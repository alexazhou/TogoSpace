"""#227 任务系统 v3（单棒接力多级审核工作流）集成判据：真库、真入口。

覆盖交付标准里点名的两条链路 + 四条红例：
  1. 完整多级链路「执行 → 初审 → 终审」走通到 DONE；
  2. reject 到**中间节点**后逐级重推进走通（防跳过重审）；
  3. 「删除 REVIEW 节点被拒」（防绕过红线）；
  4. 「认领后创建人取消被拒」；
  5. v2 兼容：0 个审核节点 ⇒ 末节点 advance 直接 DONE；1 个审核节点 ⇒ 与旧行为等价；
  6. 待办隔离：`mine` / `include_upcoming` 的持棒人过滤。

全部调用 `taskService` 的公开入口（create_task / update_task / get_task / list_tasks），
不直接拼 SQL，也不 mock 任何东西——所以「节点表真的写了、游标真的推进了」是被真库验证的。
"""
from __future__ import annotations

import os
import sys

import pytest

from constants import StageNodeType, StageStatus, TaskEventAction, TaskStatus
from dal.db import gtAgentManager, gtAgentTaskManager, gtAgentTaskStageManager, gtTeamManager
from service import (
    agentService,
    funcToolService,
    ormService,
    persistenceService,
    presetService,
    roomService,
    taskService,
)
from tests.base import ServiceTestCase
from util import configUtil

TEAM = "test_team"
_CONFIG_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "test_collaboration_task_flow",
    "config",
)

if os.name == "posix" and sys.platform == "darwin":
    os.environ.setdefault("OBJC_DISABLE_INITIALIZE_FORK_SAFETY", "YES")


def _status_of(task: dict) -> str:
    """把 `get_task` 返回体的 `status` 归一成字符串。

    `playhouse.shortcuts.model_to_dict` 对 `EnumField` 的既有输出是**单元素列表**
    （`[TaskStatus.TODO]`），这是 v2 就有的形态、v3 未改；用例里不想被它干扰，
    故集中在这里归一，而不是散落一堆 `[0].value`。
    """
    raw = task["status"]
    if isinstance(raw, list) and raw:
        raw = raw[0]
    return raw.value if hasattr(raw, "value") else str(raw)


class _WorkflowCase(ServiceTestCase):
    """真库 + 真团队（alice 主管 / bob 成员），复用协作流测试的团队配置。"""

    @classmethod
    async def async_setup_class(cls):
        db_path = cls._get_test_db_path()
        await ormService.startup(db_path)
        await persistenceService.startup()
        await roomService.startup()
        await presetService._import_role_templates_from_app_config()
        await funcToolService.startup()
        cfg = configUtil.load(_CONFIG_DIR, preset_dir=_CONFIG_DIR, force_reload=True)
        await presetService._import_team_from_config(cfg.teams_preset[0])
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

    async def _agents(self) -> tuple[int, int, int]:
        """返回 (team_id, alice_id, bob_id)。alice 是团队主管，bob 是她的下属。"""
        team = await gtTeamManager.get_team(TEAM)
        alice = await gtAgentManager.get_agent(team.id, "alice")
        bob = await gtAgentManager.get_agent(team.id, "bob")
        assert alice is not None and bob is not None, "团队配置缺 alice / bob"
        return team.id, alice.id, bob.id

    async def _create_chain(self, *, title: str) -> tuple[int, int, int, int]:
        """建一条 3 节点链：`[bob(EXEC), alice(REVIEW 初审), bob(REVIEW 终审)]`。

        返回 (task_id, team_id, alice_id, bob_id)。创建人是 alice（主管），
        她可以把任务派给下属 bob；节点负责人都是本团队在职成员，故创建合法。
        """
        team_id, alice, bob = await self._agents()
        result = await taskService.create_task(
            team_id=team_id,
            creator_id=alice,
            title=title,
            stages=[bob, 
                {"owner_id": alice, "node_type": "REVIEW", "name": "组长初审"},
                {"owner_id": bob, "node_type": "REVIEW", "name": "总监终审"},
            ],
        )
        assert result["success"] is True, result
        return result["task_id"], team_id, alice, bob

    async def _third_agent(self, team_id: int) -> int:
        """取或建团队里的第三个成员 `carol`。

        S-1 的「换验收人」必须有第三人：验收人不能等于执行人，二人团队里换人无处可换。
        """
        from dal.db import gtAgentManager
        from model.dbModel.gtAgent import GtAgent

        existing = await gtAgentManager.get_agent(team_id, "carol")
        if existing is not None:
            return existing.id
        alice = await gtAgentManager.get_agent(team_id, "alice")
        assert alice is not None
        await gtAgentManager.batch_save_agents(
            team_id,
            [GtAgent(
                team_id=team_id,
                name="carol",
                role_template_id=alice.role_template_id,
                i18n={"display_name": {"zh-CN": "carol"}},
            )],
        )
        created = await gtAgentManager.get_agent(team_id, "carol")
        assert created is not None, "第三个成员创建失败"
        return created.id

    async def _stages(self, task_id: int) -> list[tuple[int, str, int, str]]:
        """(stage_index, node_type.value, owner_id, stage_status.value) 列表。"""
        rows = await gtAgentTaskStageManager.get_stages_by_task(task_id)
        return [
            (r.stage_index, r.node_type.value, r.owner_id, r.stage_status.value) for r in rows
        ]

    async def _task(self, team_id: int, task_id: int) -> dict:
        result = await taskService.get_task(team_id=team_id, task_id=task_id)
        assert result["success"] is True, result
        return result["task"]


class TestFullChain(_WorkflowCase):
    """链路 1：执行 → 初审 → 终审 走通到 DONE。"""

    async def test_create_builds_three_stage_chain(self):
        """创建即物化 3 个节点：节点 0 恒为 EXECUTION(stages[0])，后续按 stages 顺序。

        #444：新建即可开工 ⇒ 首节点是 `READY`（轮到、未认领），后续节点仍 `WAITING`；
        「创建即搁置且从未认领」靠 `WAITING`（闸门未放行）+ 顶层 ON_HOLD 区分。
        """
        task_id, team_id, alice, bob = await self._create_chain(title="v3-链-创建")

        assert await self._stages(task_id) == [
            (0, "EXECUTION", bob, "READY"),
            (1, "REVIEW", alice, "WAITING"),
            (2, "REVIEW", bob, "WAITING"),
        ]
        task = await self._task(team_id, task_id)
        assert _status_of(task) == "TODO"
        assert task["current_stage"] == 0
        assert task["current_owner_id"] == bob
        assert [s["name"] for s in task["stages"]] == ["", "组长初审", "总监终审"]

    async def test_full_advance_chain_reaches_done(self):
        """三步交棒 + 两次审核认领：TODO →(认领) IN_PROGRESS →(交棒) WAIT_REVIEW →(认领) REVIEWING →(交棒) WAIT_REVIEW →(认领) REVIEWING → DONE。

        #466：交棒只把节点写成 `READY`（未认领）⇒ 顶层是 `WAIT_REVIEW`（待验收）；审核人
        `claim` 把节点 `READY → ACTIVE` ⇒ 顶层升到 `REVIEWING`（验收中）。这条同时覆盖
        交付项 A（认领后变验收中）与 B（未认领时是待验收）。
        """
        task_id, team_id, alice, bob = await self._create_chain(title="v3-链-走通")

        claimed = await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="claim",
        )
        assert claimed["success"] is True, claimed

        first = await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="advance",
            note="开发完成，交初审",
        )
        assert first["success"] is True, first
        assert first["action"] == "advanced"
        task = await self._task(team_id, task_id)
        # #444：交棒 ≠ 审核人已开工（节点 1 仍是 READY，不是 ACTIVE）
        # #466：节点 READY（未认领）⇒ 顶层 WAIT_REVIEW（待验收），与「验收中」可区分
        assert (_status_of(task), task["current_stage"], task["current_owner_id"]) == (
            "WAIT_REVIEW", 1, alice,
        )
        assert await self._stages(task_id) == [
            (0, "EXECUTION", bob, "APPROVED"),
            (1, "REVIEW", alice, "READY"),
            (2, "REVIEW", bob, "WAITING"),
        ]

        # A 项：审核人认领验收 ⇒ 顶层变「验收中」
        claimed_review = await taskService.update_task(
            team_id=team_id,
            caller_id=alice,
            task_id=task_id,
            action="claim",
        )
        assert claimed_review["success"] is True, claimed_review
        task = await self._task(team_id, task_id)
        assert (_status_of(task), task["current_stage"]) == ("REVIEWING", 1), task

        second = await taskService.update_task(
            team_id=team_id,
            caller_id=alice,
            task_id=task_id,
            action="advance",
            note="初审通过，交终审",
        )
        assert second["success"] is True, second
        task = await self._task(team_id, task_id)
        # 交到下一个审核节点（READY、未认领）⇒ 又是待验收
        assert (_status_of(task), task["current_stage"], task["current_owner_id"]) == (
            "WAIT_REVIEW", 2, bob,
        )

        await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="claim",
        )
        task = await self._task(team_id, task_id)
        assert (_status_of(task), task["current_stage"]) == ("REVIEWING", 2), task

        third = await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="advance",
            note="终审通过",
        )
        assert third["success"] is True, third
        task = await self._task(team_id, task_id)
        assert _status_of(task) == "DONE"
        assert await self._stages(task_id) == [
            (0, "EXECUTION", bob, "APPROVED"),
            (1, "REVIEW", alice, "APPROVED"),
            (2, "REVIEW", bob, "APPROVED"),
        ]

        # 事件时间线：每步都有明确动作类型与节点游标（同态流转不再靠猜）
        events = await taskService.list_task_events(team_id=team_id, task_id=task_id)
        # `list_task_events` 返回**最新在前**（v2 既有契约），故按事件 id 正序还原时间顺序
        advanced = sorted(
            (e for e in events["events"] if e["action_type"] == TaskEventAction.ADVANCE.value),
            key=lambda e: e["id"],
        )
        assert [(e["from_stage"], e["to_stage"]) for e in advanced] == [(0, 1), (1, 2), (2, 2)]

        # A 项（事件形态）：审核人认领验收的那条事件必须是 `待验收 → 验收中`，
        # 而不是改造前的 `待验收 → 待验收`（同态）——这正是 Operator 报的那个错句。
        claims = sorted(
            (e for e in events["events"]
             if e["action_type"] == TaskEventAction.CLAIM.value and e["from_stage"] in (1, 2)),
            key=lambda e: e["id"],
        )
        assert [(e["from_status"], e["to_status"]) for e in claims] == [
            ("WAIT_REVIEW", "REVIEWING"),
            ("WAIT_REVIEW", "REVIEWING"),
        ], claims


