"""#417 Step 4 必测判据落点：设计 §7 六条 + 防自审三条，**一条用例对应一条判据**。

出处：`docs/design/2026-12-01-agent-task-interface-unification/task_interface_unification_design.md`
§7「Step 4 — 测试与 Schema 快照全量对齐」的必测判据清单。交付报告里的
「判据 ↔ 用例名」映射表直接由每条用例 docstring 里的 `§7-<n>` 标记生成，不手抄。

几条共用口径：

- **真库 + 真入口**：全部走 `taskService` 的公开函数（`create_task` / `update_task` /
  `can_cancel`）与 DAL 的唤醒查询（`gtAgentTaskManager.get_first_active_task`），不 mock；
- 「已认领」的唯一真值是 `taskService._is_claimed`，本文件只在**断言侧**读它（用来
  与三处消费点的结果做交叉核对），不复制它的实现；
- 每个类独立一个 DB（`ServiceTestCase._get_test_db_path()` 按类名生成），避免
  `get_first_active_task`（返回「最早一条」）被兄弟用例的在途任务串扰。
"""
from __future__ import annotations

import os
import sys

from constants import StageNodeType, StageStatus, TaskEventAction, TaskStatus
from dal.db import (
    gtAgentManager,
    gtAgentTaskEventManager,
    gtAgentTaskManager,
    gtAgentTaskStageManager,
)
from model.dbModel.gtAgentTask import GtAgentTask
from service import taskService
from tests.integration.task_helpers import create_task_with_event
from tests.integration.test_task_workflow_v3.test import _WorkflowCase, _status_of

if os.name == "posix" and sys.platform == "darwin":
    os.environ.setdefault("OBJC_DISABLE_INITIALIZE_FORK_SAFETY", "YES")


class _Case(_WorkflowCase):
    """复用 v3 工作流用例的团队夹具（alice 主管 / bob 成员，真实部门树）。"""

    async def _insert_legacy_task(
        self,
        *,
        team_id: int,
        title: str,
        status: TaskStatus,
        current_owner_id: int,
        stages: list[dict],
        current_stage: int = 0,
        creator_id: int,
        assignee_id: int,
    ) -> GtAgentTask:
        """直接落库造「迁移 0022 回填形态」的存量行（`current_stage` / 节点状态可故意不一致）。

        为什么不用 `create_task`：判据要的是**存量脏形态**（`current_stage=0` 配
        `REVIEWING`、`stages[0]=ACTIVE` 配「从未开工」），服务入口造不出来。
        """
        task = GtAgentTask(
            team_id=team_id,
            title=title,
            assignee_id=assignee_id,
            creator_id=creator_id,
            status=status,
            current_stage=current_stage,
            current_owner_id=current_owner_id,
        )
        task = await create_task_with_event(task)
        await gtAgentTaskStageManager.create_stages(task.id, stages)
        return task

    async def _append_transition(
        self,
        task: GtAgentTask,
        *,
        from_status: TaskStatus,
        to_status: TaskStatus,
        actor_id: int,
    ) -> None:
        """补一条真实流转事件（`_is_claimed` 在歧义态会读它）。

        `from_status` 必须显式给：存量行的主表状态已经是**最终态**，用它当 `from_status`
        会写出自环事件（DAL 会拒绝）。
        """
        await gtAgentTaskEventManager.append_event(
            task.id, actor_id, from_status=from_status, to_status=to_status, content=""
        )


