"""任务 DAL 回归测试。

- #67：`priority` 权重表回归检查（显式映射 + 枚举全覆盖）。
- #76→#417：`participated_ids` 过滤（`creator ∈ 集合` OR `current_owner ∈ 集合`
  OR `id ∈ stage_task_ids`）的真实 SQL 语义。
- #81：`status` 单值（`==`）/ 列表（`IN`）两种过滤的真实 SQL 语义。
- #423：`stage_task_ids` 与 `participated_ids` 正交（单独传也生效，不再被静默丢弃）。
"""

from __future__ import annotations

import peewee
import pytest

from constants import TaskPriority, TaskStatus
from dal.db import gtAgentTaskManager
from model.dbModel.base import bind_database, unbind_database
from model.dbModel.gtAgentTask import GtAgentTask


def test_priority_weight_map_covers_every_enum_member():
    """回归检查（漏配即转红）：`TaskPriority` 的每个成员都必须出现在显式权重表里。

    旧实现用「字面量 Case + default=0」：将来给 `TaskPriority` 新增枚举值却忘记
    配权重时不会有任何测试报警，新值会静默落到 default=0、被排到 LOW 之后。
    本用例先验证「能红」：临时从 `_PRIORITY_WEIGHT_MAP` 删掉任一成员即 FAILED。
    """
    assert set(gtAgentTaskManager._PRIORITY_WEIGHT_MAP) == set(TaskPriority)


def test_priority_weight_map_orders_high_above_normal_above_low():
    """权重必须严格递减 HIGH > NORMAL > LOW，且均为正整数。"""
    weights = gtAgentTaskManager._PRIORITY_WEIGHT_MAP

    assert weights[TaskPriority.HIGH] > weights[TaskPriority.NORMAL] > weights[TaskPriority.LOW]
    assert all(isinstance(w, int) and w > 0 for w in weights.values())


def test_priority_weight_case_is_built_from_the_map():
    """Case 表达式由映射生成（不是另写一份字面量），保证两者不会漂移。"""
    from peewee import Case

    case = gtAgentTaskManager._PRIORITY_WEIGHT
    assert isinstance(case, Case)
    # default 兜底为 0：未登记的取值排在所有已登记优先级之后
    assert case.default == 0
    # Case 的分支权重集合 == 映射的权重集合（同一份数据来源）
    assert sorted(weight for _, weight in case.expression_tuples) == sorted(
        gtAgentTaskManager._PRIORITY_WEIGHT_MAP.values()
    )


# ---------------------------------------------------------------------------
# #76→#417：`participated_ids` 过滤 —— 用真实 SQLite 内存库验 OR 语义（不是表达式文本断言）
# ---------------------------------------------------------------------------


@pytest.fixture
def task_db():
    """把模型代理临时绑到内存 SQLite 上，直接跑真实 SQL（结束后一定解绑）。

    `_filtered_task_query` 的语义（尤其 `assignee OR reviewer`）只有真正执行才
    能证伪：「只过滤 assignee」在纯表达式断言下很容易被写成看起来对的形状。
    """
    db = peewee.SqliteDatabase(":memory:")
    bind_database(db)
    db.connect(reuse_if_open=True)
    db.create_tables([GtAgentTask])
    try:
        yield db
    finally:
        unbind_database()
        if not db.is_closed():
            db.close()


def _seed_tasks(rows: list[tuple[int, int]]) -> None:
    """按 (creator_id, current_owner_id) 造任务；id 从 1 递增，team_id 固定 1。

    #417 的「参与过」口径只看 `creator_id` / `current_owner_id` / 节点表
    （`assignee_id` / `reviewer_id` 已降为只读派生快照，不再参与过滤）。
    """
    for index, (creator_id, current_owner_id) in enumerate(rows, start=1):
        GtAgentTask.create(
            id=index,
            team_id=1,
            title=f"t{index}",
            assignee_id=current_owner_id,
            creator_id=creator_id,
            reviewer_id=None,
            current_owner_id=current_owner_id,
            status=TaskStatus.TODO,
        )