class TestReject(_WorkflowCase):
    """链路 2：打回中间节点后必须逐级重推进。"""

    async def test_reject_to_middle_stage_resets_later_stages(self):
        """终审打回到初审（2 → 1）：节点 1 ACTIVE、节点 2 重置 WAITING，状态仍 REVIEWING。"""
        task_id, team_id, alice, bob = await self._create_chain(title="v3-打回")
        await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="claim",
        )
        await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="advance",
        )
        await taskService.update_task(
            team_id=team_id,
            caller_id=alice,
            task_id=task_id,
            action="advance",
        )

        rejected = await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="reject",
            note="初审口径有遗漏，退回重核",
            target_stage=1,
        )
        assert rejected["success"] is True, rejected
        assert rejected["action"] == "rejected"
        task = await self._task(team_id, task_id)
        assert (_status_of(task), task["current_stage"], task["current_owner_id"]) == (
            "REVIEWING", 1, alice,
        )
        assert await self._stages(task_id) == [
            (0, "EXECUTION", bob, "APPROVED"),
            (1, "REVIEW", alice, "ACTIVE"),
            (2, "REVIEW", bob, "WAITING"),
        ]

        # 逐级重推：初审 → 终审 → DONE
        again = await taskService.update_task(
            team_id=team_id,
            caller_id=alice,
            task_id=task_id,
            action="advance",
            note="已重新核对",
        )
        assert again["success"] is True, again
        done = await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="advance",
            note="终审通过",
        )
        assert done["success"] is True, done
        assert _status_of(await self._task(team_id, task_id)) == "DONE"

    async def test_reject_back_to_execution_returns_in_progress(self):
        """打回节点 0（执行）：状态回到 IN_PROGRESS，后续审核节点全部 WAITING。"""
        task_id, team_id, alice, bob = await self._create_chain(title="v3-打回执行")
        await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="claim",
        )
        await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="advance",
        )

        rejected = await taskService.update_task(
            team_id=team_id,
            caller_id=alice,
            task_id=task_id,
            action="reject",
            note="实现有缺陷，退回开发",
        )
        assert rejected["success"] is True, rejected
        task = await self._task(team_id, task_id)
        assert (_status_of(task), task["current_stage"], task["current_owner_id"]) == (
            "IN_PROGRESS", 0, bob,
        )
        assert [s[3] for s in await self._stages(task_id)] == ["ACTIVE", "WAITING", "WAITING"]

    async def test_reject_requires_note(self):
        """打回必须写原因（否则被打回的人不知道要改什么）。"""
        task_id, team_id, alice, bob = await self._create_chain(title="v3-打回无note")
        await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="claim",
        )
        await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="advance",
        )

        result = await taskService.update_task(
            team_id=team_id,
            caller_id=alice,
            task_id=task_id,
            action="reject",
        )
        assert result["success"] is False
        assert result["error_code"] == "reject_note_required"

    async def test_reject_target_must_be_earlier(self):
        """target_stage 必须 < 当前游标（含「打回给自己」也必须被拒）。"""
        task_id, team_id, alice, bob = await self._create_chain(title="v3-打回越界")
        await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="claim",
        )
        await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="advance",
        )

        for target in (1, 2):
            result = await taskService.update_task(
            team_id=team_id,
            caller_id=alice,
            task_id=task_id,
            action="reject",
            note="x",
            target_stage=target,
        )
            assert result["success"] is False, (target, result)
            assert result["error_code"] == "invalid_reject_target", (target, result)

    async def test_reject_from_stage_zero_rejected(self):
        """节点 0 没有前序节点，不可打回。"""
        task_id, team_id, alice, bob = await self._create_chain(title="v3-节点0打回")
        await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="claim",
        )

        result = await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="reject",
            note="x",
            target_stage=0,
        )
        assert result["success"] is False
        assert result["error_code"] == "invalid_reject_target"


class TestWaitReviewWindow466(_WorkflowCase):
    """#466 判据 C：新状态 `WAIT_REVIEW`（待验收窗口）下，既有能力一个都不能丢。

    改造前这一窗口的顶层值是 `REVIEWING`（与「验收中」共用一个值），而权限判定本身读的是
    节点真值（`_is_claimed`），所以「创建人可打回 / 可取消、持棒人可直接推进」这些能力
    与新状态词无关——本类就是钉「换的是词汇，不是能力」：
      · 打回 / 推进：允许状态集合里必须**同时**含 `WAIT_REVIEW` 与 `REVIEWING`
        （漏掉前者，未认领窗口里谁也不能动这根棒）；
      · 取消：创建人可取消的判定走 `_is_claimed`，未认领窗口必须放行。
    """

    async def _create_chain_with_third_reviewer(self, *, title: str) -> tuple[int, int, int, int, int]:
        """建 2 节点链 `[bob(EXEC), carol(REVIEW)]`：创建人 alice 与持棒人 carol **不是同一人**，
        这样才能证明「未认领窗口里创建人可操作」不是靠持棒人身份混过去的。"""
        team_id, alice, bob = await self._agents()
        carol = await self._third_agent(team_id)
        result = await taskService.create_task(
            team_id=team_id,
            creator_id=alice,
            title=title,
            stages=[bob, {"owner_id": carol, "node_type": "REVIEW", "name": "第三方验收"}],
        )
        assert result["success"] is True, result
        return result["task_id"], team_id, alice, bob, carol

    async def _hand_to_review(self, task_id: int, team_id: int, bob: int) -> None:
        """bob 认领并交棒 ⇒ 任务进入「审核节点 READY、审核人未认领」的待验收窗口。"""
        await taskService.update_task(team_id=team_id, caller_id=bob, task_id=task_id, action="claim")
        first = await taskService.update_task(
            team_id=team_id, caller_id=bob, task_id=task_id, action="advance", note="开发完成，交验收",
        )
        assert first["success"] is True, first
        task = await self._task(team_id, task_id)
        assert (_status_of(task), task["current_stage"]) == ("WAIT_REVIEW", 1), task

    async def test_holder_can_reject_in_wait_review_window(self):
        """待验收窗口里**持棒人**可打回（打回权一直只给持棒人，与是否认领无关）；
        事件词汇是 `WAIT_REVIEW → IN_PROGRESS`。"""
        task_id, team_id, alice, bob, carol = await self._create_chain_with_third_reviewer(
            title="v3-待验收窗口打回",
        )
        await self._hand_to_review(task_id, team_id, bob)

        rejected = await taskService.update_task(
            team_id=team_id,
            caller_id=carol,
            task_id=task_id,
            action="reject",
            note="验收口径要改，退回重做",
            target_stage=0,
        )
        assert rejected["success"] is True, rejected
        assert rejected["action"] == "rejected"
        task = await self._task(team_id, task_id)
        assert (_status_of(task), task["current_stage"], task["current_owner_id"]) == (
            "IN_PROGRESS", 0, bob,
        )
        assert await self._stages(task_id) == [
            (0, "EXECUTION", bob, "ACTIVE"),
            (1, "REVIEW", carol, "WAITING"),
        ]

        # 事件词汇：打回的前一状态是新值 `WAIT_REVIEW`（改造前同一时刻是 `REVIEWING`）
        events = await taskService.list_task_events(team_id=team_id, task_id=task_id)
        reject_events = [
            e for e in events["events"] if e["action_type"] == TaskEventAction.REJECT.value
        ]
        assert [(e["from_status"], e["to_status"]) for e in reject_events] == [
            ("WAIT_REVIEW", "IN_PROGRESS"),
        ], reject_events

    async def test_non_holder_creator_cannot_reject_in_wait_review_window(self):
        """反向也钉住：待验收窗口里创建人（非持棒人）打回必须被拒——改造前同样被拒
        （`reject` 的权限只看持棒人，与认领无关）。这条防「拆状态时顺手放宽了打回权」。"""
        task_id, team_id, alice, bob, carol = await self._create_chain_with_third_reviewer(
            title="v3-待验收窗口越权打回",
        )
        await self._hand_to_review(task_id, team_id, bob)

        denied = await taskService.update_task(
            team_id=team_id,
            caller_id=alice,
            task_id=task_id,
            action="reject",
            note="x",
            target_stage=0,
        )
        assert denied["success"] is False, denied
        assert denied["error_code"] == "not_current_stage_owner"
        # 被拒后状态与节点都没动
        task = await self._task(team_id, task_id)
        assert (_status_of(task), task["current_stage"]) == ("WAIT_REVIEW", 1)

    async def test_holder_can_advance_in_wait_review_window_without_claim(self):
        """待验收窗口里持棒人可直接推进（不必先认领，v2/v3 既有行为）；回执词汇跟新命名。"""
        task_id, team_id, alice, bob, carol = await self._create_chain_with_third_reviewer(
            title="v3-待验收窗口直接推进",
        )
        await self._hand_to_review(task_id, team_id, bob)

        advanced = await taskService.update_task(
            team_id=team_id,
            caller_id=carol,
            task_id=task_id,
            action="advance",
            note="验收通过",
        )
        assert advanced["success"] is True, advanced
        assert advanced["action"] == "advanced"
        # E 项：动作回执里直接给出新词汇，不存在「工具说 REVIEWING、库里写 WAIT_REVIEW」的新旧混用
        assert "WAIT_REVIEW" in advanced["message"], advanced["message"]
        assert _status_of(await self._task(team_id, task_id)) == "DONE"

        events = await taskService.list_task_events(team_id=team_id, task_id=task_id)
        final = [
            e for e in events["events"]
            if e["action_type"] == TaskEventAction.ADVANCE.value and e["to_status"] == "DONE"
        ]
        assert [(e["from_status"], e["to_status"]) for e in final] == [("WAIT_REVIEW", "DONE")], final

    async def test_creator_can_cancel_in_wait_review_window(self):
        """待验收窗口里创建人可取消（未认领 ⇒ 取消权仍在创建人手上）。"""
        task_id, team_id, alice, bob, carol = await self._create_chain_with_third_reviewer(
            title="v3-待验收窗口取消",
        )
        await self._hand_to_review(task_id, team_id, bob)

        cancelled = await taskService.update_task(
            team_id=team_id, caller_id=alice, task_id=task_id, action="cancel", note="需求作废",
        )
        assert cancelled["success"] is True, cancelled
        assert _status_of(await self._task(team_id, task_id)) == "CANCELLED"


class TestStageProtection(_WorkflowCase):
    """红线与权限：REVIEW 不可删（认领后）、非持棒人不能推进、认领后创建人不能取消。"""

    async def test_remove_review_stage_rejected_after_claim(self):
        """认领后删除 REVIEW 节点必须被拒——这是「防绕过审批」的核心红线。"""
        task_id, team_id, alice, bob = await self._create_chain(title="v3-删审核")
        await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="claim",
        )

        result = await taskService.update_task(
            team_id=team_id, caller_id=bob, task_id=task_id, remove_stage_index=1,
        )
        assert result["success"] is False, result
        assert result["error_code"] == "cannot_remove_review_stage"
        # 链没被打断：仍 3 个节点，第 1 个还是 REVIEW
        assert len(await self._stages(task_id)) == 3
        assert (await self._stages(task_id))[1][1] == StageNodeType.REVIEW.value

    async def test_remove_review_stage_rejected_even_for_creator_after_claim(self):
        """创建人也不例外：认领后谁都不能删 REVIEW 节点。"""
        task_id, team_id, alice, bob = await self._create_chain(title="v3-创建人删审核")
        await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="claim",
        )

        result = await taskService.update_task(
            team_id=team_id, caller_id=alice, task_id=task_id, remove_stage_index=2,
        )
        assert result["success"] is False, result
        assert result["error_code"] in ("cannot_remove_review_stage", "not_current_stage_owner")

    async def test_creator_can_remove_review_stage_before_claim(self):
        """认领前创建人可自由编排（含删 REVIEW 节点）——与「认领后不可删」成对，避免一刀切。"""
        team_id, alice, bob = await self._agents()
        created = await taskService.create_task(
            team_id=team_id,
            creator_id=alice,
            title="v3-认领前删",
            # #417：相邻 REVIEW 同人（bob 审 bob）会被 `_validate_chain_invariants` 拦下，
            # 故审核节点放 alice（创建人自己）。
            stages=[bob, {"owner_id": alice, "node_type": "REVIEW", "name": "临时审核"}],
        )
        assert created["success"] is True, created
        task_id = created["task_id"]

        removed = await taskService.update_task(
            team_id=team_id, caller_id=alice, task_id=task_id, remove_stage_index=1,
            note="该审核节点不需要了",
        )
        assert removed["success"] is True, removed
        assert [s[0] for s in await self._stages(task_id)] == [0]
        # 兼容列同步：没有任何 REVIEW 节点 ⇒ reviewer_id 置空
        task = await self._task(team_id, task_id)
        assert task["reviewer_id"] is None

    async def test_append_execution_stage_then_remove_it(self):
        """后置加签加一个执行节点（未开始，可删）：加人可由持棒人做，减人只有创建人能删。

        #443 权限收敛后「减人」只留给创建人（撤销承诺不可逆），所以加签仍用持棒人 bob、
        删除改用创建人 alice —— 两个动作的身份口径不同，是本单的核心改动点之一。
        """
        task_id, team_id, alice, bob = await self._create_chain(title="v3-加签")
        await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="claim",
        )

        added = await taskService.update_task(
            team_id=team_id, caller_id=bob, task_id=task_id,
            append_stages=[{"owner_id": bob, "node_type": "EXECUTION", "name": "补测"}],
        )
        assert added["success"] is True, added
        assert len(await self._stages(task_id)) == 4
        assert (await self._stages(task_id))[3][1] == StageNodeType.EXECUTION.value

        removed = await taskService.update_task(
            team_id=team_id, caller_id=alice, task_id=task_id, remove_stage_index=3,
            note="复用现有用例，无需补测",
        )
        assert removed["success"] is True, removed
        assert len(await self._stages(task_id)) == 3

    async def test_non_holder_cannot_advance(self):
        """「谁拿棒谁说话」：棒在 bob 手上时 alice 不能替他交棒。"""
        task_id, team_id, alice, bob = await self._create_chain(title="v3-越权交棒")
        await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="claim",
        )

        result = await taskService.update_task(
            team_id=team_id,
            caller_id=alice,
            task_id=task_id,
            action="advance",
            note="x",
        )
        assert result["success"] is False, result
        assert result["error_code"] == "not_current_stage_owner"

    async def test_creator_cannot_cancel_after_claim(self):
        """认领后创建人取消必须被拒；当前持棒人可以取消（成对，避免一刀切）。"""
        task_id, team_id, alice, bob = await self._create_chain(title="v3-取消权")
        await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="claim",
        )

        denied = await taskService.update_task(
            team_id=team_id,
            caller_id=alice,
            task_id=task_id,
            action="cancel",
        )
        assert denied["success"] is False, denied
        assert denied["error_code"] == "creator_cannot_cancel_after_claim"

        ok = await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="cancel",
            note="需求取消",
        )
        assert ok["success"] is True, ok
        assert _status_of(await self._task(team_id, task_id)) == "CANCELLED"

    async def test_creator_can_cancel_before_claim(self):
        """认领前创建人可取消（v2 行为保留）。"""
        task_id, team_id, alice, bob = await self._create_chain(title="v3-认领前取消")
        result = await taskService.update_task(
            team_id=team_id,
            caller_id=alice,
            task_id=task_id,
            action="cancel",
        )
        assert result["success"] is True, result
        assert _status_of(await self._task(team_id, task_id)) == "CANCELLED"


