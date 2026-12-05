"""#464 / #467 单元测试：`get_room_info(tag=...)` —— 按标签过滤房间。

## 口径变更（#467，Operator 2026-12-05 19:22–19:26 定）

`#464` 曾让 `tag="CONTROL"` 在「未传成员参数」时**自动锁定调用方自己**。`#467` 把这条取消：

- `tag` **只做标签过滤** —— `tag="CONTROL"` 返回团队内**所有**带该标签的房间（自己的 + 别人的）；
- 缺 `agent_id` 时**不再报错**（自动锁定既然没了，身份也就不是必要条件）；
- 要一步定位「我自己的控制房」，必须**显式**给出自己的成员条件：
  `tag="CONTROL", member_names=["<自己的名字>"]`。

## 判据分组（各自会单独漂移，所以分开钉）

1. **标签过滤本身**：`tag="CONTROL"` 返回全部带标签的房间，别人的控制房**也要出现**
   （这条正是 #467 反转 #464 的地方 —— 若实现退回「自动锁定自己」，它会红）。
2. **显式定位**：`tag` + 自己的成员条件 ⇒ 只返回自己那一间（替代掉被删掉的自动锁定用法）。
3. **返回结构统一**（#467 的 A）：有过滤与无过滤**顶层都只有** `success` / `rooms`
   （`count` 与 `applied_filters` 已删）。
4. **无身份不报错**（#467 的 B 后半）：`tag="CONTROL"` + 上下文无 `agent_id` ⇒ 正常返回。
5. **组合语义**：`tag` 与 `member_*` 同时给 ⇒ **同时满足**（不是「任一个」）。
6. **不是 CONTROL 硬编码**：`tag="DEPT"` 也走同一条过滤逻辑。

## 恒真风险与对策

「只返回 1 条」这种断言如果样本里本来只有 1 个控制房，就永远看不出过滤是否生效。
所以样本里刻意放了：调用方自己的控制房、**另一个 Agent 的控制房**、调用方参与的
普通房间、带 `DEPT` 的群 —— 每条判据都能因为「过滤没做」或「又退回自动锁定」而红。
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import service.roomService as roomService
import toolResult
from constants import EmployStatus, RoomTag, RoomType, SpecialAgent
from service.funcToolService import tools
from service.roomService import ToolCallContext

TEAM_ID = 1
SELF_ID = 1
OTHER_ID = 2
OPERATOR_ID = int(SpecialAgent.OPERATOR.value)


def _ctx(agent_id: int | None = SELF_ID) -> ToolCallContext:
    return ToolCallContext(agent_id=agent_id, team_id=TEAM_ID, tool_name="get_room_info")


def _agent(agent_id: int, name: str) -> SimpleNamespace:
    return SimpleNamespace(
        id=agent_id,
        name=name,
        display_name=name,
        employ_status=EmployStatus.ON_BOARD,
    )


def _room(
    room_id: int,
    name: str,
    agent_ids: list[int],
    *,
    tags: list[str] | None = None,
    room_type: RoomType = RoomType.PRIVATE,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=room_id,
        team_id=TEAM_ID,
        name=name,
        type=room_type,
        agent_ids=list(agent_ids),
        tags=list(tags or []),
        initial_topic="",
        max_rounds=None,
        i18n={},
    )


def _patch(monkeypatch, rooms: list[SimpleNamespace], agents: list[SimpleNamespace]) -> None:
    """把房间/成员查询与运行态换成替身（运行态不建：`state` 走 INIT 分支）。"""

    async def _by_id(room_id: int):
        return next((room for room in rooms if room.id == room_id), None)

    monkeypatch.setattr(tools.gtRoomManager, "get_rooms_by_team", AsyncMock(return_value=rooms))
    monkeypatch.setattr(tools.gtRoomManager, "get_room_by_id", AsyncMock(side_effect=_by_id))
    monkeypatch.setattr(
        tools.gtRoomManager,
        "get_room_by_team_and_name",
        AsyncMock(side_effect=lambda team_id, name: next((r for r in rooms if r.name == name), None)),
    )
    monkeypatch.setattr(roomService, "get_room", lambda room_id: None)
    monkeypatch.setattr(tools.gtRoomMessageManager, "count_room_messages", AsyncMock(return_value=0))
    monkeypatch.setattr(tools.gtAgentManager, "get_team_all_agents", AsyncMock(return_value=agents))
    monkeypatch.setattr(tools.gtAgentManager, "get_agents_by_ids", AsyncMock(return_value=[]))


#: 样本：自己的控制房 / **别人的**控制房 / 自己参与的普通私聊 / 带 DEPT 的群。
def _sample() -> tuple[list[SimpleNamespace], list[SimpleNamespace]]:
    rooms = [
        _room(101, "self_control", [OPERATOR_ID, SELF_ID], tags=[RoomTag.CONTROL.value]),
        _room(102, "other_control", [OPERATOR_ID, OTHER_ID], tags=[RoomTag.CONTROL.value]),
        _room(103, "self_dm", [SELF_ID, OTHER_ID]),  # 自己参与，但不是控制房
        _room(104, "dept_room", [SELF_ID, OTHER_ID], tags=[RoomTag.DEPT.value], room_type=RoomType.GROUP),
    ]
    agents = [_agent(SELF_ID, "self"), _agent(OTHER_ID, "other")]
    return rooms, agents


# --------------------------------------------------------------------------- #
# ① 标签过滤本身（#467 反转 #464 的自动锁定）
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_tag_control_returns_all_control_rooms_of_team(monkeypatch) -> None:
    """`tag="CONTROL"` 只按标签过滤 ⇒ 返回团队内**所有**控制房，含别人的（#467 的 B）。

    若实现退回 #464 的「未传成员就自动锁定调用方」，这里只会剩 `self_control`，用例即红。
    """
    rooms, agents = _sample()
    _patch(monkeypatch, rooms, agents)

    res = await tools.get_room_info(tag=RoomTag.CONTROL.value, _context=_ctx(SELF_ID))

    assert res["success"] is True, res
    names = sorted(room["room_name"] for room in res["rooms"])
    assert names == ["other_control", "self_control"], f"tag 未能按标签列出全部控制房：{names}"


@pytest.mark.asyncio
async def test_tag_control_without_agent_identity_succeeds(monkeypatch) -> None:
    """`tag="CONTROL"` 且上下文没有 `agent_id` ⇒ **正常返回**，不再报 `MISSING_CONTEXT`（#467 的 B）。"""
    rooms, agents = _sample()
    _patch(monkeypatch, rooms, agents)

    res = await tools.get_room_info(tag=RoomTag.CONTROL.value, _context=_ctx(None))

    assert res["success"] is True, res
    assert len(res["rooms"]) == 2, f"缺身份不应影响标签过滤：{[r['room_name'] for r in res['rooms']]}"


