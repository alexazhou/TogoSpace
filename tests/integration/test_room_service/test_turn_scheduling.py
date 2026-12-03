import os
import sys
from unittest.mock import patch

import pytest

import service.ormService as ormService
import service.persistenceService as persistenceService
import service.roomService as roomService
from service import presetService, agentService
from constants import MessageBusTopic, RoomState
from dal.db import gtTeamManager, gtAgentManager
from model.dbModel.gtAgent import GtAgent
from model.dbModel.gtTeam import GtTeam
from ...base import ServiceTestCase

TEAM = "test_team"

if os.name == "posix" and sys.platform == "darwin":
    os.environ.setdefault("OBJC_DISABLE_INITIALIZE_FORK_SAFETY", "YES")



class TestTurnScheduling(ServiceTestCase):
    @classmethod
    async def async_setup_class(cls):
        db_path = cls._get_test_db_path()
        await ormService.startup(db_path)
        await persistenceService.startup()
        await agentService.startup()
        await roomService.startup()

        # 预创建 team，_create_room 不再自动创建
        team = await gtTeamManager.save_team(GtTeam(name=TEAM))
        await gtAgentManager.batch_save_agents(
            team.id,
            [
                GtAgent(team_id=team.id, name="alice", role_template_id=0),
                GtAgent(team_id=team.id, name="bob", role_template_id=0),
                GtAgent(team_id=team.id, name="a", role_template_id=0),
            ],
        )
        cls.team_id = team.id

    @classmethod
    async def async_teardown_class(cls):
        await agentService.shutdown()
        roomService.shutdown()
        await persistenceService.shutdown()
        await ormService.shutdown()

    async def _get_agent_id(self, name: str) -> int | None:
        gt_agent = await gtAgentManager.get_agent(self.team_id, name)
        return gt_agent.id if gt_agent else None

    async def test_create_room_does_not_publish_first_agent(self):
        """建房后不应立刻发布首个发言人的 TURN 事件（INIT 状态不广播状态变更）。"""
        with patch("service.messageBus.publish") as mock_publish:
            await self.create_room(TEAM, "r", ["alice", "bob"], max_rounds=5)
            topics = [call.args[0] for call in mock_publish.call_args_list]
            assert MessageBusTopic.ROOM_STATUS_CHANGED not in topics

    async def test_start_scheduling_publishes_first_agent(self):
        """显式启动调度后，才发布首个发言人的状态变更事件。"""
        await self.create_room(TEAM, "r", ["alice", "bob"], max_rounds=5)
        room = roomService.get_room_by_key(f"r@{TEAM}")
        alice_id = await self._get_agent_id("alice")

        with patch("service.messageBus.publish") as mock_publish:
            await room.activate_scheduling()
            mock_publish.assert_any_call(
                MessageBusTopic.ROOM_STATUS_CHANGED,
                gt_room=room.gt_room,
                state=RoomState.SCHEDULING,
                current_turn_agent_id=alice_id,
                need_scheduling=True,
                agent_read_index={},
            )

    async def test_add_message_publishes_next_agent(self):
        """当前发言人发言后，调用 finish_turn 才调度下一个发言人。"""
        await self.create_room(TEAM, "r", ["alice", "bob"], max_rounds=5)
        room = roomService.get_room_by_key(f"r@{TEAM}")
        await room.activate_scheduling()
        alice_id = await self._get_agent_id("alice")
        bob_id = await self._get_agent_id("bob")

        with patch("service.messageBus.publish") as mock_publish:
            await room.add_message(alice_id, "hello")
            # 消息不会自动推进轮次，需要显式调用 finish_turn
            await room.handle_finish_request(alice_id)
            mock_publish.assert_any_call(
                MessageBusTopic.ROOM_STATUS_CHANGED,
                gt_room=room.gt_room,
                state=RoomState.SCHEDULING,
                current_turn_agent_id=bob_id,
                need_scheduling=True,
                agent_read_index={},
            )

    async def test_turn_state_becomes_idle_after_max_rounds(self):
        """房间默认 INIT，完成一轮后应进入 IDLE。"""
        await self.create_room(TEAM, "r", ["a"], max_rounds=1)
        room = roomService.get_room_by_key(f"r@{TEAM}")
        assert room.state == RoomState.INIT
        await room.activate_scheduling()
        a_id = await self._get_agent_id("a")
        await room.add_message(a_id, "msg")
        # 消息不会自动推进轮次，需要显式调用 finish_turn
        await room.handle_finish_request(a_id)
        assert room.state == RoomState.IDLE

    async def test_no_publish_after_max_rounds_reached(self):
        """超过最大轮次后继续发消息，不应再触发新的调度。"""
        await self.create_room(TEAM, "r", ["a"], max_rounds=1)
        room = roomService.get_room_by_key(f"r@{TEAM}")
        await room.activate_scheduling()
        a_id = await self._get_agent_id("a")
        await room.add_message(a_id, "msg1")

        with patch("service.messageBus.publish") as mock_publish:
            await room.add_message(a_id, "msg2")
            scheduling_calls = [
                c for c in mock_publish.call_args_list
                if c[0][0] == MessageBusTopic.ROOM_STATUS_CHANGED
                and c[1].get("need_scheduling")
            ]
            assert scheduling_calls == []

    async def test_new_room_activate_persists_speaker_index(self):
        """新建空房间首次激活时，初始系统消息走标准唤醒链路并将 speaker_index 持久化。"""
        from constants import RoomType, SpecialAgent
        from dal.db import gtRoomManager

        await self.create_room(TEAM, "new_persist_r", ["OPERATOR", "alice"], room_type=RoomType.PRIVATE, max_rounds=-1)
        room = roomService.get_room_by_key(f"new_persist_r@{TEAM}")
        alice_id = await self._get_agent_id("alice")

        await room.activate_scheduling()
        assert room.state == RoomState.SCHEDULING
        assert room.get_current_turn_agent_id() == alice_id

        _, persisted_speaker = await gtRoomManager.get_room_state(room.room_id)
        assert persisted_speaker == 1

    async def test_activate_restored_idle_room_stays_idle_without_dispatch(self):
        """停机前已进入 IDLE（speaker_index=None）的存量房间，重启激活后应直接恢复为 IDLE，不派发空转调度。"""
        from dal.db import gtRoomManager

        await self.create_room(TEAM, "idle_restore_r", ["alice", "bob"], max_rounds=5)
        room = roomService.get_room_by_key(f"idle_restore_r@{TEAM}")
        alice_id = await self._get_agent_id("alice")
        bob_id = await self._get_agent_id("bob")

        await room.activate_scheduling()
        await room.handle_finish_request(alice_id)
        await room.handle_finish_request(bob_id)
        assert room.state == RoomState.IDLE
        _, persisted_speaker = await gtRoomManager.get_room_state(room.room_id)
        assert persisted_speaker is None

        # 模拟重启：卸载房间后从 DB 重新加载并激活
        await roomService.close_team_rooms(self.team_id)
        await roomService.load_team_rooms(self.team_id)
        restored = roomService.get_room_by_key(f"idle_restore_r@{TEAM}")
        assert restored.state == RoomState.INIT

        with patch("service.messageBus.publish") as mock_publish:
            assert await restored.activate_scheduling() is True
            assert restored.state == RoomState.IDLE
            assert restored._current_speaker_index is None
            mock_publish.assert_called_once_with(
                MessageBusTopic.ROOM_STATUS_CHANGED,
                gt_room=restored.gt_room,
                state=RoomState.IDLE,
                current_turn_agent_id=None,
                need_scheduling=False,
                agent_read_index={},
            )

    async def test_activate_restored_scheduling_room_resumes_at_persisted_speaker(self):
        """停机前处于 SCHEDULING（speaker_index 非空）的房间，重启激活后应从持久化发言位恢复状态。

        B318：激活只还原房间状态并广播状态同步，**不置 need_scheduling=True**——
        启动/重载期的任务对齐与 Agent 拉起由 `schedulerService.start_scheduling`
        的两阶段统一完成，房间侧不再借运行期事件路径派发调度。
        """
        from dal.db import gtRoomManager

        await self.create_room(TEAM, "sched_restore_r", ["alice", "bob"], max_rounds=5)
        room = roomService.get_room_by_key(f"sched_restore_r@{TEAM}")
        alice_id = await self._get_agent_id("alice")
        bob_id = await self._get_agent_id("bob")

        await room.activate_scheduling()
        await room.add_message(alice_id, "hello bob")
        await room.handle_finish_request(alice_id)
        assert room.state == RoomState.SCHEDULING
        assert room.get_current_turn_agent_id() == bob_id
        _, persisted_speaker = await gtRoomManager.get_room_state(room.room_id)
        assert persisted_speaker == 1

        # 模拟重启：卸载房间后从 DB 重新加载并激活
        await roomService.close_team_rooms(self.team_id)
        await roomService.load_team_rooms(self.team_id)
        restored = roomService.get_room_by_key(f"sched_restore_r@{TEAM}")

        with patch("service.messageBus.publish") as mock_publish:
            assert await restored.activate_scheduling() is True
            assert restored.state == RoomState.SCHEDULING
            assert restored.get_current_turn_agent_id() == bob_id
            mock_publish.assert_called_once_with(
                MessageBusTopic.ROOM_STATUS_CHANGED,
                gt_room=restored.gt_room,
                state=RoomState.SCHEDULING,
                current_turn_agent_id=bob_id,
                need_scheduling=False,
                agent_read_index={},
            )

    async def test_idle_wakeup_via_finish_request_persists_speaker_index(self):
        """私聊尾唤醒（IDLE 下调用 handle_finish_request）应将新的 speaker_index 持久化到 DB。"""
        from constants import RoomType
        from dal.db import gtRoomManager

        await self.create_room(TEAM, "tail_wake_r", ["OPERATOR", "alice"], room_type=RoomType.PRIVATE, max_rounds=-1)
        room = roomService.get_room_by_key(f"tail_wake_r@{TEAM}")
        alice_id = await self._get_agent_id("alice")

        await room.activate_scheduling()
        await room.handle_finish_request(alice_id)
        assert room.state == RoomState.IDLE
        assert (await gtRoomManager.get_room_state(room.room_id))[1] is None

        await room.handle_finish_request(room.OPERATOR_MEMBER_ID)
        assert room.state == RoomState.SCHEDULING
        assert (await gtRoomManager.get_room_state(room.room_id))[1] == 1

    async def test_handle_cancel_turn_persists_speaker_index_null(self):
        """用户手动停止 turn（handle_cancel_turn）应把房间切回 IDLE 并将 speaker_index=None 持久化。"""
        from unittest.mock import AsyncMock, MagicMock
        from constants import ScheduleJobType
        from dal.db import gtRoomManager
        from model.dbModel.gtScheduleJob import GtScheduleJob
        from service.agentService.agentTurnRunner import AgentTurnRunner

        await self.create_room(TEAM, "cancel_persist_r", ["alice", "bob"], max_rounds=5)
        room = roomService.get_room_by_key(f"cancel_persist_r@{TEAM}")
        alice_gt = await gtAgentManager.get_agent(self.team_id, "alice")
        await room.activate_scheduling()
        assert (await gtRoomManager.get_room_state(room.room_id))[1] == 0

        runner = AgentTurnRunner(gt_agent=alice_gt, system_prompt="p")
        runner.driver = MagicMock()
        runner.driver.cancel_turn = AsyncMock()
        runner._history.finalize_cancel_turn = AsyncMock()
        # 模拟 run_task_turn finally 已清空 _current_room 后，通过 job 定位房间并落库 IDLE
        job = GtScheduleJob(id=1, agent_id=alice_gt.id, job_type=ScheduleJobType.ROOM_MESSAGE, task_data={"room_id": room.room_id})

        with patch("service.agentService.agentTurnRunner.agentActivityService.fail_started_activities", new=AsyncMock()):
            await runner.handle_cancel_turn(job)

        assert room.state == RoomState.IDLE
        assert (await gtRoomManager.get_room_state(room.room_id))[1] is None