class TestSingleNodeAndSingleReview(_WorkflowCase):
    """单节点链与单审核链的端到端行为（#417 收掉了 v2 兼容层，链条形态仍要覆盖）。"""

    async def test_no_reviewer_single_node_advance_to_done(self):
        """`stages=[bob]`（0 个审核节点）⇒ 单节点链；交棒即 DONE，且不需要「提交验收」。"""
        team_id, alice, bob = await self._agents()
        created = await taskService.create_task(
            team_id=team_id,
            creator_id=alice,
            title="v2-无审核",
            stages=[bob],
        )
        assert created["success"] is True, created
        task_id = created["task_id"]
        assert len(await self._stages(task_id)) == 1

        await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="claim",
        )
        result = await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="advance",
            note="做完了",
        )
        assert result["success"] is True, result
        task = await self._task(team_id, task_id)
        assert _status_of(task) == "DONE"
        assert [s[3] for s in await self._stages(task_id)] == ["APPROVED"]

    async def test_single_review_chain_reaches_done(self):
        """`stages=[bob, alice]`（1 个审核节点）：claim → advance → WAIT_REVIEW →（认领）REVIEWING → advance → DONE。"""
        team_id, alice, bob = await self._agents()
        created = await taskService.create_task(
            team_id=team_id,
            creator_id=alice,
            title="v2-单审核",
            stages=[bob, alice],
        )
        assert created["success"] is True, created
        task_id = created["task_id"]
        assert await self._stages(task_id) == [
            (0, "EXECUTION", bob, "READY"),
            (1, "REVIEW", alice, "WAITING"),
        ]

        await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            note="开工",
            action="claim",
        )
        submit = await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="advance",
            note="完成",
        )
        assert submit["success"] is True, submit
        assert submit["action"] == "advanced"
        # #466：交到审核节点（READY、未认领）⇒ 待验收；节点仍必须是 READY
        # （#444 的「交棒 ≠ 审核人已开工」不受影响）
        assert _status_of(await self._task(team_id, task_id)) == "WAIT_REVIEW"
        assert (await self._stages(task_id))[1][3] == "READY"

        # A 项：审核人认领验收 ⇒ 验收中
        await taskService.update_task(
            team_id=team_id,
            caller_id=alice,
            task_id=task_id,
            action="claim",
        )
        assert _status_of(await self._task(team_id, task_id)) == "REVIEWING"
        assert (await self._stages(task_id))[1][3] == "ACTIVE"

        approve = await taskService.update_task(
            team_id=team_id,
            caller_id=alice,
            task_id=task_id,
            action="advance",
            note="通过",
        )
        assert approve["success"] is True, approve
        assert _status_of(await self._task(team_id, task_id)) == "DONE"
        assert await self._stages(task_id) == [
            (0, "EXECUTION", bob, "APPROVED"),
            (1, "REVIEW", alice, "APPROVED"),
        ]

    async def test_single_review_chain_reject_returns_to_execution(self):
        """v2 的「打回」调用方式（REVIEWING → IN_PROGRESS）仍等价于打回节点 0。"""
        team_id, alice, bob = await self._agents()
        created = await taskService.create_task(
            team_id=team_id,
            creator_id=alice,
            title="v2-打回",
            stages=[bob, alice],
        )
        task_id = created["task_id"]
        await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="claim",
        )
        await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="advance",
        )
        result = await taskService.update_task(
            team_id=team_id,
            caller_id=alice,
            task_id=task_id,
            note="返工",
            action="reject",
        target_stage=0,
        )
        assert result["success"] is True, result
        task = await self._task(team_id, task_id)
        assert (_status_of(task), task["current_stage"], task["current_owner_id"]) == ("IN_PROGRESS", 0, bob)
        assert [s[3] for s in await self._stages(task_id)] == ["ACTIVE", "WAITING"]


class TestHolderView(_WorkflowCase):
    """待办隔离：`view="holding"` / `view="upcoming"`。"""

    async def test_mine_only_returns_current_holder(self):
        """棒在 bob 手上时：bob 的 holding 里能看到，alice 的 holding 里看不到。"""
        task_id, team_id, alice, bob = await self._create_chain(title="v3-待办隔离")

        bob_view = await taskService.list_tasks(
            team_id=team_id,
            view="holding",
            caller_id=bob,
        )
        assert task_id in [t["id"] for t in bob_view["tasks"]]
        # #417：`holder_view` 布尔标记被 `view` 回显取代（服务层把生效视角写回返回体）
        assert bob_view.get("view") == "holding"

        alice_view = await taskService.list_tasks(
            team_id=team_id,
            view="holding",
            caller_id=alice,
        )
        assert task_id not in [t["id"] for t in alice_view["tasks"]]

    async def test_include_upcoming_shows_future_owner(self):
        """alice 是节点 1 的负责人但还没轮到：默认看不到，`include_upcoming=True` 能看到。"""
        task_id, team_id, alice, bob = await self._create_chain(title="v3-即将轮到我")

        await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="claim",
        )
        await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="advance",
        )

        # 棒已在 alice 手上（节点 1）⇒ 此时两个人的 mine 都能看到，属预期，先钉住
        both = await taskService.list_tasks(
            team_id=team_id,
            view="holding",
            caller_id=alice,
        )
        assert task_id in [t["id"] for t in both["tasks"]]

        # 把棒交到终审（bob）后，alice 不再是持棒人；但她的节点已完成，
        # 故 include_upcoming 也不应再把它当成「即将轮到我」
        await taskService.update_task(
            team_id=team_id,
            caller_id=alice,
            task_id=task_id,
            action="advance",
        )
        after = await taskService.list_tasks(
            team_id=team_id,
            view="upcoming",
            caller_id=alice,
        )
        assert task_id not in [t["id"] for t in after["tasks"]]

    async def test_advance_with_reassign_rejected(self):
        task_id, team_id, alice, bob = await self._create_chain(title="v3-动作互斥")
        await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="claim",
        )

        result = await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="advance",
            reassign_stage={"stage_index": 1, "owner_id": bob},
        )
        assert result["success"] is False, result
        assert result["error_code"] == "ambiguous_task_update"

    async def test_terminal_task_rejects_workflow_action(self):
        """终态只允许评论：DONE 之后还能 advance 就等于「终态没收口」。"""
        task_id, team_id, alice, bob = await self._create_chain(title="v3-终态")
        await taskService.update_task(
            team_id=team_id,
            caller_id=alice,
            task_id=task_id,
            action="cancel",
        )

        result = await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="advance",
            note="x",
        )
        assert result["success"] is False, result
        assert result["error_code"] == "task_already_terminal"


