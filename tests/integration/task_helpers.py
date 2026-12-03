"""集成测试用的任务写入辅助。

DAL 已瘦身为「保存原语」；事务边界用公共的 `model.dbModel.base.atomic()`，
事件由 service 构造。测试里需要造「任务 + 事件」时，用这里的辅助函数复现
service 的写法即可，避免每个用例重复拼装事务块。

**注意**：这些辅助只写库、不推送 messageBus——测试断言事件落库，
推送行为由 `tests/unit/service/test_task_service.py` 覆盖。

**节点链（#459）**：生产侧已删除「按 v2 字段合成节点链」的兜底，缺链时
`taskService._load_stages` 直接抛 `task_stage_missing`。因此这里造数必须**同时写节点行**，
否则用例会红在「任务没有链」而不是它真正想验的行为上。
"""
from __future__ import annotations

from constants import StageNodeType, StageStatus, TaskStatus
from dal.db import gtAgentTaskEventManager, gtAgentTaskManager, gtAgentTaskStageManager
from model.dbModel.base import atomic
from model.dbModel.gtAgentTask import GtAgentTask


def stage_rows_for_task(task: GtAgentTask) -> list[dict]:
    """按 v2 字段造出与任务状态自洽的节点链（**测试造数**，不是生产判据）。

    节点构成与迁移 `0022` 一致：节点 0 = `EXECUTION(assignee_id)`，`reviewer_id` 非空时
    补节点 1 = `REVIEW(reviewer_id)`。当前节点状态按顶层状态给出：

    - `DONE` ⇒ 全链 `APPROVED`；
    - `IN_PROGRESS` ⇒ 当前节点 `ACTIVE`（已认领）；
    - `REVIEWING` ⇒ 审核节点 `ACTIVE`（已接手；「刚交棒未认领」这种 v3 真实形态由用例显式造）；
    - `PENDING` ⇒ 当前节点 `WAITING`（依赖闸门 / 创建即搁置）；
    - 其余（`TODO` / `ON_HOLD` / `CANCELLED`）⇒ 当前节点 `READY`（轮到、未认领）。

    需要其它形态（审核节点 `READY`、多段执行链等）的用例请显式 `create_stages`，不要改这里。
    """
    cursor = max(0, task.current_stage or 0)
    specs = [(StageNodeType.EXECUTION, task.assignee_id)]
    if getattr(task, "reviewer_id", None) is not None:
        specs.append((StageNodeType.REVIEW, task.reviewer_id))

    rows: list[dict] = []
    for index, (node_type, owner_id) in enumerate(specs):
        if task.status == TaskStatus.DONE or index < cursor:
            stage_status = StageStatus.APPROVED
        elif index > cursor:
            stage_status = StageStatus.WAITING
        elif task.status == TaskStatus.IN_PROGRESS:
            stage_status = StageStatus.ACTIVE
        elif task.status == TaskStatus.REVIEWING:
            stage_status = StageStatus.ACTIVE
        elif task.status == TaskStatus.PENDING:
            stage_status = StageStatus.WAITING
        else:
            stage_status = StageStatus.READY
        rows.append({
            "stage_index": index,
            "node_type": node_type,
            "owner_id": owner_id,
            "name": "",
            "stage_status": stage_status,
        })
    return rows


async def create_task_with_event(task: GtAgentTask, *, with_stages: bool = True) -> GtAgentTask:
    """插入任务 + 节点行 + 创建事件（同事务），返回含主键的任务对象。

    `with_stages=False` 供「自己构造多节点链」的用例使用：它们随后会显式
    `gtAgentTaskStageManager.create_stages(...)`，默认补链会撞
    `agent_task_stages(task_id, stage_index)` 唯一约束。
    """
    async with atomic():
        await gtAgentTaskManager.save_task(task, force_insert=True)
        if with_stages:
            await gtAgentTaskStageManager.create_stages(task.id, stage_rows_for_task(task))
        await gtAgentTaskEventManager.append_event(
            task.id,
            task.creator_id,
            from_status=None,
            to_status=task.status,
            content='',
        )
    return task


async def transition_task(
    task: GtAgentTask,
    *,
    actor_id: int,
    from_status: TaskStatus,
    to_status: TaskStatus,
    content: str = '',
) -> GtAgentTask:
    """更新主表状态 + 追加流转事件（同事务），返回任务对象。

    只改主表状态，**不动节点链**——需要「节点与状态一起变」的用例请显式调
    `gtAgentTaskStageManager.update_stage_statuses`，否则会造出「状态说已认领、
    节点还是 READY」的不自洽数据（#459 之后 `_is_claimed` 只看链，这种数据会前后矛盾）。
    """
    async with atomic():
        task.status = to_status
        await gtAgentTaskManager.save_task(task, only=[GtAgentTask.status])
        await gtAgentTaskEventManager.append_event(
            task.id,
            actor_id,
            from_status=from_status,
            to_status=to_status,
            content=content,
        )
    return task