class TestC1MultiExecutionChain(_Case):
    """§7-1：`[EXEC(A), EXEC(B), REVIEW(C)]` 中间执行节点自动唤醒 + 交棒闭环。"""

    async def test_c1_middle_execution_node_is_woken_and_chain_closes(self):
        """§7-1 `[EXEC(bob), EXEC(carol), REVIEW(alice)]`：B 被唤醒、复核交棒、C 结单。

        「自动唤醒」的判据必须落在**调度器的唯一查询入口**
        （`gtAgentTaskManager.get_first_active_task`）上：只断言「主表 current_owner_id
        是 B」证明不了 B 会被唤醒（调度器可能根本不查它）。
        交棒后还要有**反向对照**：B 不再被命中、C 此刻被命中——否则「谁都查不到」
        也能让前一条过。
        """
        team_id, alice, bob = await self._agents()
        carol = await self._third_agent(team_id)
        created = await taskService.create_task(
            team_id=team_id,
            creator_id=alice,
            title="§7-1 两段执行链",
            stages=[
                bob,
                {"owner_id": carol, "node_type": "EXECUTION", "name": "第二步执行"},
                {"owner_id": alice, "node_type": "REVIEW", "name": "终审"},
            ],
        )
        assert created["success"] is True, created
        task_id = created["task_id"]
        assert [s[1] for s in await self._stages(task_id)] == ["EXECUTION", "EXECUTION", "REVIEW"]

        await taskService.update_task(team_id=team_id, caller_id=bob, task_id=task_id, action="claim")
        moved = await taskService.update_task(
            team_id=team_id, caller_id=bob, task_id=task_id, action="advance", note="交给第二步"
        )
        assert moved["success"] is True, moved

        woken_b = await gtAgentTaskManager.get_first_active_task(carol)
        assert woken_b is not None and woken_b.id == task_id, (
            "中间执行节点 carol 没有被调度器命中 ⇒ 多段执行链的第二棒永远醒不来"
        )
        stale = await gtAgentTaskManager.get_first_active_task(bob)
        assert stale is None or stale.id != task_id, "交棒后首棒 bob 仍被唤醒（幽灵待办）"

        second = await taskService.update_task(
            team_id=team_id, caller_id=carol, task_id=task_id, action="advance", note="第二步完成"
        )
        assert second["success"] is True, second
        task = await self._task(team_id, task_id)
        assert _status_of(task) == "REVIEWING", task
        assert (task["current_stage"], task["current_owner_id"]) == (2, alice), task

        # 反向对照：此刻被命中的必须是终审 alice，而不是刚交棒的 carol。
        woken_c = await gtAgentTaskManager.get_first_active_task(alice)
        assert woken_c is not None and woken_c.id == task_id
        released = await gtAgentTaskManager.get_first_active_task(carol)
        assert released is None or released.id != task_id, "carol 交棒后仍被唤醒"

        final = await taskService.update_task(
            team_id=team_id, caller_id=alice, task_id=task_id, action="advance", note="通过"
        )
        assert final["success"] is True, final
        assert _status_of(await self._task(team_id, task_id)) == "DONE"


