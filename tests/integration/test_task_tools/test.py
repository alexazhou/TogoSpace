"""#67 集成：任务工具面（`update_task` 内联评论 / `get_task_detail` / `list_task_events` / 去 `result`·`block_reason`）。

真库 + 工具层端到端：
  - 省略 `action`、只给 note ⇒ 评论事件（from/to 均 NULL）、状态不变、action=commented；
  - 给 `action="claim"` ⇒ 认领首棒、主表状态转 IN_PROGRESS、action=claimed；
  - 未知参数（旧字段 `result`）经 `run_tool_call` 直接报错（无兼容别名）；
  - `get_task_detail` 正常返回（`get_task` 废弃别名已在 #71 删除）；
  - `list_tasks` / `list_task_events` 工具签名与返回。
"""
import json
import os
import sys

import pytest

import service.ormService as ormService
import service.taskService as taskService
from constants import (
    EVENT_CONTENT_MAX_CHARS,
    EVENT_TRUNCATED_SUFFIX,
    SpecialAgent,
    StageNodeType,
    TaskPriority,
    TaskStatus,
)
from dal.db import (
    gtAgentManager,
    gtAgentTaskEventManager,
    gtAgentTaskManager,
    gtAgentTaskStageManager,
    gtDeptManager,
    gtRoleTemplateManager,
    gtTeamManager,
)
from model.dbModel.gtAgent import GtAgent
from model.dbModel.gtAgentTask import GtAgentTask
from model.dbModel.gtRoleTemplate import GtRoleTemplate
from model.dbModel.gtTeam import GtTeam
from service.funcToolService import core as funcCore
from service.funcToolService import tools
from service.roomService.core import ToolCallContext
from tests.base import ServiceTestCase
from tests.integration.task_helpers import create_task_with_event, transition_task


if os.name == "posix" and sys.platform == "darwin":
    os.environ.setdefault("OBJC_DISABLE_INITIALIZE_FORK_SAFETY", "YES")


