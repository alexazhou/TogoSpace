"""integration tests for service.schedulerService"""
import asyncio
import logging
import os
from types import SimpleNamespace
import pytest
import sys
from unittest.mock import AsyncMock, MagicMock, patch

import service.roomService as roomService
import service.agentService as agentService
import service.schedulerService as scheduler
from service.agentService import Agent
from service.messageBus import EventBusMessage
from model.dbModel.gtScheduleJob import GtScheduleJob
from model.dbModel.gtRoom import GtRoom
from model.dbModel.gtTeam import GtTeam
from model.dbModel.gtAgent import GtAgent
from constants import (
    MessageBusTopic,
    AgentStatus,
    RoomState,
    ScheduleJobType,
    ScheduleJobStatus,
    ScheduleState,
    SpecialAgent,
)
from util.configUtil.configTypes import TeamPreset
from ...base import ServiceTestCase

TEAM = "test_team"

if os.name == "posix" and sys.platform == "darwin":
    os.environ.setdefault("OBJC_DISABLE_INITIALIZE_FORK_SAFETY", "YES")


def _make_mock_agent(name: str, team_name: str = TEAM, agent_id: int = 1) -> Agent:
    """构造最小可运行的 Agent mock，用于观察 scheduler 调度行为。"""
    agent = MagicMock(spec=Agent)
    agent.gt_agent = SimpleNamespace(id=agent_id, team_id=1, name=name, model="mock")
    agent.status = AgentStatus.IDLE
    agent.current_db_task = None
    agent.consume_task = AsyncMock()
    return agent


def _force_schedule_running() -> None:
    """强制将调度状态设为 RUNNING，供需要闸门打开的测试使用。"""
    scheduler._schedule_state = ScheduleState.RUNNING


def _make_team_config() -> TeamPreset:
    return TeamPreset.model_validate({
        "name": TEAM,
        "agents": [{"name": "alice", "role_template": "alice"}],
        "preset_rooms": [{"name": "r1", "agents": ["alice"], "max_rounds": 1}],
    })


def _patch_scheduler_teams(monkeypatch, teams: list[SimpleNamespace] | None = None) -> None:
    return None


def _patch_scheduler_rooms(monkeypatch, *rooms: roomService.ChatRoom) -> None:
    room_map = {room.room_id: room for room in rooms}
    monkeypatch.setattr(scheduler.chat_room, "get_room", lambda room_id: room_map.get(room_id))


def _make_scheduling_payload(room: roomService.ChatRoom, agent_id: int) -> dict:
    """构建 need_scheduling=True 的标准事件 payload。"""
    return {
        "gt_room": room.gt_room,
        "need_scheduling": True,
        "current_turn_agent_id": agent_id,
    }


def _make_scheduling_room(room_id: int, agent_id: int, *, max_rounds: int = 5) -> roomService.ChatRoom:
    """构造一个「已处于 SCHEDULING、发言棒停在 agent_id 身上」的房间对象。

    B318 窄窗口用例需要的是房间状态本身，不需要走过消息落库链路：
    直接把调度器置为 SCHEDULING 并指定发言位，避免用例依赖 `add_message` 的副作用。
    """
    room = roomService.ChatRoom(
        team=GtTeam(id=1, name=TEAM),
        room=GtRoom(
            id=room_id,
            team_id=1,
            name=f"r{room_id}",
            type=roomService.RoomType.GROUP,
            initial_topic="",
            max_rounds=max_rounds,
            agent_read_index=None,
            updated_at=GtRoom._now(),
            agent_ids=[agent_id],
        ),
    )
    room._scheduler.set_current_speaker_index(0)
    room._scheduler._state = RoomState.SCHEDULING
    return room