class TestC3ReviewHoldResume(_Case):
    """§7-3：`REVIEW` 节点 `hold` → `resume` 精确还原 `REVIEWING`（含 0022 存量纠偏）。"""

    async def test_c3_review_hold_resume_restores_reviewing(self):
        """§7-3(前半) 正常链路：审核节点搁置后恢复，状态/游标/持棒人/节点状态全部还原。

        「还原成 REVIEWING」不是只看顶层状态：游标若回到 0，alice 会被当成执行人
        （下一次 advance 会按 EXECUTION 映射出 IN_PROGRESS），所以四处一起断言。
        """
        team_id, alice, bob = await self._agents()
        created = await taskService.create_task(
            team_id=team_id,
            creator_id=alice,
            title="§7-3 审核搁置恢复",
            stages=[bob, {"owner_id": alice, "node_type": "REVIEW", "name": "初审"}],
        )
        task_id = created["task_id"]
        await taskService.update_task(team_id=team_id, caller_id=bob, task_id=task_id, action="claim")
        await taskService.update_task(
            team_id=team_id, caller_id=bob, task_id=task_id, action="advance", note="提交初审"
        )

        held = await taskService.update_task(
            team_id=team_id, caller_id=alice, task_id=task_id, action="hold", note="等上游数据"
        )
        assert held["success"] is True, held
        assert _status_of(await self._task(team_id, task_id)) == "ON_HOLD"

        resumed = await taskService.update_task(
            team_id=team_id, caller_id=alice, task_id=task_id, action="resume"
        )
        assert resumed["success"] is True, resumed
        task = await self._task(team_id, task_id)
        assert _status_of(task) == "REVIEWING", task
        assert (task["current_stage"], task["current_owner_id"]) == (1, alice), task
        stages = await gtAgentTaskStageManager.get_stages_by_task(task_id)
        assert stages[1].stage_status == StageStatus.ACTIVE, stages

    async def test_c3_legacy_zero_cursor_is_corrected_on_resume(self):
        """§7-3(后半) 0022 存量行 `current_stage=0` 但历史已 REVIEWING：恢复时读时纠偏。

        存量行的游标是回填值（0），真实位置要靠历史事件推出来。若不纠偏，审核人
        `resume` 后会拿到一个「执行人身份」的 REVIEWING 任务——下一次 advance 会按
        EXECUTION 映射回 IN_PROGRESS，链条直接错位。判据必须包含**游标被改写**这一条。
        """
        team_id, alice, bob = await self._agents()
        task = await self._insert_legacy_task(
            team_id=team_id,
            title="§7-3 存量零游标",
            status=TaskStatus.REVIEWING,
            # 持棒人快照是对的（审核人），**只有游标是脏值**——这正是 `_effective_cursor`
            # docstring 点名的「手工修过/直接 SQL 插入」的行：0022 会把游标和持棒人一起写，
            # 但两者脱钩后，搁置期间状态变成 ON_HOLD、状态纠偏失效，`resume` 只能靠
            # 「历史 REVIEWING 事件 + 首个审核节点」把游标拨回 1。写成 bob 就测不到这条。
            current_owner_id=alice,
            current_stage=0,
            creator_id=alice,
            assignee_id=bob,
            stages=[
                {"owner_id": bob, "node_type": StageNodeType.EXECUTION, "stage_status": StageStatus.ACTIVE},
                {"owner_id": alice, "node_type": StageNodeType.REVIEW, "stage_status": StageStatus.WAITING},
            ],
        )
        # 真实历史：TODO → IN_PROGRESS → REVIEWING（v2 时代就是这么写的）
        await self._append_transition(
            task, from_status=TaskStatus.TODO, to_status=TaskStatus.IN_PROGRESS, actor_id=bob
        )
        await self._append_transition(
            task, from_status=TaskStatus.IN_PROGRESS, to_status=TaskStatus.REVIEWING, actor_id=bob
        )

        held = await taskService.update_task(
            team_id=team_id, caller_id=alice, task_id=task.id, action="hold", note="存量搁置"
        )
        assert held["success"] is True, held
        before_resume = await gtAgentTaskManager.get_task(task.id)
        assert before_resume is not None and before_resume.current_stage == 0, (
            "前置不成立：搁置期间游标已被改写成非 0，后面那条断言就证明不了「读时纠偏」"
        )

        resumed = await taskService.update_task(
            team_id=team_id, caller_id=alice, task_id=task.id, action="resume"
        )
        assert resumed["success"] is True, resumed
        reloaded = await gtAgentTaskManager.get_task(task.id)
        assert reloaded is not None
        assert reloaded.status == TaskStatus.REVIEWING, reloaded.status
        assert reloaded.current_stage == 1, (
            f"恢复后游标仍是 {reloaded.current_stage} ⇒ 读时纠偏没生效，审核人会被当成执行人"
        )
        assert reloaded.current_owner_id == alice, reloaded.current_owner_id