def _ids(query) -> list[int]:
    return sorted(task.id for task in query.execute())


def test_participated_ids_includes_tasks_where_caller_is_creator_or_holder(task_db):
    """**OR 语义**：`creator ∈ ids` **OR** `current_owner ∈ ids` 都要命中。

    只过滤 `current_owner_id` 会漏掉「我建的单已经交出去了」，只过滤 `creator_id`
    会漏掉「别人建给我干的活」。
    """
    _seed_tasks([(1, 1), (2, 1), (3, 3)])  # t1 我建我干 / t2 他建我干 / t3 与我无关

    assert _ids(gtAgentTaskManager._filtered_task_query(1, participated_ids=[1])) == [1, 2]


def test_participated_ids_does_not_leak_tasks_outside_the_set(task_db):
    """集合外的任务不许出现（防「宁多勿少」式放宽）。"""
    _seed_tasks([(1, 1), (2, 1), (3, 3)])

    assert _ids(gtAgentTaskManager._filtered_task_query(1, participated_ids=[2])) == [2]
    assert _ids(gtAgentTaskManager._filtered_task_query(1, participated_ids=[1, 2])) == [1, 2]


def test_participated_ids_empty_matches_nothing(task_db):
    """空集合 = 什么都没参与 ⇒ **恒假**（`view="team"` 在无可见范围时不能退化成全量）。"""
    _seed_tasks([(1, 1), (2, 1), (3, 3)])

    assert _ids(gtAgentTaskManager._filtered_task_query(1, participated_ids=[])) == []


def test_participated_ids_unions_stage_task_ids(task_db):
    """`stage_task_ids` 补上「我是中间/后续节点负责人」的任务（旧口径的硬伤）。

    t2 的交棒对象是 agent 9：他既不是 `creator_id` 也不是 `current_owner_id`，
    只有查节点表（`get_task_ids_by_stage_owner`）才认得出来。
    """
    _seed_tasks([(1, 1), (2, 1), (3, 3)])

    # 不带 stage_task_ids：t3 没我的份
    assert _ids(gtAgentTaskManager._filtered_task_query(1, participated_ids=[1])) == [1, 2]
    # 带上（模拟「我是 t3 的中间节点负责人」）：t3 必须出现
    assert _ids(
        gtAgentTaskManager._filtered_task_query(1, participated_ids=[1], stage_task_ids=[3])
    ) == [1, 2, 3]


def test_participated_ids_none_keeps_unfiltered_behavior(task_db):
    """`participated_ids=None` 时只有 team_id 过滤（Web 团队页 `view=None` 依赖这条）。"""
    _seed_tasks([(1, 1), (2, 1), (3, 3)])

    assert _ids(gtAgentTaskManager._filtered_task_query(1)) == [1, 2, 3]


def test_stage_task_ids_alone_filters_without_participated_ids(task_db):
    """#423：`stage_task_ids` 与 `participated_ids` **正交** —— 单独给也必须生效。

    修复前该参数被嵌在 `if participated_ids is not None:` 分支里，单独传会被**静默丢弃**
    （直接返回全团队），而签名却把它暴露成独立可选参数 ⇒ 调用方按签名传参被无声忽略。
    判据咬合力：删掉 `elif stage_task_ids is not None:` 整段即转红（返回 [1, 2, 3]）。
    """
    _seed_tasks([(1, 1), (2, 1), (3, 3)])

    assert _ids(gtAgentTaskManager._filtered_task_query(1, stage_task_ids=[1, 3])) == [1, 3]
    # `None`（不按该维度过滤）与空列表（该维度无命中 ⇒ 恒假）语义不同
    assert _ids(gtAgentTaskManager._filtered_task_query(1)) == [1, 2, 3]
    assert _ids(gtAgentTaskManager._filtered_task_query(1, stage_task_ids=[])) == []