class TestTaskTools(ServiceTestCase):
    @classmethod
    async def async_setup_class(cls):
        db_path = cls._get_test_db_path()
        await ormService.startup(db_path)

    @classmethod
    async def async_teardown_class(cls):
        await ormService.shutdown()

    def _ctx(self, *, tool_name: str = "") -> ToolCallContext:
        return ToolCallContext(agent_id=8, team_id=1, tool_name=tool_name)

    async def _make_task(self, *, status: TaskStatus = TaskStatus.TODO) -> GtAgentTask:
        """造一条「首棒在我手上」的任务（`current_owner_id` 必须与 assignee 一致）。

        v3 的列表视角按 `current_owner_id`（游标快照）过滤，只写 `assignee_id` 会让
        `view="holding"` 一条也查不到——那种「0 命中」会被误读成「过滤生效了」。
        """
        task = GtAgentTask(
            team_id=1,
            title="tool task",
            assignee_id=8,
            creator_id=8,
            status=status,
            current_stage=0,
            current_owner_id=8,
        )
        return await create_task_with_event(task)

    async def _make_task_for(
        self,
        assignee_id: int,
        *,
        status: TaskStatus = TaskStatus.TODO,
        priority: TaskPriority = TaskPriority.NORMAL,
    ) -> GtAgentTask:
        """按指定 assignee / 状态 / 优先级建任务（用于隔离的排序与过滤用例）。"""
        task = GtAgentTask(
            team_id=1,
            title="tool task",
            assignee_id=assignee_id,
            creator_id=8,
            status=status,
            priority=priority,
            current_stage=0,
            current_owner_id=assignee_id,
        )
        return await create_task_with_event(task)

    async def test_update_task_comment_via_tool(self):
        """省略 new_status ⇒ 追加评论事件、状态不变、action=commented。"""
        task = await self._make_task()

        res = await tools.update_task(task_id=task.id, note="复测通过", _context=self._ctx())

        assert res["success"] is True
        assert res["action"] == "commented"
        reloaded = await gtAgentTaskManager.get_task(task.id)
        assert reloaded.status == TaskStatus.TODO
        events = await gtAgentTaskEventManager.list_events(task.id, limit=10)
        assert events[0].from_status is None
        assert events[0].to_status is None
        assert events[0].content == "复测通过"
        assert events[0].actor_id == 8

    async def test_update_task_claim_via_tool(self):
        """给定 `action="claim"` ⇒ 认领首棒（action=claimed、状态 IN_PROGRESS）。"""
        task = await self._make_task()

        res = await tools.update_task(task_id=task.id, action="claim", note="开工", _context=self._ctx())

        assert res["success"] is True
        assert res["action"] == "claimed"
        reloaded = await gtAgentTaskManager.get_task(task.id)
        assert reloaded.status == TaskStatus.IN_PROGRESS
        assert reloaded.current_owner_id == 8, reloaded.current_owner_id

    async def test_run_tool_call_rejects_unknown_param(self):
        """旧字段 result 作为未知参数经 run_tool_call ⇒ 直接报错（无兼容别名）。"""
        task = await self._make_task()
        funcCore.load_func_tools()
        ctx = self._ctx(tool_name="update_task")

        res = await funcCore.run_tool_call(json.dumps({"task_id": task.id, "result": "x"}), ctx)

        assert res["success"] is False
        assert "result" in res["message"]

    async def test_get_task_detail_returns_task(self):
        task = await self._make_task()

        res = await tools.get_task_detail(task_id=task.id, _context=self._ctx())
        assert res["success"] is True
        assert res["task"]["id"] == task.id
        assert "events" in res["task"]

    async def test_get_task_detail_event_limit_returns_latest_and_reports_total(self):
        """event_limit 只返回最新 N 条；events_total 为事件总数（跨 limit）。"""
        task = await self._make_task()  # 创建事件 1 条
        for i in range(3):
            await tools.update_task(task_id=task.id, note=f"备注{i}", _context=self._ctx())
        # 事件总数 = 1（创建）+ 3（评论）= 4

        res = await tools.get_task_detail(task_id=task.id, event_limit=1, _context=self._ctx())

        assert res["success"] is True
        events = res["task"]["events"]
        assert len(events) == 1
        assert events[0]["content"] == "备注2"  # 最新一条在前
        assert res["task"]["events_total"] == 4

    async def test_get_task_detail_default_event_limit_is_three(self):
        """不传 event_limit 时默认取最近 3 条（工具层默认 3）。"""
        task = await self._make_task()  # 1 条
        for i in range(4):
            await tools.update_task(task_id=task.id, note=f"备注{i}", _context=self._ctx())
        # 共 5 条事件

        res = await tools.get_task_detail(task_id=task.id, _context=self._ctx())

        assert len(res["task"]["events"]) == 3
        assert res["task"]["events_total"] == 5

    async def test_list_task_events_tool(self):
        """工具层 list_task_events 返回时间线（创建事件 + 评论）。"""
        task = await self._make_task()
        await tools.update_task(task_id=task.id, note="备注1", _context=self._ctx())

        res = await tools.list_task_events(task_id=task.id, _context=self._ctx())

        assert res["success"] is True
        assert len(res["events"]) >= 2

    async def test_list_task_events_total_is_cross_page(self):
        """F-a：`total` = 该任务事件总数（跨页）；`limit` 只截断本页（`count`）。"""
        task = await self._make_task()
        # 创建事件 1 条 + 3 条评论 = 4 条事件
        for i in range(3):
            await tools.update_task(task_id=task.id, note=f"备注{i}", _context=self._ctx())

        page1 = await tools.list_task_events(task_id=task.id, limit=2, _context=self._ctx())
        assert page1["total"] == 4  # 跨页总数
        assert page1["count"] == 2  # 本页条数（被 limit 截断）
        assert len(page1["events"]) == 2

        # 用游标向前翻页：total 不变，第二页返回剩余 2 条
        last_id = page1["events"][-1]["id"]
        page2 = await tools.list_task_events(
            task_id=task.id, limit=2, before_id=last_id, _context=self._ctx()
        )
        assert page2["total"] == 4
        assert page2["count"] == 2

    async def test_get_task_event_returns_full_single_event_with_actor_name(self):
        """按事件 id 取单条事件：字段完整、状态转字符串、actor_name 为展示名。

        内容超过 EVENT_CONTENT_MAX_CHARS 时仍返回**完整原文**（本工具不截断）。
        """
        task = await self._make_task()
        long_note = "打回原因：" + "很长的说明" * 30  # 远超 100 字符
        await transition_task(
            task,
            actor_id=SpecialAgent.SYSTEM.value,
            from_status=TaskStatus.TODO,
            to_status=TaskStatus.IN_PROGRESS,
            content=long_note,
        )
        latest = (await gtAgentTaskEventManager.list_events(task.id, limit=1))[0]

        res = await tools.get_task_event(event_id=latest.id, _context=self._ctx())

        assert res["success"] is True
        event = res["event"]
        assert event["id"] == latest.id
        assert event["task_id"] == task.id
        assert event["actor_id"] == SpecialAgent.SYSTEM.value
        assert event["from_status"] == "TODO"
        assert event["to_status"] == "IN_PROGRESS"
        assert event["content"] == long_note  # 完整原文，不截断
        assert event["actor_name"] == "系统"

    async def test_get_task_event_comment_event_has_null_statuses(self):
        """评论事件（from/to 均 NULL）取回后 actor_name 走 agent 展示名分支。"""
        task = await self._make_task()
        await tools.update_task(task_id=task.id, note="纯评论", _context=self._ctx())
        latest = (await gtAgentTaskEventManager.list_events(task.id, limit=1))[0]

        res = await tools.get_task_event(event_id=latest.id, _context=self._ctx())

        assert res["success"] is True
        assert res["event"]["from_status"] is None
        assert res["event"]["to_status"] is None
        assert res["event"]["content"] == "纯评论"
        # actor_id=8 在测试库中通常无对应 Agent ⇒ 回退占位名，但字段必须存在且非空
        assert isinstance(res["event"]["actor_name"], str) and res["event"]["actor_name"]

    async def test_get_task_event_not_found_returns_failure(self):
        """event_id 不存在 ⇒ 失败（success=False + message），不抛异常。"""
        res = await tools.get_task_event(event_id=10 ** 9, _context=self._ctx())

        assert res["success"] is False
        assert "事件不存在" in res["message"]
        assert "event" not in res

    async def test_get_task_event_cross_team_is_rejected(self):
        """跨团队事件 ⇒ 拒绝，且不泄露事件内容。"""
        other = GtAgentTask(
            team_id=2,
            title="other team task",
            assignee_id=8,
            creator_id=8,
            status=TaskStatus.TODO,
        )
        other = await create_task_with_event(other)
        latest = (await gtAgentTaskEventManager.list_events(other.id, limit=1))[0]

        res = await tools.get_task_event(event_id=latest.id, _context=self._ctx())  # 上下文 team_id=1

        assert res["success"] is False
        assert "事件不属于当前团队" in res["message"]
        assert "event" not in res

    async def test_list_tasks_tool_named_params(self):
        """工具层 list_tasks 用 `owner_id` + 默认 holding 视角。"""
        task = await self._make_task()

        res = await tools.list_tasks(owner_id=8, _context=self._ctx())

        assert res["success"] is True
        assert any(t["id"] == task.id for t in res["tasks"])

    async def test_list_tasks_default_open_only_excludes_finished(self):
        """默认 open_only=True：只返回未完结任务（排除 DONE / CANCELLED）。"""
        assignee = 71  # 独立 assignee，避免与其他用例的任务串扰
        open_task = await self._make_task_for(assignee, status=TaskStatus.IN_PROGRESS)
        done_task = await self._make_task_for(assignee, status=TaskStatus.DONE)
        cancelled_task = await self._make_task_for(assignee, status=TaskStatus.CANCELLED)

        res = await tools.list_tasks(owner_id=assignee, _context=self._ctx())

        ids = [t["id"] for t in res["tasks"]]
        assert open_task.id in ids
        assert done_task.id not in ids
        assert cancelled_task.id not in ids

    async def test_list_tasks_status_done_returns_finished(self):
        """显式 status="DONE" 时能查到已完结任务（open_only 不生效）。"""
        assignee = 72
        await self._make_task_for(assignee, status=TaskStatus.IN_PROGRESS)
        done_task = await self._make_task_for(assignee, status=TaskStatus.DONE)

        res = await tools.list_tasks(owner_id=assignee, status="DONE", _context=self._ctx())

        ids = [t["id"] for t in res["tasks"]]
        assert done_task.id in ids
        assert all(t["status"] == TaskStatus.DONE for t in res["tasks"])

    async def test_list_tasks_open_only_false_returns_finished(self):
        """open_only=False 时返回全部（含已完结）。"""
        assignee = 73
        open_task = await self._make_task_for(assignee, status=TaskStatus.TODO)
        done_task = await self._make_task_for(assignee, status=TaskStatus.DONE)

        res = await tools.list_tasks(owner_id=assignee, open_only=False, _context=self._ctx())

        ids = [t["id"] for t in res["tasks"]]
        assert open_task.id in ids
        assert done_task.id in ids

    async def test_list_tasks_without_filters_defaults_to_holding(self):
        """过滤项全缺 ⇒ 默认 `view="holding"`（只看此刻棒在我手上的）。

        v3 之前这里靠「自动补 `scope="self"` + `auto_filled_filters` 说明」；
        现在智能默认收口成 `view` 一个参数，`view` 会**回显**在返回体里，
        「默认是什么」因此是可指认的，不再靠一句提示文本。

        保护点仍是**口径本身**：默认不是全团队。所以要有一条「只属于别人」的任务做反证——
        它出现在结果里，就说明默认视角漏成了全表查询。
        """
        mine = await self._make_task()
        # 独立 assignee（77，本文件其余用例未占用；与当前调用者 agent 8 无关）
        others = await self._make_task_for(77, status=TaskStatus.TODO)

        res = await tools.list_tasks(_context=self._ctx())

        assert res["success"] is True, res
        assert res["view"] == "holding", res
        ids = [t["id"] for t in res["tasks"]]
        assert mine.id in ids, f"自己的任务没出现：{ids}"
        assert others.id not in ids, f"默认 holding 没生效，别人持棒的任务也漏出来了：{ids}"

    async def test_list_tasks_sorted_latest_first(self):
        """工具层排序契约（#83 改动）：**id 倒序 = 最新在前**，与优先级无关。

        为什么工具层要倒序：Agent 关注「刚发生的事」；Web 列表接口仍走
        `taskService.list_tasks` 的默认优先级排序，两路互不影响（见下一个用例）。
        构造 id 与优先级交错的序列，使「按优先级排」的实现必然排错。
        """
        assignee = 74
        high1 = await self._make_task_for(assignee, priority=TaskPriority.HIGH)
        normal = await self._make_task_for(assignee, priority=TaskPriority.NORMAL)
        low = await self._make_task_for(assignee, priority=TaskPriority.LOW)
        high2 = await self._make_task_for(assignee, priority=TaskPriority.HIGH)

        res = await tools.list_tasks(owner_id=assignee, _context=self._ctx())

        assert res["success"] is True
        # id 倒序：最后创建的排最前（high2 > low > normal > high1）
        assert [t["id"] for t in res["tasks"]] == [high2.id, low.id, normal.id, high1.id]
        # 顺手钉住「这不是优先级排序」：优先级序列不应是 HIGH→HIGH→NORMAL→LOW
        assert [t["priority"] for t in res["tasks"]] == [
            TaskPriority.HIGH,
            TaskPriority.LOW,
            TaskPriority.NORMAL,
            TaskPriority.HIGH,
        ]

    async def test_service_list_tasks_keeps_priority_order_for_web(self):
        """**Web 路径默认排序零变化**：`taskService.list_tasks` 不传 order ⇒ 优先级优先。

        `TeamTasksHandler` 调的正是「只给 team_id + open_only」这一形态，所以这里按它构造。

        `agentController.py` 的两处列表接口走的就是这条链路；改默认值会静默翻掉前端顺序。
        """
        assignee = 80  # 独立 assignee，避免与相邻用例串扰
        high1 = await self._make_task_for(assignee, priority=TaskPriority.HIGH)
        normal = await self._make_task_for(assignee, priority=TaskPriority.NORMAL)
        low = await self._make_task_for(assignee, priority=TaskPriority.LOW)
        high2 = await self._make_task_for(assignee, priority=TaskPriority.HIGH)

        # 走 Web 团队页那条链路（`TeamTasksHandler`：不给 view / owner_id / order）。
        # limit 放大是**测试夹具需要**：同库其余用例也会建任务，默认 20 条会把本用例的
        # 低优先级任务挤出页外，断言就变成在比「谁排进了前 20」而不是排序口径本身。
        res = await taskService.list_tasks(team_id=1, open_only=False, limit=100)

        ours = [t["id"] for t in res["tasks"] if t["assignee_id"] == assignee]
        assert ours == [high1.id, high2.id, normal.id, low.id]

    async def test_dal_list_tasks_sorted_by_priority_then_id(self):
        """DAL 层直接校验排序（不经过工具层）。"""
        assignee = 75
        high = await self._make_task_for(assignee, priority=TaskPriority.HIGH)
        normal = await self._make_task_for(assignee, priority=TaskPriority.NORMAL)
        low = await self._make_task_for(assignee, priority=TaskPriority.LOW)

        rows = await gtAgentTaskManager.list_tasks(team_id=1, current_owner_id=assignee)

        assert [t.id for t in rows] == [high.id, normal.id, low.id]

    async def test_list_tasks_total_is_real_total_not_page_len(self):
        """#67：`total` = 真实总数（跨页），`count` = 本页条数（被默认 limit=20 截断）。

        建 21 条未完结任务 ⇒ 不传 limit 时默认 20，故 count=20、total=21，
        Agent 可据此察觉「还有更多任务」；旧实现 total=len(tasks)=20，本用例在其下必红。
        """
        assignee = 76
        for _ in range(21):
            await self._make_task_for(assignee, status=TaskStatus.TODO)

        res = await tools.list_tasks(owner_id=assignee, _context=self._ctx())

        assert res["success"] is True
        assert res["count"] == 20
        assert res["total"] == 21
        assert len(res["tasks"]) == 20

    async def test_list_tasks_total_respects_open_only_filter(self):
        """总数与列表同一过滤口径：open_only 默认排除 DONE/CANCELLED，`total` 也不含它们。"""
        assignee = 78
        await self._make_task_for(assignee, status=TaskStatus.TODO)
        await self._make_task_for(assignee, status=TaskStatus.IN_PROGRESS)
        await self._make_task_for(assignee, status=TaskStatus.DONE)

        open_res = await tools.list_tasks(owner_id=assignee, _context=self._ctx())
        all_res = await tools.list_tasks(owner_id=assignee, open_only=False, _context=self._ctx())

        assert (open_res["count"], open_res["total"]) == (2, 2)
        assert (all_res["count"], all_res["total"]) == (3, 3)

    async def test_dal_count_tasks_shares_filters_with_list_tasks(self):
        """DAL：`count_tasks` 与 `list_tasks` 共用同一 where 构造 ⇒ 同参数下总数==列表条数。"""
        assignee = 79
        await self._make_task_for(assignee, status=TaskStatus.TODO)
        await self._make_task_for(assignee, status=TaskStatus.IN_PROGRESS)
        await self._make_task_for(assignee, status=TaskStatus.DONE)
        closed = [TaskStatus.DONE, TaskStatus.CANCELLED]

        rows = await gtAgentTaskManager.list_tasks(
            team_id=1, current_owner_id=assignee, exclude_statuses=closed, limit=20
        )
        count = await gtAgentTaskManager.count_tasks(
            team_id=1, current_owner_id=assignee, exclude_statuses=closed
        )
        count_all = await gtAgentTaskManager.count_tasks(team_id=1, current_owner_id=assignee)

        assert count == len(rows) == 2  # 同一过滤口径
        assert count_all == 3  # 不带过滤时含已完结

    async def test_event_content_truncation_detail_vs_full_event(self):
        """#65：同一条 >100 字事件，get_task_detail 截断、get_task_event 返回完整原文（互为对照）。

        旧实现（get_task_detail 回传完整 content）在本用例下必红；
        本用例同时防 #66 回归（get_task_event 是唯一不截断的原文入口）。
        """
        task = await self._make_task()
        long_note = "打回原因：" + "很长的说明" * 30
        assert len(long_note) > EVENT_CONTENT_MAX_CHARS
        await tools.update_task(task_id=task.id, note=long_note, _context=self._ctx())
        latest = (await gtAgentTaskEventManager.list_events(task.id, limit=1))[0]

        detail = await tools.get_task_detail(task_id=task.id, _context=self._ctx())
        single = await tools.get_task_event(event_id=latest.id, _context=self._ctx())

        expected = long_note[:EVENT_CONTENT_MAX_CHARS] + EVENT_TRUNCATED_SUFFIX
        detail_content = detail["task"]["events"][0]["content"]
        assert detail_content == expected
        assert detail_content != long_note
        # 同一条事件的完整原文必须由 get_task_event 取回
        assert single["event"]["id"] == latest.id
        assert single["event"]["content"] == long_note

    async def test_list_task_events_truncates_long_content(self):
        """#65：list_task_events 与 get_task_detail 共用同一截断口径。"""
        task = await self._make_task()
        long_note = "很长的说明" * 30
        await tools.update_task(task_id=task.id, note=long_note, _context=self._ctx())

        res = await tools.list_task_events(task_id=task.id, _context=self._ctx())

        expected = long_note[:EVENT_CONTENT_MAX_CHARS] + EVENT_TRUNCATED_SUFFIX
        assert res["events"][0]["content"] == expected

    async def test_get_task_detail_truncates_last_note_and_block_reason(self):
        """#65：派生字段 last_note / current_block_reason 同样按 100 字符截断。"""
        task = await self._make_task()
        long_note = "等待外部依赖：" + "很长的说明" * 30
        res_t = await tools.update_task(
            task_id=task.id, action="hold", note=long_note, _context=self._ctx()
        )
        assert res_t["success"] is True

        res = await tools.get_task_detail(task_id=task.id, _context=self._ctx())

        expected = long_note[:EVENT_CONTENT_MAX_CHARS] + EVENT_TRUNCATED_SUFFIX
        assert res["task"]["last_note"] == expected
        assert res["task"]["current_block_reason"] == expected

    # ------------------------------------------------------- B4：搁置原因出窗口 ----
    async def test_block_reason_survives_default_event_limit_of_three(self):
        """B4：搁置原因被挤出 `get_task_detail` 默认 3 条事件窗口后仍要读得出。

        工具层默认 `event_limit=3` 是展示口径；「当前搁置原因」是状态派生值，
        不该由窗口大小决定。搁置后再产生 3 条评论，窗口里一条 ON_HOLD 都没有。
        """
        task = await self._make_task()
        await transition_task(
            task, actor_id=8, from_status=TaskStatus.TODO,
            to_status=TaskStatus.ON_HOLD, content="缺少测试账号",
        )
        for i in range(3):
            await tools.update_task(task_id=task.id, note=f"评论{i}", _context=self._ctx())

        res = await tools.get_task_detail(task_id=task.id, _context=self._ctx())

        assert res["task"]["events_total"] == 5
        # 窗口里确实已经没有 ON_HOLD 事件了（否则这个用例证明不了 B4）
        assert len(res["task"]["events"]) == 3
        assert all(e["to_status"] is None for e in res["task"]["events"])
        assert res["task"]["current_block_reason"] == "缺少测试账号"

    async def test_block_reason_ignores_bare_on_hold_without_note(self):
        """B4 另一形态：没写原因的搁置不能把已有原因清空成 `''`。

        PIN-1 禁止自环（同状态不得记为流转），故「裸 ON_HOLD('')」只能经
        「恢复 → 再搁置但没写原因」产生：`ON_HOLD('缺少测试账号')` → `IN_PROGRESS('恢复')`
        → `ON_HOLD('')`。旧逻辑取窗口内最新那条 ON_HOLD 的 content ⇒ 返回 `''`，
        与「从未搁置」同形；新口径跳过空 content，回溯到最近一条有内容的原因。
        """
        task = await self._make_task()
        await transition_task(
            task, actor_id=8, from_status=TaskStatus.TODO,
            to_status=TaskStatus.ON_HOLD, content="缺少测试账号",
        )
        await transition_task(
            task, actor_id=8, from_status=TaskStatus.ON_HOLD,
            to_status=TaskStatus.IN_PROGRESS, content="恢复",
        )
        await transition_task(
            task, actor_id=8, from_status=TaskStatus.IN_PROGRESS,
            to_status=TaskStatus.ON_HOLD, content="",
        )

        res = await tools.get_task_detail(task_id=task.id, _context=self._ctx())

        assert res["task"]["events"][0]["content"] == ""
        assert res["task"]["events"][0]["to_status"] == "ON_HOLD"
        assert res["task"]["current_block_reason"] == "缺少测试账号"

    # -------------------------------------- B4 存活变异：多次搁置必须取最新那条 ----
    async def test_block_reason_takes_latest_of_multiple_holds(self):
        """多次「有原因」的搁置：必须取**最后一次**的原因，不能取第一次。

        守卫的存活变异：把 DAL `get_latest_event_with_content_by_to_status` 的
        `id.desc()` 改成 `id.asc()`，此前全量 181 条用例**全绿**——因为唯一覆盖
        「跨搁置」的用例 `test_block_reason_ignores_bare_on_hold_without_note`
        只回溯到唯一一条有内容的 ON_HOLD，取最新取最旧同值。

        真库后果：`IN_PROGRESS → ON_HOLD('原因A-第一次搁置')` → 恢复 →
        `ON_HOLD('原因B-第二次搁置')`，Agent 的 `get_task_detail` 会读到
        **"原因A-第一次搁置"**，拿上一次的搁置原因去推进——真实的错误信息泄漏。

        可红性：`id.desc()` → `id.asc()` 时，下面断言从
        `'原因B-第二次搁置'` 变成 `'原因A-第一次搁置'` ⇒ 失败。
        """
        task = await self._make_task()
        await transition_task(
            task, actor_id=8, from_status=TaskStatus.TODO,
            to_status=TaskStatus.ON_HOLD, content="原因A-第一次搁置",
        )
        await transition_task(
            task, actor_id=8, from_status=TaskStatus.ON_HOLD,
            to_status=TaskStatus.IN_PROGRESS, content="恢复",
        )
        await transition_task(
            task, actor_id=8, from_status=TaskStatus.IN_PROGRESS,
            to_status=TaskStatus.ON_HOLD, content="原因B-第二次搁置",
        )

        res = await tools.get_task_detail(task_id=task.id, _context=self._ctx())

        reason = res["task"]["current_block_reason"]
        assert reason == "原因B-第二次搁置", (
            f"多次搁置应取最近一条 ON_HOLD 的原因（期望 '原因B-第二次搁置'），"
            f"实际取到 {reason!r}；"
            f"取到 '原因A-第一次搁置' 说明排序方向反了（id.asc 存活变异）"
        )
        # 两次搁置事件都真的在库里（否则上面断言证明不了「取最新」）
        all_ev = await gtAgentTaskEventManager.list_events(task.id, limit=100)
        hold_ids = [e.id for e in all_ev if e.to_status == TaskStatus.ON_HOLD]
        assert len(hold_ids) == 2
        assert hold_ids[0] > hold_ids[1]  # list_events 降序，最新在前

    async def test_block_reason_backtracks_to_latest_non_empty_hold(self):
        """反向：最后一次搁置没写原因时，回溯到**最近一条有内容**的搁置。

        三段搁置：`ON_HOLD('原因A')` → 恢复 → `ON_HOLD('原因B')` → 恢复 →
        `ON_HOLD('')`。正确结果是「原因B」，不是「原因A」、也不是 `''`。

        `gtAgentTaskEventManager.py:99-100` 已登记这条回溯边界（空 content 无法区分
        「忘了写」与「就是旧原因」），本用例**固化它，不修改实现**。

        可红性（双变异）：
          - `id.desc()` → `id.asc()` ⇒ 取到 `'原因A'` ⇒ 失败；
          - 去掉 `content != ''` 条件 ⇒ 取到 `''` ⇒ 失败。
        """
        task = await self._make_task()
        for from_status, to_status, content in (
            (TaskStatus.TODO, TaskStatus.ON_HOLD, "原因A-第一次搁置"),
            (TaskStatus.ON_HOLD, TaskStatus.IN_PROGRESS, "恢复1"),
            (TaskStatus.IN_PROGRESS, TaskStatus.ON_HOLD, "原因B-第二次搁置"),
            (TaskStatus.ON_HOLD, TaskStatus.IN_PROGRESS, "恢复2"),
            (TaskStatus.IN_PROGRESS, TaskStatus.ON_HOLD, ""),
        ):
            await transition_task(
                task, actor_id=8, from_status=from_status,
                to_status=to_status, content=content,
            )

        res = await tools.get_task_detail(task_id=task.id, _context=self._ctx())

        reason = res["task"]["current_block_reason"]
        assert reason == "原因B-第二次搁置", (
            f"最后一搁置无内容时应回溯到最近一条有内容的原因（'原因B-第二次搁置'），"
            f"实际取到 {reason!r}：'' 说明空 content 被当成原因，"
            f"'原因A-第一次搁置' 说明排序方向反了"
        )

    async def test_block_reason_honours_truncate_content_false(self):
        """`truncate_content=False`（Web 口径）时搁置原因必须是**完整原文**。

        守卫的第二个存活变异：把 `current_block_reason` 末尾的
        `return _truncate_event_content(content) if truncate_content else content`
        改成无条件截断（忽略入参），此前全量 181 条用例**全绿**——
        既有截断用例 `test_get_task_detail_truncates_last_note_and_block_reason`
        只走 `truncate_content=True`（默认）方向，False 方向对 `current_block_reason`
        **零覆盖**（`TestTaskEventFullContent` 只断言了 `last_note` 与 `events`）。

        真库后果：Web 时间线看到的是被截到 100 字 + `…(已截断)` 的搁置原因，
        与 `TASK_EVENT_APPENDED` 推送的完整原文不一致。

        前提（否则断言会落在 `None` 上恒真）：任务必须真推进到 `ON_HOLD`——
        `taskService.current_block_reason` 第一行就是非 ON_HOLD 直接 `return None`。
        故走 `transition_task` 真走路，不用固定 `status='TODO'` 的 seed 辅助。

        可红性：
          - 忽略 `truncate_content` 恒截断 ⇒ 第二个断言失败（取到截断串）；
          - 恒不截断 ⇒ 第一个断言失败。
        """
        long_reason = "等待外部依赖：" + "很长的说明" * 30
        assert len(long_reason) > EVENT_CONTENT_MAX_CHARS  # 前提：确实超长

        task = await self._make_task()
        await transition_task(
            task, actor_id=8, from_status=TaskStatus.TODO,
            to_status=TaskStatus.ON_HOLD, content=long_reason,
        )

        # Agent 口径（默认 True）：截断 + 省略标记
        agent_view = await taskService.get_task(team_id=1, task_id=task.id)
        truncated = long_reason[:EVENT_CONTENT_MAX_CHARS] + EVENT_TRUNCATED_SUFFIX
        assert agent_view["task"]["current_block_reason"] == truncated

        # Web 口径（False）：完整原文
        web_view = await taskService.get_task(
            team_id=1, task_id=task.id, truncate_content=False
        )
        reason = web_view["task"]["current_block_reason"]
        assert reason == long_reason, (
            f"truncate_content=False 时搁置原因应为完整原文（{len(long_reason)} 字符），"
            f"实际取到 {len(reason) if isinstance(reason, str) else reason!r}："
            f"被截断说明实现忽略了 truncate_content 入参"
        )


