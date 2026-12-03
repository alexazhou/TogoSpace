"""integration tests for task-driven agent wakeup (collaboration task flow).

验证范围：
  1. 任务优先级：ROOM_MESSAGE 调度优先于 TODO_TASK
  2. 自动调度：ROOM_MESSAGE turn 完成后，若有 TODO/IN_PROGRESS 协作任务，自动创建调度记录
  3. 幂等保护：重复触发不会创建多条 TODO_TASK 调度记录
  4. Turn 执行：TODO_TASK turn 注入任务上下文后正常完成
  5. 自动重唤醒：agent 调用 finish_action 但未完成协作任务时，下一轮 turn 结束后再次创建调度
"""
import asyncio
import os
import sys

import pytest

from constants import (
    AgentStatus,
    ScheduleJobStatus,
    ScheduleJobType,
    StageNodeType,
    StageStatus,
    TaskStatus,
)
from dal.db import (
    gtAgentManager,
    gtAgentTaskManager,
    gtAgentTaskStageManager,
    gtScheduleJobManager,
    gtTeamManager,
)
from model.dbModel.gtAgentTask import GtAgentTask
from model.dbModel.gtScheduleJob import GtScheduleJob
from service import presetService, agentService, roomService, ormService, persistenceService, funcToolService
from util import configUtil
from ...base import ServiceTestCase
from tests.integration.task_helpers import create_task_with_event, transition_task

TEAM = "test_team"
_CONFIG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config")

if os.name == "posix" and sys.platform == "darwin":
    os.environ.setdefault("OBJC_DISABLE_INITIALIZE_FORK_SAFETY", "YES")


class _CollabTaskCase(ServiceTestCase):
    """协作任务集成测试基类：统一加载测试专用 agent/team 配置。"""

    @classmethod
    async def async_setup_class(cls):
        db_path = cls._get_test_db_path()
        await ormService.startup(db_path)
        await persistenceService.startup()
        await roomService.startup()
        await presetService._import_role_templates_from_app_config()
        await funcToolService.startup()
        cfg = configUtil.load(_CONFIG_DIR, preset_dir=_CONFIG_DIR, force_reload=True)
        team_cfg = cfg.teams_preset[0]
        await presetService._import_team_from_config(team_cfg)
        await agentService.startup()
        await agentService.load_all_team_agents()
        await roomService.load_all_rooms()

    @classmethod
    async def async_teardown_class(cls):
        await agentService.shutdown()
        funcToolService.shutdown()
        roomService.shutdown()
        await persistenceService.shutdown()
        await ormService.shutdown()

    async def _get_alice(self):
        team = await gtTeamManager.get_team(TEAM)
        alice_db = await gtAgentManager.get_agent(team.id, "alice")
        return team, alice_db, agentService.get_agent(alice_db.id)

    async def _create_collab_task(self, agent_id: int, team_id: int, title: str = "测试协作任务", description: str = "", initial_status: TaskStatus = TaskStatus.IN_PROGRESS) -> GtAgentTask:
        """创建一条协作任务，默认状态为 IN_PROGRESS（模拟已开始处理的任务）。

        `current_owner_id` 必须一起写：v3 的自动调度只认「当前持棒人」
        （`get_first_active_task`），只写 `assignee_id` 的任务不会被唤醒——
        那样本文件的判据会退化成「调度器没扫到」，而不是被测的调度行为。
        节点链同样物化，避免走「按 v2 字段合成只读链」的异常兜底。
        """
        task = GtAgentTask(
            team_id=team_id,
            title=title,
            description=description,
            assignee_id=agent_id,
            creator_id=agent_id,  # 补全非空字段
            status=initial_status,
            current_stage=0,
            current_owner_id=agent_id,
        )
        # 自带 specs 链 ⇒ 不让 helper 补默认链（会撞节点唯一约束）
        task = await create_task_with_event(task, with_stages=False)
        await gtAgentTaskStageManager.create_stages(
            task.id,
            [{
                "owner_id": agent_id,
                "node_type": StageNodeType.EXECUTION,
                "stage_status": StageStatus.ACTIVE,
            }],
        )
        return task

    async def _create_review_chain(
        self,
        team_id: int,
        *,
        executor_id: int,
        reviewer_id: int,
        final_reviewer_id: int | None = None,
        title: str = "待验收任务",
    ) -> GtAgentTask:
        """造一条「已提交、等 reviewer 验收」的任务：节点 0 已 APPROVED，棒在节点 1。

        `final_reviewer_id` 非空时再补一个 `REVIEW` 终审节点（`[EXEC, REVIEW(初审), REVIEW(终审)]`），
        用来验证「初审必须交棒给终审」而不是直接结单。
        """
        task = GtAgentTask(
            team_id=team_id,
            title=title,
            description="已提交验收",
            assignee_id=executor_id,
            creator_id=executor_id,
            reviewer_id=reviewer_id,
            status=TaskStatus.REVIEWING,
            current_stage=1,
            current_owner_id=reviewer_id,
        )
        # 自带 specs 链 ⇒ 不让 helper 补默认链（会撞节点唯一约束）
        task = await create_task_with_event(task, with_stages=False)
        specs = [
            {
                "owner_id": executor_id,
                "node_type": StageNodeType.EXECUTION,
                "stage_status": StageStatus.APPROVED,
            },
            {
                "owner_id": reviewer_id,
                "node_type": StageNodeType.REVIEW,
                "stage_status": StageStatus.ACTIVE,
            },
        ]
        if final_reviewer_id is not None:
            specs.append(
                {
                    "owner_id": final_reviewer_id,
                    "node_type": StageNodeType.REVIEW,
                    "stage_status": StageStatus.WAITING,
                }
            )
        await gtAgentTaskStageManager.create_stages(task.id, specs)
        return task