class TestC4CreatorOnHoldOnCreate(_Case):
    """§7-4：创建即搁置的单，创建人能 `resume`（回 TODO）或直接 `cancel`。"""

    async def test_c4_creator_resumes_hold_on_create_back_to_todo(self):
        """§7-4(前半) `hold_on_create=True` → 创建人 `resume` → 事件 `to_status == TODO`。

        `TODO`（而不是 IN_PROGRESS）是核心不变量：`to_status IN (IN_PROGRESS, REVIEWING)`
        恒等于「已开工」，若这里写成 IN_PROGRESS，`_is_claimed` 会把这张从未开工的
        单判成已认领，创建人从此失去取消权。所以除事件还断言 `can_cancel` 的两向：
        创建人仍可取消（未认领口径），首棒负责人不能（取消限创建人）。
        """
        team_id, alice, bob = await self._agents()
        created = await taskService.create_task(
            team_id=team_id,
            creator_id=alice,
            title="§7-4 创建即搁置",
            stages=[bob],
            hold_on_create=True,
            note="等需求确认",
        )
        assert created["success"] is True, created
        task_id = created["task_id"]
        assert _status_of(await self._task(team_id, task_id)) == "ON_HOLD"
        stages = await gtAgentTaskStageManager.get_stages_by_task(task_id)
        assert stages[0].stage_status == StageStatus.WAITING, stages

        resumed = await taskService.update_task(
            team_id=team_id, caller_id=alice, task_id=task_id, action="resume"
        )
        assert resumed["success"] is True, resumed
        task = await self._task(team_id, task_id)
        assert _status_of(task) == "TODO", f"未开工的单恢复后必须回 TODO，实际 {task['status']}"

        events = await gtAgentTaskEventManager.list_events(task_id, limit=20)
        resume_events = [e for e in events if e.to_status == TaskStatus.TODO]
        assert resume_events, f"没有 to_status=TODO 的恢复事件：{[(e.from_status, e.to_status) for e in events]}"

        row = await gtAgentTaskManager.get_task(task_id)
        assert row is not None
        assert await taskService.can_cancel(row, alice) is True, "创建人对未认领的单应仍有取消权"
        assert await taskService.can_cancel(row, bob) is False, "未认领时取消只限创建人"

    async def test_c4_legacy_active_first_stage_without_claim_events_can_cancel(self):
        """§7-4(后半) 存量 `stages[0]=ACTIVE` 但无开工事件 ⇒ 创建人仍可取消（配正向对照）。

        `0022` 回填把**所有**存量行的 `stages[0]` 写成 `ACTIVE`，包括「创建即搁置、
        从未开工」的单。所以 `stages[0].stage_status` 单独不足以判「已认领」，必须
        回查事件表。这里两个形态只差**一条 IN_PROGRESS 事件**，结论必须相反——
        这种「只差一个变量」的对照才排得掉「反正都能取消」的恒真判据。
        """
        team_id, alice, bob = await self._agents()

        legacy = await self._insert_legacy_task(
            team_id=team_id,
            title="§7-4 存量 ACTIVE 未开工",
            status=TaskStatus.ON_HOLD,
            current_owner_id=bob,
            creator_id=alice,
            assignee_id=bob,
            stages=[{"owner_id": bob, "node_type": StageNodeType.EXECUTION, "stage_status": StageStatus.ACTIVE}],
        )
        cancelled = await taskService.update_task(
            team_id=team_id, caller_id=alice, task_id=legacy.id, action="cancel", note="需求取消"
        )
        assert cancelled["success"] is True, (
            f"创建人未能取消「回填 ACTIVE 但从未开工」的存量单：{cancelled}"
        )
        assert _status_of(await self._task(team_id, legacy.id)) == "CANCELLED"

        # 正向对照：同样的库形态，只多一条 IN_PROGRESS 事件 ⇒ 已认领，创建人不得取消。
        claimed = await self._insert_legacy_task(
            team_id=team_id,
            title="§7-4 存量 ACTIVE 已开工",
            status=TaskStatus.ON_HOLD,
            current_owner_id=bob,
            creator_id=alice,
            assignee_id=bob,
            stages=[{"owner_id": bob, "node_type": StageNodeType.EXECUTION, "stage_status": StageStatus.ACTIVE}],
        )
        await self._append_transition(
            claimed, from_status=TaskStatus.TODO, to_status=TaskStatus.IN_PROGRESS, actor_id=bob
        )

        blocked = await taskService.update_task(
            team_id=team_id, caller_id=alice, task_id=claimed.id, action="cancel", note="需求取消"
        )
        assert blocked["success"] is False, f"已开工的单竟被创建人取消：{blocked}"
        assert blocked["error_code"] == "creator_cannot_cancel_after_claim", blocked
        assert _status_of(await self._task(team_id, claimed.id)) == "ON_HOLD", "被拒绝的调用改了库"