class TestSchedulerRun(ServiceTestCase):
    def setup_method(self):
        # 清理可能残留的 scheduler 状态，避免测试间污染
        scheduler.shutdown()

    def teardown_method(self):
        # 用例内会启动 roomService，用例结束负责关闭，避免房间注册表残留
        roomService.shutdown()

    async def test_scheduler_shutdown_stops_all_agent_consumer_tasks(self, monkeypatch):
        """调用 scheduler.shutdown() 后，应停止所有 Agent 的消费协程。"""
        alice = _make_mock_agent("alice")
        bob = _make_mock_agent("bob", agent_id=2)
        await roomService.startup()
        _patch_scheduler_teams(monkeypatch)
        await scheduler.startup()

        with patch("service.schedulerService.agentService.get_all_agents", return_value=[alice, bob]):
            scheduler.shutdown()

        alice.stop_consumer_task.assert_called_once_with()
        bob.stop_consumer_task.assert_called_once_with()

    async def test_scheduler_runs_agent_on_turn_event(self, monkeypatch):
        """收到 need_scheduling=True 的事件后，scheduler 应触发 Agent 启动消费协程。"""
        alice = _make_mock_agent("alice")
        room = roomService.ChatRoom(
            team=GtTeam(id=1, name=TEAM),
            room=GtRoom(
                id=1,
                team_id=1,
                name="r1",
                type=roomService.RoomType.GROUP,
                initial_topic="",
                max_rounds=0,
                agent_read_index=None,
                updated_at=GtRoom._now(),
                            agent_ids=[1],
),
            )

        _patch_scheduler_teams(monkeypatch, [SimpleNamespace(name=TEAM, max_function_calls=5)])
        _patch_scheduler_rooms(monkeypatch, room)
        await scheduler.startup()
        _force_schedule_running()

        with patch("service.schedulerService.agentService.get_agent", return_value=alice), \
             patch("service.schedulerService.gtScheduleJobManager") as mock_task_manager:
            mock_task_manager.create_job = AsyncMock(return_value=GtScheduleJob(
                id=1,
                agent_id=1,
                job_type=ScheduleJobType.ROOM_MESSAGE,
                task_data={"room_id": room.room_id},
            ))
            mock_task_manager.has_pending_room_job = AsyncMock(return_value=False)
            msg = EventBusMessage(
                topic=MessageBusTopic.ROOM_STATUS_CHANGED,
                payload=_make_scheduling_payload(room, alice.gt_agent.id),
            )
            await scheduler._on_room_status_changed(msg)

            # scheduler 内部只做委派，给一个短暂让渡时间以保持测试时序稳定。
            await asyncio.sleep(0.5)

            alice.start_consumer_task.assert_called_once_with()

    async def test_agent_is_active_based_on_status_and_current_db_task(self):
        """验证 Agent 活跃状态：基于 status 或 current_db_task。"""
        alice = Agent(GtAgent(id=1, team_id=1, name="alice", role_template_id=1, model="model"), "prompt")

        assert alice.is_active is False

        alice.job_consumer.status = AgentStatus.ACTIVE
        assert alice.is_active is True

        alice.job_consumer.status = AgentStatus.IDLE
        assert alice.is_active is False

    async def test_handle_event_error_logged_in_agent(self):
        """验证 Agent.job_consumer.consume 内部错误后进入 FAILED 状态。"""
        real_agent = Agent(GtAgent(id=1, team_id=1, name="test", role_template_id=1, model="model"), "prompt")

        with patch("service.agentService.jobConsumer.gtScheduleJobManager") as mock_task_manager, \
             patch("service.agentService.jobConsumer.agentActivityService") as mock_activity_svc:
            mock_activity_svc.add_activity = AsyncMock()
            mock_task_manager.get_first_unfinished_job = AsyncMock(return_value=GtScheduleJob(
                id=1,
                agent_id=1,
                job_type=ScheduleJobType.ROOM_MESSAGE,
                task_data={"room_id": 1},
            ))
            mock_task_manager.transition_job_status = AsyncMock(return_value=GtScheduleJob(
                id=1,
                agent_id=1,
                job_type=ScheduleJobType.ROOM_MESSAGE,
                task_data={"room_id": 1},
                status=ScheduleJobStatus.RUNNING,
            ))
            mock_task_manager.update_job_status = AsyncMock()

            with patch.object(real_agent.job_consumer._turn_runner, "run_task_turn", side_effect=RuntimeError("boom")):
                await real_agent.job_consumer.consume()

        assert real_agent.status == AgentStatus.FAILED

    async def test_failed_agent_does_not_restart_consumer_when_pending_tasks_remain(self):
        """任务失败后，即使仍有 pending task，也不应自动续起消费。"""
        real_agent = Agent(GtAgent(id=1, team_id=1, name="test", role_template_id=1, model="model"), "prompt")

        with patch("service.agentService.jobConsumer.gtScheduleJobManager") as mock_task_manager, \
             patch("service.agentService.jobConsumer.agentActivityService") as mock_activity_svc:
            mock_activity_svc.add_activity = AsyncMock()
            mock_task_manager.get_first_unfinished_job = AsyncMock(return_value=GtScheduleJob(
                id=1,
                agent_id=1,
                job_type=ScheduleJobType.ROOM_MESSAGE,
                task_data={"room_id": 1},
            ))
            mock_task_manager.transition_job_status = AsyncMock(return_value=GtScheduleJob(
                id=1,
                agent_id=1,
                job_type=ScheduleJobType.ROOM_MESSAGE,
                task_data={"room_id": 1},
                status=ScheduleJobStatus.RUNNING,
            ))
            mock_task_manager.update_job_status = AsyncMock()
            mock_task_manager.has_consumable_job = AsyncMock(return_value=True)

            with patch.object(real_agent.job_consumer._turn_runner, "run_task_turn", side_effect=RuntimeError("boom")):
                restart_spy = MagicMock()
                real_agent.job_consumer.start = restart_spy
                await real_agent.job_consumer.consume()

        assert real_agent.status == AgentStatus.FAILED
        restart_spy.assert_not_called()

    async def test_on_agent_turn_creates_task(self, monkeypatch):
        """收到 need_scheduling=True 消息后，创建任务并触发消费协程启动。"""
        alice = _make_mock_agent("alice")
        room = roomService.ChatRoom(
            team=GtTeam(id=1, name=TEAM),
            room=GtRoom(
                id=1,
                team_id=1,
                name="r1",
                type=roomService.RoomType.GROUP,
                initial_topic="",
                max_rounds=0,
                agent_read_index=None,
                updated_at=GtRoom._now(),
                            agent_ids=[1],
),
            )
        _patch_scheduler_teams(monkeypatch, [SimpleNamespace(name=TEAM, max_function_calls=5)])
        _patch_scheduler_rooms(monkeypatch, room)
        await scheduler.startup()
        _force_schedule_running()

        with patch("service.schedulerService.agentService.get_agent", return_value=alice), \
             patch("service.schedulerService.gtScheduleJobManager") as mock_task_manager:
            mock_task_manager.create_job = AsyncMock(return_value=GtScheduleJob(
                id=1,
                agent_id=1,
                job_type=ScheduleJobType.ROOM_MESSAGE,
                task_data={"room_id": room.room_id},
            ))
            mock_task_manager.has_pending_room_job = AsyncMock(return_value=False)
            msg = EventBusMessage(
                topic=MessageBusTopic.ROOM_STATUS_CHANGED,
                payload=_make_scheduling_payload(room, alice.gt_agent.id),
            )
            await scheduler._on_room_status_changed(msg)

        alice.start_consumer_task.assert_called_once_with()

    async def test_need_scheduling_false_skips_scheduling(self, monkeypatch):
        """need_scheduling=False 时不应创建任务（特殊成员、IDLE 等场景均由 roomService 设置该标志）。"""
        await scheduler.startup()

        with patch("service.schedulerService.gtScheduleJobManager") as mock_task_manager:
            msg = EventBusMessage(
                topic=MessageBusTopic.ROOM_STATUS_CHANGED,
                payload={"need_scheduling": False},
            )
            await scheduler._on_room_status_changed(msg)

        mock_task_manager.create_job.assert_not_called()

    async def test_duplicate_room_event_is_skipped(self, monkeypatch):
        """同一房间连续触发两次调度事件，第二次应被跳过。"""
        alice = _make_mock_agent("alice")
        room = roomService.ChatRoom(
            team=GtTeam(id=1, name=TEAM),
            room=GtRoom(
                id=1,
                team_id=1,
                name="r1",
                type=roomService.RoomType.GROUP,
                initial_topic="",
                max_rounds=0,
                agent_read_index=None,
                updated_at=GtRoom._now(),
                            agent_ids=[1],
),
            )
        _patch_scheduler_teams(monkeypatch, [SimpleNamespace(name=TEAM, max_function_calls=5)])
        _patch_scheduler_rooms(monkeypatch, room)
        await scheduler.startup()
        _force_schedule_running()

        with patch("service.schedulerService.agentService.get_agent", return_value=alice), \
             patch("service.schedulerService.gtScheduleJobManager") as mock_task_manager:
            mock_task_manager.create_job = AsyncMock(return_value=GtScheduleJob(
                id=1,
                agent_id=1,
                job_type=ScheduleJobType.ROOM_MESSAGE,
                task_data={"room_id": room.room_id},
            ))
            mock_task_manager.has_pending_room_job = AsyncMock(return_value=True)
            msg = EventBusMessage(
                topic=MessageBusTopic.ROOM_STATUS_CHANGED,
                payload=_make_scheduling_payload(room, alice.gt_agent.id),
            )
            await scheduler._on_room_status_changed(msg)

            # 已存在同房间 pending 任务时，create_task 不应被调用
            create_call_count = mock_task_manager.create_job.call_count
            await scheduler._on_room_status_changed(msg)

            assert mock_task_manager.create_job.call_count == create_call_count

    async def test_different_rooms_not_deduplicated(self, monkeypatch):
        """不同房间的事件不应被去重，各自独立创建任务。"""
        alice = _make_mock_agent("alice")
        r1 = roomService.ChatRoom(
            team=GtTeam(id=1, name=TEAM),
            room=GtRoom(
                id=1,
                team_id=1,
                name="r1",
                type=roomService.RoomType.GROUP,
                initial_topic="",
                max_rounds=0,
                agent_read_index=None,
                updated_at=GtRoom._now(),
                            agent_ids=[1],
),
            )
        r2 = roomService.ChatRoom(
            team=GtTeam(id=1, name=TEAM),
            room=GtRoom(
                id=2,
                team_id=1,
                name="r2",
                type=roomService.RoomType.GROUP,
                initial_topic="",
                max_rounds=0,
                agent_read_index=None,
                updated_at=GtRoom._now(),
                            agent_ids=[1],
),
            )
        _patch_scheduler_teams(monkeypatch, [SimpleNamespace(name=TEAM, max_function_calls=5)])
        _patch_scheduler_rooms(monkeypatch, r1, r2)
        await scheduler.startup()
        _force_schedule_running()

        with patch("service.schedulerService.agentService.get_agent", return_value=alice), \
             patch("service.schedulerService.gtScheduleJobManager") as mock_task_manager:
            mock_task_manager.create_job = AsyncMock(side_effect=[
                GtScheduleJob(id=1, agent_id=1, job_type=ScheduleJobType.ROOM_MESSAGE, task_data={"room_id": r1.room_id}),
                GtScheduleJob(id=2, agent_id=1, job_type=ScheduleJobType.ROOM_MESSAGE, task_data={"room_id": r2.room_id}),
            ])
            mock_task_manager.has_pending_room_job = AsyncMock(side_effect=[False, False])
            msg_r1 = EventBusMessage(
                topic=MessageBusTopic.ROOM_STATUS_CHANGED,
                payload=_make_scheduling_payload(r1, alice.gt_agent.id),
            )
            msg_r2 = EventBusMessage(
                topic=MessageBusTopic.ROOM_STATUS_CHANGED,
                payload=_make_scheduling_payload(r2, alice.gt_agent.id),
            )
            await scheduler._on_room_status_changed(msg_r1)
            await scheduler._on_room_status_changed(msg_r2)

        assert mock_task_manager.create_job.call_count == 2

    async def test_stop_scheduler_team(self, monkeypatch):
        """验证停止特定团队的调度。"""
        alice = _make_mock_agent("alice")
        _patch_scheduler_teams(monkeypatch, [SimpleNamespace(name=TEAM, max_function_calls=5)])
        await scheduler.startup()

        with patch("service.schedulerService.agentService.get_team_agents", return_value=[alice]):
            scheduler.stop_scheduler_team(1)

        alice.stop_consumer_task.assert_called_once_with()

    async def test_on_agent_turn_agent_not_found(self, monkeypatch):
        """验证 Agent 找不到时会直接抛出异常。"""
        _patch_scheduler_teams(monkeypatch)
        room = roomService.ChatRoom(
            team=GtTeam(id=1, name=TEAM),
            room=GtRoom(
                id=1,
                team_id=1,
                name="r1",
                type=roomService.RoomType.GROUP,
                initial_topic="",
                max_rounds=0,
                agent_read_index=None,
                updated_at=GtRoom._now(),
                            agent_ids=[1],
),
            )
        _patch_scheduler_rooms(monkeypatch, room)
        await scheduler.startup()
        _force_schedule_running()
        msg = EventBusMessage(
            topic=MessageBusTopic.ROOM_STATUS_CHANGED,
            payload=_make_scheduling_payload(room, 1),
        )
        with patch("service.schedulerService.agentService.get_agent", side_effect=KeyError("not found")):
            with pytest.raises(KeyError, match="not found"):
                await scheduler._on_room_status_changed(msg)

    async def test_on_agent_turn_general_exception(self, monkeypatch):
        """验证获取 Agent 发生通用异常时会直接抛出。"""
        _patch_scheduler_teams(monkeypatch)
        room = roomService.ChatRoom(
            team=GtTeam(id=1, name=TEAM),
            room=GtRoom(
                id=1,
                team_id=1,
                name="r1",
                type=roomService.RoomType.GROUP,
                initial_topic="",
                max_rounds=0,
                agent_read_index=None,
                updated_at=GtRoom._now(),
                            agent_ids=[1],
),
            )
        _patch_scheduler_rooms(monkeypatch, room)
        await scheduler.startup()
        _force_schedule_running()
        msg = EventBusMessage(
            topic=MessageBusTopic.ROOM_STATUS_CHANGED,
            payload=_make_scheduling_payload(room, 1),
        )
        with patch("service.schedulerService.agentService.get_agent", side_effect=RuntimeError("unexpected")):
            with pytest.raises(RuntimeError, match="unexpected"):
                await scheduler._on_room_status_changed(msg)

    async def test_stop_agent_task_non_existent(self):
        """停止不存在的 agent task 不应报错。"""
        scheduler.stop_agent_task(-1)
        # No exception means success

    async def test_stop_agent_task_delegates_to_agent(self):
        """stop_agent_task 应委派给 Agent 自身的消费 task 管理。"""
        alice = _make_mock_agent("alice")
        with patch("service.schedulerService.agentService.get_agent", return_value=alice):
            scheduler.stop_agent_task(alice.gt_agent.id)
        alice.stop_consumer_task.assert_called_once_with()