class TestTaskPriority(_CollabTaskCase):
    """验证 ROOM_MESSAGE 调度优先于 TODO_TASK 调度。"""

    async def test_room_message_priority_over_collaboration_task(self):
        """同时存在 ROOM_MESSAGE 和 TODO_TASK 调度时，get_first_unfinish_task 应先返回 ROOM_MESSAGE。"""
        team, alice_db, _ = await self._get_alice()

        collab_sched = await gtScheduleJobManager.create_job(
            alice_db.id,
            ScheduleJobType.TODO_TASK,
            {"agent_task_id": 9999},
        )
        room_sched = await gtScheduleJobManager.create_job(
            alice_db.id,
            ScheduleJobType.ROOM_MESSAGE,
            {"room_id": 9999},
        )
        try:
            first = await gtScheduleJobManager.get_first_unfinished_job(alice_db.id)
            assert first is not None
            assert first.job_type == ScheduleJobType.ROOM_MESSAGE, (
                f"期望 ROOM_MESSAGE 优先，但得到 {first.job_type}"
            )
        finally:
            await gtScheduleJobManager.update_job_status(collab_sched.id, ScheduleJobStatus.CANCELLED)
            await gtScheduleJobManager.update_job_status(room_sched.id, ScheduleJobStatus.CANCELLED)

    async def test_collaboration_task_scheduled_after_room_message_gone(self):
        """当 ROOM_MESSAGE 调度已完成时，get_first_unfinish_task 应返回 TODO_TASK。"""
        team, alice_db, _ = await self._get_alice()

        collab_sched = await gtScheduleJobManager.create_job(
            alice_db.id,
            ScheduleJobType.TODO_TASK,
            {"agent_task_id": 9998},
        )
        try:
            first = await gtScheduleJobManager.get_first_unfinished_job(alice_db.id)
            assert first is not None
            assert first.job_type == ScheduleJobType.TODO_TASK
        finally:
            await gtScheduleJobManager.update_job_status(collab_sched.id, ScheduleJobStatus.CANCELLED)


