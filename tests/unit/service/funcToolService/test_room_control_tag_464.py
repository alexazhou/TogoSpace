"""#464 单元测试：`get_room_info(tag=...)` —— Agent 一步定位自己的控制房。

## 为什么单独一个文件

`#453` 那个文件钉的是「按成员过滤」的口径（`member_names` / `member_ids` / `match`）。
本单加的是**按标签过滤**，并且带一条只有标签路径才有的语义：`tag="CONTROL"` 且未按成员
过滤时，自动锁定「调用方自己」。两类口径混在一个文件里，日后看失败信息会分不清是
「成员过滤坏了」还是「标签路径坏了」。

## 判据分组（各自会单独漂移，所以分开钉）

1. **一步定位（本单的核心可观察结果）**：`tag="CONTROL"` 不传成员参数 ⇒ 只返回
   **调用方自己**参与的控制房；别人的控制房不能出现在结果里（那是越权可见面）。
2. **组合语义**：`tag` 与 `member_*` 同时给 ⇒ **同时满足**（不是「任一个」）。
3. **无 tag 路径逐字段不变**：不传 tag 时返回体顶层仍只有 `success` / `rooms`
   （`#453` 定下的硬约束，本单不能顺手改）。
4. **错误面**：非法 tag ⇒ `invalid_tool_args` 且列出可选值；`tag="CONTROL"` 但上下文
   没有 `agent_id` ⇒ `MISSING_CONTEXT`，**不能**退化成「列出全部控制房」。
5. **不是 CONTROL 硬编码**：`tag="DEPT"` 也走同一条过滤逻辑（证明实现按标签通用，
   而不是给 CONTROL 写了个特例）。

## 恒真风险与对策

「只返回 1 条」这种断言如果样本里本来只有 1 个控制房，就永远看不出过滤是否生效。
所以样本里刻意放了：调用方自己的控制房、**另一个 Agent 的控制房**、调用方参与的
普通房间、带 `DEPT` 的群 —— 每条判据都能因为「过滤没做」而红。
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
# ① 一步定位：tag=CONTROL 自动锁定调用方自己
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_tag_control_locks_to_caller_own_control_room(monkeypatch) -> None:
    """`tag="CONTROL"` 不传成员参数 ⇒ **只**返回调用方自己的控制房（不含别人的）。"""
    rooms, agents = _sample()
    _patch(monkeypatch, rooms, agents)

    res = await tools.get_room_info(tag=RoomTag.CONTROL.value, _context=_ctx(SELF_ID))

    assert res["success"] is True, res
    names = [room["room_name"] for room in res["rooms"]]
    assert names == ["self_control"], f"一步定位返回了不该看到的房间：{names}"
    # 回显：调用方没指定成员，必须能看出「锁到了谁」
    assert res["applied_filters"]["auto_member_ids"] == [SELF_ID], res["applied_filters"]
    assert res["applied_filters"]["tag"] == RoomTag.CONTROL.value


@pytest.mark.asyncio
async def test_tag_control_result_carries_control_tag_in_view(monkeypatch) -> None:
    """返回项里能看到 `tags` 含 CONTROL —— 这是「用标签识别控制房」的可观察证据。"""
    rooms, agents = _sample()
    _patch(monkeypatch, rooms, agents)

    res = await tools.get_room_info(tag=RoomTag.CONTROL.value, _context=_ctx(SELF_ID))

    assert res["rooms"][0]["tags"] == [RoomTag.CONTROL.value], res["rooms"][0]


@pytest.mark.asyncio
async def test_tag_control_still_requires_membership(monkeypatch) -> None:
    """控制房标签存在但调用方不是成员 ⇒ 不返回（标签不是越权可见面的通行证）。"""
    rooms = [
        _room(201, "someone_else_control", [OPERATOR_ID, OTHER_ID], tags=[RoomTag.CONTROL.value]),
    ]
    _, agents = _sample()
    _patch(monkeypatch, rooms, agents)

    res = await tools.get_room_info(tag=RoomTag.CONTROL.value, _context=_ctx(SELF_ID))

    assert res["success"] is True, res
    assert res["rooms"] == [], res["rooms"]


# --------------------------------------------------------------------------- #
# ② 组合语义：tag + 成员过滤 = 同时满足
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_tag_and_member_filter_are_conjunctive(monkeypatch) -> None:
    """`tag="DEPT"` + `member_ids=[SELF]` ⇒ 两个条件都要满足（且这是 `match=all` 之外的 AND）。"""
    rooms, agents = _sample()
    _patch(monkeypatch, rooms, agents)

    res = await tools.get_room_info(
        tag=RoomTag.DEPT.value, member_ids=[SELF_ID], _context=_ctx(SELF_ID)
    )

    assert res["success"] is True, res
    names = [room["room_name"] for room in res["rooms"]]
    assert names == ["dept_room"], f"标签+成员不是同时满足：{names}"
    # 显式给了成员 ⇒ 不该再自动锁定（auto 只属于「没给成员」的情形）
    assert res["applied_filters"]["auto_member_ids"] == [], res["applied_filters"]
    assert res["applied_filters"]["resolved_member_ids"] == [SELF_ID]


@pytest.mark.asyncio
async def test_tag_dept_filters_generically(monkeypatch) -> None:
    """`tag="DEPT"` 走同一套过滤逻辑（证明实现不是给 CONTROL 写的特例）。"""
    rooms, agents = _sample()
    _patch(monkeypatch, rooms, agents)

    res = await tools.get_room_info(tag=RoomTag.DEPT.value, _context=_ctx(SELF_ID))

    names = [room["room_name"] for room in res["rooms"]]
    assert names == ["dept_room"], names


# --------------------------------------------------------------------------- #
# ③ 无 tag 路径逐字段不变
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_without_tag_body_is_unchanged(monkeypatch) -> None:
    """不传 tag 且不传成员 ⇒ 顶层仍只有 `success` / `rooms`（#453 定下的契约）。"""
    rooms, agents = _sample()
    _patch(monkeypatch, rooms, agents)

    res = await tools.get_room_info(_context=_ctx(SELF_ID))

    assert set(res) == {"success", "rooms"}, f"无过滤路径多出了字段：{sorted(res)}"
    assert len(res["rooms"]) == len(rooms)


# --------------------------------------------------------------------------- #
# ④ 错误面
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
async def test_tag_control_without_agent_identity_fails(monkeypatch) -> None:
    """`tag="CONTROL"` 但上下文没有 agent_id ⇒ 显式失败，**不得**退化成「列出全部控制房」。"""
    rooms, agents = _sample()
    _patch(monkeypatch, rooms, agents)

    res = await tools.get_room_info(tag=RoomTag.CONTROL.value, _context=_ctx(None))

    assert res["success"] is False, res
    assert res["error_code"] == toolResult.MISSING_CONTEXT, res
    assert "rooms" not in res, "失败时不应带 rooms（会被调用方当成空结果继续用）"


@pytest.mark.asyncio
async def test_tag_ignored_for_single_room_lookup(monkeypatch) -> None:
    """`room_id` 单查路径不受 tag 影响（tag 只在列表分支生效，与成员过滤同一约束）。"""
    rooms, agents = _sample()
    _patch(monkeypatch, rooms, agents)

    res = await tools.get_room_info(room_id=103, tag=RoomTag.CONTROL.value, _context=_ctx(SELF_ID))

    assert res["success"] is True, res
    assert res["room"]["room_name"] == "self_dm", res