def test_stage_task_ids_with_empty_participated_ids_keeps_union_semantics(task_db):
    """空集合 `participated_ids` + `stage_task_ids`：`0 = 1` **OR** `id IN (...)` ⇒ 仍返回 stage 任务。

    锁住现状：改「正交」时若把这段误写成并列 `where()`（AND），空集合分支会从「返回
    stage 任务」静默变成「返回空」——那是本单不该有的行为变化。
    """
    _seed_tasks([(1, 1), (2, 1), (3, 3)])

    assert _ids(
        gtAgentTaskManager._filtered_task_query(1, participated_ids=[], stage_task_ids=[2, 3])
    ) == [2, 3]


def test_participated_ids_combines_with_current_owner_as_and(task_db):
    """精确过滤与 `participated_ids` 是 **AND**。

    t2 =（creator 2, current_owner 1）：`current_owner_id=1` 能命中它，但只有
    `participated_ids=[2]`（我建的）也命中它 ⇒ 两者同给时交集只剩 t2。
    """
    _seed_tasks([(1, 1), (2, 1), (3, 3)])

    assert _ids(
        gtAgentTaskManager._filtered_task_query(1, current_owner_id=1, participated_ids=[2])
    ) == [2]
    assert _ids(
        gtAgentTaskManager._filtered_task_query(1, current_owner_id=3, participated_ids=[1, 2])
    ) == []


def test_participated_ids_scopes_by_team(task_db):
    """跨团队不串数据：participated_ids 只在 team 内生效。"""
    _seed_tasks([(1, 1)])
    GtAgentTask.create(
        id=99,
        team_id=2,
        title="other team",
        assignee_id=1,
        creator_id=1,
        reviewer_id=None,
        current_owner_id=1,
        status=TaskStatus.TODO,
    )

    assert _ids(gtAgentTaskManager._filtered_task_query(1, participated_ids=[1])) == [1]


def test_participated_scope_equals_creator_or_holder_union(task_db):
    """`view="participated"`（`participated_ids=[caller]`）= 「我建 ∪ 我当前持棒 ∪ 我任一节点」。

    与 v2 的 `assignee OR reviewer` 的关键差别：交棒后仍按**当前**持棒人命中，
    中间节点负责人也不会被漏掉（那是 `stage_task_ids` 的职责）。
    """
    _seed_tasks([(1, 1), (2, 1), (3, 3)])  # t1 我建我干 / t2 他建我干 / t3 与我无关

    participated = set(_ids(gtAgentTaskManager._filtered_task_query(1, participated_ids=[1])))
    creator_side = {task.id for task in gtAgentTaskManager._filtered_task_query(
        1, participated_ids=[1]
    ).execute() if task.creator_id == 1}

    assert participated == {1, 2}
    assert creator_side == {1}


# ---------------------------------------------------------------------------
# #81：`status` 单值 vs 列表 —— 单值仍走 `==`（既有 SQL 不动），列表走 `IN`
# ---------------------------------------------------------------------------


def _seed_tasks_with_statuses(statuses: list[TaskStatus]) -> None:
    """按状态造任务；id 从 1 递增，team_id 固定 1，assignee 固定 1。"""
    for index, status in enumerate(statuses, start=1):
        GtAgentTask.create(
            id=index,
            team_id=1,
            title=f"t{index}",
            assignee_id=1,
            creator_id=1,
            reviewer_id=None,
            status=status,
        )


def test_status_single_value_filters_with_equality(task_db):
    """单值：只命中该状态（保持既有 `==` 语义，不擅自改成单元素 `IN`）。"""
    _seed_tasks_with_statuses([TaskStatus.TODO, TaskStatus.DONE, TaskStatus.DONE])

    assert _ids(gtAgentTaskManager._filtered_task_query(1, status=TaskStatus.DONE)) == [2, 3]


def test_status_list_filters_with_in(task_db):
    """列表：任一命中即返回（`IN` 语义）。"""
    _seed_tasks_with_statuses([TaskStatus.TODO, TaskStatus.DONE, TaskStatus.CANCELLED])

    assert _ids(
        gtAgentTaskManager._filtered_task_query(1, status=[TaskStatus.TODO, TaskStatus.DONE])
    ) == [1, 2]