class TestC5IsClaimedConsistency(_Case):
    """§7-5：同一 `(task, caller)` 下 `_is_claimed` 驱动的三处权限裁定结果一致。"""

    async def _make_shape(self, kind: str) -> tuple[int, int, int, int]:
        """造三种「认领态」夹具，返回 (task_id, team_id, alice, bob)。"""
        team_id, alice, bob = await self._agents()
        if kind == "unclaimed_hold":
            created = await taskService.create_task(
                team_id=team_id,
                creator_id=alice,
                title=f"§7-5 {kind}",
                stages=[bob],
                hold_on_create=True,
                note="创建即搁置",
            )
            assert created["success"] is True, created
            return created["task_id"], team_id, alice, bob

        if kind == "legacy_hold":
            task = await self._insert_legacy_task(
                team_id=team_id,
                title=f"§7-5 {kind}",
                status=TaskStatus.ON_HOLD,
                current_owner_id=bob,
                creator_id=alice,
                assignee_id=bob,
                stages=[
                    {"owner_id": bob, "node_type": StageNodeType.EXECUTION, "stage_status": StageStatus.ACTIVE}
                ],
            )
            return task.id, team_id, alice, bob

        if kind == "claimed_hold":
            created = await taskService.create_task(
                team_id=team_id, creator_id=alice, title=f"§7-5 {kind}", stages=[bob]
            )
            task_id = created["task_id"]
            claimed = await taskService.update_task(
                team_id=team_id, caller_id=bob, task_id=task_id, action="claim"
            )
            assert claimed["success"] is True, claimed
            held = await taskService.update_task(
                team_id=team_id, caller_id=bob, task_id=task_id, action="hold", note="阻塞"
            )
            assert held["success"] is True, held
            return task_id, team_id, alice, bob

        raise AssertionError(f"未知形态：{kind}")

    async def test_c5_three_sites_agree_on_is_claimed(self):
        """§7-5 三种「认领态」× 三个调用者 × 三种裁定：全部由同一个 `_is_claimed` 派生。

        对照表（`claimed` 由 `taskService._is_claimed` 现算，不写死）：

        | 动作 | 未认领 | 已认领 |
        |---|---|---|
        | `can_cancel` / `cancel` | 仅创建人 | 仅当前持棒人（创建人得 `creator_cannot_cancel_after_claim`） |
        | `resume` | 创建人或首棒负责人 | 仅当前持棒人 |
        | `append_stages`（`_apply_stage_update`） | 仅创建人 | **创建人或当前持棒人**（#443：加人可逆，创建人交棒后仍可加） |

        任一消费点改用 `status not in (TODO, PENDING)` 之类的本地写法，就会在
        `legacy_hold`（ON_HOLD + `stages[0]=ACTIVE` + 无开工事件）这一行翻车——
        它正是三处判定唯一会分叉的形态。

        #443 只放松了 `append` 的「已认领」那一列（创建人也放行），未认领列与其他两行
        一字未动：本用例仍是「认领态三处同源」的判据。
        """
        shapes = ("unclaimed_hold", "legacy_hold", "claimed_hold")
        checked = 0
        for kind in shapes:
            for who in ("creator", "holder", "outsider"):
                # 每个动作都换一张同形态的新单：取消/恢复都会改状态，共用一张会互相污染。
                for action_probe in ("can_cancel", "cancel", "resume", "append"):
                    task_id, team_id, alice, bob = await self._make_shape(kind)
                    carol = await self._third_agent(team_id)
                    caller = {"creator": alice, "holder": bob, "outsider": carol}[who]

                    row = await gtAgentTaskManager.get_task(task_id)
                    assert row is not None
                    stages = await taskService._load_stages(row)
                    claimed = await taskService._is_claimed(row, stages)
                    holder = row.current_owner_id

                    expected = (caller == row.creator_id) if not claimed else (caller == holder)
                    label = f"{kind}/{who}/{action_probe} (claimed={claimed})"

                    if action_probe == "can_cancel":
                        actual = await taskService.can_cancel(row, caller)
                        assert actual is expected, f"{label}: can_cancel={actual}，按 claimed 应为 {expected}"
                    elif action_probe == "cancel":
                        res = await taskService.update_task(
                            team_id=team_id, caller_id=caller, task_id=task_id, action="cancel", note="x"
                        )
                        assert res["success"] is expected, f"{label}: cancel={res}"
                        if not expected and claimed and caller == row.creator_id:
                            assert res["error_code"] == "creator_cannot_cancel_after_claim", res
                    elif action_probe == "resume":
                        allowed = (
                            caller in (row.creator_id, holder) if not claimed else caller == holder
                        )
                        res = await taskService.update_task(
                            team_id=team_id, caller_id=caller, task_id=task_id, action="resume"
                        )
                        assert res["success"] is allowed, (
                            f"{label}: resume={res}，未认领应为「创建人或首棒负责人」，已认领应为「仅持棒人」"
                        )
                    else:
                        # #443：加人按「动作可逆性」切——创建人随时可加；持棒人仅认领后可加。
                        append_expected = (caller == row.creator_id) or (claimed and caller == holder)
                        res = await taskService.update_task(
                            team_id=team_id, caller_id=caller, task_id=task_id,
                            append_stages=[{"owner_id": carol, "node_type": "REVIEW", "name": "加签"}],
                        )
                        assert res["success"] is append_expected, (
                            f"{label}: append={res} ⇒ 加人权限口径不符（创建人恒可加 / 持棒人认领后可加）"
                        )
                    checked += 1

        assert checked == len(shapes) * 3 * 4, checked