class TestJudgeDebt(_WorkflowCase):
    """#229 判据债：D1 状态纠偏 / D2 任务级互斥锁。

    这两条行为的共同点是「正常路径上永远不会发生」——D1 只有夹具/手工修过的行才
    触发纠偏，D2 只有并发才触发锁。所以它们此前**没有任何机器判据**（#227 验收人
    的 M9 / M10 变异各自 145 / 139 例全绿），本类专门给它们上锁。
    """

    async def _stages_of(self, task_id: int) -> list[tuple[int, str, int, str]]:
        return await self._stages(task_id)

    # ------------------------------------------------------------------
    # D1：`status=REVIEWING` 但游标仍停在 0（执行节点）⇒ 纠偏到首个 REVIEW 节点
    # ------------------------------------------------------------------

    async def test_reviewing_with_stale_cursor_can_reach_done(self):
        """状态已是 REVIEWING、`current_stage` 却仍是 0 的行，advance 必须能走到 DONE。

        这行的来源是真实的：迁移 0022 会把存量 REVIEWING 回填成 1，但**直接用 SQL
        插入的测试夹具 / 手工修过的行**不会，于是「状态说在审核、游标说在执行」。
        若不纠偏，advance 会把棒交给节点 1（还是 REVIEW）而不是判末节点完成，
        调用方看到的是「明明只有 1 个审核节点却过不去」。

        变异（M9 方向：去掉 `_effective_cursor` 的纠偏）
        ⇒ 本用例的 DONE 断言必红（结果停在 REVIEWING）。
        """
        team_id, alice, bob = await self._agents()
        created = await taskService.create_task(
            team_id=team_id,
            creator_id=alice,
            title="D1-游标滞后-单审核节点",
            stages=[bob, {"owner_id": alice, "node_type": "REVIEW", "name": "组长初审"}],
        )
        assert created["success"] is True, created
        task_id = created["task_id"]

        # 造出「状态 REVIEWING + 游标 0」的滞后行（模拟夹具 / 手工修正）
        from model.dbModel.gtAgentTask import GtAgentTask

        row = await gtAgentTaskManager.get_task(task_id)
        row.status = TaskStatus.REVIEWING
        row.current_stage = 0
        row.current_owner_id = alice  # 持棒人是审核节点负责人
        await gtAgentTaskManager.save_task(
            row,
            only=[GtAgentTask.status, GtAgentTask.current_stage, GtAgentTask.current_owner_id],
        )
        await gtAgentTaskStageManager.update_stage_statuses(
            task_id, {0: StageStatus.APPROVED, 1: StageStatus.ACTIVE}
        )
        assert (await self._task(team_id, task_id))["current_stage"] == 0, "前置：游标必须停在 0"

        result = await taskService.update_task(
            team_id=team_id,
            caller_id=alice,
            task_id=task_id,
            action="advance",
            note="终审通过（滞后游标行）",
        )

        assert result["success"] is True, f"滞后游标行交棒被拒：{result}"
        task = await self._task(team_id, task_id)
        assert _status_of(task) == "DONE", (
            f"纠偏失效：状态停在 {_status_of(task)}、游标 {task['current_stage']}"
            f"（单 REVIEW 节点应从节点 1 直接完成）"
        )

    async def test_stale_cursor_correction_does_not_apply_to_normal_rows(self):
        """对照组：正常行（游标与状态一致）不受纠偏影响，逐级推进的语义不变。

        链是 3 节点双 REVIEW：`[bob(EXEC), alice(REVIEW 初审), bob(REVIEW 终审)]`，
        本用例**必须推到节点 2 再交棒**才有鉴别力：纠偏若写成「只要 `REVIEWING` 就
        跳到首个 REVIEW 节点」（过度纠偏，去掉 `node_type != REVIEW` 这半个条件），
        在 0→1、1→2 两步上结果与正常推进**完全相同**（首个 REVIEW 恰好就是节点 1），
        看不出任何差别；只有在「持棒人已在节点 2、状态仍是 `REVIEWING`」时，游标才被
        错误地拉回节点 1 —— 那一步末节点交棒会被算成「1 → 2 再交一次」，整单永远
        到不了 DONE。#229 的旧对照组用 2 节点链（停在节点 1），纠偏在上面是空操作，
        因此过度纠偏变异下 4/4 全绿，形同虚设。

        变异（过度纠偏：`if task.status == TaskStatus.REVIEWING:` 去掉
        `and node_type != StageNodeType.REVIEW`）⇒ 本用例末步的 DONE 断言与
        ADVANCE 事件序列断言必红（红在**本对照组**内）。
        """
        task_id, team_id, alice, bob = await self._create_chain(title="D1-正常行对照")
        await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="claim",
        )
        first = await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="advance",
            note="交初审",
        )
        assert first["success"] is True, first
        task = await self._task(team_id, task_id)
        # #466：交棒到审核节点（READY）⇒ 顶层 WAIT_REVIEW；下面的 claim 把节点 READY→ACTIVE
        # 后才升到 REVIEWING，所以这里同时钉住「游标没被改坏」
        assert (_status_of(task), task["current_stage"], task["current_owner_id"]) == (
            "WAIT_REVIEW", 1, alice,
        ), "正常推进的游标被改坏了"
        await taskService.update_task(
            team_id=team_id, caller_id=alice, task_id=task_id, action="claim",
        )
        task = await self._task(team_id, task_id)
        assert (_status_of(task), task["current_stage"]) == ("REVIEWING", 1)

        second = await taskService.update_task(
            team_id=team_id,
            caller_id=alice,
            task_id=task_id,
            action="advance",
            note="初审通过，交终审",
        )
        assert second["success"] is True, second
        task = await self._task(team_id, task_id)
        # #466：节点 2 刚交棒（READY、未认领）⇒ 待验收
        assert (_status_of(task), task["current_stage"], task["current_owner_id"]) == (
            "WAIT_REVIEW", 2, bob,
        ), "正常推进到节点 2 的游标被改坏了"
        await taskService.update_task(
            team_id=team_id, caller_id=bob, task_id=task_id, action="claim",
        )

        # 节点 2 是 REVIEW 节点（不是首个 REVIEW）且已认领（顶层 REVIEWING）：
        # 这里交棒必须是「末节点 ⇒整单 DONE」，不能被纠偏拉回节点 1 再交一次
        third = await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="advance",
            note="终审通过",
        )
        assert third["success"] is True, third
        task = await self._task(team_id, task_id)
        assert _status_of(task) == "DONE", (
            f"过度纠偏：节点 2（非首个 REVIEW）的末节点交棒被拉回节点 1，"
            f"状态停在 {_status_of(task)}、游标 {task['current_stage']}"
        )
        assert await self._stages(task_id) == [
            (0, "EXECUTION", bob, "APPROVED"),
            (1, "REVIEW", alice, "APPROVED"),
            (2, "REVIEW", bob, "APPROVED"),
        ]

        events = await taskService.list_task_events(team_id=team_id, task_id=task_id)
        advanced = sorted(
            (e for e in events["events"] if e["action_type"] == TaskEventAction.ADVANCE.value),
            key=lambda e: e["id"],
        )
        assert [(e["from_stage"], e["to_stage"]) for e in advanced] == [(0, 1), (1, 2), (2, 2)], (
            "ADVANCE 事件的 from/to 游标序列被纠偏改坏了"
        )

    # ------------------------------------------------------------------
    # D2：同一任务的两路并发写必须串行化
    # ------------------------------------------------------------------

    async def test_concurrent_advance_only_one_wins(self):
        """同一 `task_id` 两路并发 advance：只允许一次成功，且只前进一格。

        为什么必须并发才有意义：`update_task` 按 `task_id` 加进程内互斥锁
        （step2 §6.1），锁外的两路会**读到同一份旧状态**再各自写 —— 表现为
        「两次都成功、棒被推两格」或「一次成功但从同一节点算了两次」。

        为了让竞态必然发生（否则两次调用可能天然串行、判据恒绿），这里把
        `_load_stages` 包一层 `sleep`：持有锁的那一路睡完继续，未被锁挡住的那一路
        会**同时**停在读之后 ⇒ 去掉锁（M10 方向）时两路都会看到游标 0。

        断言三件：恰好一次成功 / 游标只前进到 1 / 库里恰有 1 条 ADVANCE 事件。
        """
        import asyncio
        from unittest import mock

        task_id, team_id, alice, bob = await self._create_chain(title="D2-并发交棒")
        await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="claim",
        )

        real_load = taskService._load_stages
        entered = 0

        async def slow_load(task):
            nonlocal entered
            stages = await real_load(task)
            entered += 1
            # 把「读完 → 写」之间的窗口撑开：没有锁时第二路会在这里与第一路重叠
            await asyncio.sleep(0.05)
            return stages

        with mock.patch.object(taskService, "_load_stages", slow_load):
            results = await asyncio.gather(
                taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="advance",
            note="并发 A",
        ),
                taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="advance",
            note="并发 B",
        ),
            )

        successes = [r for r in results if r.get("success")]
        assert len(successes) == 1, (
            f"并发两路应只有一次成功，实际 {len(successes)} 次：{results}"
        )
        task = await self._task(team_id, task_id)
        assert task["current_stage"] == 1, (
            f"棒被推了 {task['current_stage']} 格（并发双推）；应只前进到节点 1"
        )
        assert task["current_owner_id"] == alice, "持棒人应已交给初审节点负责人"

        events = await taskService.list_task_events(team_id=team_id, task_id=task_id)
        advances = [
            e for e in events["events"] if e["action_type"] == TaskEventAction.ADVANCE.value
        ]
        assert len(advances) == 1, f"库里应有 1 条 ADVANCE 事件，实际 {len(advances)} 条"
        assert (advances[0]["from_stage"], advances[0]["to_stage"]) == (0, 1)

    async def test_concurrent_updates_on_different_tasks_are_not_serialized(self):
        """对照组：不同 `task_id` 的两路写**不**互相阻塞（锁是按任务分的，不是全局锁）。

        这条防的是「把锁写成全局锁也能过 D2」的错误修法：全局锁同样让并发只成功一次，
        但会把不相干的任务串成一队。

        **判据不绑墙钟**（#229 记档：旧版断言 `elapsed < 0.27s`，实测 0.160~0.163s，
        余量仅 0.11s，并行负载下有假红风险）。这里改判**临界区是否真的重叠**：
        在被锁包住的 `_load_stages` 上记 `enter/exit` 事件序列，算最大并发深度
        ——按任务分锁时两路能同时停在锁内（深度 2）；全局锁时后一路必须等前一路
        放锁，深度恒为 1。深度是事件序列算出来的，与机器快慢、负载无关。

        会合点用 `asyncio.Event` 而不是「各自 sleep 固定时长」：Task A 进锁后等
        Task B 也进锁（两边互相等到对方入内才继续），所以判绿路径上**不存在任何
        时间阈值**；只有被串行化（错误修法）时先入内的一路才等到 2s 超时后放行，
        那是失败路径的兜底，不会造成通过路径的假红。

        变异（M10g：`_task_lock` 恒返回同一个全局 `_GLOBAL_LOCK`）⇒ 最大并发深度
        恒为 1，本用例必红。

        **深度判据的前提**（#232 / verify-230 记档①）：深度只有在「同一任务一次
        `update_task` 只进一次临界区」时才有意义——若实现改成嵌套进入，单任务自己
        就能贡献深度 2，全局单锁也会判绿（假绿）。故这里先把前提本身判掉：时间线上
        同一 `task_id` 的未配对 `enter` 恒 ≤ 1、且 enter/exit 严格配对收尾。
        变异（`_load_stages` 读完后嵌套再调自身）⇒ 本不变式必红，且此时深度可能是 2
        （判据盲区被覆盖）；「嵌套 + 全局单锁」组合下深度判绿、不变式仍红。
        """
        import asyncio
        from unittest import mock

        team_id, alice, bob = await self._agents()
        ids = []
        for title in ("D2-对照-A", "D2-对照-B"):
            # 用 3 节点链（0→1 是真实的一格推进），单节点链会在 advance 时直接 DONE、
            # 游标不动，那样两路的结构结果区分不出「推了没推」
            task_id, _team_id, _alice, _bob = await self._create_chain(title=title)
            ids.append(task_id)
            await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="claim",
        )

        real_load = taskService._load_stages
        timeline: list[tuple[str, int]] = []
        both_inside = asyncio.Event()
        # 仅用于「被串行化时别把用例挂死」的兜底；判绿路径不依赖它
        SERIALIZED_FALLBACK = 2.0

        async def recording_load(task):
            # `enter` 记在真实读之前：区间必须**罩住整个临界区调用**，否则区间内的
            # 嵌套调用会被记到区间外（#232 的不变式就白写了）
            timeline.append(("enter", task.id))
            stages = await real_load(task)
            if len({tid for kind, tid in timeline if kind == "enter"}) >= 2:
                both_inside.set()
            try:
                await asyncio.wait_for(both_inside.wait(), timeout=SERIALIZED_FALLBACK)
            except asyncio.TimeoutError:
                pass  # 另一路在本次进去之前拿不到锁 ⇒ 交给下面的深度断言去判红
            timeline.append(("exit", task.id))
            return stages

        with mock.patch.object(taskService, "_load_stages", recording_load):
            results = await asyncio.gather(
                *[
                    taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=tid,
            action="advance",
            note="并发对照",
        )
                    for tid in ids
                ]
            )

        depths = []
        depth = 0
        for kind, _tid in timeline:
            depth += 1 if kind == "enter" else -1
            depths.append(depth)
        max_depth = max(depths, default=0)
        open_enters: dict[int, int] = {}

        assert all(r.get("success") is True for r in results), f"两路都该成功：{results}"

        # 前提不变式先证：同任务的临界区不得嵌套（否则深度判据会把「单任务自己」
        # 当成两路并发，全局单锁假绿 —— verify-230 记档①）
        for kind, tid in timeline:
            open_enters[tid] = open_enters.get(tid, 0) + (1 if kind == "enter" else -1)
            assert open_enters[tid] >= 0, (
                f"同一任务出现未配对的 exit（task {tid}）——时间线不成对：{timeline}"
            )
            assert open_enters[tid] <= 1, (
                f"同一任务的临界区出现**嵌套**（task {tid} 同时有 {open_enters[tid]} 个未配对 enter）："
                f"深度判据的前提被破坏 —— 此时「全局单锁」也会被算成深度 {max_depth} 而假绿；"
                f"时间线={timeline}"
            )
        assert set(open_enters.values()) <= {0}, (
            f"enter/exit 未收尾（残留未配对 enter）：{open_enters}；时间线={timeline}"
        )

        assert max_depth >= 2, (
            f"两个不同任务被串行化了（临界区最大并发深度 {max_depth}，按任务分锁应为 2）——"
            f"锁写成了全局锁；临界区时间线={timeline}"
        )
        # 结构正确性：两路各推进一格，且各留 1 条 (0→1) 的 ADVANCE
        for tid in ids:
            task = await self._task(team_id, tid)
            assert (task["current_stage"], task["current_owner_id"]) == (1, alice), (
                f"任务 {tid} 没被正确推进：游标 {task['current_stage']}、持棒人 {task['current_owner_id']}"
            )
            events = await taskService.list_task_events(team_id=team_id, task_id=tid)
            cursor_seq = sorted(
                (e["from_stage"], e["to_stage"])
                for e in events["events"]
                if e["action_type"] == TaskEventAction.ADVANCE.value
            )
            assert cursor_seq == [(0, 1)], f"任务 {tid} 的 ADVANCE 事件异常：{cursor_seq}"