class TestScheduleGate(ServiceTestCase):
    """调度闸门（ScheduleState）相关测试。"""

    def setup_method(self):
        scheduler.shutdown()

    async def test_initial_state_is_stopped(self):
        """scheduler 初始化后状态应为 STOPPED。"""
        assert scheduler.get_schedule_state() == ScheduleState.STOPPED
        assert scheduler.get_schedule_state() != ScheduleState.RUNNING

    async def test_start_schedule_sets_running_when_initialized(self):
        """LLM 已配置时，start_schedule 应切到 RUNNING。"""
        await scheduler.startup()
        with patch("service.schedulerService.configUtil.is_initialized", return_value=True), \
             patch("service.schedulerService.chat_room.activate_rooms", new_callable=AsyncMock):
            await scheduler.start_schedule()

        assert scheduler.get_schedule_state() == ScheduleState.RUNNING
        assert scheduler.get_schedule_state() == ScheduleState.RUNNING

    async def test_start_schedule_sets_blocked_when_not_initialized(self):
        """LLM 未配置时，start_schedule 应切到 BLOCKED。"""
        await scheduler.startup()
        with patch("service.schedulerService.configUtil.is_initialized", return_value=False):
            await scheduler.start_schedule()

        assert scheduler.get_schedule_state() == ScheduleState.BLOCKED
        assert scheduler.get_schedule_state() != ScheduleState.RUNNING

    async def test_start_schedule_activates_rooms(self):
        """start_schedule 进入 RUNNING 后应调用 activate_rooms(None)。"""
        await scheduler.startup()
        with patch("service.schedulerService.configUtil.is_initialized", return_value=True), \
             patch("service.schedulerService.chat_room.activate_rooms", new_callable=AsyncMock) as mock_activate:
            await scheduler.start_schedule()

        mock_activate.assert_awaited_once_with(None)

    async def test_stop_schedule_resets_to_stopped(self):
        """stop_schedule 应将状态重置为 STOPPED。"""
        _force_schedule_running()
        assert scheduler.get_schedule_state() == ScheduleState.RUNNING

        scheduler.stop_schedule()

        assert scheduler.get_schedule_state() == ScheduleState.STOPPED
        assert scheduler.get_schedule_state() != ScheduleState.RUNNING

    async def test_event_blocked_when_not_running(self, monkeypatch):
        """调度未 RUNNING 时，need_scheduling=True 的事件不应创建任务。"""
        await scheduler.startup()
        # startup 后状态为 STOPPED
        assert scheduler.get_schedule_state() == ScheduleState.STOPPED

        with patch("service.schedulerService.gtScheduleJobManager") as mock_task_manager:
            msg = EventBusMessage(
                topic=MessageBusTopic.ROOM_STATUS_CHANGED,
                payload={
                    "need_scheduling": True,
                    "gt_room": SimpleNamespace(id=1),
                    "current_turn_agent_id": 1,
                },
            )
            await scheduler._on_room_status_changed(msg)

        mock_task_manager.create_job.assert_not_called()

    async def test_start_scheduling_skips_when_not_running(self):
        """start_scheduling 在非 RUNNING 状态下应跳过。"""
        await scheduler.startup()
        with patch("service.schedulerService.chat_room.activate_rooms", new_callable=AsyncMock) as mock_activate:
            await scheduler.start_scheduling(team_name="some_team")

        mock_activate.assert_not_called()

    async def test_shutdown_resets_state(self):
        """shutdown 应将状态重置为 STOPPED。"""
        await scheduler.startup()
        _force_schedule_running()
        scheduler.shutdown()
        assert scheduler.get_schedule_state() == ScheduleState.STOPPED

    async def test_on_room_status_changed_skips_consumer_start_for_failed_agent(self):
        """FAILED 状态的 Agent 收到房间调度事件时，只按需排队任务，不自动拉起消费协程重跑失败任务。"""
        alice = _make_mock_agent("alice")
        alice.status = AgentStatus.FAILED
        room = roomService.ChatRoom(
            team=GtTeam(id=1, name=TEAM),
            room=GtRoom(
                id=1,
                team_id=1,
                name="r1",
                type=roomService.RoomType.GROUP,
                initial_topic="",
                max_rounds=0,
                agent_read_index=None,
                updated_at=GtRoom._now(),
                agent_ids=[1],
            ),
        )
        await scheduler.startup()
        _force_schedule_running()

        with patch("service.schedulerService.agentService.get_agent", return_value=alice), \
             patch("service.schedulerService.gtScheduleJobManager") as mock_task_manager:
            mock_task_manager.has_pending_room_job = AsyncMock(side_effect=[True, False])
            mock_task_manager.create_job = AsyncMock()
            msg = EventBusMessage(
                topic=MessageBusTopic.ROOM_STATUS_CHANGED,
                payload=_make_scheduling_payload(room, alice.gt_agent.id),
            )
            # 1) 已有同房 PENDING/FAILED 任务时：不重复创建，也不拉起 consumer
            await scheduler._on_room_status_changed(msg)
            mock_task_manager.create_job.assert_not_called()
            alice.start_consumer_task.assert_not_called()

            # 2) 其他房间新来的任务：正常落库排队，但仍不拉起 FAILED agent 的 consumer
            await scheduler._on_room_status_changed(msg)
            mock_task_manager.create_job.assert_awaited_once()
            alice.start_consumer_task.assert_not_called()

    async def test_start_scheduling_starts_agents_with_unfinished_jobs_including_failed(self):
        """阶段 2：有未完成任务（PENDING / FAILED）的 Agent 都要拉起，含 FAILED；纯空闲 Agent 不拉起。

        B318：启动/重载期的 FAILED 主要是进程重启打断的在飞任务，必须自动续跑；
        与运行期 `_on_room_status_changed` 不拉起 FAILED 的契约互不冲突（两条各自有用例）。
        """
        alice = _make_mock_agent("alice", agent_id=1)  # IDLE + PENDING job
        alice.status = AgentStatus.IDLE
        bob = _make_mock_agent("bob", agent_id=2)  # FAILED + 中断的 FAILED job
        bob.status = AgentStatus.FAILED
        charlie = _make_mock_agent("charlie", agent_id=3)  # 无未完成任务
        charlie.status = AgentStatus.IDLE

        await scheduler.startup()
        _force_schedule_running()

        with patch("service.schedulerService.chat_room.activate_rooms", new_callable=AsyncMock) as mock_activate, \
             patch("service.schedulerService.chat_room.get_all_rooms", return_value=[]), \
             patch("service.schedulerService.agentService.get_all_agents", return_value=[alice, bob, charlie]), \
             patch(
                 "service.schedulerService.gtScheduleJobManager.get_agent_ids_with_unfinished_jobs",
                 new_callable=AsyncMock,
                 return_value={1, 2},
             ) as mock_unfinished:
            await scheduler.start_scheduling(team_name=None)

        mock_activate.assert_awaited_once_with(None)
        # 一次批量查询覆盖全部 Agent（不是 n 次单 Agent 往返）
        mock_unfinished.assert_awaited_once_with([1, 2, 3])
        alice.start_consumer_task.assert_called_once_with()
        bob.start_consumer_task.assert_called_once_with()
        charlie.start_consumer_task.assert_not_called()

    async def test_start_scheduling_backfills_missing_room_job_and_starts_turn_agent(self):
        """窄窗口：房间已 SCHEDULING 但 schedule_jobs 无对应记录时，启动期要补建任务并拉起该 Agent。"""
        alice = _make_mock_agent("alice", agent_id=1)
        room = _make_scheduling_room(room_id=11, agent_id=1)

        await scheduler.startup()
        _force_schedule_running()

        with patch("service.schedulerService.chat_room.activate_rooms", new_callable=AsyncMock), \
             patch("service.schedulerService.chat_room.get_all_rooms", return_value=[room]), \
             patch("service.schedulerService.agentService.get_all_agents", return_value=[alice]), \
             patch("service.schedulerService.gtScheduleJobManager") as mock_task_manager:
            mock_task_manager.has_pending_room_job = AsyncMock(return_value=False)
            mock_task_manager.create_job = AsyncMock()
            mock_task_manager.get_agent_ids_with_unfinished_jobs = AsyncMock(return_value={1})

            await scheduler.start_scheduling(team_name=None)

        mock_task_manager.has_pending_room_job.assert_awaited_once_with(1, 11, include_failed=True)
        mock_task_manager.create_job.assert_awaited_once_with(
            1, ScheduleJobType.ROOM_MESSAGE, {"room_id": 11},
        )
        alice.start_consumer_task.assert_called_once_with()

    async def test_ensure_scheduling_room_jobs_does_not_duplicate_existing_job(self):
        """幂等：房间已有同房 PENDING/FAILED 任务时不得重复补建（否则每次启动都多一条空转）。"""
        room = _make_scheduling_room(room_id=12, agent_id=1)

        await scheduler.startup()

        with patch("service.schedulerService.chat_room.get_all_rooms", return_value=[room]), \
             patch("service.schedulerService.gtScheduleJobManager") as mock_task_manager:
            mock_task_manager.has_pending_room_job = AsyncMock(return_value=True)
            mock_task_manager.create_job = AsyncMock()

            await scheduler._ensure_scheduling_room_jobs(team_name=None)

        mock_task_manager.create_job.assert_not_called()

    async def test_ensure_scheduling_room_jobs_skips_idle_room_and_special_agent_turn(self):
        """只处理 SCHEDULING 房间；发言棒停在特殊 Agent（OPERATOR/SYSTEM）时也不补单。"""
        idle_room = _make_scheduling_room(room_id=13, agent_id=1)
        idle_room._scheduler._state = RoomState.IDLE
        operator_room = _make_scheduling_room(room_id=14, agent_id=int(SpecialAgent.OPERATOR.value))

        await scheduler.startup()

        with patch(
            "service.schedulerService.chat_room.get_all_rooms",
            return_value=[idle_room, operator_room],
        ), patch("service.schedulerService.gtScheduleJobManager") as mock_task_manager:
            mock_task_manager.has_pending_room_job = AsyncMock(return_value=False)
            mock_task_manager.create_job = AsyncMock()

            await scheduler._ensure_scheduling_room_jobs(team_name=None)

        mock_task_manager.has_pending_room_job.assert_not_called()
        mock_task_manager.create_job.assert_not_called()

