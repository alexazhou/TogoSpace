from __future__ import annotations

import datetime

import peewee

from constants import TaskPriority, TaskStatus
from model.dbModel.gtAgentTask import GtAgentTask

# `list_tasks` 的排序口径（值即标识符，便于日志与测试直接比对）。
# 默认值必须是「优先级优先」——团队级列表（`TeamTasksHandler`）依赖的既有顺序，
# 其他顺序只能显式要求，见 `list_tasks` 的 docstring。
ORDER_PRIORITY_FIRST = "priority_first"
ORDER_ID_DESC = "id_desc"
# 「最近修改在前」：Agent 任务卡列表用这个口径（谁刚被改过谁在最上面）。
ORDER_UPDATED_DESC = "updated_desc"

# `priority` 以字符串（'HIGH'/'NORMAL'/'LOW'）落库，直接对字段排序会退化成字典序
# （NORMAL > LOW > HIGH，HIGH 反而排最后）。用**显式权重映射**定义优先级顺序，
# 并由映射生成 Case 表达式：新增 `TaskPriority` 枚举值却忘记配权重时，
# 回归测试（`tests/unit/dal/test_gt_agent_task_manager.py`）会直接转红，
# 而不是让新值静默落到 `default=0`、被排到所有已登记优先级之后。
_PRIORITY_WEIGHT_MAP: dict[TaskPriority, int] = {
    TaskPriority.HIGH: 3,
    TaskPriority.NORMAL: 2,
    TaskPriority.LOW: 1,
}

_PRIORITY_WEIGHT = peewee.Case(
    None,
    tuple(
        (GtAgentTask.priority == priority, weight)
        for priority, weight in _PRIORITY_WEIGHT_MAP.items()
    ),
    default=0,
)


async def save_task(
    task: GtAgentTask,
    *,
    force_insert: bool = False,
    only: list | None = None,
) -> GtAgentTask:
    """保存任务（全量插入 / 按字段局部更新）。

    **不自带事务**，需要与事件同生共死时由调用方用
    `model.dbModel.base.atomic()` 包住（跨表公共事务边界）。
    `only` 非空时会自动刷新 `updated_at`。
    """
    if force_insert:
        await task.aio_save(force_insert=True)
        return task
    if only:
        task.updated_at = datetime.datetime.now()
        if GtAgentTask.updated_at not in only:
            only = list(only) + [GtAgentTask.updated_at]
        await task.aio_save(only=only)
        return task
    await task.aio_save()
    return task


async def get_task(task_id: int) -> GtAgentTask | None:
    """按主键查询任务。"""
    return await GtAgentTask.aio_get_or_none(GtAgentTask.id == task_id)