class TestListTasksTitleKeywordRealDb(ServiceTestCase):
    """`title_keyword` 的**真实库**链路：标题子串匹配进 SQL、`total` 同口径。

    单列一类的理由：单元用例用 `AsyncMock` 截获 DAL kwargs，只能证明「参数透传对了」，
    证明不了 `LIKE` 真的按标题、真的按 team 收敛、真的和 `count` 同一口径。
    真实库上任何一环坏掉（漏 team 过滤、`count` 忘了带 title_keyword、
    `%` / `_` 没转义成通配符），mock 用例都发现不了。
    """

    TEAM = "title_keyword_real_team"

    @classmethod
    async def async_setup_class(cls):
        db_path = cls._get_test_db_path()
        await ormService.startup(db_path)

        team = await gtTeamManager.save_team(GtTeam(name=cls.TEAM))
        cls.team_id = team.id
        template = await gtRoleTemplateManager.save_role_template(
            GtRoleTemplate(name="title_keyword_real_role", soul="soul")
        )
        cls.role_template_id = template.id

        await gtAgentManager.batch_save_agents(
            team.id,
            [
                GtAgent(team_id=team.id, name="gateway_dev", role_template_id=template.id),
                GtAgent(team_id=team.id, name="togo_dev", role_template_id=template.id),
            ],
        )
        agents = await gtAgentManager.get_team_all_agents(team.id)
        cls.agent_ids = {a.name: a for a in agents}

        # 建部门树，让调用者成为 Root Leader：`title_keyword` 不给 owner_id 时
        # 工具层默认 `view="team"`，而「能不能看全团队」由部门树决定（无树的团队会
        # 降级成只看自己，本类的判据就从「LIKE 匹配对不对」跑偏成「权限对不对」）。
        await gtDeptManager.save_dept(
            team_id=team.id,
            name="root",
            responsibility="",
            parent_id=None,
            manager_id=cls.agent_ids["gateway_dev"].id,
            agent_ids=[cls.agent_ids["gateway_dev"].id, cls.agent_ids["togo_dev"].id],
        )

        # 三个任务：两个标题含「登录」，一个不含；其中两个执行人不同
        cls.task_login_a = await create_task_with_event(
            GtAgentTask(
                team_id=team.id,
                title="登录模块联调",
                assignee_id=cls.agent_ids["gateway_dev"].id,
                creator_id=cls.agent_ids["gateway_dev"].id,
                status=TaskStatus.TODO,
            )
        )
        cls.task_login_b = await create_task_with_event(
            GtAgentTask(
                team_id=team.id,
                title="登录页样式调整",
                assignee_id=cls.agent_ids["togo_dev"].id,
                creator_id=cls.agent_ids["togo_dev"].id,
                status=TaskStatus.TODO,
                current_stage=0,
                current_owner_id=cls.agent_ids["togo_dev"].id,
            )
        )
        cls.task_pay = await create_task_with_event(
            GtAgentTask(
                team_id=team.id,
                title="支付对账",
                assignee_id=cls.agent_ids["gateway_dev"].id,
                creator_id=cls.agent_ids["gateway_dev"].id,
                status=TaskStatus.TODO,
            )
        )

    @classmethod
    async def async_teardown_class(cls):
        await ormService.shutdown()

    def _ctx(self, *, tool_name: str = "list_tasks") -> ToolCallContext:
        return ToolCallContext(
            agent_id=self.agent_ids["gateway_dev"].id, team_id=self.team_id, tool_name=tool_name
        )

    async def test_title_keyword_matches_title_substring(self):
        """搜「登录」⇒ 只命中两个标题含「登录」的任务，标题不含的排除在外。"""
        res = await tools.list_tasks(title_keyword="登录", _context=self._ctx())

        assert res["success"] is True
        ids = {t["id"] for t in res["tasks"]}
        assert ids == {self.task_login_a.id, self.task_login_b.id}
        assert self.task_pay.id not in ids
        assert res["total"] == 2

    async def test_title_keyword_is_not_agent_name_search(self):
        """关键字只对**标题**生效，不匹配执行人名字。

        搜成员名 `gateway_dev` 不命中任何任务标题 ⇒ 空列表。
        若实现退化成人名搜索，这里会命中 gateway_dev 的执行任务而变红。
        """
        res = await tools.list_tasks(title_keyword="gateway_dev", _context=self._ctx())

        assert res["success"] is True
        assert res["tasks"] == []
        assert res["total"] == 0

    async def test_title_keyword_no_match_returns_empty_not_whole_team(self):
        """搜不存在的标题片段 ⇒ **空列表**，不退化成一页全部任务。"""
        res = await tools.list_tasks(title_keyword="查无此任务确实不存在", _context=self._ctx())

        assert res["success"] is True
        assert res["tasks"] == []
        assert res["count"] == 0
        assert res["total"] == 0

    async def test_title_keyword_ascii_case_insensitive(self):
        """ASCII 大小写不敏感（SQLite 的 LIKE 对 ASCII 不区分大小写）。

        用英文标题验证一次，避免中文字符串掩盖「小写归一漏了」这类问题。
        """
        task_en = await create_task_with_event(
            GtAgentTask(
                team_id=self.team_id,
                title="Fix Login Redirect",
                assignee_id=self.agent_ids["togo_dev"].id,
                creator_id=self.agent_ids["togo_dev"].id,
                status=TaskStatus.TODO,
                current_stage=0,
                current_owner_id=self.agent_ids["togo_dev"].id,
            )
        )
        try:
            res = await tools.list_tasks(title_keyword="login", _context=self._ctx())
            assert [t["id"] for t in res["tasks"]] == [task_en.id]
        finally:
            await GtAgentTask.delete().where(GtAgentTask.id == task_en.id).aio_execute()

    async def test_title_keyword_percent_is_literal_not_wildcard(self):
        """`%` 按字面匹配，不当通配符 —— 否则搜 `%` 会返回全部任务。"""
        task_pct = await create_task_with_event(
            GtAgentTask(
                team_id=self.team_id,
                title="覆盖率提升到 80% 以上",
                assignee_id=self.agent_ids["togo_dev"].id,
                creator_id=self.agent_ids["togo_dev"].id,
                status=TaskStatus.TODO,
                current_stage=0,
                current_owner_id=self.agent_ids["togo_dev"].id,
            )
        )
        try:
            res = await tools.list_tasks(title_keyword="80%", _context=self._ctx())
            assert [t["id"] for t in res["tasks"]] == [task_pct.id]

            # 单个 `%` 若被当成通配符，会匹配全部任务（含不含 `%` 的引流任务）
            res_pct = await tools.list_tasks(title_keyword="%", _context=self._ctx())
            assert [t["id"] for t in res_pct["tasks"]] == [task_pct.id]
        finally:
            await GtAgentTask.delete().where(GtAgentTask.id == task_pct.id).aio_execute()

    async def test_title_keyword_does_not_leak_across_teams(self):
        """标题匹配只在**本团队**范围内 —— 外团队标题含「登录」的任务不能出现。"""
        other = await gtTeamManager.save_team(GtTeam(name="title_keyword_other_team"))
        await gtAgentManager.batch_save_agents(
            other.id,
            [GtAgent(team_id=other.id, name="other_dev", role_template_id=self.role_template_id)],
        )
        other_agents = await gtAgentManager.get_team_all_agents(other.id)
        other_agent_id = other_agents[0].id
        other_task = await create_task_with_event(
            GtAgentTask(
                team_id=other.id,
                title="登录模块联调（外团队）",
                assignee_id=other_agent_id,
                creator_id=other_agent_id,
                status=TaskStatus.TODO,
            )
        )
        try:
            res = await tools.list_tasks(title_keyword="登录", _context=self._ctx())

            ids = {t["id"] for t in res["tasks"]}
            assert other_task.id not in ids
            assert ids == {self.task_login_a.id, self.task_login_b.id}
        finally:
            await GtAgentTask.delete().where(GtAgentTask.id == other_task.id).aio_execute()

    async def test_title_keyword_total_matches_count(self):
        """`total`（跨页总数）与 `count`（本页条数）走同一过滤口径：都是 2。"""
        res = await tools.list_tasks(title_keyword="登录", limit=1, _context=self._ctx())

        assert res["count"] == 1
        assert res["total"] == 2
        assert res["limit"] == 1