class TestAutoSchedule(_CollabTaskCase):
    """验证 turn 完成后自动调度协作任务。"""

    async def test_collaboration_task_auto_scheduled_after_turn_completion(self):
        """consume 完成 ROOM_MESSAGE turn 后，若有 IN_PROGRESS 协作任务，应自动创建 TODO_TASK 调度。"""
        await self.create_room(TEAM, "general", ["alice", "bob"])
        room = roomService.get_room_by_key(f"general@{TEAM}")
        team, alice_db, alice = await self._get_alice()

        agent_task = await self._create_collab_task(alice_db.id, team.id, title="待处理任务")

        room_sched = await gtScheduleJobManager.create_job(
            alice_db.id,
            ScheduleJobType.ROOM_MESSAGE,
            {"room_id": room.room_id},
        )
        await room.activate_scheduling()
        bob_id = agentService.get_agent_id_by_stable_name(room.team_id, "bob")
        await room.add_message(bob_id, "hello")

        # 响应顺序：1) ROOM_MESSAGE turn 结束（无发言）; 2-3) 自动触发的 TODO_TASK turn 完成任务
        with self.patch_infer(responses=[
            {"tool_calls": [{"name": "finish_action", "arguments": {"confirm_no_need_talk": True}}]},
            {"tool_calls": [{"name": "update_task", "arguments": {"task_id": agent_task.id, "action": "advance", "note": "已完成"}}]},
            {"tool_calls": [{"name": "finish_action", "arguments": {}}]},
        ]):
            await alice.job_consumer.consume()

        # ROOM_MESSAGE 调度应已完成
        completed_sched = await gtScheduleJobManager.get_job(room_sched.id)
        assert completed_sched.status == ScheduleJobStatus.COMPLETED

        # 应已自动创建并完成了 TODO_TASK 调度（验证 auto-schedule 机制）
        all_scheds = list(await GtScheduleJob.select().where(
            GtScheduleJob.agent_id == alice_db.id,
            GtScheduleJob.job_type == ScheduleJobType.TODO_TASK,
        ).aio_execute())
        assert len(all_scheds) >= 1, "ROOM_MESSAGE turn 完成后，应自动创建协作任务调度"

        # 清理
        agent_task.status = TaskStatus.DONE
        await gtAgentTaskManager.update_task(agent_task, [GtAgentTask.status])

    async def test_reviewing_task_auto_scheduled_for_manager_after_turn_completion(self):
        """consume 完成 ROOM_MESSAGE turn 后，若有待自己验收的 REVIEWING 任务，应自动创建 TODO_TASK 调度。"""
        await self.create_room(TEAM, "review_room", ["alice", "bob"])
        room = roomService.get_room_by_key(f"review_room@{TEAM}")
        team, alice_db, alice = await self._get_alice()
        bob_db = await gtAgentManager.get_agent(team.id, "bob")

        review_task = await self._create_review_chain(
            team.id, executor_id=bob_db.id, reviewer_id=alice_db.id, title="待 Alice 验收的任务"
        )

        room_sched = await gtScheduleJobManager.create_job(
            alice_db.id,
            ScheduleJobType.ROOM_MESSAGE,
            {"room_id": room.room_id},
        )
        await room.activate_scheduling()
        await room.add_message(bob_db.id, "请帮我验收一下刚提交的任务")

        with self.patch_infer(responses=[
            {"tool_calls": [{"name": "finish_action", "arguments": {"confirm_no_need_talk": True}}]},
            {"tool_calls": [{"name": "update_task", "arguments": {"task_id": review_task.id, "action": "advance", "note": "验收通过"}}]},
            {"tool_calls": [{"name": "finish_action", "arguments": {}}]},
        ]):
            await alice.job_consumer.consume()

        completed_sched = await gtScheduleJobManager.get_job(room_sched.id)
        assert completed_sched.status == ScheduleJobStatus.COMPLETED

        all_scheds = list(await GtScheduleJob.select().where(
            GtScheduleJob.agent_id == alice_db.id,
            GtScheduleJob.job_type == ScheduleJobType.TODO_TASK,
        ).aio_execute())
        assert any(t.task_data.get("agent_task_id") == review_task.id for t in all_scheds), (
            "ROOM_MESSAGE turn 完成后，应自动创建待自己验收任务的协作调度"
        )

    async def test_collaboration_task_not_duplicated_idempotent(self):
        """若已存在 PENDING 的 TODO_TASK 调度，重复触发不应创建第二条。"""
        team, alice_db, _ = await self._get_alice()

        agent_task = await self._create_collab_task(alice_db.id, team.id, title="幂等测试任务")

        # 先手动创建一条
        sched1 = await gtScheduleJobManager.create_job(
            alice_db.id,
            ScheduleJobType.TODO_TASK,
            {"agent_task_id": agent_task.id},
        )

        # 再调用自动调度方法
        consumer = agentService.get_agent(alice_db.id).job_consumer
        await consumer._check_and_schedule_collaboration_tasks()

        # 查询 PENDING 中的 TODO_TASK 调度，应只有 1 条
        all_tasks = list(
            await GtScheduleJob.select()
            .where(
                GtScheduleJob.agent_id == alice_db.id,
                GtScheduleJob.job_type == ScheduleJobType.TODO_TASK,
                GtScheduleJob.status == ScheduleJobStatus.PENDING,
            )
            .aio_execute()
        )
        matching = [t for t in all_tasks if t.task_data.get("agent_task_id") == agent_task.id]
        assert len(matching) == 1, f"期望 1 条 PENDING TODO_TASK，实际 {len(matching)} 条"

        # 清理
        await gtScheduleJobManager.update_job_status(sched1.id, ScheduleJobStatus.CANCELLED)
        agent_task.status = TaskStatus.DONE
        await gtAgentTaskManager.update_task(agent_task, [GtAgentTask.status])

    async def test_reviewing_task_for_other_manager_not_scheduled(self):
        """别人的 REVIEWING 任务不应被当前 agent 自动捞起。"""
        team, alice_db, alice = await self._get_alice()
        bob_db = await gtAgentManager.get_agent(team.id, "bob")

        review_task = await self._create_review_chain(
            team.id, executor_id=bob_db.id, reviewer_id=bob_db.id, title="Bob 的验收任务"
        )

        before_scheds = list(
            await GtScheduleJob.select()
            .where(
                GtScheduleJob.agent_id == alice_db.id,
                GtScheduleJob.job_type == ScheduleJobType.TODO_TASK,
                GtScheduleJob.status == ScheduleJobStatus.PENDING,
            )
            .aio_execute()
        )

        await alice.job_consumer._check_and_schedule_collaboration_tasks()

        after_scheds = list(
            await GtScheduleJob.select()
            .where(
                GtScheduleJob.agent_id == alice_db.id,
                GtScheduleJob.job_type == ScheduleJobType.TODO_TASK,
                GtScheduleJob.status == ScheduleJobStatus.PENDING,
            )
            .aio_execute()
        )

        assert len(after_scheds) == len(before_scheds), "别人的 REVIEWING 任务不应为当前 agent 创建调度"
        assert not any(t.task_data.get("agent_task_id") == review_task.id for t in after_scheds)

    async def test_no_schedule_when_no_active_collab_task(self):
        """无 TODO/IN_PROGRESS 协作任务时，_check_and_schedule_collaboration_tasks 不应创建调度。"""
        team, alice_db, alice = await self._get_alice()

        before_count = len(list(
            await GtScheduleJob.select()
            .where(
                GtScheduleJob.agent_id == alice_db.id,
                GtScheduleJob.job_type == ScheduleJobType.TODO_TASK,
                GtScheduleJob.status == ScheduleJobStatus.PENDING,
            )
            .aio_execute()
        ))

        await alice.job_consumer._check_and_schedule_collaboration_tasks()

        after_count = len(list(
            await GtScheduleJob.select()
            .where(
                GtScheduleJob.agent_id == alice_db.id,
                GtScheduleJob.job_type == ScheduleJobType.TODO_TASK,
                GtScheduleJob.status == ScheduleJobStatus.PENDING,
            )
            .aio_execute()
        ))
        assert after_count == before_count, "无活跃协作任务时不应创建调度"


