"""`#491` `wait_idle` 判据的单元测试：`_probe_room_idle` 的取值组合。

**为什么这层必须单独测**：`wait_idle` 的错法只有一种——把「房间还在干活」判成空闲
（假 idle）。它一旦发生，调用方就会在中间态继续断言，于是 flaky 原样复发，而且表现
成「偶尔还红」。HTTP 用例很难稳定造出「`state==IDLE` 但 job 还在队列里」这一瞬间，
所以这里直接把运行时房间与 job 查询替换掉，逐个钉住判据的每个分支。

**`#499` 之后的量具**：`message_count` 与 `min_messages` 都按**房间真实消息总数**
（DB `COUNT(*)`，桩在 `gtRoomMessageManager.count_room_messages`），
**不再读运行时房间的内存窗口** `room.messages`（那是 ≤100 的滑窗）。
所以本文件的假房间只提供 `state` / `current_turn_agent_id` 两个属性，
消息数一律由 `db_message_count` 显式给出——不要在桩里用窗口条数冒充总数。
"""

from __future__ import annotations

import pytest

from constants import RoomState
from controller import roomController
from dal.db import gtRoomMessageManager, gtScheduleJobManager
from service import roomService


class _FakeRoom:
    """只暴露 `_probe_room_idle` 会读的两个运行时属性。

    刻意**不**提供 `messages`：实现若又回去读内存窗口，这里会直接 AttributeError，
    比断言更早、更清楚地暴露回退。
    """

    def __init__(self, state: RoomState, current_turn: int | None):
        self.state = state
        self.current_turn_agent_id = current_turn