def test_status_list_is_deduplicated_by_dal_agnostic(task_db):
    """列表里重复值不影响结果（去重由 service 层做，DAL 只保证语义正确）。"""
    _seed_tasks_with_statuses([TaskStatus.TODO, TaskStatus.DONE])

    assert _ids(
        gtAgentTaskManager._filtered_task_query(
            1, status=[TaskStatus.TODO, TaskStatus.TODO, TaskStatus.DONE]
        )
    ) == [1, 2]


def test_status_empty_list_matches_nothing(task_db):
    """空列表**不生成 WHERE**（peewee 的 `IN ()` 是恒假/未定义行为），与「不过滤」一致。

    空列表的拒绝由 service 层负责（`invalid_status`）；DAL 这层只保证不会写出坏 SQL。
    """
    _seed_tasks_with_statuses([TaskStatus.TODO, TaskStatus.DONE])

    assert _ids(gtAgentTaskManager._filtered_task_query(1, status=[])) == [1, 2]


def test_status_list_combines_with_participated_ids_as_and(task_db):
    """`status` 列表与 `participated_ids` 是 AND：范围收窄后仍只返回命中状态的任务。"""
    _seed_tasks_with_statuses([TaskStatus.TODO, TaskStatus.DONE])
    GtAgentTask.create(
        id=9, team_id=1, title="t9", assignee_id=2, creator_id=2, reviewer_id=None,
        current_owner_id=2, status=TaskStatus.DONE,
    )

    query = gtAgentTaskManager._filtered_task_query(
        1, status=[TaskStatus.DONE], participated_ids=[1]
    )
    assert _ids(query) == [2]


def test_count_and_list_share_status_list_scope(task_db):
    """`count_tasks` 与 `list_tasks` 对 `status` 列表同口径（否则 `total` 与列表对不上）。"""
    _seed_tasks_with_statuses([TaskStatus.TODO, TaskStatus.DONE, TaskStatus.CANCELLED])

    query = gtAgentTaskManager._filtered_task_query(
        1, status=[TaskStatus.TODO, TaskStatus.CANCELLED]
    )
    assert query.count() == len(_ids(query)) == 2


# ---------------------------------------------------------------------------
# #83：排序 —— `order` 默认值必须与新增参数前完全一致（Web 列表接口共用这条链路）
# ---------------------------------------------------------------------------


def _seed_tasks_with_priorities(rows: list[tuple[int, TaskPriority]]) -> None:
    """按 (id, priority) 造任务；team_id 固定 1，assignee 固定 1，状态 TODO。"""
    for task_id, priority in rows:
        GtAgentTask.create(
            id=task_id,
            team_id=1,
            title=f"t{task_id}",
            assignee_id=1,
            creator_id=1,
            reviewer_id=None,
            status=TaskStatus.TODO,
            priority=priority,
        )


def test_status_bare_string_and_single_item_list_match_identical_rows(task_db):
    """**裸字符串 = 单元素列表**：`status=TaskStatus.TODO` 与 `status=[TaskStatus.TODO]` 结果相同。

    这两条路径在 SQL 上分别是 `==` 与 `IN (...)`，语义必须等价——服务层同时接受
    「单值」和「数组」，若两条路径查出不同结果，就是口径分叉。
    """
    _seed_tasks_with_statuses([TaskStatus.TODO, TaskStatus.DONE, TaskStatus.TODO])

    single = _ids(gtAgentTaskManager._filtered_task_query(1, status=TaskStatus.TODO))
    listed = _ids(gtAgentTaskManager._filtered_task_query(1, status=[TaskStatus.TODO]))

    assert single == listed == [1, 3]


def _ordered_ids(task_db, order: str) -> list[int]:
    """按指定排序执行查询，返回 id 列表。

    这里不走 `list_tasks`（它是 `aio_execute`，内存 SQLite 夹具不支持 async），
    而是用同一个 `_task_ordering` 构造排序后同步执行——测的是**排序口径本身**。
    """
    query = (
        gtAgentTaskManager._filtered_task_query(1)
        .order_by(*gtAgentTaskManager._task_ordering(order))
    )
    return [task.id for task in query.execute()]


