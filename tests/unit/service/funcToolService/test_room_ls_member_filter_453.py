"""#453 单元测试：`room ls` 按成员过滤（`improve_01.md` §4 / §7）。

判据只打**可观察结果**（返回体字段、错误码、help 文本、解析出来的选项），不钉实现细节。

三组口径分开钉，因为它们会各自漂移：

1. **无过滤路径逐字段不变**（文档 §4.4 的硬约束）——返回体顶层只能有 `success` / `rooms`，
   多一个字段就算违约，哪怕它"看起来更有用"；
2. **过滤口径与 `members` 输出同源**（文档 §2.5）——剔除 `SYSTEM`、保留 `OPERATOR`。
   两处各写一份判断是这类漂移的典型来源，所以这里既断 `members` 又不含 SYSTEM，
   又断「按 `OPERATOR` 能过滤到含 `-1` 的房间」；
3. **名称通道的错误是两种自纠动作**——`not_found`（去 `agent ls` 找名字）与
   `ambiguous_member`（改用 `--member-id` 换通道）。合成一个码会让调用方重试同一个写法。

`match` 与 `SYSTEM` 两条判据都做过变异验证（把 `all` 当 `any`、去掉 SYSTEM 剔除 ⇒ 对应用例
变红），否则「恒真断言」也能让它们绿。
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import service.roomService as roomService
import toolResult
from constants import EmployStatus, RoomType, SpecialAgent
from service.funcToolService import consoleRegistry as cr
from service.funcToolService import consoleTool as ct
from service.funcToolService import tools
from service.funcToolService.consoleParsing import ConsoleError, _parse_options
from service.roomService import ToolCallContext

TEAM_ID = 1
SYSTEM_ID = int(SpecialAgent.SYSTEM.value)
OPERATOR_ID = int(SpecialAgent.OPERATOR.value)


def _ctx() -> ToolCallContext:
    return ToolCallContext(agent_id=1, team_id=TEAM_ID, tool_name="get_room_info")


def _agent(
    agent_id: int,
    name: str,
    display_name: str | None = None,
    employ_status: EmployStatus = EmployStatus.ON_BOARD,
) -> SimpleNamespace:
    """成员替身：带 `display_name`（真实 `GtAgent` 是 property，替身直接给字段）。"""
    return SimpleNamespace(
        id=agent_id,
        name=name,
        display_name=display_name or name,
        employ_status=employ_status,
    )


def _room(room_id: int, name: str, agent_ids: list[int]) -> SimpleNamespace:
    return SimpleNamespace(
        id=room_id,
        team_id=TEAM_ID,
        name=name,
        type=RoomType.PRIVATE,
        agent_ids=list(agent_ids),
        tags=[],
        initial_topic="",
        max_rounds=None,
        i18n={},
    )


def _patch(
    monkeypatch,
    rooms: list[SimpleNamespace],
    agents: list[SimpleNamespace],
    *,
    operator: SimpleNamespace | None = None,
) -> None:
    """把房间/成员查询与运行态换成替身（运行态不建：`state` 走 INIT 分支）。"""

    async def _by_id(room_id: int):
        return next((room for room in rooms if room.id == room_id), None)

    monkeypatch.setattr(tools.gtRoomManager, "get_rooms_by_team", AsyncMock(return_value=rooms))
    monkeypatch.setattr(tools.gtRoomManager, "get_room_by_id", AsyncMock(side_effect=_by_id))
    monkeypatch.setattr(
        tools.gtRoomManager, "get_room_by_team_and_name",
        AsyncMock(side_effect=lambda team_id, name: next((r for r in rooms if r.name == name), None)),
    )
    monkeypatch.setattr(roomService, "get_room", lambda room_id: None)
    monkeypatch.setattr(
        tools.gtRoomMessageManager, "count_room_messages", AsyncMock(return_value=0),
    )
    monkeypatch.setattr(tools.gtAgentManager, "get_team_all_agents", AsyncMock(return_value=agents))
    monkeypatch.setattr(
        tools.gtAgentManager, "get_agents_by_ids",
        AsyncMock(return_value=[operator] if operator is not None else []),
    )


# --------------------------------------------------------------------------- #
# ① help / 可达性：过滤选项只在 `room ls`
# --------------------------------------------------------------------------- #


def test_help_renders_filter_options_on_room_ls() -> None:
    """`room ls` 的 help 必须出现三个过滤参数的短形态（文档 §4.1 的 CLI 形态）。"""
    detail = ct.HELP_DETAIL["room ls"]

    for option in ("--member", "--member-id", "--match"):
        assert option in detail, f"`room ls` 的 help 缺 {option}：\n{detail}"
    # 用法行同时要宣称「有选项」——否则模型不会去点开选项区。
    assert "[--选项 ...]" in detail.splitlines()[0], detail


def test_room_get_does_not_render_filter_options() -> None:
    """`room get <id>` 上不出现过滤参数（过滤只在列表分支生效，`exclude` 必须覆盖）。"""
    detail = ct.HELP_DETAIL["room get"]

    for option in ("--member", "--member-id", "--match"):
        assert option not in detail, f"`room get` 仍渲染了 {option}：\n{detail}"


@pytest.mark.parametrize(
    "argv",
    [
        ["--member", "alice"],
        ["--member-id", "9"],
        ["--match", "all"],
    ],
)
def test_room_get_rejects_filter_options_at_parse(argv: list[str]) -> None:
    """裁剪要落到解析白名单：`room get 1 --member x` 是 `unknown_option`，不是静默忽略。"""
    spec = cr.get_table().by_path["room get"]

    with pytest.raises(ConsoleError) as excinfo:
        _parse_options(spec, argv)

    assert excinfo.value.code == "unknown_option", excinfo.value


def test_filter_options_parse_equivalently_in_three_forms() -> None:
    """CSV / 重复出现 / JSON 数组三种写法解析后**等价的工具入参**（文档 §7.3）。"""
    spec = cr.get_table().by_path["room ls"]
    # 只断言真的传下去的那一项：`match` 没写就不该出现在入参里（默认值由工具签名给）。
    expected = {"member_names": ["alice", "bob"]}

    for argv in (
        ["--member", "alice,bob"],
        ["--member", "alice", "--member", "bob"],
        ["--member", '["alice","bob"]'],
        ["--member-names", "alice,bob"],
    ):
        positional, options, _source = _parse_options(spec, argv)
        args = ct._option_args(spec, options)
        for key, value in expected.items():
            assert args.get(key) == value, (argv, key, args)
        assert "match" not in args, (argv, args)


def test_member_id_accepts_csv_of_integers_and_rejects_quoted_strings() -> None:
    """`--member-id` 走整数元素收敛：`9,10` 与 `[9,10]` 可用，`["9"]` 被拒（文档 §7.4）。"""
    spec = cr.get_table().by_path["room ls"]

    for argv in (["--member-id", "9,10"], ["--member-id", "[9,10]"]):
        _positional, options, _source = _parse_options(spec, argv)
        args = ct._option_args(spec, options)
        assert args.get("member_ids") == [9, 10], (argv, args)

    with pytest.raises(ConsoleError) as excinfo:
        _positional, options, _source = _parse_options(spec, ["--member-id", '["9"]'])
        ct._option_args(spec, options)
    assert "整数" in str(excinfo.value) or "[9,10]" in str(excinfo.value), excinfo.value


# --------------------------------------------------------------------------- #
# ② 回归：无过滤路径逐字段不变
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_no_filter_response_keys_unchanged(monkeypatch) -> None:
    """不传过滤参数 ⇒ 顶层只有 `success` / `rooms`，且不出现 `count` / `applied_filters`。"""
    _patch(
        monkeypatch,
        [_room(11, "r_alpha", [1, 2]), _room(22, "r_beta", [2])],
        [_agent(1, "alice"), _agent(2, "bob")],
    )

    result = await tools.get_room_info(_context=_ctx())

    assert set(result) == {"success", "rooms"}, sorted(result)
    assert [room["room_name"] for room in result["rooms"]] == ["r_alpha", "r_beta"]
    # 既有的列表项字段一个都不许少（#335 的 `room_id` 是被打回过的字段）。
    assert set(result["rooms"][0]) == {
        "room_id", "room_name", "room_type", "state", "members", "member_count", "tags",
    }


@pytest.mark.asyncio
async def test_explicit_empty_lists_match_zero_rooms(monkeypatch) -> None:
    """`member_ids=[]` / `member_names=[]` ⇒ **匹配 0 条**（#467 反转 #453 的口径）。

    `[]` 是「要求匹配 0 个成员」的合法意图，不是「不筛」。只有 `None`（不传）才表示没这个条件。
    这条刻意让「空数组」与「不传」在**同一份数据**上对照：若实现把 `[]` 当「没给过滤」，
    `rooms` 会是 1 条（全部）而不是 0 条，用例即红。

    实现侧必须短路：空集合在 `match="all"` 下是「空真」（`set() <= members` 恒为 True），
    不短路会把全部房间返回，正好与语义相反 —— 所以 `all` 也要钉一次。
    """
    _patch(monkeypatch, [_room(11, "r_alpha", [1])], [_agent(1, "alice")])

    unfiltered = await tools.get_room_info(_context=_ctx())
    empty_ids = await tools.get_room_info(member_ids=[], _context=_ctx())
    empty_names = await tools.get_room_info(member_names=[], _context=_ctx())
    empty_both_all = await tools.get_room_info(member_names=[], member_ids=[], match="all", _context=_ctx())

    assert set(unfiltered) == {"success", "rooms"}, sorted(unfiltered)
    assert len(unfiltered["rooms"]) == 1, "不传过滤参数应返回全部房间（对照组）"
    for label, result in (
        ("member_ids=[]", empty_ids),
        ("member_names=[]", empty_names),
        ("两个都给空 + match=all", empty_both_all),
    ):
        assert result["success"] is True, (label, result)
        assert set(result) == {"success", "rooms"}, (label, sorted(result))
        assert result["rooms"] == [], f"{label} 应匹配 0 条，实际 {len(result['rooms'])} 条"


# --------------------------------------------------------------------------- #
# ③ 名称解析：name / display_name / 歧义 / 未知名 / OPERATOR
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_filter_matches_member_name(monkeypatch) -> None:
    """按**成员名**过滤：返回的每个房间都真的含这个人（逐条断言，不抽样）。"""
    _patch(
        monkeypatch,
        [
            _room(11, "with_alice", [1, 2]),
            _room(22, "without_alice", [2, 3]),
        ],
        [_agent(1, "alice"), _agent(2, "bob"), _agent(3, "carol")],
    )

    result = await tools.get_room_info(member_names=["alice"], _context=_ctx())

    assert result["success"] is True, result
    assert [room["room_name"] for room in result["rooms"]] == ["with_alice"]
    assert all("alice" in room["members"] for room in result["rooms"])
    # 名字通道与 id 通道必须命中同一批房间（替代被删掉的 `resolved_member_ids` 回显断言）
    by_id = await tools.get_room_info(member_ids=[1], _context=_ctx())
    assert [room["room_name"] for room in by_id["rooms"]] == [
        room["room_name"] for room in result["rooms"]
    ], by_id


@pytest.mark.asyncio
async def test_filter_matches_display_name(monkeypatch) -> None:
    """按**显示名**过滤：界面上看到的名字必须能用（文档 §2.4 的坑）。"""
    _patch(
        monkeypatch,
        [_room(11, "with_alice", [1, 2]), _room(22, "other", [2])],
        [_agent(1, "alice", "阿丽丝"), _agent(2, "bob")],
    )

    result = await tools.get_room_info(member_names=["阿丽丝"], _context=_ctx())

    assert [room["room_name"] for room in result["rooms"]] == ["with_alice"], result
    by_id = await tools.get_room_info(member_ids=[1], _context=_ctx())
    assert [room["room_name"] for room in by_id["rooms"]] == ["with_alice"], by_id


@pytest.mark.asyncio
async def test_name_matching_both_fields_of_same_agent_is_not_ambiguous(monkeypatch) -> None:
    """同一个人「本名命中 + 显示名命中」不算歧义（文档 §7.5）。"""
    _patch(
        monkeypatch,
        [_room(11, "r", [1])],
        [_agent(1, "alice", "alice"), _agent(2, "bob", "bob")],
    )

    result = await tools.get_room_info(member_names=["alice"], _context=_ctx())

    assert result["success"] is True, result
    assert [room["room_name"] for room in result["rooms"]] == ["r"], result


class _DisplayNameRaises:
    """`display_name` 在 AppConfig 未初始化时会抛 RuntimeError 的成员替身。"""

    def __init__(self, agent_id: int, name: str) -> None:
        self.id = agent_id
        self.name = name
        self.employ_status = EmployStatus.ON_BOARD

    @property
    def display_name(self) -> str:
        raise RuntimeError("AppConfig 未初始化，请先调用 configUtil.load(...)")


@pytest.mark.asyncio
async def test_display_name_failure_falls_back_to_name(monkeypatch) -> None:
    """`display_name` 抛异常（AppConfig 未初始化）时退回 `name`，过滤仍可用。

    这不是假想边界：`GtAgent.display_name` → `i18nUtil` → `configUtil.get_language()`，
    独立脚本/未加载配置的进程里会直接抛 RuntimeError（本单实测踩到）。名称解析不该因为
    「读不到语言配置」整条不可用。
    """
    _patch(monkeypatch, [_room(11, "r", [1])], [_DisplayNameRaises(1, "alice")])

    result = await tools.get_room_info(member_names=["alice"], _context=_ctx())

    assert result["success"] is True, result
    assert [room["room_name"] for room in result["rooms"]] == ["r"]


@pytest.mark.asyncio
async def test_duplicate_name_reports_ambiguous_member_with_candidates(monkeypatch) -> None:
    """重名 ⇒ `ambiguous_member`，候选里给 `id:name(display)` 并指路 `--member-id`。"""
    _patch(
        monkeypatch,
        [_room(11, "r", [1, 2])],
        [
            _agent(1, "dup", "老王"),
            _agent(2, "dup", "老王二"),
        ],
    )

    result = await tools.get_room_info(member_names=["dup"], _context=_ctx())

    assert result["success"] is False, result
    assert result["error_code"] == toolResult.AMBIGUOUS_MEMBER, result
    for fragment in ("1:dup(老王)", "2:dup(老王二)", "member-id"):
        assert fragment in result["message"], result["message"]


@pytest.mark.asyncio
async def test_unknown_name_lists_every_unresolved_member(monkeypatch) -> None:
    """未知名 ⇒ `not_found`，一次列出**全部**未解析项（不是只报第一个）。"""
    _patch(monkeypatch, [_room(11, "r", [1])], [_agent(1, "alice")])

    result = await tools.get_room_info(
        member_names=["alice", "查无此人", "也没这人"], _context=_ctx(),
    )

    assert result["success"] is False, result
    assert result["error_code"] == toolResult.NOT_FOUND, result
    for fragment in ("查无此人", "也没这人", "agent ls"):
        assert fragment in result["message"], result["message"]


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["OPERATOR", "操作者"])
async def test_operator_is_filterable_by_name_and_display_name(monkeypatch, name: str) -> None:
    """`OPERATOR`（`-1`）在房间里，必须能按它的名字或显示名过滤到。

    它的记录挂在 `team_id=-1`，不在团队列表里 —— 只按团队列表解析的话，这条会红。
    """
    operator = _agent(OPERATOR_ID, "OPERATOR", "操作者")
    _patch(
        monkeypatch,
        [_room(11, "with_operator", [OPERATOR_ID, 1]), _room(22, "no_operator", [1])],
        [_agent(1, "alice")],
        operator=operator,
    )

    result = await tools.get_room_info(member_names=[name], _context=_ctx())

    assert result["success"] is True, result
    names = [room["room_name"] for room in result["rooms"]]
    assert names == ["with_operator"], names


# --------------------------------------------------------------------------- #
# ④ 过滤口径：SYSTEM 剔除 / OPERATOR 保留 / any 与 all
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_members_never_show_system_but_filtering_by_system_id_is_rejected(monkeypatch) -> None:
    """`members` 与过滤同源：`SYSTEM` 不是房间成员 —— 既不出现在 `members`，也不能按 id 过滤。

    `member_ids` 只收正整数（文档 §5），所以 `-2` 走 `invalid_tool_args`；要过滤 `OPERATOR`
    请用名字通道（`--member 操作者`），这也是文档 §4.2.3 把特殊名映射到 `-1` 的原因。
    """
    _patch(
        monkeypatch,
        [_room(11, "r_system_plus_alice", [SYSTEM_ID, 1])],
        [_agent(1, "alice")],
    )

    listed = await tools.get_room_info(_context=_ctx())
    assert listed["rooms"][0]["members"] == ["alice"], listed["rooms"][0]
    assert listed["rooms"][0]["member_count"] == 1

    by_system = await tools.get_room_info(member_ids=[SYSTEM_ID], _context=_ctx())
    assert by_system["success"] is False, by_system
    assert by_system["error_code"] == toolResult.INVALID_TOOL_ARGS, by_system

    # 同一条房间里按真人过滤仍然命中（剔除 SYSTEM 不该把整个房间的成员集合弄空）。
    by_alice = await tools.get_room_info(member_names=["alice"], _context=_ctx())
    assert [room["room_name"] for room in by_alice["rooms"]] == ["r_system_plus_alice"], by_alice


@pytest.mark.asyncio
async def test_match_any_requires_one_and_all_requires_every(monkeypatch) -> None:
    """`any` = 含任一；`all` = 同时含全部 —— 同一份数据两种口径结果必须不同。"""
    _patch(
        monkeypatch,
        [
            _room(11, "only_alice", [1]),
            _room(22, "alice_and_bob", [1, 2]),
            _room(33, "only_bob", [2]),
        ],
        [_agent(1, "alice"), _agent(2, "bob")],
    )

    any_result = await tools.get_room_info(
        member_names=["alice", "bob"], _context=_ctx(),
    )
    all_result = await tools.get_room_info(
        member_names=["alice", "bob"], match="all", _context=_ctx(),
    )

    assert [room["room_name"] for room in any_result["rooms"]] == [
        "only_alice", "alice_and_bob", "only_bob",
    ], any_result
    assert [room["room_name"] for room in all_result["rooms"]] == ["alice_and_bob"], all_result


@pytest.mark.asyncio
async def test_member_ids_and_names_take_union(monkeypatch) -> None:
    """名称通道与 id 通道取并集（两者语义正交，不报错）。"""
    _patch(
        monkeypatch,
        [_room(11, "r_a", [1]), _room(22, "r_b", [2]), _room(33, "r_c", [3])],
        [_agent(1, "alice"), _agent(2, "bob"), _agent(3, "carol")],
    )

    result = await tools.get_room_info(
        member_names=["alice"], member_ids=[2], _context=_ctx(),
    )

    assert [room["room_name"] for room in result["rooms"]] == ["r_a", "r_b"], result


@pytest.mark.asyncio
async def test_empty_result_is_success_not_error(monkeypatch) -> None:
    """过滤后没有房间 ⇒ `success: true` + 空数组（不是错误：调用方要能区分「参数错」与「确实没有」）。"""
    _patch(monkeypatch, [_room(11, "r", [1])], [_agent(1, "alice"), _agent(2, "bob")])

    result = await tools.get_room_info(member_names=["bob"], _context=_ctx())

    assert result["success"] is True, result
    assert result["rooms"] == []
    assert set(result) == {"success", "rooms"}, sorted(result)


# --------------------------------------------------------------------------- #
# ⑤ 参数校验：match 非法 / member_ids 非法
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_invalid_match_value_is_rejected(monkeypatch) -> None:
    """`match` 非法值 ⇒ `invalid_tool_args`，message 给出有效值（不许当成 any 静默跑）。"""
    _patch(monkeypatch, [_room(11, "r", [1])], [_agent(1, "alice")])

    result = await tools.get_room_info(
        member_names=["alice"], match="every", _context=_ctx(),
    )

    assert result["success"] is False, result
    assert result["error_code"] == toolResult.INVALID_TOOL_ARGS, result
    for fragment in ("any", "all"):
        assert fragment in result["message"], result["message"]


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_id", [0, -1])
async def test_non_positive_member_id_is_rejected(monkeypatch, bad_id: int) -> None:
    """`member_ids` 只接受正整数，非法值要点名（文档 §5）。"""
    _patch(monkeypatch, [_room(11, "r", [1])], [_agent(1, "alice")])

    result = await tools.get_room_info(member_ids=[bad_id], _context=_ctx())

    assert result["success"] is False, result
    assert result["error_code"] == toolResult.INVALID_TOOL_ARGS, result
    assert str(bad_id) in result["message"], result["message"]


# --------------------------------------------------------------------------- #
# ⑥ 单查分支不受影响
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_room_get_ignores_filter_and_returns_detail(monkeypatch) -> None:
    """`room get <id>` 的返回体与过滤无关（过滤参数即使在工具层直调也不改变单查结果）。"""
    _patch(monkeypatch, [_room(11, "r_alpha", [1, 2])], [_agent(1, "alice"), _agent(2, "bob")])

    result = await tools.get_room_info(
        room_id=11, member_names=["nobody"], match="all", _context=_ctx(),
    )

    assert set(result) == {"success", "room"}, sorted(result)
    assert result["room"]["room_name"] == "r_alpha"