def _filtered_task_query(
    team_id: int,
    *,
    status: TaskStatus | list[TaskStatus] | None = None,
    exclude_statuses: list[TaskStatus] | None = None,
    title_keyword: str | None = None,
    current_owner_id: int | None = None,
    upcoming_task_ids: list[int] | None = None,
    participated_ids: list[int] | None = None,
    stage_task_ids: list[int] | None = None,
):
    """构造任务过滤条件（`list_tasks` 与 `count_tasks` **共用同一 where 构造**）。

    保证「本页列表」与「跨页总数」永远按同一口径筛选，不会两处走偏。

    `participated_ids` 是 v3 的「参与过」过滤（取代旧的 `agent_ids`）：

        `creator_id ∈ ids` OR `current_owner_id ∈ ids` OR `id ∈ stage_task_ids`

    旧口径 `(assignee_id IN ids) | (reviewer_id IN ids)` 有两个硬伤：中间执行/审核节点的
    负责人被完全漏掉（多段接力链上 B 既不是 assignee 也不是 reviewer），以及任务交棒后
    仍按旧 assignee 命中。`stage_task_ids` 由调用方用
    `gtAgentTaskStageManager.get_task_ids_by_stage_owner` 算好传进来，DAL 不做跨表子查询。

    `stage_task_ids` 与 `participated_ids` **正交**（两者都可独立生效）：`participated_ids`
    给出时它并入上面的 OR 条件；`participated_ids is None` 时它单独作为 `id IN (...)` 过滤。
    `None` 与空列表语义不同——`None` = 不按该维度过滤，空列表 = 该维度无命中（恒假）。

    `current_owner_id` 是「当前持棒人」精确过滤；`upcoming_task_ids` 是「后续节点
    WAITING 且负责人是我」的任务 id，二者同时给出时取 **OR**（`view="upcoming"`）。

    `status` 接受**单值或列表**：列表走 `IN`（任一命中），单值仍走 `==`。
    `title_keyword` 按任务标题子串匹配，空串由调用方拦掉（`LIKE '%%'` 会匹配全部）。
    """
    query = GtAgentTask.select().where(GtAgentTask.team_id == team_id)
    if isinstance(status, list):
        if status:  # 空列表不能进 IN（peewee 会生成恒假条件，语义上也应由调用方拦掉）
            query = query.where(GtAgentTask.status.in_(status))
    elif status is not None:
        query = query.where(GtAgentTask.status == status)
    if exclude_statuses:
        query = query.where(GtAgentTask.status.not_in(exclude_statuses))
    if title_keyword is not None:
        query = query.where(GtAgentTask.title.contains(title_keyword))

    if participated_ids is not None:
        # 空集合 = 什么都没参与 ⇒ 恒假条件（不能用 `id.in_([])`，peewee 的 IN () 行为由
        # 方言决定，显式写 `False` 更明确）
        condition = peewee.SQL("0 = 1") if not participated_ids else (
            (GtAgentTask.creator_id.in_(participated_ids))
            | (GtAgentTask.current_owner_id.in_(participated_ids))
        )
        if stage_task_ids:
            condition = condition | (GtAgentTask.id.in_(stage_task_ids))
        query = query.where(condition)
    elif stage_task_ids is not None:
        # `participated_ids` 未给 ⇒ 只按「节点负责人命中」过滤（两参数正交）。修复前本段嵌在
        # 上面的 `if` 里，单独传 `stage_task_ids` 会被静默丢弃并返回全团队。空列表语义与空
        # `participated_ids` 对齐：恒假（不能直接 `id.in_([])`，方言相关）。
        query = query.where(
            GtAgentTask.id.in_(stage_task_ids) if stage_task_ids else peewee.SQL("0 = 1")
        )

    if current_owner_id is not None:
        if upcoming_task_ids:
            # view="upcoming"：当前持棒 **OR** 后续节点包含我（WAITING 节点）
            query = query.where(
                (GtAgentTask.current_owner_id == current_owner_id)
                | (GtAgentTask.id.in_(upcoming_task_ids))
            )
        else:
            query = query.where(GtAgentTask.current_owner_id == current_owner_id)
    elif upcoming_task_ids:
        query = query.where(GtAgentTask.id.in_(upcoming_task_ids))
    return query


def _task_ordering(order: str) -> tuple:
    """把排序标识符翻译成 peewee 排序表达式。

    - `ORDER_PRIORITY_FIRST`（默认）：`priority desc, id asc` —— **与新增 `order` 参数前一致**；
    - `ORDER_ID_DESC`：`id desc`（按创建顺序最新在前）；
    - `ORDER_UPDATED_DESC`：`updated_at desc, id desc`（**最近修改在前**；
      同一时间戳（SQLite 精度内撞车）时用 id desc 兜底，保证顺序稳定且偏新）。
    非法值抛 `ValueError`：排序写错不该静默兜底成一个「看起来正常」的顺序。
    """
    if order == ORDER_PRIORITY_FIRST:
        return (_PRIORITY_WEIGHT.desc(), GtAgentTask.id.asc())
    if order == ORDER_ID_DESC:
        return (GtAgentTask.id.desc(),)
    if order == ORDER_UPDATED_DESC:
        return (GtAgentTask.updated_at.desc(), GtAgentTask.id.desc())
    raise ValueError(
        f"不支持的排序方式：{order}，有效值为 {ORDER_PRIORITY_FIRST} / {ORDER_ID_DESC} / {ORDER_UPDATED_DESC}"
    )


