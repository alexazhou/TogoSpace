import asyncio
import os
import sys

import pytest

from constants import AgentStatus, OpenaiApiRole, SpecialAgent, ScheduleJobStatus, ScheduleJobType, ScheduleState
from dal.db import gtAgentManager, gtScheduleJobManager
from tests.base import ServiceTestCase
from util import configUtil
from service import (
    roomService,
    presetService,
    agentService,
    funcToolService,
    messageBus,
    schedulerService as scheduler,
    ormService,
    persistenceService,
)

TEAM = "test_team"
_CONFIG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "test_chat_flow", "config")

if os.name == "posix" and sys.platform == "darwin":
    os.environ.setdefault("OBJC_DISABLE_INITIALIZE_FORK_SAFETY", "YES")



class TestPersistenceRestoreIntegration(ServiceTestCase):
    async def _reset_runtime_services(self):
        scheduler.shutdown()
        funcToolService.shutdown()
        await messageBus.shutdown()
        await persistenceService.shutdown()
        # 先关闭 agentService，确保消费者任务停止后再关闭数据库连接
        await agentService.shutdown()
        roomService.shutdown()
        await ormService.shutdown()

    @pytest.fixture(autouse=True)
    async def _reset_between_tests(self):
        gtAgentManager.clear_agent_cache()  # 清空缓存，避免测试间数据污染
        self.cleanup_sqlite_files()
        await self._reset_runtime_services()
        yield
        await self._reset_runtime_services()
        self.cleanup_sqlite_files()

    async def _bootstrap(self):
        cfg = configUtil.load(_CONFIG_DIR, preset_dir=_CONFIG_DIR, force_reload=True)
        team_config = cfg.teams_preset[0]

        from src.db import migrate_database
        migrate_database(self._get_test_db_path())

        await roomService.startup()
        await funcToolService.startup()
        await ormService.startup(self._get_test_db_path())
        await persistenceService.startup()
        await presetService._import_role_templates_from_app_config()
        await agentService.startup()
        await presetService._import_team_from_config(team_config)
        await agentService.load_all_team_agents()
        await roomService.load_all_rooms()
        await agentService.restore_all_agents_runtime_state()
        await roomService.restore_all_rooms_runtime_state()
        await scheduler.startup()
        scheduler._schedule_state = ScheduleState.RUNNING
        return team_config

    async def test_room_requires_explicit_start_before_scheduler_runs(self):
        await self._bootstrap()

        room = roomService.get_room_by_key(f"general@{TEAM}")
        assert len(room.messages) == 0

        async def fake_infer(model, ctx):
            return self.normalize_to_mock({"tool_calls": [{"name": "send_chat_msg", "arguments": {"room_name": "general", "msg": "hello"}}]})

        with self.patch_infer(handler=fake_infer):
            agent_messages = [m for m in room.messages if m.sender_id != room.SYSTEM_MEMBER_ID]
            assert len(agent_messages) == 0

            await room.activate_scheduling()
            await self.wait_until(
                lambda: len([m for m in room.messages if m.sender_id != room.SYSTEM_MEMBER_ID]) >= 1,
                timeout=2.0,
                message="房间激活后未在限时内收到 Agent 回复",
            )

        agent_messages = [m for m in room.messages if m.sender_id != room.SYSTEM_MEMBER_ID]
        assert len(agent_messages) >= 1

    async def test_restore_runtime_state_recovers_room_and_agent_history(self):
        await self._bootstrap()

        room = roomService.get_room_by_key(f"general@{TEAM}")

        replies = {
            "alice": [{"tool_calls": [{"name": "send_chat_msg", "arguments": {"room_name": "general", "msg": "from alice"}, "id": "a1"}]}, {"tool_calls": [{"name": "finish_action", "arguments": {}, "id": "a2"}]}],
            "bob": [{"tool_calls": [{"name": "send_chat_msg", "arguments": {"room_name": "general", "msg": "from bob"}, "id": "b1"}]}, {"tool_calls": [{"name": "finish_action", "arguments": {}, "id": "b2"}]}],
        }

        async def fake_infer(model, ctx):
            name = next((n for n in replies if f"你当前的名字：{n}" in ctx.system_prompt), None)
            res = replies[name].pop(0) if name and replies[name] else {"tool_calls": [{"name": "send_chat_msg", "arguments": {"room_name": "general", "msg": "..."}}]}
            return self.normalize_to_mock(res)

        from constants import MessageBusTopic
        alice_arrived = asyncio.Event()
        bob_arrived = asyncio.Event()

        def on_msg(msg):
            m = msg.payload.get("gt_message")
            if m and m.content == "from alice":
                alice_arrived.set()
            elif m and m.content == "from bob":
                bob_arrived.set()

        messageBus.subscribe(MessageBusTopic.ROOM_MSG_ADDED, on_msg)
        try:
            with self.patch_infer(handler=fake_infer):
                await room.activate_scheduling()
                await asyncio.wait_for(
                    asyncio.gather(alice_arrived.wait(), bob_arrived.wait()),
                    timeout=2.0
                )
        finally:
            messageBus.unsubscribe(MessageBusTopic.ROOM_MSG_ADDED, on_msg)

        assert any(m.content == "from alice" for m in room.messages)
        assert any(m.content == "from bob" for m in room.messages)
        assert agentService.get_agent(agentService.get_agent_id_by_stable_name(room.team_id, "alice")).job_consumer._turn_runner._history

        # 手动清理服务以模拟重启
        scheduler.shutdown()
        funcToolService.shutdown()
        await persistenceService.shutdown()
        await ormService.shutdown()
        await agentService.shutdown()
        roomService.shutdown()

        # 重启并恢复状态
        await self._bootstrap()

        restored_room = roomService.get_room_by_key(f"general@{TEAM}")
        restored_alice = agentService.get_agent(agentService.get_agent_id_by_stable_name(restored_room.team_id, "alice"))

        assert any(m.content == "from alice" for m in restored_room.messages)
        assert any(m.content == "from bob" for m in restored_room.messages)
        assert any(msg.content and "alice" in msg.content for msg in restored_alice.job_consumer._turn_runner._history if msg.content)

    async def test_b318_turn_interrupted_by_restart_self_heals_without_manual_resume(self):
        """B318 端到端：Turn 在飞时进程被杀，重启后**无需人工 resume** 自动重跑 FAILED 任务并推进房间。

        构造的真实现场：
        1. `general` 房间 `rooms.turn_pos` 落库指向 alice；
        2. alice 名下有一条 `RUNNING` 的 `ROOM_MESSAGE`（模拟 LLM 推理在飞）；
        3. 直接杀进程（关闭全部服务）再按启动链路恢复。

        修复前：恢复把 job 标 FAILED、agent 置 FAILED，`activate()` 把房间还原成 SCHEDULING
        却没人消费，`on_message` 守卫又挡住新消息 ⇒ 死局，重启原地复现。
        修复后：`start_scheduling` 阶段 1b 补齐房间任务、阶段 2 拉起 FAILED 的 alice 重跑。
        """
        await self._bootstrap()

        room = roomService.get_room_by_key(f"general@{TEAM}")
        alice_id = agentService.get_agent_id_by_stable_name(room.team_id, "alice")

        # 先把房间推到「发言棒停在 alice」的 SCHEDULING 态，且**不**触发调度（闸门关掉再激活）
        scheduler.stop_schedule()
        await room.activate_scheduling()
        assert room.state.name == "SCHEDULING"
        assert room.get_current_turn_agent_id() == alice_id
        await room.persist_state()

        # 在一次未完成的 Turn 中途落一条 RUNNING 任务（正常链路是 consume 认领后置 RUNNING）
        job = await gtScheduleJobManager.create_job(
            alice_id, ScheduleJobType.ROOM_MESSAGE, {"room_id": room.room_id},
        )
        await gtScheduleJobManager.update_job_status(job.id, ScheduleJobStatus.RUNNING)

        # ── 模拟 kill -9：直接关服务，不走任何优雅停止 ──
        scheduler.shutdown()
        funcToolService.shutdown()
        await persistenceService.shutdown()
        await ormService.shutdown()
        await agentService.shutdown()
        roomService.shutdown()

        await self._bootstrap()

        restored_room = roomService.get_room_by_key(f"general@{TEAM}")
        restored_alice = agentService.get_agent(agentService.get_agent_id_by_stable_name(restored_room.team_id, "alice"))

        # 恢复期现场确认：job 被标 FAILED、agent 停在 FAILED（此时房间仍是 INIT，还没有人消费）
        revived_job = await gtScheduleJobManager.get_job(job.id)
        assert revived_job is not None and revived_job.status == ScheduleJobStatus.FAILED
        assert restored_alice.status == AgentStatus.FAILED

        replies = {
            "alice": [
                {"tool_calls": [{"name": "send_chat_msg", "arguments": {"room_name": "general", "msg": "from alice after restart"}, "id": "a1"}]},
                {"tool_calls": [{"name": "finish_action", "arguments": {}, "id": "a2"}]},
            ],
            "bob": [
                {"tool_calls": [{"name": "send_chat_msg", "arguments": {"room_name": "general", "msg": "from bob after restart"}, "id": "b1"}]},
                {"tool_calls": [{"name": "finish_action", "arguments": {}, "id": "b2"}]},
            ],
        }

        async def fake_infer(model, ctx):
            name = next((n for n in replies if f"你当前的名字：{n}" in ctx.system_prompt), None)
            res = replies[name].pop(0) if name and replies[name] else {
                "tool_calls": [{"name": "finish_action", "arguments": {}, "id": "fallback"}],
            }
            return self.normalize_to_mock(res)

        from constants import MessageBusTopic
        alice_arrived = asyncio.Event()

        def on_msg(msg):
            m = msg.payload.get("gt_message")
            if m and m.content == "from alice after restart":
                alice_arrived.set()

        messageBus.subscribe(MessageBusTopic.ROOM_MSG_ADDED, on_msg)
        try:
            with self.patch_infer(handler=fake_infer):
                # 唯一的人工动作就是「启动调度」——没有任何 resume/wake_up 调用
                await scheduler.start_scheduling(team_name=None)
                await asyncio.wait_for(alice_arrived.wait(), timeout=5.0)
                # 消息先落库、`finish_action` 之后 job 才 COMPLETED，故按 job 终态收口
                deadline = asyncio.get_event_loop().time() + 5.0
                while True:
                    settled = await gtScheduleJobManager.get_job(job.id)
                    if settled is not None and settled.status == ScheduleJobStatus.COMPLETED:
                        break
                    if asyncio.get_event_loop().time() > deadline:
                        raise AssertionError(
                            f"FAILED 任务未被续跑至终态，当前状态={settled.status if settled else None}"
                        )
                    await asyncio.sleep(0.05)
        finally:
            messageBus.unsubscribe(MessageBusTopic.ROOM_MSG_ADDED, on_msg)

        # 自愈生效：FAILED 任务被重新认领并跑完，agent 不再停在 FAILED，房间已向前推进
        done_job = await gtScheduleJobManager.get_job(job.id)
        assert done_job is not None and done_job.status == ScheduleJobStatus.COMPLETED
        assert restored_alice.status != AgentStatus.FAILED
        assert any(m.content == "from alice after restart" for m in restored_room.messages)
        assert not (
            restored_room.state.name == "SCHEDULING"
            and restored_room.get_current_turn_agent_id() == alice_id
        ), "房间仍停在 alice 的发言位上，说明 FAILED 任务没有被续跑"