class TestReviewFix253(_WorkflowCase):
    """#253 review_notes 落地判据：S-1（reviewer 变更同步）/ S-2（PENDING·ON_HOLD 闸门）
    / S-4（append_stages·reassign_stage 兼容列同步）/ S-6（末节点 EXECUTION 的 v2 DONE 写法）。

    每条都先在 `2e155037`（未改代码）上跑过并红（证据见 `shared/task-v3-review-fix.md`）。
    """

    # ---------------- S-1：reviewer_id 变更必须同步节点链与持棒人 ----------------

    async def test_s1_change_reviewer_before_claim_syncs_chain_and_compat(self):
        """换验收人（认领前）：节点负责人、`reviewer_id` 与后来的持棒人必须一起换，新验收人可收尾。

        原缺陷：`_update_reviewer_with_event` 只改 `agent_tasks.reviewer_id`，节点链与
        持棒人不动 ⇒ 新验收人调 DONE/advance/reject 全被拒，待办仍挂在旧人名下。

        #443：换人边界收敛为「只能编排尚未开始的节点」，**认领后在途节点不可换人**
        （见 `TestOrchestrationPermission443.test_443_cannot_reassign_active_stage_after_claim`），
        故这条兼容列同步的判据落在唯一合法路径——认领前换后续审核节点。
        """
        team_id, alice, bob = await self._agents()
        carol = await self._third_agent(team_id)
        created = await taskService.create_task(
            team_id=team_id,
            creator_id=alice,
            title="S1-换验收人（认领前）",
            stages=[bob, alice],
        )
        assert created["success"] is True, created
        task_id = created["task_id"]
        assert (await self._stages(task_id))[1][2] == alice, "前置：节点 1 应是旧验收人"

        # #417：换审核节点负责人 = `reassign_stage`（`reviewer_id` 入参已删除）
        changed = await taskService.update_task(
            team_id=team_id, caller_id=alice, task_id=task_id,
            reassign_stage={"stage_index": 1, "owner_id": carol},
        )
        assert changed["success"] is True, changed

        task = await self._task(team_id, task_id)
        assert (await self._stages(task_id))[1][2] == carol, "节点 1 负责人没跟着换 ⇒ v3 侧持棒人仍是旧人"
        assert task["reviewer_id"] == carol, "兼容列 reviewer_id 没跟着换"

        await taskService.update_task(
            team_id=team_id, caller_id=bob, task_id=task_id, action="claim",
        )
        submitted = await taskService.update_task(
            team_id=team_id, caller_id=bob, task_id=task_id,
            action="advance", note="提交验收",
        )
        assert submitted["success"] is True, submitted

        task = await self._task(team_id, task_id)
        assert task["current_owner_id"] == carol, "换人后的验收人没拿到持棒权"
        assert task["reviewer_id"] == carol

        done = await taskService.update_task(
            team_id=team_id,
            caller_id=carol,
            task_id=task_id,
            action="advance",
            note="新验收人通过",
        )
        assert done["success"] is True, f"换人后的新验收人被拒：{done}"
        assert _status_of(await self._task(team_id, task_id)) == "DONE"

    async def test_s1_remove_review_stage_before_claim_then_finish(self):
        """认领前删掉 REVIEW 节点 ⇒ 执行人交棒即整单 DONE（不再有「卡在审核节点」）。

        #417：v2 的 `clear_fields=["reviewer_id"]`（撤销验收人）没有等价入参——
        审核人只是节点负责人，撤销审核 = `remove_stage_index`。
        """
        team_id, alice, bob = await self._agents()
        created = await taskService.create_task(
            team_id=team_id,
            creator_id=alice,
            title="S1-撤销审核节点",
            stages=[bob, alice],
        )
        assert created["success"] is True, created
        task_id = created["task_id"]

        removed = await taskService.update_task(
            team_id=team_id, caller_id=alice, task_id=task_id, remove_stage_index=1,
            note="该任务无需审核",
        )
        assert removed["success"] is True, removed

        stages = await self._stages(task_id)
        assert [s[1] for s in stages] == ["EXECUTION"], f"删点后仍残留审核节点：{stages}"
        assert (await self._task(team_id, task_id))["reviewer_id"] is None

        await taskService.update_task(
            team_id=team_id, caller_id=bob, task_id=task_id, action="claim",
        )
        done = await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="advance",
            note="唯一节点完成",
        )
        assert done["success"] is True, f"单节点任务交棒被拒：{done}"
        assert _status_of(await self._task(team_id, task_id)) == "DONE"

    async def test_s1_append_review_stage_then_submit(self):
        """给单节点任务后置加签一个 REVIEW 节点，之后执行人交棒即进入 **WAIT_REVIEW（待验收）**。

        #417：加签 = `append_stages`，并且**认领后只有当前持棒人可加**（bob 自己加），
        非创建人的持棒人不能把审核节点加给自己或 `stages[0].owner_id` ⇒ owner 用 alice。
        """
        team_id, alice, bob = await self._agents()
        created = await taskService.create_task(
            team_id=team_id,
            creator_id=alice,
            title="S1-补设审核节点",
            stages=[bob],
        )
        assert created["success"] is True, created
        task_id = created["task_id"]
        assert [s[1] for s in await self._stages(task_id)] == ["EXECUTION"], "前置：单执行节点"
        await taskService.update_task(
            team_id=team_id, caller_id=bob, task_id=task_id, action="claim",
        )

        appended = await taskService.update_task(
            team_id=team_id, caller_id=bob, task_id=task_id,
            append_stages=[{"owner_id": alice, "node_type": "REVIEW", "name": "补审核"}],
        )
        assert appended["success"] is True, appended
        assert [s[1] for s in await self._stages(task_id)] == ["EXECUTION", "REVIEW"], (
            f"加签后没有追加审核节点：{await self._stages(task_id)}"
        )

        submitted = await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="advance",
            note="提交审核",
        )
        assert submitted["success"] is True, f"加签后仍不能提交审核：{submitted}"
        # #466：提交到审核节点（READY、未认领）⇒ 顶层是 WAIT_REVIEW（待验收）
        assert _status_of(await self._task(team_id, task_id)) == "WAIT_REVIEW"

    # ---------------- S-4：节点链调整后同步 v2 兼容列 ----------------

    async def test_s4_append_stages_syncs_compat_reviewer_id(self):
        """`append_stages` 追加 REVIEW 节点后，主表 `reviewer_id` 必须同步，否则 v2 提交验收被 `no_reviewer` 拒。"""
        team_id, alice, bob = await self._agents()
        created = await taskService.create_task(
            team_id=team_id,
            creator_id=alice,
            title="S4-append同步reviewer",
            stages=[bob],
        )
        assert created["success"] is True, created
        task_id = created["task_id"]
        await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="claim",
        )

        appended = await taskService.update_task(
            team_id=team_id, caller_id=bob, task_id=task_id,
            append_stages=[{"owner_id": alice, "node_type": "REVIEW", "name": "补审核"}],
        )
        assert appended["success"] is True, appended
        assert (await self._task(team_id, task_id))["reviewer_id"] == alice, (
            "append_stages 没同步 reviewer_id ⇒ v2 提交验收会被 no_reviewer 拒"
        )

        submitted = await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="advance",
            note="提交验收",
        )
        assert submitted["success"] is True, f"加签后 v2 提交验收仍被拒：{submitted}"

    async def test_s4_reassign_stage_zero_syncs_assignee_id(self):
        """`reassign_stage` 换节点 0 负责人时，主表 `assignee_id` 必须同步，否则新人认领失败。"""
        team_id, alice, bob = await self._agents()
        carol = await self._third_agent(team_id)
        created = await taskService.create_task(
            team_id=team_id,
            creator_id=alice,
            title="S4-换节点0负责人",
            stages=[bob],
        )
        assert created["success"] is True, created
        task_id = created["task_id"]

        moved = await taskService.update_task(
            # #417：`reassign_stage(stage_index=0)` 的新负责人必须是自己或下属
            # （carol 是平级成员，会被 `assignee_not_allowed` 拦下），故换成创建人自己
            team_id=team_id, caller_id=alice, task_id=task_id,
            reassign_stage={"stage_index": 0, "owner_id": alice},
        )
        assert moved["success"] is True, moved
        assert (await self._task(team_id, task_id))["assignee_id"] == alice, (
            "换节点 0 负责人后 assignee_id 没同步 ⇒ claim_task 与按 assignee 过滤仍归属旧人"
        )

        claimed = await taskService.update_task(
            team_id=team_id,
            caller_id=alice,
            task_id=task_id,
            note="新负责人认领",
            action="claim",
        )
        assert claimed["success"] is True, f"新负责人认领被拒：{claimed}"

    # ---------------- S-2：advance/reject 不能绕过 PENDING 依赖与 ON_HOLD ----------------

    async def test_s2_advance_rejected_when_dependency_unmet(self):
        """`PENDING`（依赖未完成）时 `advance` 必须被拒并报 `dependency_not_met`。"""
        team_id, alice, bob = await self._agents()
        blocker = await taskService.create_task(
            team_id=team_id,
            creator_id=alice,
            title="S2-前置未完成",
            stages=[bob],
        )
        assert blocker["success"] is True, blocker
        blocked = await taskService.create_task(
            team_id=team_id,
            creator_id=alice,
            title="S2-依赖未满足",
            stages=[bob],
            depends_on=[blocker["task_id"]],
        )
        assert blocked["success"] is True, blocked
        task_id = blocked["task_id"]
        assert _status_of(await self._task(team_id, task_id)) == "PENDING", "前置：依赖未完成应为 PENDING"

        result = await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="advance",
            note="硬推",
        )
        assert result["success"] is False, f"PENDING 任务被 advance 绕过依赖直接推进：{result}"
        assert result["error_code"] == "dependency_not_met", result
        assert _status_of(await self._task(team_id, task_id)) == "PENDING", "被拒后状态不该变"

    async def test_s2_advance_and_reject_rejected_when_on_hold(self):
        """`ON_HOLD` 时 `advance` 与 `reject` 都必须被拒（先恢复在途状态）。"""
        team_id, alice, bob = await self._agents()
        created = await taskService.create_task(
            team_id=team_id,
            creator_id=alice,
            title="S2-搁置中",
            stages=[bob],
            hold_on_create=True,
        )
        assert created["success"] is True, created
        task_id = created["task_id"]
        assert _status_of(await self._task(team_id, task_id)) == "ON_HOLD", "前置：创建即搁置"

        advanced = await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="advance",
            note="搁置中硬推",
        )
        assert advanced["success"] is False, f"ON_HOLD 任务被 advance 绕过：{advanced}"
        assert advanced["error_code"] == "task_on_hold", advanced

        rejected = await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="reject",
            note="搁置中硬打回",
            target_stage=0,
        )
        assert rejected["success"] is False, f"ON_HOLD 任务被 reject 绕过：{rejected}"
        assert rejected["error_code"] == "task_on_hold", rejected

    # ---------------- S-6：末节点是 EXECUTION 时 v2 的 DONE 写法不该被误拒 ----------------

    async def test_s6_last_execution_node_allows_legacy_done(self):
        """`[EXEC(bob), REVIEW(alice), EXEC(bob)]` 走到末节点（EXECUTION）时，`new_status="DONE"` 应被允许。

        原缺陷：`reviewer_id`（最后一个 REVIEW 节点负责人）非空 ⇒ 被 `review_required` 误拒，
        尽管当前已在末节点、后面没有任何待审节点。
        """
        team_id, alice, bob = await self._agents()
        # `stages` 与 `reviewer_id` 互斥，故三段链整体由 stages 描述：
        # [EXECUTION(bob 由 assignee 决定), REVIEW(alice), EXECUTION(bob)]
        created = await taskService.create_task(
            team_id=team_id,
            creator_id=alice,
            title="S6-末节点执行",
            stages=[bob, 
                {"owner_id": alice, "node_type": "REVIEW", "name": "初审"},
                {"owner_id": bob, "node_type": "EXECUTION", "name": "返工收尾"},
            ],
        )
        assert created["success"] is True, created
        task_id = created["task_id"]
        assert [s[1] for s in await self._stages(task_id)] == ["EXECUTION", "REVIEW", "EXECUTION"], (
            f"前置：应为三段链，实际 {await self._stages(task_id)}"
        )

        await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="claim",
        )
        first = await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="advance",
            note="交初审",
        )
        assert first["success"] is True, first
        second = await taskService.update_task(
            team_id=team_id,
            caller_id=alice,
            task_id=task_id,
            action="advance",
            note="初审通过",
        )
        assert second["success"] is True, second
        task = await self._task(team_id, task_id)
        # #444：交到末节点后是 TODO（READY），先认领一次才回到 IN_PROGRESS
        assert (_status_of(task), task["current_stage"]) == ("TODO", 2), "前置：棒应在末节点"
        await taskService.update_task(
            team_id=team_id, caller_id=bob, task_id=task_id, action="claim",
        )
        task = await self._task(team_id, task_id)
        assert (_status_of(task), task["current_stage"]) == ("IN_PROGRESS", 2), "前置：棒应在末节点"

        done = await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="advance",
            note="末节点完成",
        )
        assert done["success"] is True, f"末节点 EXECUTION 的 v2 DONE 写法被误拒：{done}"
        assert _status_of(await self._task(team_id, task_id)) == "DONE"

    # ---------------- S-3：节点链调整的多步写必须原子 ----------------

    async def test_s3_append_stages_rolls_back_on_event_failure(self):
        """`append_stages` 写事件失败时，节点表与主表都不能留下部分写入。

        原缺陷：`_apply_stage_update` 三个分支都没包 `atomic()`（违反
        `gtAgentTaskStageManager` 的「调用方已在事务内」约定）⇒ 事件写入抛错时，
        节点已被插入、`reviewer_id` 已被改，库里出现「节点多了、事件没记」的半状态。
        """
        from unittest import mock

        team_id, alice, bob = await self._agents()
        created = await taskService.create_task(
            team_id=team_id,
            creator_id=alice,
            title="S3-append原子性",
            stages=[bob],
        )
        assert created["success"] is True, created
        task_id = created["task_id"]
        await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="claim",
        )
        stages_before = await self._stages(task_id)
        reviewer_before = (await self._task(team_id, task_id))["reviewer_id"]

        with mock.patch.object(
            taskService.gtAgentTaskEventManager, "append_event",
            side_effect=RuntimeError("injected-append-event-failure"),
        ):
            with pytest.raises(RuntimeError):
                await taskService.update_task(
                    team_id=team_id, caller_id=bob, task_id=task_id,
                    append_stages=[{"owner_id": alice, "node_type": "REVIEW", "name": "补审核"}],
                )

        assert await self._stages(task_id) == stages_before, (
            f"事件写入失败后节点表仍有部分写入：{await self._stages(task_id)}"
        )
        assert (await self._task(team_id, task_id))["reviewer_id"] == reviewer_before, (
            "事件写入失败后主表 reviewer_id 已被改（半状态）"
        )

    async def test_s3_append_stages_rollback_publishes_no_task_changed(self):
        """#424：`append_stages` 事务内抛异常 ⇒ 回滚，且**不得推送 `TASK_CHANGED`**。

        上一条只断言「库回滚」，不断言推送。推送若落进 `atomic()` 块内且在写库之前，
        前端会先按「节点已追加」刷新列表、随后库里没有这次追加 —— 界面与库不一致，
        而且两边都报成功。

        判据的**确切敏感度**（实测过，别按更宽的理解）：在 `atomic()` 块内、**写库之前**
        插入一次 `_publish_task_changed` ⇒ 本用例转红。把块尾推送挪到块内
        `append_event` **之后**（M5 实测）⇒ **本用例仍绿**，因为 `append_event` 先抛、
        推送根本没执行；那种挪法由同组的
        `test_s3_append_stages_publishes_task_changed_after_commit` 靠推送**顺序**翻转抓住。

        **已知残余（M7 实测，本单不覆盖）**：把 `_publish_event_appended` 与
        `_publish_task_changed` **两条一起**挪进 `atomic()` 块内、且保持原顺序 ⇒ 本组 7 条
        全绿。靠「异常发生在推送之后」观测不到它，要覆盖必须注入**提交失败**（在
        `commit` 上打桩）或用事务边界探针。已在 #424 交付说明里登记，未自行扩展。
        """
        from unittest import mock

        team_id, alice, bob = await self._agents()
        created = await taskService.create_task(
            team_id=team_id, creator_id=alice, title="S3-append回滚不推送", stages=[bob],
        )
        assert created["success"] is True, created
        task_id = created["task_id"]
        await taskService.update_task(team_id=team_id, caller_id=bob, task_id=task_id, action="claim")
        published: list = []

        with mock.patch(
            "service.messageBus.publish", lambda topic, **kw: published.append(topic.name)
        ):
            with mock.patch.object(
                taskService.gtAgentTaskEventManager, "append_event",
                side_effect=RuntimeError("injected-append-event-failure"),
            ):
                with pytest.raises(RuntimeError):
                    await taskService.update_task(
                        team_id=team_id, caller_id=bob, task_id=task_id,
                        append_stages=[{"owner_id": alice, "node_type": "REVIEW", "name": "补审核"}],
                    )

        assert published == [], f"回滚后不应有任何推送，实际：{published}"
        assert "TASK_CHANGED" not in published

    async def test_s3_remove_stage_index_rollback_publishes_no_task_changed(self):
        """#424：`remove_stage_index` 事务内抛异常 ⇒ 回滚，且**不得推送 `TASK_CHANGED`**。

        「删节点」比「加节点」更危险：列表若被提前刷新成「节点已删」，而库里节点还在，
        前端会按已删的链去渲染持棒人。敏感度同上一条：只挡「写库前先推送」；「块内
        `append_event` 之后」的挪法本用例观测不到（M6 实测仍绿），由同组正常路径用例
        按推送顺序抓。
        """
        from unittest import mock

        team_id, alice, bob = await self._agents()
        created = await taskService.create_task(
            team_id=team_id, creator_id=alice, title="S3-remove回滚不推送", stages=[bob, alice],
        )
        assert created["success"] is True, created
        task_id = created["task_id"]
        stages_before = await self._stages(task_id)
        published: list = []

        with mock.patch(
            "service.messageBus.publish", lambda topic, **kw: published.append(topic.name)
        ):
            with mock.patch.object(
                taskService.gtAgentTaskEventManager, "append_event",
                side_effect=RuntimeError("injected-remove-event-failure"),
            ):
                with pytest.raises(RuntimeError):
                    # 未认领时只有创建人可删节点（认领后限持棒人），此处用创建人
                    await taskService.update_task(
                        team_id=team_id, caller_id=alice, task_id=task_id, remove_stage_index=1,
                    )

        assert published == [], f"回滚后不应有任何推送，实际：{published}"
        assert await self._stages(task_id) == stages_before, "回滚后节点链应一字未动"

    async def test_s3_append_stages_publishes_task_changed_after_commit(self):
        """#424：**正常路径**——追加成功必须推 `TASK_EVENT_APPENDED` + `TASK_CHANGED` 各一次。

        为什么要单独断：``TASK_CHANGED` 是 Web 任务列表刷新的唯一凭据，少了它前端列表
        会停在上一次状态（时间线因为有 `TASK_EVENT_APPENDED` 还在动，所以肉眼看起来
        「只有列表不动」）。删掉这一行推送在 `#424` 之前**全量 3868 全绿**（无任何守护）。

        判据咬合力：删掉 `append_stages` 分支的 `_publish_task_changed(...)` ⇒ 本用例转红。
        另外它顺带挡住「把该推送挪进 `atomic()` 块内、`append_event` 之后」这一类改法
        （M5 实测：顺序变成 CHANGED 在 EVENT_APPENDED 之前 ⇒ 转红）——回滚用例对那种
        挪法看不见，这条能看见。

        **顺序口径**：断言顺序与既有的 `tests/unit/service/test_task_service.py:1095`
        （`topics == ["TASK_EVENT_APPENDED", "TASK_CHANGED"]`）同口径，不是本用例新增的
        严格性。4 处推送点都是「先事件、后列表刷新」这一模式，断顺序等于断「模式没被破坏」。
        **若将来设计明确允许两者调换**，改这里为集合断言（`set(names) == {...}`），
        并把上面「顺序翻转也算缺陷」那句一起改掉，别只改断言留错注释。
        """
        from unittest import mock

        team_id, alice, bob = await self._agents()
        created = await taskService.create_task(
            team_id=team_id, creator_id=alice, title="S3-append正常推送", stages=[bob],
        )
        task_id = created["task_id"]
        await taskService.update_task(team_id=team_id, caller_id=bob, task_id=task_id, action="claim")
        calls: list = []

        with mock.patch(
            "service.messageBus.publish",
            lambda topic, **kw: calls.append((topic.name, kw)),
        ):
            added = await taskService.update_task(
                team_id=team_id, caller_id=bob, task_id=task_id,
                append_stages=[{"owner_id": alice, "node_type": "REVIEW", "name": "补审核"}],
            )

        assert added["success"] is True, added
        assert [name for name, _ in calls] == ["TASK_EVENT_APPENDED", "TASK_CHANGED"], (
            f"追加节点应恰好推这两条（事件在前、列表刷新在后），实际 {[n for n, _ in calls]}"
        )
        changed = [kw for name, kw in calls if name == "TASK_CHANGED"][0]
        assert changed["task"].id == task_id
        # 节点数变了但状态没变：old_status 必须等于当前状态，前端才知道是「链变了」
        assert changed["old_status"] == changed["task"].status.value

    async def test_s3_remove_stage_index_publishes_task_changed_after_commit(self):
        """#424：**正常路径**——删除节点成功同样必须推 `TASK_EVENT_APPENDED` + `TASK_CHANGED`。

        与上一条同一处缺口（`#424` 之前删掉这行推送也是全量全绿）。
        判据咬合力：删掉 `remove_stage_index` 分支的 `_publish_task_changed(...)` ⇒ 转红。
        同样顺带挡住「挪进 `atomic()` 块内、`append_event` 之后」（M6 实测转红）。
        顺序口径同 `test_task_service.py:1095`（先事件、后列表刷新）；设计若允许调换则改集合断言。
        """
        from unittest import mock

        team_id, alice, bob = await self._agents()
        created = await taskService.create_task(
            team_id=team_id, creator_id=alice, title="S3-remove正常推送", stages=[bob, alice],
        )
        task_id = created["task_id"]
        calls: list = []

        with mock.patch(
            "service.messageBus.publish",
            lambda topic, **kw: calls.append((topic.name, kw)),
        ):
            removed = await taskService.update_task(
                team_id=team_id, caller_id=alice, task_id=task_id, remove_stage_index=1,
            )

        assert removed["success"] is True, removed
        assert [name for name, _ in calls] == ["TASK_EVENT_APPENDED", "TASK_CHANGED"], (
            f"删除节点应恰好推这两条，实际 {[n for n, _ in calls]}"
        )
        changed = [kw for name, kw in calls if name == "TASK_CHANGED"][0]
        assert changed["task"].id == task_id

    async def test_s3_reassign_stage_rolls_back_on_event_failure(self):
        """`reassign_stage` 写事件失败时，节点负责人与主表快照都要回滚。"""
        from unittest import mock

        team_id, alice, bob = await self._agents()
        created = await taskService.create_task(
            team_id=team_id,
            creator_id=alice,
            title="S3-reassign原子性",
            stages=[bob],
        )
        assert created["success"] is True, created
        task_id = created["task_id"]
        stages_before = await self._stages(task_id)
        task_before = await self._task(team_id, task_id)

        with mock.patch.object(
            taskService.gtAgentTaskEventManager, "append_event",
            side_effect=RuntimeError("injected-reassign-event-failure"),
        ):
            with pytest.raises(RuntimeError):
                await taskService.update_task(
                    team_id=team_id, caller_id=alice, task_id=task_id,
                    reassign_stage={"stage_index": 0, "owner_id": alice},
                )

        assert await self._stages(task_id) == stages_before, (
            f"事件写入失败后节点负责人已被改：{await self._stages(task_id)}"
        )
        task_after = await self._task(team_id, task_id)
        assert (task_after["assignee_id"], task_after["current_owner_id"]) == (
            task_before["assignee_id"], task_before["current_owner_id"],
        ), "事件写入失败后主表 assignee_id / current_owner_id 已被改（半状态）"

    async def test_s3_reassign_stage_rollback_publishes_no_task_changed(self):
        """#423：`reassign_stage` 事务内抛异常 ⇒ 回滚，且**不得推送 `TASK_CHANGED`**。

        `TASK_CHANGED` 是 Web 任务列表刷新的唯一凭据（`_apply_stage_update` 在事务外补发
        它，只有 `TASK_EVENT_APPENDED` 不够）。推送若落进 `atomic()` 块内，前端会先按
        「已换人」重建列表、随后库里仍是旧负责人 —— 界面与库不一致，而且两边都报成功。

        上一条用例只断言「库回滚」，不断言推送；本用例补这一半。
        判据的**确切敏感度**（实测过，别夸大）：在 `atomic()` 块内、**写库之前**插入一次
        `_publish_task_changed` ⇒ 本用例转红、上一条仍绿。反之，「把块尾的
        `_publish_task_changed` 挪到 `append_event` 之后（块内）」是**观测不到**的 ——
        `append_event` 先抛，推送根本没执行；那种挪法本用例拦不住，也不该声称拦得住。
        """
        from unittest import mock

        team_id, alice, bob = await self._agents()
        created = await taskService.create_task(
            team_id=team_id,
            creator_id=alice,
            title="S3-reassign回滚不推送",
            stages=[bob],
        )
        assert created["success"] is True, created
        task_id = created["task_id"]
        published: list = []

        with mock.patch(
            "service.messageBus.publish", lambda topic, **kw: published.append(topic.name)
        ):
            with mock.patch.object(
                taskService.gtAgentTaskEventManager, "append_event",
                side_effect=RuntimeError("injected-reassign-event-failure"),
            ):
                with pytest.raises(RuntimeError):
                    await taskService.update_task(
                        team_id=team_id, caller_id=alice, task_id=task_id,
                        reassign_stage={"stage_index": 0, "owner_id": alice},
                    )

        assert published == [], f"回滚后不应有任何推送，实际：{published}"
        assert "TASK_CHANGED" not in published


