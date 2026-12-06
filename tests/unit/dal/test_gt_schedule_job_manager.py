"""`schedule_jobs` DAL 回归测试：B318 启动恢复用的批量查询。

被测对象：`gtScheduleJobManager.get_agent_ids_with_unfinished_jobs(agent_ids)`。

**为什么必须跑真实 SQL 而不是断言查询表达式**：
它的语义是「未完成 = PENDING / RUNNING / FAILED」，而 `COMPLETED` / `CANCELLED`
必须被排除。写成表达式断言时，「漏掉 FAILED」和「把 COMPLETED 也算进来」两类错
在形状上都很像对的（`status.in_([...])` 换个元素就行），只有真跑一遍才能证伪。

**为什么要一次 DISTINCT 批量查询**：启动恢复阶段 2 要按 Agent 维度判断 n 个 Agent
是否需要拉起消费协程；逐个 `has_consumable_job` 是 n 次往返，且口径还不同
（那个函数把 FAILED 视为不可消费，与启动期「FAILED 也要重跑」正好相反）。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from constants import ScheduleJobStatus, ScheduleJobType
from dal.db import gtScheduleJobManager
from model.dbModel.base import bind_database, unbind_database
from model.dbModel.gtScheduleJob import GtScheduleJob
from service.ormService import AioSqliteDatabase

from container_db_schema import migrate_all


@pytest.fixture
async def job_db(tmp_path):
    """临时文件库（跑全量迁移）+ 异步连接；`:memory:` 在连接池下每连接独立，用不了。"""
    db_path = Path(tmp_path) / "schedule_jobs.db"
    migrate_all(db_path, workspace_root=tmp_path)

    db = AioSqliteDatabase(str(db_path), pool_params={"timeout": 30})
    bind_database(db)
    await db.aio_connect()
    try:
        yield db
    finally:
        await db.aio_close()
        unbind_database()


async def _seed(rows: list[tuple[int, ScheduleJobStatus]]) -> None:
    """按 (agent_id, status) 造调度任务记录。"""
    for agent_id, status in rows:
        await GtScheduleJob.aio_create(
            agent_id=agent_id,
            job_type=ScheduleJobType.ROOM_MESSAGE,
            task_data={"room_id": 1},
            status=status,
        )


async def test_pending_running_failed_all_count_as_unfinished(job_db):
    """PENDING / RUNNING / FAILED 三种都必须命中（FAILED 是 B318 要重跑的那一类）。"""
    await _seed([
        (1, ScheduleJobStatus.PENDING),
        (2, ScheduleJobStatus.RUNNING),
        (3, ScheduleJobStatus.FAILED),
    ])

    assert await gtScheduleJobManager.get_agent_ids_with_unfinished_jobs([1, 2, 3]) == {1, 2, 3}


async def test_completed_and_cancelled_agents_are_excluded(job_db):
    """只剩 COMPLETED / CANCELLED 的 Agent 不得被拉起（否则每次启动都白转一圈 ACTIVE→IDLE）。"""
    await _seed([
        (1, ScheduleJobStatus.COMPLETED),
        (2, ScheduleJobStatus.CANCELLED),
        (3, ScheduleJobStatus.PENDING),
    ])

    assert await gtScheduleJobManager.get_agent_ids_with_unfinished_jobs([1, 2, 3]) == {3}


async def test_agent_without_any_record_is_excluded(job_db):
    """完全没有调度记录的 Agent 不返回。"""
    await _seed([(1, ScheduleJobStatus.PENDING)])

    assert await gtScheduleJobManager.get_agent_ids_with_unfinished_jobs([1, 99]) == {1}


async def test_result_is_scoped_to_the_given_agent_ids(job_db):
    """入参之外的 Agent 即使有未完成任务也不能出现在结果里（防「宁多勿少」式扩大）。"""
    await _seed([
        (1, ScheduleJobStatus.PENDING),
        (2, ScheduleJobStatus.FAILED),
    ])

    assert await gtScheduleJobManager.get_agent_ids_with_unfinished_jobs([1]) == {1}


async def test_multiple_jobs_per_agent_are_deduplicated(job_db):
    """同一 Agent 多条未完成任务只返回一次（`SELECT DISTINCT` 的去重语义）。"""
    await _seed([
        (1, ScheduleJobStatus.PENDING),
        (1, ScheduleJobStatus.FAILED),
        (1, ScheduleJobStatus.RUNNING),
    ])

    assert await gtScheduleJobManager.get_agent_ids_with_unfinished_jobs([1]) == {1}


async def test_empty_input_returns_empty_set_without_query(job_db):
    """空入参直接返回空集合：`id IN ()` 是非法 SQL，提前返回才不会在恢复期炸库。"""
    await _seed([(1, ScheduleJobStatus.PENDING)])

    assert await gtScheduleJobManager.get_agent_ids_with_unfinished_jobs([]) == set()


# ── #491：`has_unfinished_room_job` / `job_room_id`（wait_idle 的判据数据源）──
#
# 这两个函数的错法都很安静：漏判 ⇒ `wait_idle` 返回「假 idle」⇒ #446 那条
# 「断言房间第 N 条消息」的 flaky 原样复发，而且表现为「偶尔还红」。
# 所以必须真跑 SQL，覆盖：int / 字符串 room_id、缺失 room_id、别的房间、
# 以及只有 COMPLETED 时不得误判为未完成。


async def test_room_job_detected_for_int_and_string_room_id(job_db):
    """int 与字符串两种写法都必须命中：`"7"` 漏判就是假 idle。"""
    await GtScheduleJob.aio_create(
        agent_id=1, job_type=ScheduleJobType.ROOM_MESSAGE, task_data={"room_id": 7},
        status=ScheduleJobStatus.PENDING,
    )
    await GtScheduleJob.aio_create(
        agent_id=2, job_type=ScheduleJobType.ROOM_MESSAGE, task_data={"room_id": "8"},
        status=ScheduleJobStatus.RUNNING,
    )

    assert await gtScheduleJobManager.has_unfinished_room_job(7) is True
    assert await gtScheduleJobManager.has_unfinished_room_job(8) is True


async def test_room_job_not_detected_for_other_room(job_db):
    """别的房间的任务不得算到本房间头上。"""
    await GtScheduleJob.aio_create(
        agent_id=1, job_type=ScheduleJobType.ROOM_MESSAGE, task_data={"room_id": 11},
        status=ScheduleJobStatus.PENDING,
    )

    assert await gtScheduleJobManager.has_unfinished_room_job(11) is True
    assert await gtScheduleJobManager.has_unfinished_room_job(12) is False


async def test_room_scoped_job_without_room_id_is_treated_as_busy(job_db):
    """**fail-safe**：房间类任务取不到 `room_id` ⇒ 按「无法证明空闲」处理，不得返回空闲。

    退化方向必须是「宁可超时，不可假 idle」：`schedule_jobs` 没有 room_id 列，房间信息
    在 `task_data["room_id"]`；哪天这个字段改名/写脏，若这里判成「没有本房间的 job」，
    `wait_idle` 会静默退化成「永远 idle」，把 flaky 藏回去而不是暴露出来。
    """
    await GtScheduleJob.aio_create(
        agent_id=1, job_type=ScheduleJobType.ROOM_MESSAGE,
        task_data={"roomId": 7},   # 故意写错字段名
        status=ScheduleJobStatus.PENDING,
    )

    assert await gtScheduleJobManager.has_unfinished_room_job(7) is True
    assert await gtScheduleJobManager.has_unfinished_room_job(8) is True


async def test_non_room_scoped_job_is_ignored(job_db):
    """`TODO_TASK` 天生不含 room_id（只有 `agent_task_id`）⇒ 与房间判定无关，不算误判。"""
    await GtScheduleJob.aio_create(
        agent_id=1, job_type=ScheduleJobType.TODO_TASK, task_data={"agent_task_id": 99},
        status=ScheduleJobStatus.PENDING,
    )

    assert await gtScheduleJobManager.has_unfinished_room_job(1) is False


async def test_room_job_ignores_finished_statuses(job_db):
    """只剩 COMPLETED / CANCELLED / FAILED 时房间算「已停」：FAILED 不再有消费者会跑。"""
    for agent_id, status in (
        (1, ScheduleJobStatus.COMPLETED),
        (2, ScheduleJobStatus.CANCELLED),
        (3, ScheduleJobStatus.FAILED),
    ):
        await GtScheduleJob.aio_create(
            agent_id=agent_id, job_type=ScheduleJobType.ROOM_MESSAGE,
            task_data={"room_id": 21}, status=status,
        )

    assert await gtScheduleJobManager.has_unfinished_room_job(21) is False


def test_job_room_id_tolerates_dirty_task_data():
    """`job_room_id` 对脏数据只返回 None，不抛异常（它跑在每次轮询的热路径上）。"""
    def _job(task_data):  # 只用到 `task_data` 字段
        return GtScheduleJob(agent_id=1, task_data=task_data)

    assert gtScheduleJobManager.job_room_id(_job({"room_id": 5})) == 5
    assert gtScheduleJobManager.job_room_id(_job({"room_id": "5"})) == 5
    assert gtScheduleJobManager.job_room_id(_job({"room_id": None})) is None
    assert gtScheduleJobManager.job_room_id(_job({"room_id": "abc"})) is None
    assert gtScheduleJobManager.job_room_id(_job({})) is None
    assert gtScheduleJobManager.job_room_id(_job(None)) is None