class TestC6AntiSelfReview(_Case):
    """§7-6：防自审三条 —— 换人 / 加签 / 删节点三个入口都不能让执行人变成审核人。"""

    async def test_c6_holder_cannot_reassign_later_review_stage(self):
        """§7-6(a) 已认领的首棒执行人给后续 `REVIEW` 节点换人 ⇒ `cannot_reassign_review_stage`。

        换掉审批人 = 让自己人审自己，与「删审核节点」同一条红线；所以即使调用者
        是当前持棒人也必须拒。
        """
        team_id, alice, bob = await self._agents()
        carol = await self._third_agent(team_id)
        created = await taskService.create_task(
            team_id=team_id,
            creator_id=alice,
            title="§7-6 偷换审批人",
            stages=[bob, {"owner_id": alice, "node_type": "REVIEW", "name": "初审"}],
        )
        task_id = created["task_id"]
        await taskService.update_task(team_id=team_id, caller_id=bob, task_id=task_id, action="claim")

        tampered = await taskService.update_task(
            team_id=team_id, caller_id=bob, task_id=task_id,
            reassign_stage={"stage_index": 1, "owner_id": bob},
        )
        assert tampered["success"] is False, f"持棒人竟换掉了后续审批人：{tampered}"
        assert tampered["error_code"] == "cannot_reassign_review_stage", tampered
        stages = await gtAgentTaskStageManager.get_stages_by_task(task_id)
        assert stages[1].owner_id == alice, "被拒绝的调用改了审批人"

    async def test_c6_creator_can_reassign_later_review_stage_to_third_party(self):
        """§7-6(a) **正向对照**：同一条链，**创建人**把后续 `REVIEW` 节点换给第三人 ⇒ 必须成功。

        只有反向用例（持棒人换被拒）证明不了这道闸门没把合法操作一起挡掉——闸门误报同样
        会让「审批人离职、由创建人换人」这类正常运维无路可走，而反向用例对误报永远是绿的。

        一并钉住三处副作用（少任一处都算半改）：
        1. 节点链上 `stages[1].owner_id` 真的换了；
        2. **当前持棒人不动**（棒还在 bob 手上，因为换的是后续节点，不是 cursor）；
        3. `reviewer_id` 兼容列同步成新审批人，且有 `STAGE_REASSIGN` 事件可审计。
        """
        team_id, alice, bob = await self._agents()
        carol = await self._third_agent(team_id)
        created = await taskService.create_task(
            team_id=team_id,
            creator_id=alice,
            title="§7-6 创建人换后续审批人（正例）",
            stages=[bob, {"owner_id": alice, "node_type": "REVIEW", "name": "初审"}],
        )
        task_id = created["task_id"]
        await taskService.update_task(team_id=team_id, caller_id=bob, task_id=task_id, action="claim")

        changed = await taskService.update_task(
            team_id=team_id, caller_id=alice, task_id=task_id,
            reassign_stage={"stage_index": 1, "owner_id": carol},
            note="审批人离职，改由 carol 审",
        )
        assert changed["success"] is True, f"创建人换后续审批人被误挡：{changed}"
        assert changed["action"] == "stage_reassigned", changed

        stages = await gtAgentTaskStageManager.get_stages_by_task(task_id)
        assert stages[1].owner_id == carol, "节点链上的审批人没换"
        row = await gtAgentTaskManager.get_task(task_id)
        assert row.current_owner_id == bob, "换后续节点不该动当前持棒人"
        assert row.reviewer_id == carol, "兼容列 reviewer_id 没同步到新审批人"

        events = await gtAgentTaskEventManager.list_events(task_id, limit=20)
        reassigned = [e for e in events if e.action_type == TaskEventAction.STAGE_REASSIGN]
        assert len(reassigned) == 1, f"换人应恰好留一条 STAGE_REASSIGN 事件，实际 {len(reassigned)} 条"
        assert (reassigned[0].from_stage, reassigned[0].to_stage) == (1, 1)

    async def test_c6_reassign_stage_zero_to_non_subordinate_is_rejected(self):
        """§7-6(b) `reassign_stage(0)` 换给非下属 ⇒ `assignee_not_allowed`。

        首棒换人必须与创建时同一道闸门（自己或直接/间接下属），否则可以绕过
        `create_task` 的 `assignee_not_allowed` 把首棒塞给任意人。carol 在团队里
        但不在 alice 的部门树下，正好是「本团队成员但非下属」。
        """
        team_id, alice, bob = await self._agents()
        carol = await self._third_agent(team_id)
        created = await taskService.create_task(
            team_id=team_id,
            creator_id=alice,
            title="§7-6 首棒换人越权",
            stages=[bob],
        )
        task_id = created["task_id"]

        rejected = await taskService.update_task(
            team_id=team_id, caller_id=alice, task_id=task_id,
            reassign_stage={"stage_index": 0, "owner_id": carol},
        )
        assert rejected["success"] is False, f"首棒竟被换给非下属：{rejected}"
        assert rejected["error_code"] == "assignee_not_allowed", rejected
        row = await gtAgentTaskManager.get_task(task_id)
        assert row is not None and row.assignee_id == bob, "被拒绝的调用改了首棒"

    async def test_c6_holder_cannot_append_self_as_reviewer(self):
        """§7-6(c) 非创建人持棒人给自己加终审节点 ⇒ `invalid_stages`。

        `append_stages=[自己(REVIEW), 首棒(REVIEW)]` 这种「隔位加签」能绕过创建时的
        「相邻同人」校验：`[EXEC(A), REVIEW(B), REVIEW(A)]` 里两个 REVIEW 不相邻，
        但 A 仍是执行人又变成终审。
        """
        team_id, alice, bob = await self._agents()
        created = await taskService.create_task(
            team_id=team_id,
            creator_id=alice,
            title="§7-6 隔位加签自审",
            stages=[bob, {"owner_id": alice, "node_type": "REVIEW", "name": "初审"}],
        )
        task_id = created["task_id"]
        await taskService.update_task(team_id=team_id, caller_id=bob, task_id=task_id, action="claim")

        rejected = await taskService.update_task(
            team_id=team_id, caller_id=bob, task_id=task_id,
            append_stages=[
                {"owner_id": bob, "node_type": "REVIEW", "name": "自己终审"},
                {"owner_id": bob, "node_type": "REVIEW", "name": "再一道"},
            ],
        )
        assert rejected["success"] is False, f"持棒人竟给自己加审核节点：{rejected}"
        assert rejected["error_code"] == "invalid_stages", rejected
        stages = await gtAgentTaskStageManager.get_stages_by_task(task_id)
        assert len(stages) == 2, f"被拒绝的调用改了节点链：{[(s.stage_index, s.owner_id) for s in stages]}"

    async def test_c6_remove_stage_index_cannot_create_adjacent_self_review(self):
        """§7-6(d) 删节点造出「相邻同人自审」⇒ `invalid_stages`。

        构造 `[bob(EXEC), carol(REVIEW), bob(EXEC), carol(REVIEW)]`：删掉中间的
        `bob(EXEC)` 后剩下两个连续的 carol 审核节点——链路本身合法校验必须在
        **删之后**再跑一遍，否则「删一个节点」就能拼出自审链。
        """
        team_id, alice, bob = await self._agents()
        carol = await self._third_agent(team_id)
        created = await taskService.create_task(
            team_id=team_id,
            creator_id=alice,
            title="§7-6 删节点拼自审",
            stages=[
                bob,
                {"owner_id": carol, "node_type": "REVIEW", "name": "初审"},
                {"owner_id": bob, "node_type": "EXECUTION", "name": "返工"},
                {"owner_id": carol, "node_type": "REVIEW", "name": "终审"},
            ],
        )
        assert created["success"] is True, created
        task_id = created["task_id"]

        rejected = await taskService.update_task(
            team_id=team_id, caller_id=alice, task_id=task_id, remove_stage_index=2
        )
        assert rejected["success"] is False, f"删节点拼出了相邻同人自审：{rejected}"
        assert rejected["error_code"] == "invalid_stages", rejected
        stages = await gtAgentTaskStageManager.get_stages_by_task(task_id)
        assert [s.owner_id for s in stages] == [bob, carol, bob, carol], "被拒绝的调用改了节点链"

    async def test_c6_guard_is_not_vacuous_creator_can_append_distinct_reviewer(self):
        """§7-6 反向对照：创建人加一个**不同人**的审核节点必须成功。

        没有这条，「三条防自审」可能是靠「加签一律失败」实现的——那种实现同样能让
        上面三条绿。所以必须有正向对照证明闸门只拦自审。
        """
        team_id, alice, bob = await self._agents()
        carol = await self._third_agent(team_id)
        created = await taskService.create_task(
            team_id=team_id, creator_id=alice, title="§7-6 合法加签", stages=[bob]
        )
        task_id = created["task_id"]

        added = await taskService.update_task(
            team_id=team_id, caller_id=alice, task_id=task_id,
            append_stages=[{"owner_id": carol, "node_type": "REVIEW", "name": "外部审核"}],
        )
        assert added["success"] is True, f"合法加签被误拦：{added}"
        stages = await gtAgentTaskStageManager.get_stages_by_task(task_id)
        assert [s.owner_id for s in stages] == [bob, carol], stages