@pytest.mark.asyncio
async def test_tag_control_result_carries_control_tag_in_view(monkeypatch) -> None:
    """返回项里能看到 `tags` 含 CONTROL —— 这是「用标签识别控制房」的可观察证据。"""
    rooms, agents = _sample()
    _patch(monkeypatch, rooms, agents)

    res = await tools.get_room_info(tag=RoomTag.CONTROL.value, _context=_ctx(SELF_ID))

    for room in res["rooms"]:
        assert room["tags"] == [RoomTag.CONTROL.value], room


# --------------------------------------------------------------------------- #
# ② 显式定位自己的控制房（替代被删掉的自动锁定，即 #467 的 D）
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_explicit_member_filter_locates_own_control_room(monkeypatch) -> None:
    """`tag="CONTROL"` + 自己的成员条件 ⇒ 只返回自己那一间（系统提示里推荐的写法）。"""
    rooms, agents = _sample()
    _patch(monkeypatch, rooms, agents)

    res = await tools.get_room_info(
        tag=RoomTag.CONTROL.value, member_names=["self"], _context=_ctx(SELF_ID)
    )

    assert res["success"] is True, res
    names = [room["room_name"] for room in res["rooms"]]
    assert names == ["self_control"], f"显式成员条件没把结果限定到自己：{names}"


@pytest.mark.asyncio
async def test_explicit_member_id_filter_locates_own_control_room(monkeypatch) -> None:
    """id 通道同样能一步定位（名称通道之外的精确写法）。"""
    rooms, agents = _sample()
    _patch(monkeypatch, rooms, agents)

    res = await tools.get_room_info(
        tag=RoomTag.CONTROL.value, member_ids=[SELF_ID], _context=_ctx(SELF_ID)
    )

    names = [room["room_name"] for room in res["rooms"]]
    assert names == ["self_control"], names