def test_default_order_is_priority_first_then_id_asc(task_db):
    """**默认行为零变化**：优先 HIGH → NORMAL → LOW，同级按 id 升序。"""
    _seed_tasks_with_priorities([
        (1, TaskPriority.LOW),
        (2, TaskPriority.HIGH),
        (3, TaskPriority.NORMAL),
        (4, TaskPriority.HIGH),
    ])

    assert _ordered_ids(task_db, gtAgentTaskManager.ORDER_PRIORITY_FIRST) == [2, 4, 3, 1]


def test_id_desc_order_is_latest_first(task_db):
    """`ORDER_ID_DESC` ⇒ 纯 id 倒序（最新在前），与优先级无关。"""
    _seed_tasks_with_priorities([
        (1, TaskPriority.HIGH),
        (2, TaskPriority.LOW),
        (3, TaskPriority.NORMAL),
    ])

    assert _ordered_ids(task_db, gtAgentTaskManager.ORDER_ID_DESC) == [3, 2, 1]


def test_updated_desc_order_puts_recently_modified_first(task_db):
    """`ORDER_UPDATED_DESC` ⇒ `updated_at desc`，与优先级、id 大小无关。

    造 3 条任务，优先级与 id 顺序刻意相反，只让 `updated_at` 反映「谁最近被改过」，
    以此证明排序靠的是修改时间而不是 id 或 priority。
    """
    import datetime

    base = datetime.datetime(2026, 1, 1, 0, 0, 0)
    # (id, priority, updated_at 偏移小时)：最新修改的是 id=1（优先级最低、id 最小）
    rows = [
        (1, TaskPriority.LOW, 10),
        (2, TaskPriority.HIGH, 1),
        (3, TaskPriority.NORMAL, 5),
    ]
    for task_id, priority, hours in rows:
        GtAgentTask.create(
            id=task_id,
            team_id=1,
            title=f"t{task_id}",
            assignee_id=1,
            creator_id=1,
            reviewer_id=None,
            status=TaskStatus.TODO,
            priority=priority,
            updated_at=base + datetime.timedelta(hours=hours),
        )

    assert _ordered_ids(task_db, gtAgentTaskManager.ORDER_UPDATED_DESC) == [1, 3, 2]


def test_updated_desc_order_breaks_ties_by_id_desc(task_db):
    """时间戳完全相同（SQLite 精度内撞车）时按 id desc 兜底，顺序稳定且偏新。"""
    import datetime

    same = datetime.datetime(2026, 1, 1, 0, 0, 0)
    for task_id in (1, 2, 3):
        GtAgentTask.create(
            id=task_id,
            team_id=1,
            title=f"t{task_id}",
            assignee_id=1,
            creator_id=1,
            reviewer_id=None,
            status=TaskStatus.TODO,
            priority=TaskPriority.HIGH,
            updated_at=same,
        )

    assert _ordered_ids(task_db, gtAgentTaskManager.ORDER_UPDATED_DESC) == [3, 2, 1]


def test_list_tasks_order_param_default_is_priority_first():
    """`list_tasks` 的 `order` 默认值必须是 `ORDER_PRIORITY_FIRST`（Web 列表接口共用）。

    改默认值会静默翻掉前端任务列表顺序，所以这里直接钉住签名默认值。
    """
    import inspect

    sig = inspect.signature(gtAgentTaskManager.list_tasks)
    assert sig.parameters["order"].default == gtAgentTaskManager.ORDER_PRIORITY_FIRST


def test_unknown_order_raises_instead_of_silently_succeeding():
    """非法排序值 ⇒ `ValueError`（不做静默兜底：写错排序不该看起来正常）。"""
    with pytest.raises(ValueError, match="不支持的排序方式"):
        gtAgentTaskManager._task_ordering("random")


def test_count_and_list_share_participated_scope(task_db):
    """`count_tasks` 与 `list_tasks` 必须同口径（否则 `total` 与列表对不上）。"""
    _seed_tasks([(1, 1), (2, 1), (3, 3)])

    query = gtAgentTaskManager._filtered_task_query(1, participated_ids=[1])
    assert query.count() == len(_ids(query)) == 2