@pytest.fixture
def patch_probe(monkeypatch):
    """按用例需要装配：运行时房间、是否有未完成 job、DB 真实消息数。"""

    def _apply(*, room: _FakeRoom | None, has_job: bool, db_message_count: int = 0):
        monkeypatch.setattr(roomService, "get_room", lambda room_id: room)
        monkeypatch.setattr(gtScheduleJobManager, "has_unfinished_room_job", _async(has_job))
        monkeypatch.setattr(
            gtRoomMessageManager, "count_room_messages", _async(db_message_count),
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
    patch_probe(room=_FakeRoom(RoomState.IDLE, None), has_job=False, db_message_count=3)

    snapshot = await roomController._probe_room_idle(room_id=1, min_messages=0)

    assert snapshot["idle"] is True
    assert snapshot["initialized"] is True
    assert snapshot["message_count"] == 3


@pytest.mark.asyncio
async def test_scheduling_room_is_not_idle(patch_probe):
    """回合进行中（SCHEDULING + 当前发言人）不算空闲。"""
    patch_probe(room=_FakeRoom(RoomState.SCHEDULING, 7), has_job=False, db_message_count=3)

    snapshot = await roomController._probe_room_idle(room_id=1, min_messages=0)

    assert snapshot["idle"] is False
    assert snapshot["current_turn_agent_id"] == 7


@pytest.mark.asyncio
async def test_idle_state_with_pending_job_is_not_idle(patch_probe):
    """**核心分支**：状态已回 IDLE，但房间还有未完成 job ⇒ 不得算空闲。

    这就是「只看 `state == IDLE` 会提前返回」的那个空隙：消息入库 → job 派出 →
    job 还没被消费完，此刻房子看起来是 IDLE。
    """
    patch_probe(room=_FakeRoom(RoomState.IDLE, None), has_job=True, db_message_count=3)

    snapshot = await roomController._probe_room_idle(room_id=1, min_messages=0)

    assert snapshot["idle"] is False
    assert snapshot["has_unfinished_job"] is True


@pytest.mark.asyncio
async def test_idle_but_zero_messages_means_not_initialized(patch_probe):
    """IDLE 且 0 条消息 = 还没初始化完（激活流程中间），必须继续等。"""
    patch_probe(room=_FakeRoom(RoomState.IDLE, None), has_job=False, db_message_count=0)

    snapshot = await roomController._probe_room_idle(room_id=1, min_messages=0)

    assert snapshot["idle"] is False
    assert snapshot["initialized"] is False


@pytest.mark.asyncio
async def test_init_state_is_not_idle(patch_probe):
    """INIT（未激活）不是空闲。"""
    patch_probe(room=_FakeRoom(RoomState.INIT, None), has_job=False, db_message_count=5)

    snapshot = await roomController._probe_room_idle(room_id=1, min_messages=0)

    assert snapshot["idle"] is False
    assert snapshot["initialized"] is False


@pytest.mark.asyncio
async def test_min_messages_not_reached_is_not_idle(patch_probe):
    """`min_messages` 未达到时即使房间安静也不能算就绪。"""
    patch_probe(room=_FakeRoom(RoomState.IDLE, None), has_job=False, db_message_count=1)

    snapshot = await roomController._probe_room_idle(room_id=1, min_messages=2)

    assert snapshot["idle"] is False
    assert snapshot["message_count"] == 1


@pytest.mark.asyncio
async def test_room_not_loaded_counts_as_not_initialized(patch_probe):
    """房间不在运行时表里（未装载）⇒ 未初始化，消息数同样走 DB 真实总数。"""
    patch_probe(room=None, has_job=False, db_message_count=4)

    snapshot = await roomController._probe_room_idle(room_id=1, min_messages=0)

    assert snapshot["idle"] is False
    assert snapshot["initialized"] is False
    assert snapshot["message_count"] == 4


@pytest.mark.asyncio
async def test_scheduling_without_current_turn_is_not_idle(patch_probe):
    """**单独钉住 `state == IDLE` 这个条件**：SCHEDULING 且当前发言人已为空也不算空闲。

    为什么必须单列：真实时序里 job 派出后 `current_turn_agent_id` 先被清空、房间状态
    要晚一步才回 IDLE，于是「状态还在 SCHEDULING / 当前发言人 None」是可观测的真实组合。
    若判据只写 `current_turn_after is None`，`state` 那个条件就成了摆设——去掉它这里全绿。
    """
    patch_probe(room=_FakeRoom(RoomState.SCHEDULING, None), has_job=False, db_message_count=3)

    snapshot = await roomController._probe_room_idle(room_id=1, min_messages=0)

    assert snapshot["state"] == RoomState.SCHEDULING.name
    assert snapshot["current_turn_agent_id"] is None
    assert snapshot["idle"] is False


@pytest.mark.asyncio
async def test_snapshot_disturbed_during_db_query_is_not_idle(monkeypatch):
    """**单独钉住 `stable` 复核**：查库（唯一的 await）期间房间又动了 ⇒ 本轮判未就绪。

    判据要的是「同一时刻」的运行时状态；查库必须 await，于是存在
    「查库前安静、查库后房间被唤醒」的窗口，此刻若直接采信快照就是假 idle。
    对照组见下一条（同样的装配、不扰动 ⇒ idle）。
    """
    room = _FakeRoom(RoomState.IDLE, None)
    monkeypatch.setattr(roomService, "get_room", lambda room_id: room)
    monkeypatch.setattr(gtRoomMessageManager, "count_room_messages", _async(3))

    async def _unfinished_job_and_disturb(*_args, **_kwargs):
        # 查库期间房间被新消息唤醒：状态与当前发言人同时变
        room.state = RoomState.SCHEDULING
        room.current_turn_agent_id = 7
        return False

    monkeypatch.setattr(
        gtScheduleJobManager, "has_unfinished_room_job", _unfinished_job_and_disturb,
    )

    snapshot = await roomController._probe_room_idle(room_id=1, min_messages=0)

    assert snapshot["state"] == RoomState.SCHEDULING.name
    assert snapshot["idle"] is False


@pytest.mark.asyncio
async def test_snapshot_undisturbed_control_is_idle(monkeypatch):
    """上一条的不扰动对照组：装配完全相同，只是查库期间房间没动 ⇒ idle。

    有它才能证明上一条变红是「被扰动」导致的，而不是装配本身不成立。
    """
    room = _FakeRoom(RoomState.IDLE, None)
    monkeypatch.setattr(roomService, "get_room", lambda room_id: room)
    monkeypatch.setattr(gtRoomMessageManager, "count_room_messages", _async(3))
    monkeypatch.setattr(gtScheduleJobManager, "has_unfinished_room_job", _async(False))

    snapshot = await roomController._probe_room_idle(room_id=1, min_messages=0)

    assert snapshot["message_count"] == 3
    assert snapshot["idle"] is True


@pytest.mark.asyncio
async def test_min_messages_equal_to_count_is_idle(patch_probe):
    """`min_messages` **恰好等于**当前条数时必须判 idle（判据是 `>=`，不是 `>`）。

    为什么单列这一格：调用方最自然的用法就是「等到至少有我这条」（`min_messages` 取当前
    条数），实现若写成 `message_count > min_messages`，这一格会一直等到超时，而
    「没达到 ⇒ 不 idle」那几条用例仍然全绿——判据没有鉴别力。
    变异自证：把 `>=` 改成 `>`，本条必须红；还原后必须绿。
    """
    patch_probe(room=_FakeRoom(RoomState.IDLE, None), has_job=False, db_message_count=3)

    snapshot = await roomController._probe_room_idle(room_id=1, min_messages=3)

    assert snapshot["message_count"] == 3
    assert snapshot["idle"] is True


@pytest.mark.asyncio
async def test_message_count_is_db_total_not_memory_window(patch_probe):
    """**#499 的核心格**：报告的是 DB 真实总数，不受内存滑窗（100）压制。

    构造：真房间已有 150 条（> `WINDOW_SIZE=100`），调用方要求 `min_messages=150`。
    - 旧实现（读内存窗口）：`message_count` 恒 ≤100 ⇒ 这一格永远等不到，静默超时；
    - 新实现（DB `COUNT(*)`）：`message_count == 150` 且 `min_messages=150` 当场成立 ⇒ idle。
    变异自证：把实现换回 `len(runtime_room.messages)`，本条必须红
    （`_FakeRoom` 没有 `messages` 属性，会以 AttributeError 明确暴露回退）。
    """
    patch_probe(room=_FakeRoom(RoomState.IDLE, None), has_job=False, db_message_count=150)

    snapshot = await roomController._probe_room_idle(room_id=1, min_messages=150)

    assert snapshot["message_count"] == 150
    assert snapshot["initialized"] is True
    assert snapshot["idle"] is True