class TestCollaborationTaskTurnExecution(_CollabTaskCase):
    """验证 TODO_TASK turn 的执行逻辑。"""

    async def test_collaboration_task_turn_injects_task_context_into_history(self):
        """执行 TODO_TASK turn 后，历史中应包含任务通知提示。"""
        team, alice_db, alice = await self._get_alice()

        agent_task = await self._create_collab_task(
            alice_db.id, team.id,
            title="编写单元测试",
            description="为 foo 模块添加测试",
        )
        sched = await gtScheduleJobManager.create_job(
            alice_db.id,
            ScheduleJobType.TODO_TASK,
            {"agent_task_id": agent_task.id},
        )

        with self.patch_infer(responses=[
            {"tool_calls": [{"name": "update_task", "arguments": {"task_id": agent_task.id, "action": "advance", "note": "已完成"}}]},
            {"tool_calls": [{"name": "finish_action", "arguments": {}}]},
        ]):
            await alice.job_consumer.consume()
        from constants import AgentHistoryTag
        history = alice.job_consumer._turn_runner._history
        turn_begin_entries = [h for h in history if AgentHistoryTag.ROOM_TURN_BEGIN in (h.tags or [])]
        assert len(turn_begin_entries) >= 1
        content = turn_begin_entries[-1].content or ""
        assert "任务通知" in content
        assert "编写单元测试" in content

        # 调度记录应已 COMPLETED
        completed_sched = await gtScheduleJobManager.get_job(sched.id)
        assert completed_sched.status == ScheduleJobStatus.COMPLETED

        # 清理
        agent_task.status = TaskStatus.DONE
        await gtAgentTaskManager.update_task(agent_task, [GtAgentTask.status])

    async def test_collaboration_task_turn_completes_without_room(self):
        """TODO_TASK turn 不依赖房间，finish_action 应成功终止 turn。"""
        team, alice_db, alice = await self._get_alice()

        agent_task = await self._create_collab_task(alice_db.id, team.id, title="无房间任务")
        sched = await gtScheduleJobManager.create_job(
            alice_db.id,
            ScheduleJobType.TODO_TASK,
            {"agent_task_id": agent_task.id},
        )

        completed = False

        with self.patch_infer(responses=[
            {"tool_calls": [{"name": "update_task", "arguments": {"task_id": agent_task.id, "action": "advance", "note": "已完成"}}]},
            {"tool_calls": [{"name": "finish_action", "arguments": {}}]},
        ]):
            await alice.job_consumer.consume()
            completed = True

        assert completed, "TODO_TASK turn 应正常完成（不因缺少房间而异常）"

        completed_sched = await gtScheduleJobManager.get_job(sched.id)
        assert completed_sched.status == ScheduleJobStatus.COMPLETED

        # 清理
        agent_task.status = TaskStatus.DONE
        await gtAgentTaskManager.update_task(agent_task, [GtAgentTask.status])

    async def test_collaboration_task_rewake_if_not_completed(self):
        """Agent 调用 finish_action 完成 turn，但协作任务仍为 IN_PROGRESS（未标记完成），应自动再次创建调度（重唤醒）。"""
        team, alice_db, alice = await self._get_alice()

        # 创建一个保持 IN_PROGRESS 状态的协作任务（agent 不调用 update_task 更新为 DONE）
        agent_task = await self._create_collab_task(alice_db.id, team.id, title="未完成协作任务")
        sched1 = await gtScheduleJobManager.create_job(
            alice_db.id,
            ScheduleJobType.TODO_TASK,
            {"agent_task_id": agent_task.id},
        )

        # Agent 第一轮只调用 finish_action，不更新任务状态 → 触发重唤醒
        # 第二轮（自动创建的重唤醒调度）：更新任务为 DONE 后再 finish_action → 循环正常结束
        with self.patch_infer(responses=[
            {"tool_calls": [{"name": "finish_action", "arguments": {}}]},
            {"tool_calls": [{"name": "update_task", "arguments": {"task_id": agent_task.id, "action": "advance", "note": "完成"}}]},
            {"tool_calls": [{"name": "finish_action", "arguments": {}}]},
        ]):
            await alice.job_consumer.consume()

        # 第一轮调度应 COMPLETED
        completed_sched = await gtScheduleJobManager.get_job(sched1.id)
        assert completed_sched.status == ScheduleJobStatus.COMPLETED

        # 协作任务未完成时，应自动创建了第二条唤醒调度（重唤醒机制）
        all_todo_scheds = list(await GtScheduleJob.select().where(
            GtScheduleJob.agent_id == alice_db.id,
            GtScheduleJob.job_type == ScheduleJobType.TODO_TASK,
        ).aio_execute())
        rewake_scheds = [s for s in all_todo_scheds if s.id != sched1.id]
        assert len(rewake_scheds) >= 1, "协作任务未完成时，应自动创建新的唤醒调度（重唤醒）"

        # 清理（任务已由第二轮置为 DONE，无需额外清理）