async def list_tasks(
    team_id: int,
    *,
    status: TaskStatus | list[TaskStatus] | None = None,
    exclude_statuses: list[TaskStatus] | None = None,
    limit: int = 20,
    title_keyword: str | None = None,
    order: str = ORDER_PRIORITY_FIRST,
    current_owner_id: int | None = None,
    upcoming_task_ids: list[int] | None = None,
    participated_ids: list[int] | None = None,
    stage_task_ids: list[int] | None = None,
) -> list[GtAgentTask]:
    """按条件查询任务列表（过滤口径见 `_filtered_task_query`）。

    `order` 决定排序，**默认值与新增该参数前完全一致**——`taskService.list_tasks`
    同时被 Web 列表接口使用，改默认值会静默翻掉前端顺序。
    """
    query = (
        _filtered_task_query(
            team_id,
            status=status,
            exclude_statuses=exclude_statuses,
            title_keyword=title_keyword,
            current_owner_id=current_owner_id,
            upcoming_task_ids=upcoming_task_ids,
            participated_ids=participated_ids,
            stage_task_ids=stage_task_ids,
        )
        .order_by(*_task_ordering(order))
        .limit(limit)
    )
    return list(await query.aio_execute())


async def count_tasks(
    team_id: int,
    *,
    status: TaskStatus | list[TaskStatus] | None = None,
    exclude_statuses: list[TaskStatus] | None = None,
    title_keyword: str | None = None,
    current_owner_id: int | None = None,
    upcoming_task_ids: list[int] | None = None,
    participated_ids: list[int] | None = None,
    stage_task_ids: list[int] | None = None,
) -> int:
    """统计符合条件的任务**总数**（跨页；不受 `limit` 影响，与 `list_tasks` 同一过滤口径）。"""
    return await _filtered_task_query(
        team_id,
        status=status,
        exclude_statuses=exclude_statuses,
        title_keyword=title_keyword,
        current_owner_id=current_owner_id,
        upcoming_task_ids=upcoming_task_ids,
        participated_ids=participated_ids,
        stage_task_ids=stage_task_ids,
    ).aio_count()


async def list_pending_dependents(team_id: int, dep_task_id: int) -> list[GtAgentTask]:
    """返回 team 内 `status=PENDING` 且 `depends_on` 含 `dep_task_id` 的任务（下游依赖）。"""
    rows = await (
        GtAgentTask
        .select()
        .where((GtAgentTask.team_id == team_id) & (GtAgentTask.status == TaskStatus.PENDING))
        .aio_execute()
    )
    return [t for t in rows if dep_task_id in (t.depends_on or [])]


async def get_tasks_by_ids(task_ids: list[int]) -> list[GtAgentTask]:
    """批量查询任务（用于依赖状态检查）。"""
    if not task_ids:
        return []
    return list(
        await GtAgentTask.select()
        .where(GtAgentTask.id.in_(task_ids))  # type: ignore[attr-defined]
        .aio_execute()
    )


async def get_first_active_task(agent_id: int) -> GtAgentTask | None:
    """获取 Agent 当前持棒的最早任务（按 ID 升序）；没有则 None。

    唯一真值（设计 §4.1）：`current_owner_id == agent_id AND status IN (TODO, IN_PROGRESS,
    WAIT_REVIEW` / `REVIEWING)`。**不再**把 v2 的 `assignee_id` 并进来——多段执行链 `[EXEC(A), EXEC(B)]`
    棒已交到 B 时，A 的 `assignee_id` 仍等于自己，旧 `OR` 写法会给 A 造出一个「幽灵待办」
    并被调度唤醒（这正是多执行节点跳过回合 Bug 的一半成因）。
    """
    return await (
        GtAgentTask
        .select()
        .where(
            (GtAgentTask.current_owner_id == agent_id)
            & (
                GtAgentTask.status.in_(  # type: ignore[attr-defined]
                    [
                        TaskStatus.TODO, TaskStatus.IN_PROGRESS,
                        TaskStatus.WAIT_REVIEW, TaskStatus.REVIEWING,
                    ]
                )
            )
        )
        .order_by(GtAgentTask.id.asc())  # type: ignore[attr-defined]
        .aio_first()
    )


async def delete_tasks_by_team(team_id: int) -> int:
    """删除团队下所有协作任务。"""
    return await (
        GtAgentTask.delete()
        .where(GtAgentTask.team_id == team_id)
        .aio_execute()
    )


async def update_task(task: GtAgentTask, fields: list) -> GtAgentTask:
    """更新指定字段，同时刷新 updated_at。"""
    task.updated_at = datetime.datetime.now()
    if GtAgentTask.updated_at not in fields:
        fields = list(fields) + [GtAgentTask.updated_at]
    await task.aio_save(only=fields)
    return task