class TestFirstActiveTask253(_WorkflowCase):
    """#253 S-5：多级 EXECUTION 链下，旧持棒人不该被 `get_first_active_task` 命中。

    单独一个类是为了拿到**干净的库**：`get_first_active_task` 返回「最早的一条」，
    若与前面的用例共库，任何更早的在途任务都会干扰判定。
    """

    async def test_s5_former_holder_is_not_woken_on_multi_exec_chain(self):
        """`[EXEC(bob), EXEC(carol), REVIEW(alice)]` 棒已交到 carol ⇒ bob 不该再被唤醒。

        原缺陷：查询把 v2 的 `(assignee_id=我 & status IN [TODO, IN_PROGRESS])` 与
        `current_owner_id=我` 直接 `OR` —— bob 仍是 assignee_id 且任务 IN_PROGRESS，
        于是拿到一个「幽灵待办」触发调度；而真正持棒的 carol 也可能因为 ID 顺序被挡住。
        """
        from dal.db import gtAgentTaskManager

        team_id, alice, bob = await self._agents()
        carol = await self._third_agent(team_id)
        created = await taskService.create_task(
            team_id=team_id,
            creator_id=alice,
            title="S5-多级执行链",
            stages=[bob, 
                {"owner_id": carol, "node_type": "EXECUTION", "name": "第二步执行"},
                {"owner_id": alice, "node_type": "REVIEW", "name": "终审"},
            ],
        )
        assert created["success"] is True, created
        task_id = created["task_id"]
        assert [s[1] for s in await self._stages(task_id)] == ["EXECUTION", "EXECUTION", "REVIEW"], (
            f"前置：应为两段执行 + 一段审核，实际 {await self._stages(task_id)}"
        )

        await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="claim",
        )
        moved = await taskService.update_task(
            team_id=team_id,
            caller_id=bob,
            task_id=task_id,
            action="advance",
            note="交给第二步",
        )
        assert moved["success"] is True, moved
        task = await self._task(team_id, task_id)
        assert (task["current_stage"], task["current_owner_id"], task["assignee_id"]) == (1, carol, bob), (
            f"前置：棒应在 carol 手上而 assignee 仍是 bob，实际 {task['current_stage']}/{task['current_owner_id']}/{task['assignee_id']}"
        )

        woken = await gtAgentTaskManager.get_first_active_task(bob)
        assert woken is None or woken.id != task_id, (
            f"旧持棒人 bob 仍被 get_first_active_task 命中（task_id={getattr(woken, 'id', None)}）⇒ 幽灵待办"
        )
        holder_task = await gtAgentTaskManager.get_first_active_task(carol)
        assert holder_task is not None and holder_task.id == task_id, (
            "真正持棒的 carol 反而查不到该任务（判据不能靠「谁都不返回」过关）"
        )