class TestTaskDrivenToolUsage(_CollabTaskCase):
    """验证在任务驱动 Turn 中调用工具的正确性。"""

    async def test_review_stage_notification_has_prev_stages_and_reject_range(self):
        """§7-2 初审节点的任务通知：前序节点简表 + `target_stage` 范围 `0 .. 0` + `advance` 指引。

        判据分三段，缺一不可：
        1. **前序简表**：通知里出现 `0: bob（执行）`——审核人要能看出这一棒在审谁的东西；
        2. **打回范围**：`0 .. 0`（当前游标 1，前序只有节点 0），写错就会给出越界指令；
        3. **正向动作**：`action="advance"` 出现在通知里，且照它执行后**真的交棒给终审**。

        只断言第 3 段是不够的：通知里没有前序/范围信息时模型只能瞎猜，
        而「advance 能跑通」在没读通知的直连调用里也成立。
        """
        from constants import AgentHistoryTag

        team, alice_db, alice = await self._get_alice()
        bob_db = await gtAgentManager.get_agent(team.id, "bob")

        task = await self._create_review_chain(
            team.id,
            executor_id=bob_db.id,
            reviewer_id=alice_db.id,
            final_reviewer_id=bob_db.id,
            title="初审通知判据",
        )
        sched = await gtScheduleJobManager.create_job(
            alice_db.id,
            ScheduleJobType.TODO_TASK,
            {"agent_task_id": task.id},
        )

        with self.patch_infer(responses=[
            {"tool_calls": [{"name": "update_task", "arguments": {
                "task_id": task.id, "action": "advance", "note": "初审通过"}}]},
            {"tool_calls": [{"name": "finish_action", "arguments": {}}]},
        ]):
            await alice.job_consumer.consume()

        history = alice.job_consumer._turn_runner._history
        turn_begin_entries = [h for h in history if AgentHistoryTag.ROOM_TURN_BEGIN in (h.tags or [])]
        assert turn_begin_entries, "没有 ROOM_TURN_BEGIN 记录 ⇒ 通知没注入"
        content = turn_begin_entries[-1].content or ""
        assert "任务通知" in content, content
        assert "前序节点" in content, f"通知里没有前序节点段：{content}"
        assert "0: bob（执行）" in content, f"前序简表缺行或占位名没解析：{content}"
        assert "0 .. 0" in content, f"打回范围不是 0 .. 0（当前游标 1）：{content}"
        assert 'action="advance"' in content, content

        reloaded = await gtAgentTaskManager.get_task(task.id)
        assert reloaded is not None
        assert (reloaded.current_stage, reloaded.current_owner_id) == (2, bob_db.id), (
            f"初审 advance 没有交棒给终审：current_stage={reloaded.current_stage}, owner={reloaded.current_owner_id}"
        )
        completed = await gtScheduleJobManager.get_job(sched.id)
        assert completed.status == ScheduleJobStatus.COMPLETED

    async def test_send_chat_msg_success_in_task_turn(self):
        """在任务驱动 Turn 中（无 room 上下文），应允许向所属房间发消息汇报进度。"""
        await self.create_room(TEAM, "collab_room", ["alice", "bob"])
        room = roomService.get_room_by_key(f"collab_room@{TEAM}")
        team, alice_db, alice = await self._get_alice()

        agent_task = await self._create_collab_task(alice_db.id, team.id, title="汇报任务")
        await gtScheduleJobManager.create_job(
            alice_db.id,
            ScheduleJobType.TODO_TASK,
            {"agent_task_id": agent_task.id},
        )

        # 模拟模型：先发消息，再改状态，最后 finish
        responses = [
            {
                "tool_calls": [
                    {
                        "name": "send_chat_msg",
                        "arguments": {"room_name": "collab_room", "msg": "我开始处理任务了"}
                    }
                ]
            },
            {
                "tool_calls": [
                    {
                        "name": "update_task",
                        "arguments": {"task_id": agent_task.id, "action": "advance", "note": "已汇报"}
                    }
                ]
            },
            {
                "tool_calls": [{"name": "finish_action", "arguments": {}}]
            }
        ]

        with self.patch_infer(responses=responses):
            await alice.job_consumer.consume()

        # 验证消息是否送达
        messages = room.messages
        assert any("我开始处理任务了" in m.content for m in messages)
        
        # 验证任务是否 DONE
        updated_task = await gtAgentTaskManager.get_task(agent_task.id)
        assert updated_task.status == TaskStatus.DONE


