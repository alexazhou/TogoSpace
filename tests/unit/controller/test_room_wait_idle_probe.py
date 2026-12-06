"""`#491` `wait_idle` 判据的单元测试：`_probe_room_idle` 的取值组合。

**为什么这层必须单独测**：`wait_idle` 的错法只有一种——把「房间还在干活」判成空闲
（假 idle）。它一旦发生，调用方就会在中间态继续断言，于是 flaky 原样复发，而且表现
成「偶尔还红」。HTTP 用例很难稳定造出「`state==IDLE` 但 job 还在队列里」这一瞬间，
所以这里直接把运行时房间与 job 查询替换掉，逐个钉住判据的每个分支。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from constants import RoomState
from controller import roomController
from dal.db import gtScheduleJobManager
from service import roomService


class _FakeRoom:
    """只暴露 `_probe_room_idle` 会读的三个属性。"""

    def __init__(self, state: RoomState, current_turn: int | None, message_count: int):
        self.state = state
        self.current_turn_agent_id = current_turn
        self.messages = [SimpleNamespace(id=i) for i in range(message_count)]


@pytest.fixture
def patch_probe(monkeypatch):
    """按用例需要装配：运行时房间、是否有未完成 job、DB 消息数。"""

    def _apply(*, room: _FakeRoom | None, has_job: bool, db_message_count: int = 0):
        monkeypatch.setattr(roomService, "get_room", lambda room_id: room)
        monkeypatch.setattr(gtScheduleJobManager, "has_unfinished_room_job", _async(has_job))
        monkeypatch.setattr(
            roomService, "get_room_messages_from_db", _async(([None] * db_message_count, False)),
        )
        return room

    return _apply


def _async(value):
    async def _coro(*_args, **_kwargs):
        return value

    return _coro


@pytest.mark.asyncio
async def test_idle_requires_no_turn_no_job_and_initialized(patch_probe):
    """真正空闲：IDLE + 无当前发言人 + 无未完成 job + 已有消息 ⇒ idle。"""
    patch_probe(room=_FakeRoom(RoomState.IDLE, None, 3), has_job=False)

    snapshot = await roomController._probe_room_idle(room_id=1, min_messages=0)

    assert snapshot["idle"] is True
    assert snapshot["initialized"] is True
    assert snapshot["message_count"] == 3


@pytest.mark.asyncio
async def test_scheduling_room_is_not_idle(patch_probe):
    """回合进行中（SCHEDULING + 当前发言人）不算空闲。"""
    patch_probe(room=_FakeRoom(RoomState.SCHEDULING, 7, 3), has_job=False)

    snapshot = await roomController._probe_room_idle(room_id=1, min_messages=0)

    assert snapshot["idle"] is False
    assert snapshot["current_turn_agent_id"] == 7


@pytest.mark.asyncio
async def test_idle_state_with_pending_job_is_not_idle(patch_probe):
    """**核心分支**：状态已回 IDLE，但房间还有未完成 job ⇒ 不得算空闲。

    这就是「只看 `state == IDLE` 会提前返回」的那个空隙：消息入库 → job 派出 →
    job 还没被消费完，此刻房子看起来是 IDLE。
    """
    patch_probe(room=_FakeRoom(RoomState.IDLE, None, 3), has_job=True)

    snapshot = await roomController._probe_room_idle(room_id=1, min_messages=0)

    assert snapshot["idle"] is False
    assert snapshot["has_unfinished_job"] is True


@pytest.mark.asyncio
async def test_idle_but_zero_messages_means_not_initialized(patch_probe):
    """IDLE 且 0 条消息 = 还没初始化完（激活流程中间），必须继续等。"""
    patch_probe(room=_FakeRoom(RoomState.IDLE, None, 0), has_job=False)

    snapshot = await roomController._probe_room_idle(room_id=1, min_messages=0)

    assert snapshot["idle"] is False
    assert snapshot["initialized"] is False


@pytest.mark.asyncio
async def test_init_state_is_not_idle(patch_probe):
    """INIT（未激活）不是空闲。"""
    patch_probe(room=_FakeRoom(RoomState.INIT, None, 5), has_job=False)

    snapshot = await roomController._probe_room_idle(room_id=1, min_messages=0)

    assert snapshot["idle"] is False
    assert snapshot["initialized"] is False


@pytest.mark.asyncio
async def test_min_messages_not_reached_is_not_idle(patch_probe):
    """`min_messages` 未达到时即使房间安静也不能算就绪。"""
    patch_probe(room=_FakeRoom(RoomState.IDLE, None, 1), has_job=False)

    snapshot = await roomController._probe_room_idle(room_id=1, min_messages=2)

    assert snapshot["idle"] is False
    assert snapshot["message_count"] == 1


@pytest.mark.asyncio
async def test_room_not_loaded_counts_as_not_initialized(patch_probe):
    """房间不在运行时表里（未装载）⇒ 未初始化，消息数走持久层。"""
    patch_probe(room=None, has_job=False, db_message_count=4)

    snapshot = await roomController._probe_room_idle(room_id=1, min_messages=0)

    assert snapshot["idle"] is False
    assert snapshot["initialized"] is False
    assert snapshot["message_count"] == 4