# --------------------------------------------------------------------------- #
# ③ 返回结构统一（#467 的 A）
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_without_tag_body_is_unchanged(monkeypatch) -> None:
    """不传任何过滤 ⇒ 顶层只有 `success` / `rooms`，且条数即全部房间。"""
    rooms, agents = _sample()
    _patch(monkeypatch, rooms, agents)

    res = await tools.get_room_info(_context=_ctx(SELF_ID))

    assert set(res) == {"success", "rooms"}, f"无过滤路径多出了字段：{sorted(res)}"
    assert len(res["rooms"]) == len(rooms)


@pytest.mark.asyncio
async def test_filtered_body_has_same_shape_as_unfiltered(monkeypatch) -> None:
    """有过滤 ⇒ 顶层**同样只有** `success` / `rooms`（`count` / `applied_filters` 已删，A）。

    必须走**成员过滤**路径：基线里「只有 `tag`、没给成员」走的是「无过滤」分支，返回体本来
    就是 `{success, rooms}` —— 用那种组合做判据在改前也是绿的，等于漏检 `count`/`applied_filters`。
    """
    rooms, agents = _sample()
    _patch(monkeypatch, rooms, agents)

    res = await tools.get_room_info(
        tag=RoomTag.DEPT.value, member_ids=[SELF_ID], _context=_ctx(SELF_ID)
    )

    assert set(res) == {"success", "rooms"}, f"过滤路径仍带多余字段：{sorted(res)}"
    assert [room["room_name"] for room in res["rooms"]] == ["dept_room"], res


# --------------------------------------------------------------------------- #
# ④ 组合语义：tag + 成员过滤 = 同时满足
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_tag_and_member_filter_are_conjunctive(monkeypatch) -> None:
    """`tag="DEPT"` + `member_ids=[SELF]` ⇒ 两个条件都要满足（`match=all` 之外的 AND）。"""
    rooms, agents = _sample()
    _patch(monkeypatch, rooms, agents)

    res = await tools.get_room_info(
        tag=RoomTag.DEPT.value, member_ids=[SELF_ID], _context=_ctx(SELF_ID)
    )

    assert res["success"] is True, res
    names = [room["room_name"] for room in res["rooms"]]
    assert names == ["dept_room"], f"标签+成员不是同时满足：{names}"


@pytest.mark.asyncio
async def test_tag_dept_filters_generically(monkeypatch) -> None:
    """`tag="DEPT"` 走同一套过滤逻辑（证明实现不是给 CONTROL 写的特例）。"""
    rooms, agents = _sample()
    _patch(monkeypatch, rooms, agents)

    res = await tools.get_room_info(tag=RoomTag.DEPT.value, _context=_ctx(SELF_ID))

    names = [room["room_name"] for room in res["rooms"]]
    assert names == ["dept_room"], names


# --------------------------------------------------------------------------- #
# ⑤ 错误面
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_invalid_tag_rejected_with_allowed_values(monkeypatch) -> None:
    """非法 tag ⇒ `invalid_tool_args`，且文案列出可选值（否则调用方只能瞎猜）。"""
    rooms, agents = _sample()
    _patch(monkeypatch, rooms, agents)

    res = await tools.get_room_info(tag="NOT_A_TAG", _context=_ctx(SELF_ID))

    assert res["success"] is False, res
    assert res["error_code"] == toolResult.INVALID_TOOL_ARGS, res
    for value in (RoomTag.CONTROL.value, RoomTag.DEPT.value):
        assert value in res["message"], f"错误文案没列出 {value}：{res['message']}"


@pytest.mark.asyncio
async def test_tag_ignored_for_single_room_lookup(monkeypatch) -> None:
    """`room_id` 单查路径不受 tag 影响（tag 只在列表分支生效，与成员过滤同一约束）。"""
    rooms, agents = _sample()
    _patch(monkeypatch, rooms, agents)

    res = await tools.get_room_info(room_id=103, tag=RoomTag.CONTROL.value, _context=_ctx(SELF_ID))

    assert res["success"] is True, res
    assert res["room"]["room_name"] == "self_dm", res