class TestConsumeRetryBehavior(_CollabTaskCase):
    """验证消费循环的重试逻辑。"""

    async def test_failed_todo_task_schedule_is_retried(self):
        """FAILED 状态的 TODO_TASK 调度应在下次 consume 时被重新执行并完成。"""
        team, alice_db, alice = await self._get_alice()

        agent_task = await self._create_collab_task(alice_db.id, team.id, title="重试任务")
        sched = await gtScheduleJobManager.create_job(
            alice_db.id,
            ScheduleJobType.TODO_TASK,
            {"agent_task_id": agent_task.id},
        )
        await gtScheduleJobManager.update_job_status(sched.id, ScheduleJobStatus.FAILED)

        with self.patch_infer(responses=[
            {"tool_calls": [{"name": "update_task", "arguments": {"task_id": agent_task.id, "action": "advance", "note": "完成"}}]},
            {"tool_calls": [{"name": "finish_action", "arguments": {}}]},
        ]):
            await alice.job_consumer.consume()

        completed_sched = await gtScheduleJobManager.get_job(sched.id)
        assert completed_sched.status == ScheduleJobStatus.COMPLETED
        assert alice.job_consumer.status == AgentStatus.IDLE

        # 清理
        agent_task.status = TaskStatus.DONE
        await gtAgentTaskManager.update_task(agent_task, [GtAgentTask.status])

    async def test_failed_consumer_status_retries_todo_task(self):
        """consumer.status == FAILED 时，仍能重试 FAILED 的调度任务并完成。"""
        team, alice_db, alice = await self._get_alice()

        agent_task = await self._create_collab_task(alice_db.id, team.id, title="状态重试任务")
        sched = await gtScheduleJobManager.create_job(
            alice_db.id,
            ScheduleJobType.TODO_TASK,
            {"agent_task_id": agent_task.id},
        )
        await gtScheduleJobManager.update_job_status(sched.id, ScheduleJobStatus.FAILED)
        alice.job_consumer.status = AgentStatus.FAILED

        with self.patch_infer(responses=[
            {"tool_calls": [{"name": "update_task", "arguments": {"task_id": agent_task.id, "action": "advance", "note": "完成"}}]},
            {"tool_calls": [{"name": "finish_action", "arguments": {}}]},
        ]):
            await alice.job_consumer.consume()

        completed_sched = await gtScheduleJobManager.get_job(sched.id)
        assert completed_sched.status == ScheduleJobStatus.COMPLETED
        assert alice.job_consumer.status == AgentStatus.IDLE

        # 清理
        agent_task.status = TaskStatus.DONE
        await gtAgentTaskManager.update_task(agent_task, [GtAgentTask.status])

    async def test_consume_processes_multiple_tasks_sequentially(self):
        """consume 应顺序处理多个 PENDING 调度，直到队列清空。"""
        team, alice_db, alice = await self._get_alice()

        agent_task1 = await self._create_collab_task(alice_db.id, team.id, title="任务1")
        sched1 = await gtScheduleJobManager.create_job(
            alice_db.id, ScheduleJobType.TODO_TASK, {"agent_task_id": agent_task1.id}
        )
        agent_task2 = await self._create_collab_task(alice_db.id, team.id, title="任务2")
        sched2 = await gtScheduleJobManager.create_job(
            alice_db.id, ScheduleJobType.TODO_TASK, {"agent_task_id": agent_task2.id}
        )

        with self.patch_infer(responses=[
            {"tool_calls": [{"name": "update_task", "arguments": {"task_id": agent_task1.id, "action": "advance", "note": "完成"}}]},
            {"tool_calls": [{"name": "finish_action", "arguments": {}}]},
            {"tool_calls": [{"name": "update_task", "arguments": {"task_id": agent_task2.id, "action": "advance", "note": "完成"}}]},
            {"tool_calls": [{"name": "finish_action", "arguments": {}}]},
        ]):
            await alice.job_consumer.consume()

        sched1_result = await gtScheduleJobManager.get_job(sched1.id)
        sched2_result = await gtScheduleJobManager.get_job(sched2.id)
        assert sched1_result.status == ScheduleJobStatus.COMPLETED
        assert sched2_result.status == ScheduleJobStatus.COMPLETED
        assert alice.job_consumer.status == AgentStatus.IDLE