class TestListTasksParticipatedViewRealDb(ServiceTestCase):
    """`view="participated"` 的**真实库**链路：不得塌陷成 `holding`（架构组复核缺陷）。

    为什么单列真库类：单元用例用 `AsyncMock` 截获 DAL kwargs，只能证明「参数透传对了」；
    #417 的缺陷恰恰是**参数传错了**——`participated` 多传了 `current_owner_id`，而 DAL 里
    `current_owner_id` 与 `participated_ids` 是两个独立 `where()`（AND，见
    `test_participated_ids_combines_with_current_owner_as_and`），于是 `participated ≡ holding`。
    旧单测还把错口径断言成了规范，所以「两层各自绿」挡不住它。

    本类把参与的**三种身份拆开**，各自独立断言（红时能指认是哪一种丢了）：
      A 仅创建人（creator=me，节点全不含我，棒在别人手上）
      B 仅历史持棒人（我曾是节点 0 负责人，棒已交到别人）
      C 仅未来节点负责人（我是节点 1 负责人，棒还在节点 0 的别人手上）
    外加 `holding` 反向对照与一条完全无关的任务做排除。
    """

    TEAM = "participated_view_real_team"

    @classmethod
    async def async_setup_class(cls):
        db_path = cls._get_test_db_path()
        await ormService.startup(db_path)

        team = await gtTeamManager.save_team(GtTeam(name=cls.TEAM))
        cls.team_id = team.id
        template = await gtRoleTemplateManager.save_role_template(
            GtRoleTemplate(name="participated_view_role", soul="soul")
        )
        await gtAgentManager.batch_save_agents(
            team.id,
            [
                GtAgent(team_id=team.id, name="pv_me", role_template_id=template.id),
                GtAgent(team_id=team.id, name="pv_other", role_template_id=template.id),
                GtAgent(team_id=team.id, name="pv_third", role_template_id=template.id),
            ],
        )
        agents = {a.name: a.id for a in await gtAgentManager.get_team_all_agents(team.id)}
        me, other, third = agents["pv_me"], agents["pv_other"], agents["pv_third"]
        cls.me, cls.other, cls.third = me, other, third

        # t_holding：creator=me 且棒在我手上 ⇒ holding 唯一应命中的一条
        cls.t_holding = await cls._make_task(
            "participated-holding",
            creator=me,
            current_owner=me,
            current_stage=0,
            stages=[
                {"owner_id": me, "node_type": StageNodeType.EXECUTION},
                {"owner_id": third, "node_type": StageNodeType.REVIEW},
            ],
        )
        # A 仅创建人：我建的，但节点全不含我、棒在 other 手上 ⇒ 只能靠 creator_id 命中
        cls.t_creator_only = await cls._make_task(
            "participated-creator-only",
            creator=me,
            current_owner=other,
            current_stage=0,
            stages=[
                {"owner_id": other, "node_type": StageNodeType.EXECUTION},
                {"owner_id": third, "node_type": StageNodeType.REVIEW},
            ],
        )
        # B 仅历史持棒人：我曾是节点 0 负责人，棒已交到 third（current_stage=1）
        cls.t_past_holder = await cls._make_task(
            "participated-past-holder",
            creator=other,
            current_owner=third,
            current_stage=1,
            stages=[
                {"owner_id": me, "node_type": StageNodeType.EXECUTION},
                {"owner_id": third, "node_type": StageNodeType.REVIEW},
            ],
        )
        # C 仅未来节点负责人：我是节点 1 负责人，棒还在节点 0 的 other 手上
        cls.t_future_node = await cls._make_task(
            "participated-future-node",
            creator=other,
            current_owner=other,
            current_stage=0,
            stages=[
                {"owner_id": other, "node_type": StageNodeType.EXECUTION},
                {"owner_id": me, "node_type": StageNodeType.EXECUTION},
            ],
        )
        # D 完全无关：creator / 持棒 / 全部节点都不含我 ⇒ 任何视角都不得命中
        cls.t_unrelated = await cls._make_task(
            "participated-unrelated",
            creator=other,
            current_owner=other,
            current_stage=0,
            stages=[
                {"owner_id": other, "node_type": StageNodeType.EXECUTION},
                {"owner_id": third, "node_type": StageNodeType.REVIEW},
            ],
        )

    @classmethod
    async def async_teardown_class(cls):
        await ormService.shutdown()

    @classmethod
    async def _make_task(
        cls, title: str, *, creator: int, current_owner: int, current_stage: int, stages: list
    ) -> GtAgentTask:
        task = GtAgentTask(
            team_id=cls.team_id,
            title=title,
            assignee_id=stages[0]["owner_id"],
            creator_id=creator,
            status=TaskStatus.IN_PROGRESS,
            current_stage=current_stage,
            current_owner_id=current_owner,
        )
        task = await create_task_with_event(task, with_stages=False)
        await gtAgentTaskStageManager.create_stages(task.id, stages)
        return task

    async def _ids(self, **view_kwargs) -> set:
        res = await taskService.list_tasks(
            team_id=self.team_id,
            owner_id=self.me,
            caller_id=self.me,
            open_only=False,
            limit=50,
            **view_kwargs,
        )
        assert res["success"] is True, res
        return {t["id"] for t in res["tasks"]}

    def _expected_participated(self) -> set:
        """participated 视图的**精确**期望集合：holding + 另三种身份各一条（unrelated 排除）。"""
        return {
            self.t_holding.id,
            self.t_creator_only.id,
            self.t_past_holder.id,
            self.t_future_node.id,
        }

    async def test_participated_hits_creator_only(self):
        """A 仅创建人：creator=me、节点全不含我、棒在别人手上 ⇒ 必须命中。

        #423：断言做成**精确集合相等**，不再只 `in`。单侧 `in` 在「视图退化成全团队」时
        仍然绿，只能靠 `test_participated_superset_of_holding_by_exactly_three_identities`
        兜底 —— 那条一旦被删/被改，这条就退化成恒真。改成相等后本条自足。
        """
        ids = await self._ids(view="participated")

        assert self.t_creator_only.id in ids, "「我建已交棒」的单被 AND 掉了（participated 塌陷成 holding）"
        assert ids == self._expected_participated(), f"参与面既不能漏也不能多：{ids}"

    async def test_participated_hits_past_holder(self):
        """B 仅历史持棒人：我曾是节点 0 负责人，棒已交出 ⇒ 必须命中（同样精确相等，理由见上条）。"""
        ids = await self._ids(view="participated")

        assert self.t_past_holder.id in ids, "「我是历史持棒人」的单被 AND 掉了"
        assert ids == self._expected_participated(), f"参与面既不能漏也不能多：{ids}"

    async def test_participated_hits_future_node_owner(self):
        """C 仅未来节点负责人：我是节点 1 负责人、棒还在节点 0 ⇒ 必须命中（同样精确相等）。"""
        ids = await self._ids(view="participated")

        assert self.t_future_node.id in ids, "「我是中间/未来节点负责人」的单被 AND 掉了"
        assert ids == self._expected_participated(), f"参与面既不能漏也不能多：{ids}"

    async def test_participated_excludes_unrelated(self):
        """D 完全无关的任务不得出现在参与面里（防止视图退化成「全团队」）。"""
        ids = await self._ids(view="participated")

        assert self.t_unrelated.id not in ids

    async def test_holding_only_hits_task_currently_in_my_hand(self):
        """**反向对照**：`holding` 只命中「此刻棒在我手上」的一条。

        它在修复前也是绿的 ⇒ 只证明「修复没把 holding 弄坏」，**不能**证明 participated 被修好；
        两类断言必须分开看。
        """
        ids = await self._ids(view="holding")

        assert ids == {self.t_holding.id}
        assert self.t_creator_only.id not in ids
        assert self.t_past_holder.id not in ids
        assert self.t_future_node.id not in ids

    async def test_participated_superset_of_holding_by_exactly_three_identities(self):
        """`holding ⊂ participated`，且差集**恰为那三种身份**（指认差异，不只看非空）。"""
        participated = await self._ids(view="participated")
        holding = await self._ids(view="holding")

        assert holding < participated, "participated 必须是 holding 的严格超集"
        assert participated - holding == {
            self.t_creator_only.id,
            self.t_past_holder.id,
            self.t_future_node.id,
        }

    async def test_participated_total_matches_list(self):
        """`total`（跨页总数）与列表同一口径：4 条。"""
        res = await taskService.list_tasks(
            team_id=self.team_id,
            view="participated",
            owner_id=self.me,
            caller_id=self.me,
            open_only=False,
            limit=50,
        )

        assert res["count"] == 4
        assert res["total"] == 4