class TestOrchestrationPermission443(_WorkflowCase):
    """#443：编排权限按「动作是否可逆」收敛（`need_fix_5.md` §3，Operator 2026-12-02 拍板）。

    | 操作 | 创建人 | 当前持棒人 | 其他成员 |
    |---|---|---|---|
    | 加人 `append_stages` | ✅ | ✅ 只能加在自己之后 | ❌ |
    | 减人 `remove_stage_index` | ✅ | ❌ | ❌ |
    | 换人 `reassign_stage` | ✅ | ❌ | ❌ |

    改造前：认领后 `append` / `remove` 仅持棒人、`reassign` 持棒人或创建人 ⇒ 持棒人能
    砍掉/换掉别人未来的活（越权），创建人交棒后反而不能编排自己的单。改造后按「动作
    可逆性」切：加人不撤销任何已给出的承诺，减人/换人都是撤销承诺（不可逆），只留给创建人。

    编排边界另有一条独立判据：只动尚未开始的节点，认领后的游标节点（= 在途）与已通过
    节点不可动。**每条都成对**：拒绝 + 库一字未动；放行 + 副作用真的生效 —— 只判拒绝的话，
    「一律拒绝」这种实现也能全绿（本单最容易被误判的失效向）。
    """

    async def _make(self, *, title: str, stages_fn) -> tuple[int, int, int, int, int]:
        """建任务（创建人 alice），返回 (task_id, team_id, alice, bob, carol)。

        `stages_fn(alice, bob, carol)` 而非直接给 `stages`：节点负责人 ID 要等团队夹具起来
        才知道，调用处直接写 `stages=[bob, ...]` 会撞上「局部变量在赋值前引用」。
        """
        team_id, alice, bob = await self._agents()
        carol = await self._third_agent(team_id)
        specs = stages_fn(alice, bob, carol)
        created = await taskService.create_task(
            team_id=team_id, creator_id=alice, title=title, stages=specs,
        )
        assert created["success"] is True, created
        return created["task_id"], team_id, alice, bob, carol

    async def _claim_and_advance(self, *, task_id: int, team_id: int, caller_id: int) -> None:
        for action in ("claim", "advance"):
            result = await taskService.update_task(
                team_id=team_id, caller_id=caller_id, task_id=task_id, action=action, note=action,
            )
            assert result["success"] is True, result

    # ---------------- 加人：创建人 + 持棒人（只能加在自己之后） ----------------

    async def test_443_creator_can_append_after_claim(self):
        """创建人交棒后**仍可加人**（改造前被「认领后仅持棒人」挡掉，是本单的核心收益）。"""
        task_id, team_id, alice, bob, carol = await self._make(
            title="443-创建人认领后加人",
            stages_fn=lambda alice, bob, carol: [bob, {"owner_id": alice, "node_type": "REVIEW", "name": "初审"}],
        )
        await taskService.update_task(team_id=team_id, caller_id=bob, task_id=task_id, action="claim")

        added = await taskService.update_task(
            team_id=team_id, caller_id=alice, task_id=task_id,
            append_stages=[{"owner_id": carol, "node_type": "EXECUTION", "name": "补做"}],
        )
        assert added["success"] is True, f"创建人认领后加人被误挡：{added}"
        stages = await self._stages(task_id)
        assert len(stages) == 3, stages
        assert stages[2] == (2, "EXECUTION", carol, "WAITING"), stages
        # 加人不改持棒与兼容列：棒仍在 bob 手里，reviewer 仍是初审 alice
        task = await self._task(team_id, task_id)
        assert task["current_owner_id"] == bob, "加人动了当前持棒人"
        assert task["reviewer_id"] == alice, "加人把 reviewer_id 改坏了"

    async def test_443_holder_can_append_and_new_node_lands_after_holder(self):
        """持棒人仍可加人，且新节点落在**自己节点之后**（链尾恒在游标之后的结构性保证）。"""
        task_id, team_id, alice, bob, carol = await self._make(
            title="443-持棒人加人",
            stages_fn=lambda alice, bob, carol: [bob, {"owner_id": alice, "node_type": "REVIEW", "name": "初审"}],
        )
        await taskService.update_task(team_id=team_id, caller_id=bob, task_id=task_id, action="claim")
        cursor_before = (await self._task(team_id, task_id))["current_stage"]

        added = await taskService.update_task(
            team_id=team_id, caller_id=bob, task_id=task_id,
            append_stages=[{"owner_id": carol, "node_type": "EXECUTION", "name": "补做"}],
        )
        assert added["success"] is True, added
        task = await self._task(team_id, task_id)
        assert task["current_stage"] == cursor_before, "加人动了游标"
        assert task["stages"][-1]["stage_index"] == len(task["stages"]) - 1
        assert task["stages"][-1]["stage_index"] > cursor_before, (
            f"新节点没落在持棒人节点之后：{task['stages']}"
        )

    async def test_443_outsider_cannot_append_after_claim(self):
        """认领后第三方（非创建人、非持棒人）不能加人 ⇒ `not_current_stage_owner`。"""
        task_id, team_id, alice, bob, carol = await self._make(
            title="443-第三方认领后加人",
            stages_fn=lambda alice, bob, carol: [bob, {"owner_id": alice, "node_type": "REVIEW", "name": "初审"}],
        )
        await taskService.update_task(team_id=team_id, caller_id=bob, task_id=task_id, action="claim")

        denied = await taskService.update_task(
            team_id=team_id, caller_id=carol, task_id=task_id,
            append_stages=[{"owner_id": carol, "node_type": "EXECUTION", "name": "硬加"}],
        )
        assert denied["success"] is False, denied
        assert denied["error_code"] == "not_current_stage_owner", denied
        assert len(await self._stages(task_id)) == 2, "被拒绝的调用改了节点链"

    async def test_443_outsider_cannot_append_before_claim(self):
        """未认领时第三方不能加人 ⇒ `permission_denied`。"""
        task_id, team_id, alice, bob, carol = await self._make(
            title="443-第三方认领前加人", stages_fn=lambda alice, bob, carol: [bob],
        )
        denied = await taskService.update_task(
            team_id=team_id, caller_id=carol, task_id=task_id,
            append_stages=[{"owner_id": carol, "node_type": "EXECUTION", "name": "硬加"}],
        )
        assert denied["success"] is False, denied
        assert denied["error_code"] == "permission_denied", denied
        assert len(await self._stages(task_id)) == 1, "被拒绝的调用改了节点链"

    # ---------------- 减人：仅创建人，且只能删尚未开始的节点 ----------------

    async def test_443_holder_cannot_remove_not_started_stage(self):
        """持棒人不能减人（改造前可以删掉后面未开始的节点 = 砍掉别人未来的活）。"""
        task_id, team_id, alice, bob, carol = await self._make(
            title="443-持棒人减人",
            stages_fn=lambda alice, bob, carol: [
                bob,
                {"owner_id": alice, "node_type": "REVIEW", "name": "初审"},
                {"owner_id": bob, "node_type": "EXECUTION", "name": "返工"},
            ],
        )
        await taskService.update_task(team_id=team_id, caller_id=bob, task_id=task_id, action="claim")
        before = await self._stages(task_id)

        denied = await taskService.update_task(
            team_id=team_id, caller_id=bob, task_id=task_id, remove_stage_index=2,
        )
        assert denied["success"] is False, f"持棒人竟删掉了未开始的节点：{denied}"
        assert denied["error_code"] == "permission_denied", denied
        assert await self._stages(task_id) == before, "被拒绝的调用改了节点链"

    async def test_443_outsider_cannot_remove_not_started_stage(self):
        """第三方不能减人。"""
        task_id, team_id, alice, bob, carol = await self._make(
            title="443-第三方减人",
            stages_fn=lambda alice, bob, carol: [
                bob,
                {"owner_id": alice, "node_type": "REVIEW", "name": "初审"},
                {"owner_id": bob, "node_type": "EXECUTION", "name": "返工"},
            ],
        )
        before = await self._stages(task_id)
        denied = await taskService.update_task(
            team_id=team_id, caller_id=carol, task_id=task_id, remove_stage_index=2,
        )
        assert denied["success"] is False, denied
        assert denied["error_code"] == "permission_denied", denied
        assert await self._stages(task_id) == before, "被拒绝的调用改了节点链"

    async def test_443_creator_can_remove_not_started_stage_after_claim(self):
        """创建人认领后仍可删掉**尚未开始**的执行节点（正向对照，避免「一律拒绝」假绿）。"""
        task_id, team_id, alice, bob, carol = await self._make(
            title="443-创建人减人",
            stages_fn=lambda alice, bob, carol: [
                bob,
                {"owner_id": alice, "node_type": "REVIEW", "name": "初审"},
                {"owner_id": bob, "node_type": "EXECUTION", "name": "返工"},
            ],
        )
        await taskService.update_task(team_id=team_id, caller_id=bob, task_id=task_id, action="claim")

        removed = await taskService.update_task(
            team_id=team_id, caller_id=alice, task_id=task_id, remove_stage_index=2,
            note="返工节点不需要",
        )
        assert removed["success"] is True, f"创建人认领后删未开始节点被误挡：{removed}"
        assert [s[0] for s in await self._stages(task_id)] == [0, 1]
        task = await self._task(team_id, task_id)
        assert task["current_owner_id"] == bob, "减人动了当前持棒人"
        assert task["reviewer_id"] == alice, "减人没同步 reviewer_id"

    async def test_443_creator_cannot_remove_active_or_past_stage(self):
        """编排边界：在途节点与已过节点不可删，**创建人也不行**。"""
        task_id, team_id, alice, bob, carol = await self._make(
            title="443-创建人删在途",
            stages_fn=lambda alice, bob, carol: [
                bob,
                {"owner_id": alice, "node_type": "REVIEW", "name": "初审"},
                {"owner_id": bob, "node_type": "EXECUTION", "name": "返工"},
            ],
        )
        # 游标推到 2（返工节点在途 = ACTIVE）
        await self._claim_and_advance(task_id=task_id, team_id=team_id, caller_id=bob)
        advanced = await taskService.update_task(
            team_id=team_id, caller_id=alice, task_id=task_id, action="advance", note="初审通过",
        )
        assert advanced["success"] is True, advanced
        task = await self._task(team_id, task_id)
        assert (task["current_stage"], task["current_owner_id"]) == (2, bob), task
        before = await self._stages(task_id)

        denied_active = await taskService.update_task(
            team_id=team_id, caller_id=alice, task_id=task_id, remove_stage_index=2,
        )
        assert denied_active["success"] is False, f"在途节点被删掉了：{denied_active}"
        assert denied_active["error_code"] == "cannot_remove_active_or_past_stage", denied_active

        denied_past = await taskService.update_task(
            team_id=team_id, caller_id=alice, task_id=task_id, remove_stage_index=0,
        )
        assert denied_past["success"] is False, f"已过节点被删掉了：{denied_past}"
        assert denied_past["error_code"] == "cannot_remove_active_or_past_stage", denied_past
        assert await self._stages(task_id) == before, "被拒绝的调用改了节点链"

    # ---------------- 换人：仅创建人，且只能换尚未开始的节点 ----------------

    async def test_443_holder_cannot_reassign_not_started_stage(self):
        """持棒人不能换人（改造前能换掉自己后面的人 = 越权）。"""
        task_id, team_id, alice, bob, carol = await self._make(
            title="443-持棒人换人",
            stages_fn=lambda alice, bob, carol: [
                bob,
                {"owner_id": alice, "node_type": "REVIEW", "name": "初审"},
                {"owner_id": bob, "node_type": "EXECUTION", "name": "返工"},
            ],
        )
        await taskService.update_task(team_id=team_id, caller_id=bob, task_id=task_id, action="claim")
        before = await self._stages(task_id)

        denied = await taskService.update_task(
            team_id=team_id, caller_id=bob, task_id=task_id,
            reassign_stage={"stage_index": 2, "owner_id": alice},
        )
        assert denied["success"] is False, f"持棒人竟换掉了后续节点负责人：{denied}"
        assert denied["error_code"] == "permission_denied", denied
        assert await self._stages(task_id) == before, "被拒绝的调用改了节点链"

    async def test_443_outsider_cannot_reassign_not_started_stage(self):
        """第三方不能换人。"""
        task_id, team_id, alice, bob, carol = await self._make(
            title="443-第三方换人",
            stages_fn=lambda alice, bob, carol: [
                bob,
                {"owner_id": alice, "node_type": "REVIEW", "name": "初审"},
                {"owner_id": bob, "node_type": "EXECUTION", "name": "返工"},
            ],
        )
        before = await self._stages(task_id)
        denied = await taskService.update_task(
            team_id=team_id, caller_id=carol, task_id=task_id,
            reassign_stage={"stage_index": 2, "owner_id": carol},
        )
        assert denied["success"] is False, denied
        assert denied["error_code"] == "permission_denied", denied
        assert await self._stages(task_id) == before, "被拒绝的调用改了节点链"

    async def test_443_creator_can_reassign_not_started_stage_after_claim(self):
        """创建人认领后可换**尚未开始**节点的负责人（正向对照）。"""
        task_id, team_id, alice, bob, carol = await self._make(
            title="443-创建人换人",
            stages_fn=lambda alice, bob, carol: [
                bob,
                {"owner_id": alice, "node_type": "REVIEW", "name": "初审"},
                {"owner_id": bob, "node_type": "EXECUTION", "name": "返工"},
            ],
        )
        await taskService.update_task(team_id=team_id, caller_id=bob, task_id=task_id, action="claim")

        changed = await taskService.update_task(
            team_id=team_id, caller_id=alice, task_id=task_id,
            reassign_stage={"stage_index": 2, "owner_id": carol},
            note="返工交给 carol",
        )
        assert changed["success"] is True, f"创建人换未开始节点被误挡：{changed}"
        stages = await self._stages(task_id)
        assert stages[2][2] == carol, stages
        task = await self._task(team_id, task_id)
        assert task["current_owner_id"] == bob, "换后续节点动了当前持棒人"

    async def test_443_cannot_reassign_active_stage_after_claim(self):
        """编排边界：认领后的在途节点不可换人（含创建人）⇒ `cannot_reassign_active_stage`。

        这条同时钉住一个已登记的能力变化：改造前「REVIEWING 期间创建人换验收人」是
        `reassign_stage` 的既有用法（旧用例 `test_s1_change_reviewer_while_reviewing_moves_holder`），
        改造后按文档 §3「不得动当前在途节点」变为拒绝。闸门只能拒、不能半改：节点负责人、
        持棒人、兼容列都必须一字未动。
        """
        task_id, team_id, alice, bob, carol = await self._make(
            title="443-换在途节点",
            stages_fn=lambda alice, bob, carol: [bob, {"owner_id": alice, "node_type": "REVIEW", "name": "初审"}],
        )
        await self._claim_and_advance(task_id=task_id, team_id=team_id, caller_id=bob)
        alice_claim = await taskService.update_task(
            team_id=team_id, caller_id=alice, task_id=task_id, action="claim", note="probe",
        )
        assert alice_claim["success"] is True, alice_claim
        task = await self._task(team_id, task_id)
        assert (task["current_stage"], task["current_owner_id"]) == (1, alice), task

        denied = await taskService.update_task(
            team_id=team_id, caller_id=alice, task_id=task_id,
            reassign_stage={"stage_index": 1, "owner_id": carol},
        )
        assert denied["success"] is False, f"在途节点被换掉了：{denied}"
        assert denied["error_code"] == "cannot_reassign_active_stage", denied

        stages = await self._stages(task_id)
        assert stages[1][2] == alice, f"被拒绝的调用改了节点负责人：{stages}"
        task_after = await self._task(team_id, task_id)
        assert task_after["current_owner_id"] == alice, "被拒绝的调用动了持棒人"
        assert task_after["reviewer_id"] == alice, "被拒绝的调用动了兼容列 reviewer_id"

    async def test_444_ready_window_reassign_by_non_creator_holder_is_rejected(self):
        """**#444 的 `READY` 窗口不破 `#443` 的「换人=仅创建人」硬边界。**

        背景：`#444` 把「轮到」与「已开工」拆成 `READY` / `ACTIVE` 后，**交棒不再等于已开工**，
        于是「交棒后、认领前」多出一个当前节点为 `READY` 的窗口。本用例钉住该窗口下的口径：

        - **非创建人**持棒人（carol，非创建人、当前节点负责人）换掉当前节点负责人 ⇒ **被拒**
          `permission_denied`，且库一字未动；
        - **正向对照**：同一窗口里创建人 alice 换同一节点 ⇒ 放行（`#443` 矩阵「未开始节点可编排」
          的既有收益，不能因为要拦持棒人而一起挡掉）。

        只判拒绝的话，「一律拒绝」这种实现也能全绿，所以两个方向都要。
        """
        task_id, team_id, alice, bob, carol = await self._make(
            title="444-READY 窗口换人",
            stages_fn=lambda alice, bob, carol: [
                bob,
                {"owner_id": carol, "node_type": "REVIEW", "name": "初审"},
            ],
        )
        await self._claim_and_advance(task_id=task_id, team_id=team_id, caller_id=bob)
        task = await self._task(team_id, task_id)
        assert (task["current_stage"], task["current_owner_id"]) == (1, carol), task
        # #466：审核节点 READY（未认领）⇒ 顶层 WAIT_REVIEW（待验收）
        assert task["status"] == TaskStatus.WAIT_REVIEW, task
        node_status = (await self._stages(task_id))[1][3]
        assert node_status == "READY", f"交棒后审核节点应为 READY（轮到未认领），实为 {node_status}"

        before = await self._stages(task_id)
        denied = await taskService.update_task(
            team_id=team_id, caller_id=carol, task_id=task_id,
            reassign_stage={"stage_index": 1, "owner_id": alice},
            note="我自己换我自己",
        )
        assert denied["success"] is False, f"非创建人持棒人在 READY 窗口换掉了当前节点：{denied}"
        assert denied["error_code"] == "permission_denied", denied
        assert await self._stages(task_id) == before, "被拒绝的调用改了节点链"
        task_after = await self._task(team_id, task_id)
        assert task_after["current_owner_id"] == carol, "被拒绝的调用动了持棒人"

        changed = await taskService.update_task(
            team_id=team_id, caller_id=alice, task_id=task_id,
            reassign_stage={"stage_index": 1, "owner_id": alice},
            note="创建人换初审人",
        )
        assert changed["success"] is True, f"创建人换未开始节点被误挡：{changed}"
        assert (await self._stages(task_id))[1][2] == alice, await self._stages(task_id)

    async def test_443_cannot_reassign_past_stage(self):
        """已通过（APPROVED）的节点不可换人，创建人也不行 ⇒ `cannot_reassign_past_stage`。"""
        task_id, team_id, alice, bob, carol = await self._make(
            title="443-换已过节点",
            stages_fn=lambda alice, bob, carol: [
                bob,
                {"owner_id": alice, "node_type": "REVIEW", "name": "初审"},
                {"owner_id": bob, "node_type": "EXECUTION", "name": "返工"},
            ],
        )
        await self._claim_and_advance(task_id=task_id, team_id=team_id, caller_id=bob)
        advanced = await taskService.update_task(
            team_id=team_id, caller_id=alice, task_id=task_id, action="advance", note="初审通过",
        )
        assert advanced["success"] is True, advanced

        denied = await taskService.update_task(
            team_id=team_id, caller_id=alice, task_id=task_id,
            reassign_stage={"stage_index": 0, "owner_id": carol},
        )
        assert denied["success"] is False, f"已过节点被换掉了：{denied}"
        assert denied["error_code"] == "cannot_reassign_past_stage", denied
        assert (await self._stages(task_id))[0][2] == bob, "被拒绝的调用改了首棒负责人"
        assert (await self._task(team_id, task_id))["assignee_id"] == bob, "兼容列 assignee_id 被改"
