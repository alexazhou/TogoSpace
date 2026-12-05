"""test_task_service 单元测试：测试任务服务。"""

from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from constants import (
    EVENT_CONTENT_MAX_CHARS,
    EVENT_TRUNCATED_SUFFIX,
    EmployStatus,
    SpecialAgent,
    StageNodeType,
    StageStatus,
    TaskPriority,
    TaskStatus,
)
from dal.db import gtAgentTaskManager
from exception import TogoException
from model.dbModel.gtAgentTask import GtAgentTask
from service import taskService


@asynccontextmanager
async def _passthrough_atomic():
    """公共事务边界 `model.dbModel.base.atomic()` 的测试替身：不加锁直接放行。"""
    yield


def _save_task_side_effect(task, *, force_insert: bool = False, only=None):
    """`save_task` 的测试替身：插入时回填主键（贴近 peewee 的真实行为）。"""
    if force_insert and getattr(task, "id", None) is None:
        task.id = 42
    return task


def _save_task_side_effect(task, *, force_insert: bool = False, only=None):
    """`save_task` 的测试替身：插入时回填主键（贴近 peewee 的真实行为）。"""
    if force_insert and getattr(task, "id", None) is None:
        task.id = 42
    return task


@pytest.fixture
def task_manager_mock():
    """统一 mock 任务 DAL，避免访问真实数据库。

    DAL 已瘦身为「保存原语」（`save_task()`）；事务边界是公共的
    `model.dbModel.base.atomic()`，事件的构造与推送由 service 负责
    （见 `taskService._transition_with_event`）。
    """
    with patch("service.taskService.gtAgentTaskManager") as mock_manager, \
            patch("service.taskService.atomic", new=_passthrough_atomic):
        mock_manager.list_pending_dependents = AsyncMock(return_value=[])
        mock_manager.save_task = AsyncMock(side_effect=_save_task_side_effect)
        yield mock_manager


@pytest.fixture(autouse=True)
def event_manager_mock():
    """统一 mock 事件 DAL，避免 get_task / list_task_events 访问真实数据库。"""
    with patch("service.taskService.gtAgentTaskEventManager") as mock_events:
        mock_events.list_events = AsyncMock(return_value=[])
        mock_events.count_events = AsyncMock(return_value=0)
        # B4：current_block_reason 改为独立查库（不受事件窗口 limit 影响），默认「查不到」。
        mock_events.get_latest_event_with_content_by_to_status = AsyncMock(return_value=None)
        mock_events.append_event = AsyncMock(return_value=SimpleNamespace(
            id=1, task_id=1, actor_id=0, from_status=None, to_status=None, content='',
        ))
        # #444：`_is_claimed` 不再查事件表（改由节点状态 READY/ACTIVE 直接判定），
        # 因此这里不再提供 `has_claimed_event` 替身。
        yield mock_events


# ---------------------------------------------------------------------------
# 测试侧节点链造数（#459）
#
# 生产侧已**删除**「按 v2 字段合成节点链」的兜底：节点链缺失时 `_load_stages` 直接抛
# `task_stage_missing`（显式失败，不再编一条链出来）。所以单测造数必须自己给出节点链——
# `_build_task()` 会按 v2 字段（status / current_stage / assignee / reviewer）登记一条
# **显式**链，`stage_manager_mock` 按 task.id 返回它。
#
# 这是测试数据，不是生产判据：需要验证其它链形态的用例照旧覆写 `get_stages_by_task`。
# ---------------------------------------------------------------------------

_STAGE_CHAINS: dict[int, list] = {}


def _current_node_status(task) -> StageStatus:
    """按 v2 字段给出「当前节点」的状态（仅用于造测试数据）。"""
    if task.status == TaskStatus.IN_PROGRESS:
        return StageStatus.ACTIVE
    if task.status == TaskStatus.REVIEWING:
        # 存量 v2 里 `REVIEWING` 就是「在审核」⇒ 当前审核节点按已接手（ACTIVE）造，
        # 与「刚交棒、未认领（READY）」这种 v3 真实形态区分开（后者用例自行覆写）。
        return StageStatus.ACTIVE if (task.reviewer_id is not None) else StageStatus.READY
    if task.status == TaskStatus.PENDING:
        # 依赖闸门 / 创建即搁置：节点还没轮到 ⇒ WAITING（与生产建单口径一致）
        return StageStatus.WAITING
    return StageStatus.READY


def _stage_chain_for_task(task) -> list[SimpleNamespace]:
    """按 v2 字段造一条**显式**节点链：节点 0 = EXECUTION(assignee)，有 reviewer 补 REVIEW。"""
    cursor = max(0, task.current_stage or 0)
    specs = [(StageNodeType.EXECUTION, task.assignee_id)]
    if task.reviewer_id is not None:
        specs.append((StageNodeType.REVIEW, task.reviewer_id))

    chain: list[SimpleNamespace] = []
    for index, (node_type, owner_id) in enumerate(specs):
        if task.status == TaskStatus.DONE:
            stage_status = StageStatus.APPROVED
        elif index < cursor:
            stage_status = StageStatus.APPROVED
        elif index == cursor:
            stage_status = _current_node_status(task)
        else:
            stage_status = StageStatus.WAITING
        chain.append(SimpleNamespace(
            stage_index=index, node_type=node_type, owner_id=owner_id,
            name="", stage_status=stage_status,
        ))
    return chain


@pytest.fixture(autouse=True)
def stage_manager_mock():
    """v3 节点链 DAL 的测试替身。

    生产侧**不再合成节点链**（#459：缺链即 `task_stage_missing` 显式失败），因此本夹具
    按 `_build_task()` 登记的显式链返回；没登记过的 task_id 返回空链 ⇒ 走生产侧的
    「缺链显式失败」，正好让忘构造节点链的用例红出来（而不是被兜底蒙过去）。
    需要验证其它链形态的用例自行覆写 `get_stages_by_task`。
    """
    _STAGE_CHAINS.clear()
    with patch("service.taskService.gtAgentTaskStageManager") as mock_stages:
        mock_stages.get_stages_by_task = AsyncMock(
            side_effect=lambda task_id: _STAGE_CHAINS.get(task_id, [])
        )
        mock_stages.get_task_ids_by_upcoming_owner = AsyncMock(return_value=[])
        # #417：`view="participated"` / `view="team"` 用「任意节点负责人」查任务 id
        mock_stages.get_task_ids_by_stage_owner = AsyncMock(return_value=[])
        mock_stages.update_stage_statuses = AsyncMock()
        mock_stages.create_stages = AsyncMock(return_value=[])
        mock_stages.insert_stages_after = AsyncMock(return_value=[])
        mock_stages.delete_stage_and_reindex = AsyncMock()
        mock_stages.update_stage_owner = AsyncMock()
        yield mock_stages


@pytest.fixture(autouse=True)
def publish_mock():
    """统一 mock 消息总线，避免推送链路在单元测试里真实调度回调。"""
    with patch("service.messageBus.publish") as mock_publish:
        yield mock_publish


@pytest.fixture(autouse=True)
def mock_model_to_dict():
    """简化 peewee model_to_dict，便于对 MagicMock 断言。"""

    def _fake_model_to_dict(task, recurse=False):
        status = getattr(task, "status", None)
        priority = getattr(task, "priority", None)
        return {
            "id": getattr(task, "id", None),
            "team_id": getattr(task, "team_id", None),
            "title": getattr(task, "title", None),
            "description": getattr(task, "description", ""),
            "assignee_id": getattr(task, "assignee_id", None),
            "creator_id": getattr(task, "creator_id", None),
            "reviewer_id": getattr(task, "reviewer_id", None),
            "status": status.value if isinstance(status, TaskStatus) else status,
            "priority": priority.value if isinstance(priority, TaskPriority) else priority,
            "depends_on": list(getattr(task, "depends_on", []) or []),
            "current_stage": getattr(task, "current_stage", 0),
            "current_owner_id": getattr(task, "current_owner_id", None),
        }

    with patch("playhouse.shortcuts.model_to_dict", side_effect=_fake_model_to_dict):
        yield


@pytest.fixture(autouse=True)
def agent_manager_mock():
    """统一 mock Agent DAL：`list_tasks` 会给每个任务补 `assignee_name` / `reviewer_name`，
    走的是一次批量 `get_agents_by_ids`。默认返回空列表（等价于「Agent 都查不到」），
    这样没有单独 patch 的用例也不会去访问真实数据库；需要具体名字的用例自己 patch 本 fixture。"""
    with patch("service.taskService.gtAgentManager") as mock_agents:
        mock_agents.get_agents_by_ids = AsyncMock(return_value=[])

        async def _fake_team_agents(team_id: int, agent_ids: list[int]):
            """`_validate_stage_owners` 的下属/成员校验：默认把请求到的 id 全部当成
            本团队在职成员（用例要测「无效负责人」时自己覆写本方法）。"""
            return [
                SimpleNamespace(id=agent_id, team_id=team_id, employ_status=EmployStatus.ON_BOARD)
                for agent_id in agent_ids
            ]

        mock_agents.get_team_agents_by_ids = AsyncMock(side_effect=_fake_team_agents)
        yield mock_agents


@pytest.fixture
def saved_task():
    task = MagicMock(spec=GtAgentTask)
    task.id = 42
    return task


def _build_task(**overrides):
    """构造任务 mock，减少重复样板代码。"""
    task = MagicMock(spec=GtAgentTask)
    task.id = overrides.get("id", 1)
    task.team_id = overrides.get("team_id", 1)
    task.title = overrides.get("title", "test task")
    task.description = overrides.get("description", "")
    task.assignee_id = overrides.get("assignee_id", 11)
    task.creator_id = overrides.get("creator_id", 11)
    task.reviewer_id = overrides.get("reviewer_id")
    task.status = overrides.get("status", TaskStatus.TODO)
    task.priority = overrides.get("priority", TaskPriority.NORMAL)
    task.depends_on = overrides.get("depends_on", [])
    # v3 接力游标：MagicMock(spec=...) 不会自动给默认值，漏设会让 `current_stage or 0`
    # 拿到一个 MagicMock（恒真）从而把游标算错——所以这里显式给「默认停在节点 0、
    # 持棒人 = 执行人」，与 v2 形状任务的真实取值一致。
    # 与迁移 0022 的回填口径一致：REVIEWING 且设有验收人 ⇒ 棒在节点 1（验收人手上）；
    # 其余 ⇒ 停在节点 0（执行人手上）。
    reviewing = overrides.get("status") == TaskStatus.REVIEWING and overrides.get("reviewer_id") is not None
    task.current_stage = overrides.get("current_stage", 1 if reviewing else 0)
    task.current_owner_id = overrides.get(
        "current_owner_id", task.reviewer_id if reviewing else task.assignee_id
    )
    # #459：生产侧不再合成节点链，`_build_task` 顺带登记一条显式链供 `stage_manager_mock` 返回。
    _STAGE_CHAINS[task.id] = _stage_chain_for_task(task)
    return task


def _expected_filters(**overrides) -> dict:
    """`list_tasks` 交给 DAL 的过滤参数字典（#417 口径）。

    七个键**每次都全给**（未生效的为 None）：`status` / `exclude_statuses` /
    `title_keyword` / `current_owner_id` / `upcoming_task_ids` / `participated_ids` /
    `stage_task_ids`。v2 的 `assignee_id` / `reviewer_id` / `agent_ids` 已删除。
    """
    filters = dict(
        status=None,
        exclude_statuses=None,
        title_keyword=None,
        current_owner_id=None,
        upcoming_task_ids=None,
        participated_ids=None,
        stage_task_ids=None,
    )
    filters.update(overrides)
    return filters


# ---------------------------------------------------------------------------
# `_derive_task_status` 的依赖闸门：只拦未开工任务（正反两向）
#
# 架构师 02:23 打回点：把 `if unfinished_deps and not _claimed_from_stages(...)` 改成
# `if unfinished_deps:` 之后全量门依然全绿 —— 说明这条豁免只有注释、没有判据。
# 下面两组就是那条判据：在途 ⇒ 不得被打回 PENDING；未开工 ⇒ 必须被打回 PENDING。
# ---------------------------------------------------------------------------


def _chain(*statuses):
    """按位置造只读节点链（0 号 EXECUTION，其余 REVIEW）。"""
    return [
        {
            "stage_index": index,
            "node_type": StageNodeType.EXECUTION if index == 0 else StageNodeType.REVIEW,
            "stage_status": status,
        }
        for index, status in enumerate(statuses)
    ]


@pytest.mark.parametrize(
    ("statuses", "expected"),
    [
        ((StageStatus.ACTIVE, StageStatus.WAITING), TaskStatus.IN_PROGRESS),
        ((StageStatus.APPROVED, StageStatus.ACTIVE), TaskStatus.REVIEWING),
    ],
)
def test_derive_status_dep_gate_does_not_demote_claimed_task(statuses, expected):
    """**在途 + 未完成依赖 ⇒ 状态不得变成 `PENDING`**（PM 点名硬约束的可观察判据）。

    摘掉 `_derive_task_status` 里的 `not _claimed_from_stages(stages)` 豁免，本用例会拿到
    `PENDING`——即「在途任务被依赖变更打回未开工」的回归。
    """
    assert (
        taskService._derive_task_status(None, _chain(*statuses), unfinished_deps=[9])
        == expected
    )


@pytest.mark.parametrize(
    ("statuses", "expected"),
    [
        ((StageStatus.READY, StageStatus.WAITING), TaskStatus.PENDING),
        ((StageStatus.WAITING, StageStatus.WAITING), TaskStatus.PENDING),
    ],
)
def test_derive_status_dep_gate_still_blocks_unclaimed_task(statuses, expected):
    """**对照组**：未开工 + 未完成依赖 ⇒ 必须 `PENDING`。

    没有这条，上一条可以靠「干脆永不判 PENDING」通过——等于拆掉闸门也全绿。
    """
    assert (
        taskService._derive_task_status(None, _chain(*statuses), unfinished_deps=[9])
        == expected
    )


@pytest.mark.asyncio
async def test_create_task_same_owner_adjacent_review_is_rejected(task_manager_mock):
    """#417：链上「执行人自己审自己」在写库前被 `_validate_chain_invariants` 拦下。

    v2 的 `assignee_id == reviewer_id ⇒ invalid_reviewer` 随兼容层一起删除；
    等价语义现在是「节点 0 EXEC(11) 与节点 1 REVIEW(11) 相邻同人」⇒ `invalid_stages`。
    """
    result = await taskService.create_task(
        team_id=1,
        creator_id=11,
        title="self review",
        stages=[11, 11],
    )

    assert result["success"] is False
    assert result["error_code"] == "invalid_stages"
    assert "同一人" in result["message"]
    task_manager_mock.save_task.assert_not_called()


@pytest.mark.asyncio
async def test_create_task_success_self_assign(task_manager_mock, stage_manager_mock):
    """创建人给自己派单（`stages=[自己]`）应成功创建任务。

    #417 契约：新建节点一律 `WAITING`（认领或从 TODO 直接 advance 时才置 ACTIVE），
    这样「创建即搁置且从未认领」与「认领后搁置」在节点表上才可区分。
    """
    result = await taskService.create_task(
        team_id=1,
        creator_id=11,
        title="self task",
        stages=[11],
        description="desc",
    )

    assert result == {"success": True, "task_id": 42, "message": "任务已创建，task_id=42，状态=TODO"}
    task_manager_mock.save_task.assert_awaited_once()
    created_task = task_manager_mock.save_task.await_args.args[0]
    assert isinstance(created_task, GtAgentTask)
    assert created_task.team_id == 1
    assert created_task.creator_id == 11
    assert created_task.assignee_id == 11
    assert created_task.title == "self task"
    assert created_task.description == "desc"
    assert created_task.status == TaskStatus.TODO
    assert created_task.priority == TaskPriority.NORMAL

    chain = stage_manager_mock.create_stages.await_args.args[1]
    assert len(chain) == 1
    assert chain[0]["node_type"] == StageNodeType.EXECUTION
    assert chain[0]["owner_id"] == 11
    # #444：建单即可开工 ⇒ 首节点是「轮到、未认领」的 READY（原来一律 WAITING，
    # 三值状态下无法区分「轮到」与「已开工」，才需要回查事件表）
    assert chain[0]["stage_status"] == StageStatus.READY


@pytest.mark.asyncio
async def test_create_task_success_manager_assigns_subordinate(
    task_manager_mock, stage_manager_mock
):
    """部门主管给下属派单 + 自己做审核：`stages=[下属, 自己]`。

    `assignee_id` / `reviewer_id` 保留为**只读派生快照**：首节点负责人 / 最后一个
    REVIEW 节点负责人（设计 §1.3 第 3 条），不参与任何业务判断。
    """
    with patch("service.deptService.get_sub_agent_ids", new=AsyncMock(return_value={21, 22})):
        result = await taskService.create_task(
            team_id=1,
            creator_id=20,
            title="assign task",
            stages=[{"owner_id": 21, "name": "后端"}, 20],
        )

    assert result["success"] is True
    assert result["task_id"] == 42
    created_task = task_manager_mock.save_task.await_args.args[0]
    assert created_task.assignee_id == 21
    assert created_task.reviewer_id == 20

    chain = stage_manager_mock.create_stages.await_args.args[1]
    assert [(node["node_type"], node["owner_id"]) for node in chain] == [
        (StageNodeType.EXECUTION, 21),
        (StageNodeType.REVIEW, 20),
    ]
    # #444：首节点 READY（轮到、未认领），后续节点仍 WAITING（还没轮到）
    assert [node["stage_status"] for node in chain] == [StageStatus.READY, StageStatus.WAITING]


@pytest.mark.asyncio
async def test_create_task_permission_denied_when_assigning_non_subordinate(task_manager_mock):
    """首棒负责人不是自己也不是下属 ⇒ `assignee_not_allowed`（先于节点成员校验）。"""
    with patch("service.deptService.get_sub_agent_ids", new=AsyncMock(return_value={31})):
        result = await taskService.create_task(
            team_id=1,
            creator_id=20,
            title="assign task",
            stages=[99],
        )

    assert result["success"] is False
    assert result["error_code"] == "assignee_not_allowed"
    task_manager_mock.save_task.assert_not_called()


@pytest.mark.asyncio
async def test_create_task_invalid_priority_returns_failure(task_manager_mock):
    result = await taskService.create_task(
        team_id=1,
        creator_id=11,
        title="bad priority",
        stages=[11],
        priority="urgent",
    )

    assert result["success"] is False
    assert "无效的优先级" in result["message"]
    task_manager_mock.save_task.assert_not_called()


@pytest.mark.asyncio
async def test_create_task_depends_on_non_existent_tasks_returns_failure(task_manager_mock):
    """依赖任务缺失时不应创建。"""
    task_manager_mock.get_tasks_by_ids = AsyncMock(return_value=[])

    result = await taskService.create_task(
        team_id=1,
        creator_id=11,
        title="dep task",
        stages=[11],
        depends_on=[100, 101],
    )

    assert result["success"] is False
    assert "依赖任务不存在" in result["message"]
    task_manager_mock.save_task.assert_not_called()


@pytest.mark.asyncio
async def test_create_task_with_valid_depends_on_sets_pending_status(
    task_manager_mock, saved_task
):
    """依赖存在但未完成时，初始状态应为 PENDING。"""
    dep_task = _build_task(id=7, team_id=1, status=TaskStatus.IN_PROGRESS)
    task_manager_mock.get_tasks_by_ids = AsyncMock(return_value=[dep_task])

    result = await taskService.create_task(
        team_id=1,
        creator_id=11,
        title="dep task",
        stages=[11],
        depends_on=[7],
    )

    assert result["success"] is True
    created_task = task_manager_mock.save_task.await_args.args[0]
    assert created_task.depends_on == [7]
    assert created_task.status == TaskStatus.PENDING


@pytest.mark.asyncio
async def test_create_task_hold_on_create_creates_held_task(
    task_manager_mock, event_manager_mock, stage_manager_mock
):
    """`hold_on_create=True` ⇒ 创建即搁置，note 作为搁置原因写入创建事件。

    #417：`status="ON_HOLD"` 这个「显式初始状态」入口被删掉——初始状态只由
    `hold_on_create` 与依赖推导决定（少一个能被传错的口子）。
    """
    result = await taskService.create_task(
        team_id=1,
        creator_id=11,
        title="hold task",
        stages=[11],
        hold_on_create=True,
        note="等待三方授权",
    )

    assert result["success"] is True
    created_task = task_manager_mock.save_task.await_args.args[0]
    assert created_task.status == TaskStatus.ON_HOLD
    event_manager_mock.append_event.assert_awaited_once()
    event_kwargs = event_manager_mock.append_event.await_args.kwargs
    assert event_kwargs["from_status"] is None
    assert event_kwargs["to_status"] == TaskStatus.ON_HOLD
    assert event_kwargs["content"] == "等待三方授权"
    assert "ON_HOLD" in result["message"]
    # 新建节点仍是 WAITING（未认领），这才是「创建即搁置且从未开工」的可判别形态
    chain = stage_manager_mock.create_stages.await_args.args[1]
    assert chain[0]["stage_status"] == StageStatus.WAITING


@pytest.mark.asyncio
async def test_create_task_hold_on_create_overrides_pending_from_unfinished_dependency(
    task_manager_mock,
):
    """创建即搁置优先于依赖推导：有未完成依赖时也按 ON_HOLD 创建。"""
    dep_task = _build_task(id=7, team_id=1, status=TaskStatus.IN_PROGRESS)
    task_manager_mock.get_tasks_by_ids = AsyncMock(return_value=[dep_task])

    result = await taskService.create_task(
        team_id=1,
        creator_id=11,
        title="hold dep task",
        stages=[11],
        depends_on=[7],
        hold_on_create=True,
    )

    assert result["success"] is True
    created_task = task_manager_mock.save_task.await_args.args[0]
    assert created_task.status == TaskStatus.ON_HOLD


@pytest.mark.asyncio
async def test_create_task_status_kwarg_is_gone(task_manager_mock):
    """#417：`status=` 这个 v2 初始状态入口删除，改由 `hold_on_create` 表达。

    必须直接 TypeError 而不是被静默忽略——静默忽略会让调用方以为「指定了初始状态」，
    实际却按 TODO 创建（模型据此判断「已搁置不用管」的概率极高）。
    """
    with pytest.raises(TypeError):
        await taskService.create_task(
            team_id=1,
            creator_id=11,
            title="bad kwarg",
            stages=[11],
            status="ON_HOLD",
        )
    task_manager_mock.save_task.assert_not_called()


@pytest.mark.asyncio
async def test_create_task_empty_stages_is_rejected(task_manager_mock):
    """空 `stages` ⇒ `invalid_stages`（任务必须至少有一个执行节点）。"""
    result = await taskService.create_task(
        team_id=1,
        creator_id=11,
        title="no stages",
        stages=[],
    )

    assert result["success"] is False
    assert result["error_code"] == "invalid_stages"
    assert "至少" in result["message"]
    task_manager_mock.save_task.assert_not_called()


@pytest.mark.asyncio
async def test_update_task_advance_moves_cursor_to_review(task_manager_mock, event_manager_mock, stage_manager_mock):
    """执行人 `action="advance"`：游标 0 → 1，**下一棒进入 READY（轮到、未认领）**。

    #444：`advance` 后节点是 `READY`（不是 `ACTIVE`）——「交棒 ≠ 审核人已开工」。
    #466 口径变更（断言随新语义改写，不是放宽）：节点 `READY` 表达「未认领」，顶层状态
    按 #466 拆分为 **`WAIT_REVIEW`（待验收）**；审核人 `claim` 把节点 `READY → ACTIVE`
    之后顶层才升到 `REVIEWING`（验收中）。#459 时期两态共用一个 `REVIEWING` 值，正是
    「认领验收时时间线显示『待验收 → 待验收』」的根因。
    """
    task = _build_task(status=TaskStatus.IN_PROGRESS, assignee_id=11, creator_id=11, reviewer_id=20)
    task_manager_mock.get_task = AsyncMock(return_value=task)

    result = await taskService.update_task(team_id=1, caller_id=11, task_id=1, action="advance")

    assert result["success"] is True
    assert result["action"] == "advanced"
    assert result["task"]["status"] == "WAIT_REVIEW"
    assert result["task"]["current_stage"] == 1
    assert result["task"]["current_owner_id"] == 20
    # 节点链：上一棒 APPROVED、下一棒 READY（未认领）——顶层 WAIT_REVIEW 不改变节点状态
    stage_updates = stage_manager_mock.update_stage_statuses.await_args.args[1]
    assert stage_updates == {0: StageStatus.APPROVED, 1: StageStatus.READY}
    event_manager_mock.append_event.assert_awaited_once()
    event_kwargs = event_manager_mock.append_event.await_args.kwargs
    assert event_kwargs["from_status"] == TaskStatus.IN_PROGRESS
    assert event_kwargs["to_status"] == TaskStatus.WAIT_REVIEW
    assert event_kwargs["from_stage"] == 0
    assert event_kwargs["to_stage"] == 1


@pytest.mark.asyncio
async def test_update_task_manager_approves_review(task_manager_mock):
    """审核人在末节点 `action="advance"` ⇒ 整单 DONE。"""
    task = _build_task(status=TaskStatus.REVIEWING, assignee_id=11, creator_id=11, reviewer_id=20)
    task_manager_mock.get_task = AsyncMock(return_value=task)

    result = await taskService.update_task(team_id=1, caller_id=20, task_id=1, action="advance")

    assert result["success"] is True
    assert result["action"] == "advanced"
    assert result["task"]["status"] == "DONE"


@pytest.mark.asyncio
async def test_update_task_reject_returns_to_execution(task_manager_mock):
    """审核人 `action="reject"`：打回节点 0，状态回到 IN_PROGRESS（必须给 note 原因）。"""
    task = _build_task(status=TaskStatus.REVIEWING, assignee_id=11, creator_id=11, reviewer_id=20)
    task_manager_mock.get_task = AsyncMock(return_value=task)

    result = await taskService.update_task(
        team_id=1, caller_id=20, task_id=1, action="reject", note="返工：缺少测试"
    )

    assert result["success"] is True
    assert result["action"] == "rejected"
    assert result["task"]["status"] == "IN_PROGRESS"
    assert result["task"]["current_stage"] == 0
    assert result["task"]["current_owner_id"] == 11


@pytest.mark.asyncio
async def test_update_task_non_holder_cannot_claim(task_manager_mock):
    """非首棒负责人认领 ⇒ `not_current_stage_owner`（v2 的 `permission_denied` 已细分）。"""
    task = _build_task(status=TaskStatus.TODO, assignee_id=11, creator_id=11, reviewer_id=None)
    task_manager_mock.get_task = AsyncMock(return_value=task)

    result = await taskService.update_task(team_id=1, caller_id=12, task_id=1, action="claim")

    assert result["success"] is False
    assert result["error_code"] == "not_current_stage_owner"
    task_manager_mock.save_task.assert_not_called()


@pytest.mark.asyncio
async def test_update_task_done_rejects_action(task_manager_mock):
    """终态任务上传动作 ⇒ `task_already_terminal`（v2 的 `invalid_transition` 已删除）。"""
    task = _build_task(status=TaskStatus.DONE, assignee_id=11, creator_id=11)
    task_manager_mock.get_task = AsyncMock(return_value=task)

    result = await taskService.update_task(team_id=1, caller_id=11, task_id=1, action="advance")

    assert result["success"] is False
    assert result["error_code"] == "task_already_terminal"


@pytest.mark.asyncio
async def test_update_task_claim_blocked_by_unfinished_dependency(task_manager_mock, stage_manager_mock):
    """依赖未完成时 `claim` 被拒——按节点状态表现为**两层拦截**，两层都要有判据。

    #459 口径：能否认领只看节点链。生产建单时「依赖未满足 ⇒ 当前节点保持 `WAITING`」
    （`create_task` 的 `gate_open`），所以正常数据下第一层就拦住了（`invalid_task_action`）。

    第二层（节点已 `READY` 但依赖仍未完成）在生产里只可能是「依赖被重新打开 / 行被人改过」
    这类异常态，但它是 `_claim` 里真实存在的分支，必须单独钉住 ⇒ 用显式 `READY` 链构造。
    """
    # 第一层：依赖未满足 ⇒ 节点 WAITING（生产建单口径）
    task = _build_task(status=TaskStatus.PENDING, assignee_id=11, creator_id=11, depends_on=[7])
    dep_task = _build_task(id=7, status=TaskStatus.IN_PROGRESS)
    task_manager_mock.get_task = AsyncMock(return_value=task)
    task_manager_mock.get_tasks_by_ids = AsyncMock(return_value=[dep_task])

    result = await taskService.update_task(team_id=1, caller_id=11, task_id=1, action="claim")
    assert result["success"] is False
    assert result["error_code"] == "invalid_task_action"
    assert "READY" in result["message"]

    # 第二层：节点 READY（轮到）但依赖仍未完成 ⇒ 走依赖闸门
    stage_manager_mock.get_stages_by_task = AsyncMock(return_value=[
        SimpleNamespace(stage_index=0, node_type=StageNodeType.EXECUTION,
                        owner_id=11, name="", stage_status=StageStatus.READY),
    ])
    result = await taskService.update_task(team_id=1, caller_id=11, task_id=1, action="claim")
    assert result["success"] is False
    assert result["error_code"] == "dependency_not_met"


@pytest.mark.asyncio
async def test_update_task_claim_allowed_when_dependency_done(task_manager_mock, stage_manager_mock):
    """PENDING 且依赖已全部 DONE、当前节点已 `READY` ⇒ `claim` 置 IN_PROGRESS。

    #459：`PENDING` 本身不再是认领条件（判据只看链），但「依赖已满足、闸门已放行为
    `READY`」的任务照样能认领——这条守住 `PENDING` 不会被误挡在门外。
    """
    task = _build_task(status=TaskStatus.PENDING, assignee_id=11, creator_id=11, depends_on=[7])
    dep_task = _build_task(id=7, status=TaskStatus.DONE)
    task_manager_mock.get_task = AsyncMock(return_value=task)
    task_manager_mock.get_tasks_by_ids = AsyncMock(return_value=[dep_task])
    # 依赖满足后 auto_progress 会把节点补成 READY（真实生产路径），这里显式给出该形态
    stage_manager_mock.get_stages_by_task = AsyncMock(return_value=[
        SimpleNamespace(stage_index=0, node_type=StageNodeType.EXECUTION,
                        owner_id=11, name="", stage_status=StageStatus.READY),
    ])

    result = await taskService.update_task(team_id=1, caller_id=11, task_id=1, action="claim")

    assert result["success"] is True
    assert result["action"] == "claimed"
    assert result["task"]["status"] == "IN_PROGRESS"


@pytest.mark.asyncio
async def test_update_task_invalid_action_returns_failure(task_manager_mock):
    """非法 action 在**读任务之前**就被拒（不浪费一次查库）。"""
    result = await taskService.update_task(
        team_id=1, caller_id=11, task_id=1, action="not-an-action"
    )

    assert result["success"] is False
    assert result["error_code"] == "invalid_task_action"
    assert "无效的 action" in result["message"]
    task_manager_mock.get_task.assert_not_called()


@pytest.mark.asyncio
async def test_update_task_not_found_returns_failure(task_manager_mock):
    task_manager_mock.get_task = AsyncMock(return_value=None)

    result = await taskService.update_task(team_id=1, caller_id=11, task_id=999, action="claim")

    assert result["success"] is False
    assert "任务不存在" in result["message"]


@pytest.mark.asyncio
async def test_update_task_different_team_returns_failure(task_manager_mock):
    task = _build_task(team_id=2, assignee_id=11, creator_id=11)
    task_manager_mock.get_task = AsyncMock(return_value=task)

    result = await taskService.update_task(team_id=1, caller_id=11, task_id=1, action="claim")

    assert result["success"] is False
    assert "任务不属于当前团队" in result["message"]


@pytest.mark.asyncio
async def test_update_task_non_creator_cannot_cancel_before_claim(task_manager_mock):
    """未认领时取消权只归创建人：首棒执行人（非创建人）也不行。"""
    task = _build_task(status=TaskStatus.TODO, assignee_id=11, creator_id=30, reviewer_id=20)
    task_manager_mock.get_task = AsyncMock(return_value=task)

    result = await taskService.update_task(team_id=1, caller_id=11, task_id=1, action="cancel")

    assert result["success"] is False
    assert result["error_code"] == "permission_denied"


@pytest.mark.asyncio
async def test_update_task_manager_cannot_cancel_before_claim(task_manager_mock):
    """认领前只有创建人能取消，验收人也不行；创建人可取消。

    （认领后验收人作为当前持棒人仍可取消，见
    `test_update_task_reviewing_to_cancelled_by_reviewer`。）
    """
    task = _build_task(status=TaskStatus.TODO, assignee_id=11, creator_id=30, reviewer_id=20)
    task_manager_mock.get_task = AsyncMock(return_value=task)

    result = await taskService.update_task(team_id=1, caller_id=20, task_id=1, action="cancel")

    assert result["success"] is False
    assert result["error_code"] == "permission_denied"

    ok = await taskService.update_task(team_id=1, caller_id=30, task_id=1, action="cancel")
    assert ok["success"] is True
    assert ok["task"]["status"] == "CANCELLED"


@pytest.mark.asyncio
async def test_get_task_success_returns_task_dict(task_manager_mock):
    task = _build_task(id=1, team_id=1, title="main task", depends_on=[7])
    dep_task = _build_task(id=7, title="dep task", status=TaskStatus.DONE)
    task_manager_mock.get_task = AsyncMock(return_value=task)
    task_manager_mock.get_tasks_by_ids = AsyncMock(return_value=[dep_task])

    result = await taskService.get_task(team_id=1, task_id=1)

    assert result["success"] is True
    assert result["task"]["id"] == 1
    assert result["task"]["depends_on_details"] == [{"task_id": 7, "title": "dep task", "status": "DONE"}]


@pytest.mark.asyncio
async def test_get_task_not_found_returns_failure(task_manager_mock):
    task_manager_mock.get_task = AsyncMock(return_value=None)

    result = await taskService.get_task(team_id=1, task_id=1)

    assert result["success"] is False
    assert "任务不存在" in result["message"]


@pytest.mark.asyncio
async def test_get_task_wrong_team_returns_failure(task_manager_mock):
    task_manager_mock.get_task = AsyncMock(return_value=_build_task(team_id=2))

    result = await taskService.get_task(team_id=1, task_id=1)

    assert result["success"] is False
    assert "任务不属于当前团队" in result["message"]


@pytest.mark.asyncio
async def test_list_tasks_basic_call_returns_tasks(task_manager_mock):
    tasks = [
        _build_task(id=1, title="task 1", status=TaskStatus.TODO),
        _build_task(id=2, title="task 2", status=TaskStatus.DONE),
    ]
    task_manager_mock.list_tasks = AsyncMock(return_value=tasks)
    task_manager_mock.count_tasks = AsyncMock(return_value=2)

    result = await taskService.list_tasks(team_id=1)

    assert result["success"] is True
    assert result["count"] == 2  # 本页条数
    assert result["total"] == 2  # 符合条件的总数
    assert [task["id"] for task in result["tasks"]] == [1, 2]
    expected = _expected_filters()
    task_manager_mock.list_tasks.assert_awaited_once_with(
        1, limit=20, order=gtAgentTaskManager.ORDER_PRIORITY_FIRST, **expected
    )
    task_manager_mock.count_tasks.assert_awaited_once_with(1, **expected)


@pytest.mark.asyncio
async def test_list_tasks_total_is_real_total_not_page_len(task_manager_mock):
    """#67 回归：`total` = **真实总数**（跨页），`count` = 本页条数。"""
    page = [_build_task(id=i) for i in range(1, 21)]  # 本页满 20 条
    task_manager_mock.list_tasks = AsyncMock(return_value=page)
    task_manager_mock.count_tasks = AsyncMock(return_value=37)  # 实际共 37 条

    result = await taskService.list_tasks(team_id=1, view="holding", owner_id=11, limit=20)

    assert result["count"] == 20
    assert result["total"] == 37  # 被 limit 截断可被察觉（total > count）
    task_manager_mock.count_tasks.assert_awaited_once_with(
        1, **_expected_filters(current_owner_id=11)
    )


@pytest.mark.asyncio
async def test_list_tasks_counts_with_same_filters(task_manager_mock):
    """总数与列表必须走**同一过滤口径**（status / exclude_statuses 一并透传）。"""
    task_manager_mock.list_tasks = AsyncMock(return_value=[])
    task_manager_mock.count_tasks = AsyncMock(return_value=0)

    await taskService.list_tasks(team_id=1, view="holding", owner_id=11, open_only=True, limit=10)

    expected = _expected_filters(
        current_owner_id=11, exclude_statuses=[TaskStatus.DONE, TaskStatus.CANCELLED]
    )
    task_manager_mock.list_tasks.assert_awaited_once_with(
        1, limit=10, order=gtAgentTaskManager.ORDER_PRIORITY_FIRST, **expected
    )
    task_manager_mock.count_tasks.assert_awaited_once_with(1, **expected)


@pytest.mark.asyncio
async def test_list_tasks_explicit_status_is_passed_to_both_queries(task_manager_mock):
    """显式 status 时 `open_only` 不生效，且过滤条件同样透传给总数查询。"""
    task_manager_mock.list_tasks = AsyncMock(return_value=[])
    task_manager_mock.count_tasks = AsyncMock(return_value=0)

    await taskService.list_tasks(
        team_id=1, view="holding", owner_id=11, status="done", open_only=True
    )

    expected = _expected_filters(current_owner_id=11, status=TaskStatus.DONE)
    task_manager_mock.list_tasks.assert_awaited_once_with(
        1, limit=20, order=gtAgentTaskManager.ORDER_PRIORITY_FIRST, **expected
    )
    task_manager_mock.count_tasks.assert_awaited_once_with(1, **expected)


@pytest.mark.asyncio
async def test_list_tasks_status_array_is_passed_as_list_to_both_queries(task_manager_mock):
    """`status` 传数组 ⇒ DAL 收到 `list[TaskStatus]`（走 IN），单值/总数查询同口径。"""
    task_manager_mock.list_tasks = AsyncMock(return_value=[])
    task_manager_mock.count_tasks = AsyncMock(return_value=0)

    await taskService.list_tasks(
        team_id=1, view="holding", owner_id=11, status=["TODO", "done"]
    )

    expected = _expected_filters(
        current_owner_id=11, status=[TaskStatus.TODO, TaskStatus.DONE]  # 大小写混合已归一
    )
    task_manager_mock.list_tasks.assert_awaited_once_with(
        1, limit=20, order=gtAgentTaskManager.ORDER_PRIORITY_FIRST, **expected
    )
    task_manager_mock.count_tasks.assert_awaited_once_with(1, **expected)


@pytest.mark.asyncio
async def test_list_tasks_bare_status_string_is_not_iterated_per_character(task_manager_mock):
    """**裸字符串陷阱回归测试**：`status="TODO"` 必须等同于 `status=["TODO"]`。

    `run_tool_call` 不做类型校验，模型可能仍按老习惯传裸字符串。若实现对列表
    直接 `for s in status`，字符串会被**逐字符迭代**成 `T` / `O` / `D` / `O`，
    报「非法状态 T」——一个看起来像用户输错、实际是代码 bug 的报错。
    """
    task_manager_mock.list_tasks = AsyncMock(return_value=[])
    task_manager_mock.count_tasks = AsyncMock(return_value=0)

    await taskService.list_tasks(team_id=1, status="TODO")
    single_kwargs = dict(task_manager_mock.list_tasks.await_args.kwargs)

    task_manager_mock.list_tasks.reset_mock()
    task_manager_mock.count_tasks.reset_mock()
    await taskService.list_tasks(team_id=1, status=["TODO"])
    bare_kwargs = dict(task_manager_mock.list_tasks.await_args.kwargs)

    # 单值 ⇒ TaskStatus.TODO（走 ==）；单元素列表 ⇒ [TaskStatus.TODO]（走 IN）
    assert single_kwargs["status"] == TaskStatus.TODO
    assert bare_kwargs["status"] == [TaskStatus.TODO]
    # 其余过滤条件必须完全一致（只有 status 的表达形式不同）
    for key in ("exclude_statuses", "current_owner_id", "participated_ids", "limit", "order"):
        assert single_kwargs[key] == bare_kwargs[key], key
    # 绝不出现「逐字符迭代」的痕迹
    assert "T" not in bare_kwargs["status"]


@pytest.mark.asyncio
async def test_list_tasks_status_normalized_to_list_before_iteration(task_manager_mock):
    """裸字符串在解析**之前**就已归一成列表（`assert not isinstance(status, str)` 守）。

    这条钉住「归一发生在迭代前」：若有人把 `status = [status]` 挪到解析之后，
    `for raw in "TODO"` 会逐字符跑一遍，上面那条用例会报「非法状态 T」。
    这里直接观察解析结果，不依赖报错文案。
    """
    task_manager_mock.list_tasks = AsyncMock(return_value=[])
    task_manager_mock.count_tasks = AsyncMock(return_value=0)

    await taskService.list_tasks(team_id=1, status="IN_PROGRESS")

    assert task_manager_mock.list_tasks.await_args.kwargs["status"] == TaskStatus.IN_PROGRESS


@pytest.mark.asyncio
async def test_list_tasks_non_string_status_element_is_reported_invalid(task_manager_mock):
    """列表元素不是字符串（如整数）⇒ 归入非法项，而不是先 `.upper()` 炸 AttributeError。"""
    result = await taskService.list_tasks(team_id=1, status=[1, "TODO"])

    assert result["success"] is False
    assert result["error_code"] == "invalid_status"
    assert "1" in result["message"]
    task_manager_mock.list_tasks.assert_not_called()


@pytest.mark.asyncio
async def test_list_tasks_status_array_is_deduplicated_in_order(task_manager_mock):
    """重复值去重但保持首次出现顺序（避免 `IN (TODO, TODO)` 这类无意义 SQL）。"""
    task_manager_mock.list_tasks = AsyncMock(return_value=[])
    task_manager_mock.count_tasks = AsyncMock(return_value=0)

    await taskService.list_tasks(team_id=1, status=["done", "TODO", "DONE"])

    assert task_manager_mock.list_tasks.await_args.kwargs["status"] == [TaskStatus.DONE, TaskStatus.TODO]


@pytest.mark.asyncio
async def test_list_tasks_status_array_rejects_whole_request_on_invalid_value(task_manager_mock):
    """数组里有非法值 ⇒ **整体报错**并列出非法项，不静默丢弃后返回一个看似正常的子集。"""
    task_manager_mock.list_tasks = AsyncMock(return_value=[])
    task_manager_mock.count_tasks = AsyncMock(return_value=0)

    result = await taskService.list_tasks(team_id=1, status=["TODO", "xxx"])

    assert result["success"] is False
    assert result["error_code"] == "invalid_status"
    assert "xxx" in result["message"]
    assert "TODO" in result["message"]  # 有效值清单也给出来
    task_manager_mock.list_tasks.assert_not_called()
    task_manager_mock.count_tasks.assert_not_called()


@pytest.mark.asyncio
async def test_list_tasks_status_array_empty_is_rejected(task_manager_mock):
    """空数组不能当成「不过滤」静默放行（那会返回全量，语义上与调用意图相反）。"""
    result = await taskService.list_tasks(team_id=1, status=[])

    assert result["success"] is False
    assert result["error_code"] == "invalid_status"
    assert "为空" in result["message"]


@pytest.mark.asyncio
async def test_list_tasks_status_array_ignores_open_only(task_manager_mock):
    """显式传 status（含数组）时 `open_only` 不生效：不得再叠加排除条件。"""
    task_manager_mock.list_tasks = AsyncMock(return_value=[])
    task_manager_mock.count_tasks = AsyncMock(return_value=0)

    await taskService.list_tasks(team_id=1, status=["DONE"], open_only=True)

    kwargs = task_manager_mock.list_tasks.await_args.kwargs
    assert kwargs["status"] == [TaskStatus.DONE]
    assert kwargs["exclude_statuses"] is None


# ---------------------------------------------------------------------------
# #81：返回体补 assignee_name / reviewer_name（一次批量查，禁止 N+1）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_list_tasks_adds_assignee_and_reviewer_display_names(
    task_manager_mock, agent_manager_mock
):
    """每个任务补 `assignee_name` / `reviewer_name` / `current_owner_name`（display_name 口径）。"""
    task_manager_mock.list_tasks = AsyncMock(return_value=[
        _build_task(id=1, assignee_id=11, reviewer_id=20),
    ])
    task_manager_mock.count_tasks = AsyncMock(return_value=1)
    agent_manager_mock.get_agents_by_ids = AsyncMock(return_value=[
        SimpleNamespace(id=11, display_name="李哥"),
        SimpleNamespace(id=20, display_name="小马哥"),
    ])

    result = await taskService.list_tasks(team_id=1, view="participated", caller_id=11)

    task = result["tasks"][0]
    assert task["assignee_id"] == 11 and task["assignee_name"] == "李哥"
    assert task["reviewer_id"] == 20 and task["reviewer_name"] == "小马哥"
    # #417：当前持棒人也补名字（前端口径与 get_task_detail 一致）
    assert task["current_owner_id"] == 11 and task["current_owner_name"] == "李哥"


@pytest.mark.asyncio
async def test_list_tasks_resolves_agent_names_with_one_batched_query(
    task_manager_mock, agent_manager_mock
):
    """**防 N+1 回归**：多个任务、多个不同 Agent，只允许一次 `get_agents_by_ids`。"""
    task_manager_mock.list_tasks = AsyncMock(return_value=[
        _build_task(id=1, assignee_id=11, reviewer_id=20),
        _build_task(id=2, assignee_id=12, reviewer_id=20),
        _build_task(id=3, assignee_id=11, reviewer_id=None),
    ])
    task_manager_mock.count_tasks = AsyncMock(return_value=3)
    get_agents_by_ids = AsyncMock(return_value=[
        SimpleNamespace(id=11, display_name="李哥"),
        SimpleNamespace(id=12, display_name="阿张"),
        SimpleNamespace(id=20, display_name="小马哥"),
    ])
    agent_manager_mock.get_agents_by_ids = get_agents_by_ids

    result = await taskService.list_tasks(team_id=1, view="participated", caller_id=6)

    assert result["count"] == 3
    get_agents_by_ids.assert_awaited_once()
    # 去重后一次查完：{11, 20, 12}（按首次出现顺序），不是 3 条任务 × 3 个字段
    assert sorted(get_agents_by_ids.await_args.args[0]) == [11, 12, 20]


@pytest.mark.asyncio
async def test_list_tasks_unknown_agent_falls_back_to_agent_id_placeholder(
    task_manager_mock, agent_manager_mock
):
    """Agent 已删除 ⇒ 占位名 `Agent#<id>`（与 `agentTurnRunner` 同口径），不抛异常。"""
    task_manager_mock.list_tasks = AsyncMock(return_value=[
        _build_task(id=1, assignee_id=99, reviewer_id=None),
    ])
    task_manager_mock.count_tasks = AsyncMock(return_value=1)
    agent_manager_mock.get_agents_by_ids = AsyncMock(return_value=[])  # 查不到

    result = await taskService.list_tasks(team_id=1, view="participated", caller_id=99)

    task = result["tasks"][0]
    assert task["assignee_name"] == "Agent#99"
    assert task["reviewer_name"] is None  # reviewer_id=None ⇒ None，不是 "Agent#None"


@pytest.mark.asyncio
async def test_list_tasks_no_agents_skips_agent_query(task_manager_mock, agent_manager_mock):
    """所有任务都没有 assignee/reviewer（或列表为空）⇒ 不去打 Agent 表。"""
    task_manager_mock.list_tasks = AsyncMock(return_value=[
        _build_task(id=1, assignee_id=None, reviewer_id=None),
    ])
    task_manager_mock.count_tasks = AsyncMock(return_value=1)

    result = await taskService.list_tasks(team_id=1)

    assert result["tasks"][0]["assignee_name"] is None
    assert result["tasks"][0]["reviewer_name"] is None
    agent_manager_mock.get_agents_by_ids.assert_not_called()


@pytest.mark.asyncio
async def test_list_tasks_echoes_limit(task_manager_mock):
    """返回体回显**实际生效**的 limit（工具层已收敛过），便于模型判断是否被截断。"""
    task_manager_mock.list_tasks = AsyncMock(return_value=[])
    task_manager_mock.count_tasks = AsyncMock(return_value=0)

    result = await taskService.list_tasks(team_id=1, limit=5)

    assert result["limit"] == 5


# ---------------------------------------------------------------------------
# `title_keyword`（按任务标题搜索）与 `order`（倒序隔离）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_list_tasks_title_keyword_is_forwarded_to_dal(
    task_manager_mock, agent_manager_mock
):
    """`title_keyword` 原样传给 DAL（列表与统计同口径）。"""
    task_manager_mock.list_tasks = AsyncMock(return_value=[])
    task_manager_mock.count_tasks = AsyncMock(return_value=0)

    await taskService.list_tasks(team_id=1, title_keyword="登录")

    assert task_manager_mock.list_tasks.await_args.kwargs["title_keyword"] == "登录"
    assert task_manager_mock.count_tasks.await_args.kwargs["title_keyword"] == "登录"
    # 标题搜索不碰 Agent 表：它不是人名搜索
    agent_manager_mock.get_team_all_agents.assert_not_called()


@pytest.mark.asyncio
async def test_list_tasks_title_keyword_strips_whitespace(
    task_manager_mock, agent_manager_mock
):
    """两侧空白先 strip，避免 `" 登录 "` 因首尾空格匹配不到。"""
    task_manager_mock.list_tasks = AsyncMock(return_value=[])
    task_manager_mock.count_tasks = AsyncMock(return_value=0)

    await taskService.list_tasks(team_id=1, title_keyword="  登录  ")

    assert task_manager_mock.list_tasks.await_args.kwargs["title_keyword"] == "登录"


@pytest.mark.asyncio
async def test_list_tasks_blank_title_keyword_is_no_filter(
    task_manager_mock, agent_manager_mock
):
    """空串 / 纯空白 ⇒ 不加标题过滤（关键字不传给 DAL）。

    `LIKE '%%'` 会匹配全部任务，把它当成过滤条件等于静默取消过滤，所以这里必须归一成 None。
    """
    task_manager_mock.list_tasks = AsyncMock(return_value=[])
    task_manager_mock.count_tasks = AsyncMock(return_value=0)

    await taskService.list_tasks(team_id=1, title_keyword="   ")

    assert task_manager_mock.list_tasks.await_args.kwargs.get("title_keyword") is None


@pytest.mark.asyncio
async def test_list_tasks_title_keyword_keeps_view_agent_filter(
    task_manager_mock, agent_manager_mock, stage_manager_mock
):
    """标题关键字与 `view` 是 AND：`participated_ids` 仍按可见范围收窄，不被关键字覆盖。"""
    task_manager_mock.list_tasks = AsyncMock(return_value=[])
    task_manager_mock.count_tasks = AsyncMock(return_value=0)
    stage_manager_mock.get_task_ids_by_stage_owner = AsyncMock(return_value=[])

    tree_patch, subs_patch = _patch_dept_tree(manager_id=6, subordinates={8, 9})
    with tree_patch, subs_patch:
        await taskService.list_tasks(
            team_id=1, view="team", caller_id=7, title_keyword="登录"
        )

    kwargs = task_manager_mock.list_tasks.await_args.kwargs
    assert kwargs["participated_ids"] == [7, 8, 9]
    assert kwargs["title_keyword"] == "登录"


@pytest.mark.asyncio
async def test_list_tasks_without_keyword_passes_no_title_keyword(task_manager_mock):
    """不传 `title_keyword` 时不给 DAL 该参数（与新增该参数前一致，不加过滤）。"""
    task_manager_mock.list_tasks = AsyncMock(return_value=[])
    task_manager_mock.count_tasks = AsyncMock(return_value=0)

    await taskService.list_tasks(team_id=1)

    assert task_manager_mock.list_tasks.await_args.kwargs.get("title_keyword") is None


@pytest.mark.asyncio
async def test_list_tasks_default_order_is_unchanged(task_manager_mock):
    """**防回退关键断言**：不传 `order` 时透传 `ORDER_PRIORITY_FIRST`（DAL 默认值）。

    `taskService.list_tasks` 同时被 Web 列表接口（`agentController.py`）调用，
    排序默认值一变就会静默翻掉前端任务列表顺序。
    """
    task_manager_mock.list_tasks = AsyncMock(return_value=[])
    task_manager_mock.count_tasks = AsyncMock(return_value=0)

    await taskService.list_tasks(team_id=1)

    assert task_manager_mock.list_tasks.await_args.kwargs["order"] == gtAgentTaskManager.ORDER_PRIORITY_FIRST


@pytest.mark.asyncio
async def test_list_tasks_forwards_explicit_order(task_manager_mock):
    """显式传 `order` 时原样透传（工具层就是靠这个把倒序限制在 Agent 侧）。"""
    task_manager_mock.list_tasks = AsyncMock(return_value=[])
    task_manager_mock.count_tasks = AsyncMock(return_value=0)

    await taskService.list_tasks(team_id=1, order=gtAgentTaskManager.ORDER_ID_DESC)

    assert task_manager_mock.list_tasks.await_args.kwargs["order"] == gtAgentTaskManager.ORDER_ID_DESC


@pytest.mark.asyncio
async def test_create_task_publishes_task_created_and_event_appended(task_manager_mock, publish_mock):
    """创建任务成功时：TASK_CREATED（列表刷新）+ TASK_EVENT_APPENDED（时间线实时）各一次。"""
    result = await taskService.create_task(
        team_id=1,
        creator_id=11,
        title="broadcast test",
        stages=[11],
    )

    assert result["success"] is True
    topics = [call.args[0].name for call in publish_mock.call_args_list]
    assert topics == ["TASK_CREATED", "TASK_EVENT_APPENDED"]

    created_call = publish_mock.call_args_list[0]
    assert created_call.kwargs["task"].title == "broadcast test"

    appended_call = publish_mock.call_args_list[1]
    assert appended_call.kwargs["team_id"] == 1
    # 创建事件：from=NULL、to=初始状态、actor=creator
    assert appended_call.kwargs["task_event"]["from_status"] is None
    assert appended_call.kwargs["task"] is not None


@pytest.mark.asyncio
async def test_update_task_publishes_event_then_task_changed(task_manager_mock, publish_mock):
    """流转成功时：先 TASK_EVENT_APPENDED（事务后），再 TASK_CHANGED（列表刷新）。"""
    task = _build_task(status=TaskStatus.IN_PROGRESS, assignee_id=11, creator_id=11, reviewer_id=20)
    task_manager_mock.get_task = AsyncMock(return_value=task)

    result = await taskService.update_task(team_id=1, caller_id=11, task_id=1, action="advance")

    assert result["success"] is True
    topics = [call.args[0].name for call in publish_mock.call_args_list]
    assert topics == ["TASK_EVENT_APPENDED", "TASK_CHANGED"]
    assert publish_mock.call_args_list[1].kwargs["old_status"] == "IN_PROGRESS"


@pytest.mark.asyncio
async def test_update_task_comment_publishes_event_appended(task_manager_mock, publish_mock):
    """评论不改主表，但仍要推送事件让时间线实时可见。"""
    task = _build_task(status=TaskStatus.IN_PROGRESS, assignee_id=11, creator_id=11, reviewer_id=20)
    task_manager_mock.get_task = AsyncMock(return_value=task)

    await taskService.update_task(team_id=1, caller_id=99, task_id=1, note="路过留言")

    topics = [call.args[0].name for call in publish_mock.call_args_list]
    assert topics == ["TASK_EVENT_APPENDED"]


@pytest.mark.asyncio
async def test_create_task_does_not_publish_on_failure(task_manager_mock, publish_mock):
    """创建任务失败时不应发布任何事件。"""
    result = await taskService.create_task(
        team_id=1,
        creator_id=11,
        title="bad priority",
        stages=[11],
        priority="urgent",
    )

    assert result["success"] is False
    publish_mock.assert_not_called()


@pytest.mark.asyncio
async def test_update_task_does_not_publish_on_failure(task_manager_mock, publish_mock):
    """更新任务失败时不应发布任何事件。"""
    task_manager_mock.get_task = AsyncMock(return_value=None)

    result = await taskService.update_task(team_id=1, caller_id=11, task_id=999, action="claim")

    assert result["success"] is False
    publish_mock.assert_not_called()


@pytest.mark.asyncio
async def test_list_tasks_open_only_excludes_done_and_cancelled(task_manager_mock):
    task_manager_mock.list_tasks = AsyncMock(return_value=[_build_task(id=3, status=TaskStatus.IN_PROGRESS)])
    task_manager_mock.count_tasks = AsyncMock(return_value=1)

    result = await taskService.list_tasks(
        team_id=1, view="holding", owner_id=11, open_only=True, limit=10
    )

    assert result["success"] is True
    assert result["count"] == 1
    assert result["total"] == 1
    task_manager_mock.list_tasks.assert_awaited_once_with(
        1,
        limit=10,
        order=gtAgentTaskManager.ORDER_PRIORITY_FIRST,
        **_expected_filters(
            current_owner_id=11, exclude_statuses=[TaskStatus.DONE, TaskStatus.CANCELLED]
        ),
    )


# ---------------------------------------------------------------------------
# #76：`list_tasks` 的 scope（self / team）与可见范围解析
# ---------------------------------------------------------------------------


def _patch_dept_tree(manager_id: int | None, subordinates: set[int] | None):
    """patch 部门树两个入口：根主管 ID + 下属集合（None ⇒ 没有部门树）。"""
    tree = None if manager_id is None else SimpleNamespace(manager_id=manager_id)
    return (
        patch("service.deptService.get_dept_tree", new=AsyncMock(return_value=tree)),
        patch(
            "service.deptService.get_sub_agent_ids",
            new=AsyncMock(return_value=set(subordinates or ())),
        ),
    )


@pytest.mark.asyncio
async def test_resolve_visible_agent_ids_root_leader_is_unbounded():
    """Root Leader（根部门主管）⇒ `None`：不限范围，可见全团队。"""
    tree_patch, subs_patch = _patch_dept_tree(manager_id=6, subordinates={7, 8})
    with tree_patch, subs_patch:
        assert await taskService.resolve_visible_agent_ids(team_id=1, caller_id=6) is None


@pytest.mark.asyncio
async def test_resolve_visible_agent_ids_dept_manager_sees_self_and_subtree():
    """部门主管 ⇒ 自己 + 子孙部门成员（排序确定，便于断言与日志复现）。"""
    tree_patch, subs_patch = _patch_dept_tree(manager_id=6, subordinates={9, 8})
    with tree_patch, subs_patch:
        visible = await taskService.resolve_visible_agent_ids(team_id=1, caller_id=7)

    assert visible == [7, 8, 9]


@pytest.mark.asyncio
async def test_resolve_visible_agent_ids_plain_member_has_no_team_scope():
    """普通成员（非任何部门主管）⇒ `[]`：没有管理视角。"""
    tree_patch, subs_patch = _patch_dept_tree(manager_id=6, subordinates=set())
    with tree_patch, subs_patch:
        assert await taskService.resolve_visible_agent_ids(team_id=1, caller_id=8) == []


@pytest.mark.asyncio
async def test_resolve_visible_agent_ids_without_dept_tree_falls_back_to_self():
    """团队还没部门树 ⇒ 退化为「只看自己」：不放开全团队，也不误报无权限。"""
    tree_patch, subs_patch = _patch_dept_tree(manager_id=None, subordinates=set())
    with tree_patch, subs_patch:
        assert await taskService.resolve_visible_agent_ids(team_id=1, caller_id=8) == [8]


@pytest.mark.asyncio
async def test_resolve_visible_scope_flags_degradation_when_dept_tree_missing():
    """降级必须**显式标记**：既降级又沉默 ⇒ 调用方会以为「全团就这些任务」。"""
    tree_patch, subs_patch = _patch_dept_tree(manager_id=None, subordinates=set())
    with tree_patch, subs_patch:
        scope = await taskService.resolve_visible_scope(team_id=1, caller_id=8)

    assert scope.agent_ids == [8]
    assert scope.degraded is True


@pytest.mark.asyncio
async def test_resolve_visible_scope_no_degradation_with_normal_tree():
    """正常部门树不置降级标记（否则「降级」会变成噪声，失去警示作用）。"""
    tree_patch, subs_patch = _patch_dept_tree(manager_id=6, subordinates={8})
    with tree_patch, subs_patch:
        scope = await taskService.resolve_visible_scope(team_id=1, caller_id=7)

    assert scope.agent_ids == [7, 8]
    assert scope.degraded is False


@pytest.mark.asyncio
async def test_resolve_visible_agent_ids_without_caller_has_no_scope():
    """拿不到调用者身份 ⇒ `[]`（宁可不给，也不当成 Root Leader 放开全团队）。"""
    assert await taskService.resolve_visible_agent_ids(team_id=1, caller_id=None) == []


@pytest.mark.asyncio
async def test_list_tasks_view_team_root_leader_queries_without_range(task_manager_mock):
    """Root Leader + `view="team"` ⇒ 不加范围限制，能拿到他人的任务。"""
    task_manager_mock.list_tasks = AsyncMock(
        return_value=[_build_task(id=1, assignee_id=11), _build_task(id=2, assignee_id=99)]
    )
    task_manager_mock.count_tasks = AsyncMock(return_value=2)

    tree_patch, subs_patch = _patch_dept_tree(manager_id=6, subordinates={7, 8})
    with tree_patch, subs_patch:
        result = await taskService.list_tasks(team_id=1, view="team", caller_id=6)

    assert result["success"] is True
    assert result["total"] == 2
    expected = _expected_filters()
    task_manager_mock.list_tasks.assert_awaited_once_with(
        1, limit=20, order=gtAgentTaskManager.ORDER_PRIORITY_FIRST, **expected
    )
    task_manager_mock.count_tasks.assert_awaited_once_with(1, **expected)


@pytest.mark.asyncio
async def test_list_tasks_view_team_dept_manager_passes_visible_ids_to_both_queries(
    task_manager_mock, stage_manager_mock
):
    """部门主管 + `view="team"` ⇒ participated_ids = 自己 + 子孙；`total` 与列表同一口径。"""
    task_manager_mock.list_tasks = AsyncMock(return_value=[_build_task(id=5, assignee_id=8)])
    task_manager_mock.count_tasks = AsyncMock(return_value=1)
    stage_manager_mock.get_task_ids_by_stage_owner = AsyncMock(return_value=[5])

    tree_patch, subs_patch = _patch_dept_tree(manager_id=6, subordinates={8})
    with tree_patch, subs_patch:
        result = await taskService.list_tasks(team_id=1, view="team", caller_id=7)

    assert result["success"] is True
    expected = _expected_filters(participated_ids=[7, 8], stage_task_ids=[5])
    task_manager_mock.list_tasks.assert_awaited_once_with(
        1, limit=20, order=gtAgentTaskManager.ORDER_PRIORITY_FIRST, **expected
    )
    task_manager_mock.count_tasks.assert_awaited_once_with(1, **expected)


@pytest.mark.asyncio
async def test_list_tasks_view_team_plain_member_is_rejected_not_downgraded(task_manager_mock):
    """普通成员 + `view="team"` 且无过滤条件 ⇒ `scope_not_permitted`，**不静默降级**。"""
    tree_patch, subs_patch = _patch_dept_tree(manager_id=6, subordinates=set())
    with tree_patch, subs_patch:
        result = await taskService.list_tasks(team_id=1, view="team", caller_id=8)

    assert result["success"] is False
    assert result["error_code"] == "scope_not_permitted"
    task_manager_mock.list_tasks.assert_not_called()
    task_manager_mock.count_tasks.assert_not_called()


@pytest.mark.asyncio
async def test_list_tasks_view_team_member_with_filter_narrows_to_owner(
    task_manager_mock, stage_manager_mock
):
    """普通成员 `view="team"` + 显式 owner_id ⇒ 收窄到该成员的 participated 范围。"""
    task_manager_mock.list_tasks = AsyncMock(return_value=[_build_task(id=5, assignee_id=8)])
    task_manager_mock.count_tasks = AsyncMock(return_value=1)
    stage_manager_mock.get_task_ids_by_stage_owner = AsyncMock(return_value=[])

    tree_patch, subs_patch = _patch_dept_tree(manager_id=6, subordinates=set())
    with tree_patch, subs_patch:
        result = await taskService.list_tasks(team_id=1, view="team", caller_id=8, owner_id=8)

    assert result["success"] is True
    expected = _expected_filters(participated_ids=[8], stage_task_ids=[])
    task_manager_mock.list_tasks.assert_awaited_once_with(
        1, limit=20, order=gtAgentTaskManager.ORDER_PRIORITY_FIRST, **expected
    )
    task_manager_mock.count_tasks.assert_awaited_once_with(1, **expected)


@pytest.mark.asyncio
async def test_list_tasks_view_none_keeps_web_behavior(task_manager_mock):
    """`view=None` 是 Web 团队页内部契约：不加任何视角过滤（`TeamTasksHandler` 依赖）。

    服务层绝不能把 `view=None` 默认成 `"holding"` —— 那时 `caller_id=None` 会直接
    报 `missing_target`（HTTP 500）。智能默认只在工具层 `tools.list_tasks` 做。
    """
    task_manager_mock.list_tasks = AsyncMock(return_value=[])
    task_manager_mock.count_tasks = AsyncMock(return_value=0)

    result = await taskService.list_tasks(team_id=1, caller_id=8)

    assert result["success"] is True
    assert "view" not in result
    expected = _expected_filters()
    task_manager_mock.list_tasks.assert_awaited_once_with(
        1, limit=20, order=gtAgentTaskManager.ORDER_PRIORITY_FIRST, **expected
    )
    task_manager_mock.count_tasks.assert_awaited_once_with(1, **expected)


@pytest.mark.asyncio
async def test_list_tasks_view_participated_returns_self_related_only(
    task_manager_mock, stage_manager_mock
):
    """`view="participated"` = 我参与过（创建 / 当前持棒 / 任意节点负责人）。

    v2 的 `scope="self"` 只看 `assignee_id OR reviewer_id`，会漏掉「我是中间节点负责人」
    的任务；#417 用 `get_task_ids_by_stage_owner` 补上这一块（设计 §3.3）。
    """
    task_manager_mock.list_tasks = AsyncMock(
        return_value=[_build_task(id=1, assignee_id=7), _build_task(id=2, assignee_id=9, reviewer_id=7)]
    )
    task_manager_mock.count_tasks = AsyncMock(return_value=2)
    stage_manager_mock.get_task_ids_by_stage_owner = AsyncMock(return_value=[3])

    result = await taskService.list_tasks(team_id=1, view="participated", caller_id=7)

    assert result["success"] is True
    # `participated` **不带** `current_owner_id`：DAL 里它与 `participated_ids` 是两个
    # 独立 `where()` ⇒ AND，带上就等于 holding，会把「我建已交棒」「我是中间节点负责人」
    # 两类单过滤掉（架构组复核缺陷；反向对照见真库用例
    # `TestListTasksParticipatedViewRealDb`）。
    expected = _expected_filters(participated_ids=[7], stage_task_ids=[3])
    task_manager_mock.list_tasks.assert_awaited_once_with(
        1, limit=20, order=gtAgentTaskManager.ORDER_PRIORITY_FIRST, **expected
    )
    task_manager_mock.count_tasks.assert_awaited_once_with(1, **expected)


@pytest.mark.asyncio
async def test_list_tasks_holding_stacks_with_explicit_filters(task_manager_mock):
    """视角与过滤器同传 ⇒ 「范围内且满足过滤器」（AND），不报错。"""
    task_manager_mock.list_tasks = AsyncMock(return_value=[])
    task_manager_mock.count_tasks = AsyncMock(return_value=0)

    await taskService.list_tasks(team_id=1, view="holding", caller_id=7, status=["TODO"])

    expected = _expected_filters(current_owner_id=7, status=[TaskStatus.TODO])
    task_manager_mock.list_tasks.assert_awaited_once_with(
        1, limit=20, order=gtAgentTaskManager.ORDER_PRIORITY_FIRST, **expected
    )
    task_manager_mock.count_tasks.assert_awaited_once_with(1, **expected)


@pytest.mark.asyncio
async def test_list_tasks_holding_without_caller_is_rejected(task_manager_mock):
    """拿不到调用者身份也没有 `owner_id` ⇒ `missing_target`（不猜、不放全量）。"""
    result = await taskService.list_tasks(team_id=1, view="holding", caller_id=None)

    assert result["success"] is False
    assert result["error_code"] == "missing_target"
    task_manager_mock.list_tasks.assert_not_called()


@pytest.mark.asyncio
async def test_list_tasks_view_team_degraded_is_flagged(task_manager_mock, stage_manager_mock):
    """部门树缺失 ⇒ 降级为只看自己，但**必须**带 `scope_degraded` + message 告知调用方。"""
    task_manager_mock.list_tasks = AsyncMock(return_value=[_build_task(id=1, assignee_id=8)])
    task_manager_mock.count_tasks = AsyncMock(return_value=1)
    stage_manager_mock.get_task_ids_by_stage_owner = AsyncMock(return_value=[])

    tree_patch, subs_patch = _patch_dept_tree(manager_id=None, subordinates=set())
    with tree_patch, subs_patch:
        result = await taskService.list_tasks(team_id=1, view="team", caller_id=8)

    assert result["success"] is True
    assert result["scope_degraded"] is True
    assert "降级" in result["message"]
    task_manager_mock.list_tasks.assert_awaited_once_with(
        1,
        limit=20,
        order=gtAgentTaskManager.ORDER_PRIORITY_FIRST,
        **_expected_filters(participated_ids=[8], stage_task_ids=[]),
    )


@pytest.mark.asyncio
async def test_list_tasks_invalid_view_is_rejected(task_manager_mock):
    """非法 view（Literal 之外的入口，如 Web 接口）⇒ `invalid_view`，不落到全量查询。"""
    result = await taskService.list_tasks(team_id=1, view="all", caller_id=8)

    assert result["success"] is False
    assert result["error_code"] == "invalid_view"
    task_manager_mock.list_tasks.assert_not_called()


# ---------------------------------------------------------------------------
# #64 C-1：新增行为分支 / 新边的测试覆盖（阿张复核要求）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_update_task_advance_on_last_node_finishes_task(task_manager_mock, event_manager_mock):
    """单节点链（无审核节点）末端 `advance` ⇒ 直接 DONE。

    v2 的 `no_reviewer`（未设验收人不能提交审核）随「审核人」概念一起消失：
    没有审核节点就没有「提交审核」这一步，交棒即完成。
    """
    task = _build_task(status=TaskStatus.IN_PROGRESS, assignee_id=11, creator_id=11, reviewer_id=None)
    task_manager_mock.get_task = AsyncMock(return_value=task)

    result = await taskService.update_task(team_id=1, caller_id=11, task_id=1, action="advance")

    assert result["success"] is True
    assert result["task"]["status"] == "DONE"
    event_manager_mock.append_event.assert_awaited_once()


@pytest.mark.asyncio
async def test_update_task_advance_goes_to_review_not_done(task_manager_mock):
    """有审核节点时，执行人 `advance` 只能交到审核节点，不可能直接 DONE。

    这条取代 v2 的 `review_required`：新模型里「跳过审核」在结构上就无法表达——
    交棒只走向下一节点，没有任何参数能让执行人指定终点。

    #466：交棒到**审核节点**（`READY`、未认领）后顶层状态是 `WAIT_REVIEW`（待验收）；
    审核人 `claim` 之后才变 `REVIEWING`（验收中）。与 `EXECUTION` 节点交棒派生 `TODO` 形成对照。
    """
    task = _build_task(status=TaskStatus.IN_PROGRESS, assignee_id=11, creator_id=11, reviewer_id=20)
    task_manager_mock.get_task = AsyncMock(return_value=task)

    result = await taskService.update_task(team_id=1, caller_id=11, task_id=1, action="advance")

    assert result["success"] is True
    assert result["task"]["status"] == "WAIT_REVIEW"
    assert result["task"]["current_stage"] == 1


@pytest.mark.asyncio
async def test_update_task_advance_from_todo_hands_to_first_review(task_manager_mock):
    """TODO 上直接 `advance`：跳过认领、把棒交给第一个审核节点。

    v2 在这里报 `review_required`（不许 TODO→DONE）。新模型不允许「指定终点」，
    所以 TODO 起手只有一个可去的地方——下一节点；本条钉住这个唯一去向。

    #466：交棒后顶层状态是 `WAIT_REVIEW`（下一棒是审核节点、`READY` 未认领）；
    审核人认领后才升到 `REVIEWING`。
    """
    task = _build_task(status=TaskStatus.TODO, assignee_id=11, creator_id=11, reviewer_id=20)
    task_manager_mock.get_task = AsyncMock(return_value=task)

    result = await taskService.update_task(team_id=1, caller_id=11, task_id=1, action="advance")

    assert result["success"] is True
    assert result["task"]["status"] == "WAIT_REVIEW"
    assert result["task"]["current_stage"] == 1


@pytest.mark.asyncio
async def test_update_task_resume_unclaimed_hold_returns_todo(task_manager_mock, stage_manager_mock):
    """创建即搁置（从未认领）+ 无未完成依赖 ⇒ `resume` 回到 **TODO**，不是 IN_PROGRESS。

    这是设计 §2.2 的耦合不变量：写 IN_PROGRESS 会让「已认领」被反向推出，创建人就再也
    拿不回取消权（Bug ④ 的根因）。

    #444：判定「是否已认领」不再查事件表，改为看节点——**按 #444 之后的建单口径**，
    创建即搁置的任务首节点是 `WAITING`（闸门未放行），因此这里显式给出一条 `WAITING`
    链；恢复时把它补成 `READY` 并派生 `TODO`。
    """
    stage_manager_mock.get_stages_by_task = AsyncMock(return_value=[
        SimpleNamespace(stage_index=0, node_type=StageNodeType.EXECUTION,
                        owner_id=11, name="", stage_status=StageStatus.WAITING),
    ])
    task = _build_task(status=TaskStatus.ON_HOLD, assignee_id=11, creator_id=11, reviewer_id=None)
    task_manager_mock.get_task = AsyncMock(return_value=task)

    result = await taskService.update_task(team_id=1, caller_id=11, task_id=1, action="resume")

    assert result["success"] is True
    assert result["action"] == "resumed"
    assert result["task"]["status"] == "TODO"
    assert stage_manager_mock.update_stage_statuses.await_args.args[1] == {0: StageStatus.READY}


@pytest.mark.asyncio
async def test_update_task_pending_to_on_hold_allowed(task_manager_mock):
    """PENDING → ON_HOLD 合法（未认领，创建人可搁置）。"""
    task = _build_task(status=TaskStatus.PENDING, assignee_id=11, creator_id=11, reviewer_id=None)
    task_manager_mock.get_task = AsyncMock(return_value=task)

    result = await taskService.update_task(
        team_id=1, caller_id=11, task_id=1, action="hold", note="等上游"
    )

    assert result["success"] is True
    assert result["action"] == "held"
    assert result["task"]["status"] == "ON_HOLD"


@pytest.mark.asyncio
async def test_update_task_reviewing_to_cancelled_by_reviewer(task_manager_mock):
    """验收人（= 已认领后的当前持棒人）可取消 REVIEWING 任务。"""
    task = _build_task(status=TaskStatus.REVIEWING, assignee_id=11, creator_id=30, reviewer_id=20)
    task_manager_mock.get_task = AsyncMock(return_value=task)

    result = await taskService.update_task(team_id=1, caller_id=20, task_id=1, action="cancel")

    assert result["success"] is True
    assert result["task"]["status"] == "CANCELLED"


@pytest.mark.asyncio
async def test_update_task_non_holder_cannot_hold(task_manager_mock):
    """既不是创建人也不是首棒负责人 ⇒ 不能搁置（permission_denied）。"""
    task = _build_task(status=TaskStatus.TODO, assignee_id=11, creator_id=11, reviewer_id=None)
    task_manager_mock.get_task = AsyncMock(return_value=task)

    result = await taskService.update_task(
        team_id=1, caller_id=12, task_id=1, action="hold", note="我来搁置"
    )

    assert result["success"] is False
    assert result["error_code"] == "permission_denied"


# ---------------------------------------------------------------------------
# #66：事件流读取服务 + 派生属性
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_list_task_events_passes_cursor_and_returns_events(task_manager_mock, event_manager_mock):
    """list_task_events 应按 id 游标透传 limit/before_id，并返回事件列表。"""
    task = _build_task(id=1, team_id=1)
    task_manager_mock.get_task = AsyncMock(return_value=task)
    event_manager_mock.list_events = AsyncMock(
        return_value=[SimpleNamespace(id=9, task_id=1, actor_id=8)]
    )
    event_manager_mock.count_events = AsyncMock(return_value=3)

    result = await taskService.list_task_events(team_id=1, task_id=1, limit=10, before_id=5)

    assert result["success"] is True
    assert result["count"] == 1
    assert result["total"] == 3
    event_manager_mock.list_events.assert_awaited_once_with(1, limit=10, before_id=5)
    event_manager_mock.count_events.assert_awaited_once_with(1)


@pytest.mark.asyncio
async def test_list_task_events_total_is_cross_page_not_page_len(task_manager_mock, event_manager_mock):
    """F-a 回归：`total` = 该任务事件总数（跨页），不随 `limit` / `before_id` 缩小。

    旧实现把 `total` 写成当前页条数（`len(events)`）⇒ 本用例在其下必红（limit=1 时 total=1）。
    """
    task = _build_task(id=1, team_id=1)
    task_manager_mock.get_task = AsyncMock(return_value=task)
    event_manager_mock.list_events = AsyncMock(
        return_value=[SimpleNamespace(id=5, task_id=1, actor_id=8)]
    )
    event_manager_mock.count_events = AsyncMock(return_value=4)

    result = await taskService.list_task_events(team_id=1, task_id=1, limit=1)

    assert result["count"] == 1  # 本页条数（被 limit 截断）
    assert result["total"] == 4  # 跨页总数（不受 limit 影响）


@pytest.mark.asyncio
async def test_list_task_events_not_found(task_manager_mock):
    task_manager_mock.get_task = AsyncMock(return_value=None)

    result = await taskService.list_task_events(team_id=1, task_id=999)

    assert result["success"] is False
    assert "任务不存在" in result["message"]


@pytest.mark.asyncio
async def test_list_task_events_wrong_team(task_manager_mock):
    task_manager_mock.get_task = AsyncMock(return_value=_build_task(id=1, team_id=2))

    result = await taskService.list_task_events(team_id=1, task_id=1)

    assert result["success"] is False
    assert "任务不属于当前团队" in result["message"]


@pytest.mark.asyncio
async def test_get_task_attaches_events_and_derived_props(task_manager_mock, event_manager_mock):
    """get_task 应挂载事件时间线摘要，并给出「最近一次说明」「当前搁置原因」。"""
    task = _build_task(id=1, team_id=1, status=TaskStatus.ON_HOLD)
    task_manager_mock.get_task = AsyncMock(return_value=task)
    event_manager_mock.list_events = AsyncMock(return_value=[
        SimpleNamespace(id=5, task_id=1, actor_id=8, from_status=TaskStatus.IN_PROGRESS, to_status=TaskStatus.ON_HOLD, content="等接口"),
        SimpleNamespace(id=1, task_id=1, actor_id=8, from_status=None, to_status=TaskStatus.TODO, content=""),
    ])
    # B4：搁置原因改为独立查库（不受事件窗口 limit 影响），mock 掉这条独立查询
    event_manager_mock.get_latest_event_with_content_by_to_status = AsyncMock(return_value=SimpleNamespace(
        id=5, task_id=1, actor_id=8, from_status=TaskStatus.IN_PROGRESS, to_status=TaskStatus.ON_HOLD, content="等接口",
    ))

    result = await taskService.get_task(team_id=1, task_id=1)

    assert result["success"] is True
    assert len(result["task"]["events"]) == 2
    assert result["task"]["last_note"] == "等接口"
    assert result["task"]["current_block_reason"] == "等接口"


@pytest.mark.asyncio
async def test_get_task_derived_props_ignore_comment_and_non_hold(task_manager_mock, event_manager_mock):
    """评论（to_status=NULL）不计入「最近一次说明」；非 ON_HOLD 时「当前搁置原因」为 None。"""
    task = _build_task(id=1, team_id=1, status=TaskStatus.IN_PROGRESS)
    task_manager_mock.get_task = AsyncMock(return_value=task)
    event_manager_mock.list_events = AsyncMock(return_value=[
        SimpleNamespace(id=9, task_id=1, actor_id=8, from_status=None, to_status=None, content="纯评论"),
        SimpleNamespace(id=3, task_id=1, actor_id=8, from_status=TaskStatus.TODO, to_status=TaskStatus.IN_PROGRESS, content="开工"),
        SimpleNamespace(id=1, task_id=1, actor_id=8, from_status=None, to_status=TaskStatus.TODO, content=""),
    ])

    result = await taskService.get_task(team_id=1, task_id=1)

    assert result["task"]["last_note"] == "开工"
    assert result["task"]["current_block_reason"] is None


@pytest.mark.asyncio
async def test_current_block_reason_survives_event_window_of_three(task_manager_mock, event_manager_mock):
    """B4：搁置原因在事件窗口（工具层默认 event_limit=3）之外也必须读得出。

    `get_task_detail` 默认只取 3 条事件；搁置后再产生 3 条以上评论，若仍从窗口里
    找 ON_HOLD，原因就丢成 None，与「从未搁置」不可区分。这里让 `list_events` 只回
    3 条评论（窗口里没有任何 ON_HOLD），独立查询仍给出搁置原因。
    """
    task = _build_task(id=1, team_id=1, status=TaskStatus.ON_HOLD)
    task_manager_mock.get_task = AsyncMock(return_value=task)
    event_manager_mock.list_events = AsyncMock(return_value=[
        SimpleNamespace(id=9, task_id=1, actor_id=8, from_status=None, to_status=None, content="评论3"),
        SimpleNamespace(id=8, task_id=1, actor_id=8, from_status=None, to_status=None, content="评论2"),
        SimpleNamespace(id=7, task_id=1, actor_id=8, from_status=None, to_status=None, content="评论1"),
    ])
    event_manager_mock.get_latest_event_with_content_by_to_status = AsyncMock(return_value=SimpleNamespace(
        id=2, task_id=1, actor_id=8,
        from_status=TaskStatus.IN_PROGRESS, to_status=TaskStatus.ON_HOLD,
        content="缺少测试账号",
    ))

    result = await taskService.get_task(team_id=1, task_id=1, event_limit=3)

    assert len(result["task"]["events"]) == 3
    assert all(e["to_status"] is None for e in result["task"]["events"])
    assert result["task"]["current_block_reason"] == "缺少测试账号"
    # 独立查询只看「任务 id + ON_HOLD」，与展示窗口的 limit 无关
    event_manager_mock.get_latest_event_with_content_by_to_status.assert_awaited_once_with(1, TaskStatus.ON_HOLD)
    event_manager_mock.list_events.assert_awaited_once_with(1, limit=3)


@pytest.mark.asyncio
async def test_current_block_reason_skips_empty_content_on_hold(task_manager_mock, event_manager_mock):
    """裸 `ON_HOLD(content='')` 不能把已有原因清空：独立查询口径是「最近一条**有内容**的 ON_HOLD」。

    与 `last_note` 同口径（都跳过没写说明的流转事件）；语义由 DAL 的
    `content != ''` 条件保证，这里钉住 service 直接采信该结果、不回退到事件窗口。
    """
    task = _build_task(id=1, team_id=1, status=TaskStatus.ON_HOLD)
    task_manager_mock.get_task = AsyncMock(return_value=task)
    # 窗口里最新那条是裸 ON_HOLD('')，若按旧逻辑（窗口内第一条 ON_HOLD）会返回 ''
    event_manager_mock.list_events = AsyncMock(return_value=[
        SimpleNamespace(id=6, task_id=1, actor_id=8, from_status=TaskStatus.ON_HOLD, to_status=TaskStatus.ON_HOLD, content=""),
        SimpleNamespace(id=4, task_id=1, actor_id=8, from_status=TaskStatus.IN_PROGRESS, to_status=TaskStatus.ON_HOLD, content="缺少测试账号"),
    ])
    event_manager_mock.get_latest_event_with_content_by_to_status = AsyncMock(return_value=SimpleNamespace(
        id=4, task_id=1, actor_id=8,
        from_status=TaskStatus.IN_PROGRESS, to_status=TaskStatus.ON_HOLD,
        content="缺少测试账号",
    ))

    result = await taskService.get_task(team_id=1, task_id=1)

    assert result["task"]["current_block_reason"] == "缺少测试账号"


@pytest.mark.asyncio
async def test_current_block_reason_not_on_hold_skips_db(task_manager_mock, event_manager_mock):
    """非 ON_HOLD 时「当前搁置原因」为 None，且不该白查一次库。"""
    task = _build_task(id=1, team_id=1, status=TaskStatus.IN_PROGRESS)
    task_manager_mock.get_task = AsyncMock(return_value=task)

    result = await taskService.get_task(team_id=1, task_id=1)

    assert result["task"]["current_block_reason"] is None
    event_manager_mock.get_latest_event_with_content_by_to_status.assert_not_awaited()


@pytest.mark.asyncio
async def test_get_task_default_event_limit_keeps_twenty(task_manager_mock, event_manager_mock):
    """服务层默认仍为 EVENT_TIMELINE_LIMIT(20)——控制器/接口依赖，不可改。"""
    task = _build_task(id=1, team_id=1)
    task_manager_mock.get_task = AsyncMock(return_value=task)

    result = await taskService.get_task(team_id=1, task_id=1)

    assert taskService.EVENT_TIMELINE_LIMIT == 20
    assert result["success"] is True
    event_manager_mock.list_events.assert_awaited_once_with(1, limit=20)


@pytest.mark.asyncio
async def test_get_task_parameterizes_event_limit(task_manager_mock, event_manager_mock):
    """传入 event_limit 时按该值取事件（工具层默认 3 由工具层负责）。"""
    task = _build_task(id=1, team_id=1)
    task_manager_mock.get_task = AsyncMock(return_value=task)

    await taskService.get_task(team_id=1, task_id=1, event_limit=1)

    event_manager_mock.list_events.assert_awaited_once_with(1, limit=1)


@pytest.mark.asyncio
async def test_get_task_reports_events_total(task_manager_mock, event_manager_mock):
    """响应携带 events_total（事件总数，跨 event_limit），用于判断是否还有更早事件。"""
    task = _build_task(id=1, team_id=1)
    task_manager_mock.get_task = AsyncMock(return_value=task)
    event_manager_mock.list_events = AsyncMock(return_value=[
        SimpleNamespace(id=3, task_id=1, actor_id=8, from_status=None, to_status=None, content="纯评论"),
    ])
    event_manager_mock.count_events = AsyncMock(return_value=9)

    result = await taskService.get_task(team_id=1, task_id=1, event_limit=1)

    assert result["task"]["events_total"] == 9
    assert len(result["task"]["events"]) == 1
    event_manager_mock.count_events.assert_awaited_once_with(1)


@pytest.mark.asyncio
async def test_update_task_creator_cannot_approve_when_not_reviewer(
    task_manager_mock, event_manager_mock
):
    """创建人 ≠ 当前持棒人（棒在审核节点负责人手上）时不能交棒。

    v2 是「creator 不能验收（不看 is_reviewer 兜底）」；#417 收口成唯一判定
    「谁拿棒谁说话」，创建人身份不再自带任何流转权。
    """
    task = _build_task(status=TaskStatus.REVIEWING, assignee_id=11, creator_id=11, reviewer_id=20)
    task_manager_mock.get_task = AsyncMock(return_value=task)

    result = await taskService.update_task(team_id=1, caller_id=11, task_id=1, action="advance")

    assert result["success"] is False
    assert result["error_code"] == "not_current_stage_owner"
    event_manager_mock.append_event.assert_not_called()


# ---------------------------------------------------------------------------
# #67：update_task 改版（省略 action / 内联评论）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_update_task_omit_action_creates_comment(task_manager_mock, event_manager_mock):
    """只给 note（省略 action）⇒ 评论事件（from/to 均 NULL）、状态不变、action=commented。"""
    task = _build_task(status=TaskStatus.IN_PROGRESS, assignee_id=11, creator_id=11, reviewer_id=20)
    task_manager_mock.get_task = AsyncMock(return_value=task)
    event_manager_mock.append_event = AsyncMock(return_value=SimpleNamespace(
        id=7, task_id=1, actor_id=99, from_status=None, to_status=None, content="外部补充",
    ))

    result = await taskService.update_task(team_id=1, caller_id=99, task_id=1, note="外部补充")

    assert result["success"] is True
    assert result["action"] == "commented"
    assert result["task"]["status"] == "IN_PROGRESS"
    task_manager_mock.save_task.assert_not_called()
    event_manager_mock.append_event.assert_awaited_once_with(
        1, 99, from_status=None, to_status=None, content="外部补充",
    )


@pytest.mark.asyncio
async def test_update_task_comment_keeps_status_unchanged(task_manager_mock, event_manager_mock):
    """`action="comment"`：只写一条事件，不动主表（`save_task` 不调用）。"""
    task = _build_task(status=TaskStatus.ON_HOLD, assignee_id=11, creator_id=11, reviewer_id=20)
    task_manager_mock.get_task = AsyncMock(return_value=task)
    event_manager_mock.append_event = AsyncMock(return_value=SimpleNamespace(
        id=8, task_id=1, actor_id=11, from_status=None, to_status=None, content="仍搁置",
    ))

    result = await taskService.update_task(
        team_id=1, caller_id=11, task_id=1, action="comment", note="仍搁置"
    )

    assert result["success"] is True
    assert result["action"] == "commented"
    task_manager_mock.save_task.assert_not_called()
    assert event_manager_mock.append_event.await_args.kwargs["to_status"] is None


@pytest.mark.asyncio
async def test_update_task_comment_requires_non_empty_note(task_manager_mock, event_manager_mock):
    """评论分支 note 为空（含纯空白）⇒ 拒绝（empty_note）。"""
    task = _build_task(status=TaskStatus.TODO, assignee_id=11, creator_id=11)
    task_manager_mock.get_task = AsyncMock(return_value=task)
    event_manager_mock.append_event = AsyncMock()

    result = await taskService.update_task(
        team_id=1, caller_id=11, task_id=1, action="comment", note="   "
    )

    assert result["success"] is False
    assert result["error_code"] == "empty_note"
    event_manager_mock.append_event.assert_not_called()


@pytest.mark.asyncio
async def test_update_task_action_advance_returns_advanced(task_manager_mock):
    """回执 `action` 是**动词结果**（advanced / rejected / held ...），不是 `transitioned`。"""
    task = _build_task(status=TaskStatus.IN_PROGRESS, assignee_id=11, creator_id=11, reviewer_id=20)
    task_manager_mock.get_task = AsyncMock(return_value=task)

    result = await taskService.update_task(
        team_id=1, caller_id=11, task_id=1, action="advance", note="提交"
    )

    assert result["success"] is True
    assert result["action"] == "advanced"


@pytest.mark.asyncio
async def test_update_task_terminal_rejects_transition(task_manager_mock, event_manager_mock):
    """终态 DONE 上传动作 ⇒ 拒绝流转（task_already_terminal）。"""
    task = _build_task(status=TaskStatus.DONE, assignee_id=11, creator_id=11, reviewer_id=20)
    task_manager_mock.get_task = AsyncMock(return_value=task)

    result = await taskService.update_task(
        team_id=1, caller_id=20, task_id=1, action="advance"
    )

    assert result["success"] is False
    assert result["error_code"] == "task_already_terminal"
    event_manager_mock.append_event.assert_not_called()


@pytest.mark.asyncio
async def test_update_task_terminal_allows_comment(task_manager_mock, event_manager_mock):
    """终态任务仅传 note ⇒ 允许追加评论。"""
    task = _build_task(status=TaskStatus.CANCELLED, assignee_id=11, creator_id=30, reviewer_id=20)
    task_manager_mock.get_task = AsyncMock(return_value=task)
    event_manager_mock.append_event = AsyncMock(return_value=SimpleNamespace(
        id=9, task_id=1, actor_id=20, from_status=None, to_status=None, content="结案分析",
    ))

    result = await taskService.update_task(team_id=1, caller_id=20, task_id=1, note="结案分析")

    assert result["success"] is True
    assert result["action"] == "commented"
    task_manager_mock.save_task.assert_not_called()


@pytest.mark.asyncio
async def test_update_task_comment_allowed_for_any_team_member(task_manager_mock, event_manager_mock):
    """评论权限：团队内成员皆可（非 assignee / reviewer / creator 也可评论）。"""
    task = _build_task(status=TaskStatus.TODO, assignee_id=11, creator_id=11, reviewer_id=20)
    task_manager_mock.get_task = AsyncMock(return_value=task)
    event_manager_mock.append_event = AsyncMock(return_value=SimpleNamespace(
        id=10, task_id=1, actor_id=77, from_status=None, to_status=None, content="路过留言",
    ))

    result = await taskService.update_task(team_id=1, caller_id=77, task_id=1, note="路过留言")

    assert result["success"] is True
    assert result["action"] == "commented"


# ---------------------------------------------------------------------------
# #68：系统自动推进（依赖满足）+ 认领置位（D5=(a)）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_update_task_done_triggers_dependency_auto_progress(
    task_manager_mock, event_manager_mock
):
    """流转到 DONE 后应触发依赖自动推进（以 SYSTEM 身份，对下游 PENDING 置 TODO）。"""
    task = _build_task(status=TaskStatus.IN_PROGRESS, assignee_id=11, creator_id=11, reviewer_id=None)
    task_manager_mock.get_task = AsyncMock(return_value=task)

    with patch("service.taskService.auto_progress_dependents", new=AsyncMock(return_value=[7])) as mock_prog:
        result = await taskService.update_task(team_id=1, caller_id=11, task_id=1, action="advance")

    assert result["action"] == "advanced"
    assert result["task"]["status"] == "DONE"
    mock_prog.assert_awaited_once_with(1, 1)


@pytest.mark.asyncio
async def test_update_task_non_done_does_not_trigger_auto_progress(
    task_manager_mock, event_manager_mock
):
    """非 DONE 流转（如认领）不触发依赖推进。"""
    task = _build_task(status=TaskStatus.TODO, assignee_id=11, creator_id=11, reviewer_id=None)
    task_manager_mock.get_task = AsyncMock(return_value=task)

    with patch("service.taskService.auto_progress_dependents", new=AsyncMock(return_value=[])) as mock_prog:
        result = await taskService.update_task(team_id=1, caller_id=11, task_id=1, action="claim")

    assert result["action"] == "claimed"
    mock_prog.assert_not_awaited()


@pytest.mark.asyncio
async def test_auto_progress_dependents_sets_todo_with_system_actor(task_manager_mock, event_manager_mock):
    """依赖全部 DONE 的 PENDING 下游 ⇒ 以 SYSTEM 身份置 TODO 并写系统事件。"""
    dep = _build_task(id=7, status=TaskStatus.PENDING, depends_on=[1])
    upstream = [_build_task(id=1, status=TaskStatus.DONE)]
    task_manager_mock.list_pending_dependents = AsyncMock(return_value=[dep])
    task_manager_mock.get_tasks_by_ids = AsyncMock(return_value=upstream)
    
    progressed = await taskService.auto_progress_dependents(1, 1)

    assert progressed == [7]
    args, kwargs = event_manager_mock.append_event.await_args
    assert args[1] == SpecialAgent.SYSTEM.value  # actor_id 为位置参数
    assert kwargs["from_status"] == TaskStatus.PENDING
    assert kwargs["to_status"] == TaskStatus.TODO


@pytest.mark.asyncio
async def test_auto_progress_dependents_holds_when_upstream_unfinished(task_manager_mock, event_manager_mock):
    """上游仍有未 DONE ⇒ 不下推。"""
    dep = _build_task(id=7, status=TaskStatus.PENDING, depends_on=[1, 2])
    upstream = [_build_task(id=1, status=TaskStatus.DONE), _build_task(id=2, status=TaskStatus.TODO)]
    task_manager_mock.list_pending_dependents = AsyncMock(return_value=[dep])
    task_manager_mock.get_tasks_by_ids = AsyncMock(return_value=upstream)
    
    progressed = await taskService.auto_progress_dependents(1, 1)

    assert progressed == []
    event_manager_mock.append_event.assert_not_awaited()


# ---------------------------------------------------------------------------
# #66：get_task_event（按事件 id 查单条事件）
# ---------------------------------------------------------------------------


def _build_event(**overrides):
    """构造事件 mock（SimpleNamespace，贴近 DAL 返回的行对象）。"""
    return SimpleNamespace(
        id=overrides.get("id", 5),
        task_id=overrides.get("task_id", 1),
        actor_id=overrides.get("actor_id", 11),
        from_status=overrides.get("from_status", TaskStatus.TODO),
        to_status=overrides.get("to_status", TaskStatus.IN_PROGRESS),
        content=overrides.get("content", "开工"),
    )


@pytest.mark.asyncio
async def test_get_task_event_not_found(task_manager_mock, event_manager_mock):
    """事件不存在 ⇒ 失败，且不查任务 / 不解析 actor。"""
    event_manager_mock.get_event = AsyncMock(return_value=None)

    result = await taskService.get_task_event(team_id=1, event_id=999)

    assert result["success"] is False
    assert "事件不存在" in result["message"]
    event_manager_mock.get_event.assert_awaited_once_with(999)
    task_manager_mock.get_task.assert_not_called()


@pytest.mark.asyncio
async def test_get_task_event_wrong_team_is_rejected(task_manager_mock, event_manager_mock):
    """跨团队事件 ⇒ 一律拒绝，且不泄露事件内容。"""
    event_manager_mock.get_event = AsyncMock(return_value=_build_event(task_id=1, content="机密"))
    task_manager_mock.get_task = AsyncMock(return_value=_build_task(id=1, team_id=2))

    result = await taskService.get_task_event(team_id=1, event_id=5)

    assert result["success"] is False
    assert "事件不属于当前团队" in result["message"]
    assert "event" not in result
    assert "机密" not in str(result)


@pytest.mark.asyncio
async def test_get_task_event_success_serializes_and_resolves_display_name(task_manager_mock, event_manager_mock):
    """正常返回：复用 _serialize_event 字段（状态转字符串）+ actor_name（display_name）。"""
    event_manager_mock.get_event = AsyncMock(return_value=_build_event(id=5, task_id=1, actor_id=7))
    task_manager_mock.get_task = AsyncMock(return_value=_build_task(id=1, team_id=1))

    def _fake_model_to_dict(obj, recurse=False):
        return {
            "id": obj.id,
            "task_id": obj.task_id,
            "actor_id": obj.actor_id,
            "content": obj.content,
        }

    with patch("playhouse.shortcuts.model_to_dict", side_effect=_fake_model_to_dict):
        with patch("service.taskService.gtAgentManager") as mock_agents:
            mock_agents.get_agent_by_id = AsyncMock(return_value=SimpleNamespace(display_name="阿张"))
            result = await taskService.get_task_event(team_id=1, event_id=5)

    assert result["success"] is True
    event = result["event"]
    assert event["id"] == 5
    assert event["task_id"] == 1
    assert event["actor_id"] == 7
    assert event["from_status"] == "TODO"
    assert event["to_status"] == "IN_PROGRESS"
    assert event["content"] == "开工"
    assert event["actor_name"] == "阿张"
    mock_agents.get_agent_by_id.assert_awaited_once_with(7)


@pytest.mark.asyncio
async def test_get_task_event_system_actor_name_is_system(task_manager_mock, event_manager_mock):
    """系统 actor（SpecialAgent.SYSTEM）⇒「系统」，且不去查 Agent 表。"""
    event_manager_mock.get_event = AsyncMock(
        return_value=_build_event(actor_id=SpecialAgent.SYSTEM.value, content="系统自动推进")
    )
    task_manager_mock.get_task = AsyncMock(return_value=_build_task(id=1, team_id=1))

    with patch("service.taskService.gtAgentManager") as mock_agents:
        result = await taskService.get_task_event(team_id=1, event_id=5)

    assert result["event"]["actor_name"] == "系统"
    mock_agents.get_agent_by_id.assert_not_called()


@pytest.mark.asyncio
async def test_get_task_event_operator_actor_name_is_operator(task_manager_mock, event_manager_mock):
    """人类 Operator（SpecialAgent.OPERATOR）⇒「Operator」。"""
    event_manager_mock.get_event = AsyncMock(return_value=_build_event(actor_id=SpecialAgent.OPERATOR.value))
    task_manager_mock.get_task = AsyncMock(return_value=_build_task(id=1, team_id=1))

    with patch("service.taskService.gtAgentManager") as mock_agents:
        result = await taskService.get_task_event(team_id=1, event_id=5)

    assert result["event"]["actor_name"] == "Operator"
    mock_agents.get_agent_by_id.assert_not_called()


@pytest.mark.asyncio
async def test_get_task_event_unknown_actor_falls_back_to_id(task_manager_mock, event_manager_mock):
    """Agent 不存在（已删除）⇒ 回退占位名「Agent#<id>」，不抛异常。"""
    event_manager_mock.get_event = AsyncMock(return_value=_build_event(actor_id=99))
    task_manager_mock.get_task = AsyncMock(return_value=_build_task(id=1, team_id=1))

    with patch("service.taskService.gtAgentManager") as mock_agents:
        mock_agents.get_agent_by_id = AsyncMock(return_value=None)
        result = await taskService.get_task_event(team_id=1, event_id=5)

    assert result["event"]["actor_name"] == "Agent#99"


@pytest.mark.asyncio
async def test_claim_task_sets_in_progress_with_system_actor(task_manager_mock, event_manager_mock):
    """认领置位：TODO 的 assignee 认领 ⇒ TODO→IN_PROGRESS（SYSTEM 身份）。"""
    task = _build_task(status=TaskStatus.TODO, assignee_id=11, creator_id=11, reviewer_id=None)
    task_manager_mock.get_task = AsyncMock(return_value=task)
    
    res = await taskService.claim_task(11, 1)

    assert res == {"success": True, "action": "claimed"}
    args, kwargs = event_manager_mock.append_event.await_args
    assert args[1] == SpecialAgent.SYSTEM.value  # actor_id 为位置参数
    assert kwargs["from_status"] == TaskStatus.TODO
    assert kwargs["to_status"] == TaskStatus.IN_PROGRESS


@pytest.mark.asyncio
async def test_claim_task_skips_when_not_todo_or_not_assignee(task_manager_mock, event_manager_mock, stage_manager_mock):
    """幂等 / 越权：当前节点不是 READY（已认领）或非持棒人 ⇒ 跳过，不写事件。

    #459：能否认领只看节点链（`READY` ⇒ 可认领）。这里显式给真链，而不是依赖「缺链
    时按 v2 字段合成」的兜底——合成链认不出「节点是否已认领」，用它验认领语义等于在
    验兜底的口径（会让「已 IN_PROGRESS」被误判成可认领）。
    """
    # 已认领（节点 ACTIVE）⇒ 跳过
    stage_manager_mock.get_stages_by_task = AsyncMock(return_value=[
        SimpleNamespace(stage_index=0, node_type=StageNodeType.EXECUTION,
                        owner_id=11, name="", stage_status=StageStatus.ACTIVE),
    ])
    task_manager_mock.get_task = AsyncMock(return_value=_build_task(status=TaskStatus.IN_PROGRESS, assignee_id=11))
    assert (await taskService.claim_task(11, 1))["action"] == "skipped"

    # 非持棒人 ⇒ 跳过（节点 READY，是「可认领」但那不是他的一棒）
    stage_manager_mock.get_stages_by_task = AsyncMock(return_value=[
        SimpleNamespace(stage_index=0, node_type=StageNodeType.EXECUTION,
                        owner_id=11, name="", stage_status=StageStatus.READY),
    ])
    task_manager_mock.get_task = AsyncMock(return_value=_build_task(status=TaskStatus.TODO, assignee_id=11))
    assert (await taskService.claim_task(99, 1))["action"] == "skipped"

    event_manager_mock.append_event.assert_not_awaited()


@pytest.mark.asyncio
async def test_claim_from_pending_with_satisfied_deps_now_claims(task_manager_mock, event_manager_mock, stage_manager_mock):
    """`PENDING` 且依赖已全 DONE、节点已 `READY` ⇒ 调度侧 `claim_task` 也认领成功。

    #444：两条入口（调度侧 / `action="claim"`）合并成唯一实现，`PENDING` 不再一律 skipped。
    #459：能不能认领由**节点链**决定（`READY`）。依赖满足后 `auto_progress_dependents` 会把
    节点补成 `READY`（顶层仍是 `PENDING` 的窄窗口里也能认领，Agent 不必空转等一轮）——
    这里显式给出该链形态，不再依赖已删除的合成兜底。

    `dependency_not_met` 并没有放松：依赖未满足仍被拒（见下一条用例）。
    """
    task = _build_task(status=TaskStatus.PENDING, assignee_id=11, creator_id=11, reviewer_id=None)
    task_manager_mock.get_task = AsyncMock(return_value=task)
    task_manager_mock.get_tasks_by_ids = AsyncMock(return_value=[])  # 依赖已全部 DONE/已清空
    stage_manager_mock.get_stages_by_task = AsyncMock(return_value=[
        SimpleNamespace(stage_index=0, node_type=StageNodeType.EXECUTION,
                        owner_id=11, name="", stage_status=StageStatus.READY),
    ])

    res = await taskService.claim_task(11, 1)

    assert res == {"success": True, "action": "claimed"}
    kwargs = event_manager_mock.append_event.await_args.kwargs
    assert kwargs["from_status"] == TaskStatus.PENDING
    assert kwargs["to_status"] == TaskStatus.IN_PROGRESS


@pytest.mark.asyncio
async def test_claim_from_pending_with_unfinished_deps_is_still_rejected(task_manager_mock, event_manager_mock, stage_manager_mock):
    """依赖闸门不放松：`PENDING` + 依赖未完成 ⇒ 显式 claim 被拒，`claim_task` 翻译成幂等跳过。

    #459：报错分两层——生产数据里依赖未满足时节点停在 `WAITING`，认领在「节点不是 READY」
    这一层就被拒（`invalid_task_action`）；这里显式给 `READY` 链，让依赖闸门那一层也被钉住
    （`dependency_not_met`）。
    """
    task = _build_task(status=TaskStatus.PENDING, assignee_id=11, creator_id=11, reviewer_id=None)
    task_manager_mock.get_task = AsyncMock(return_value=task)
    dep = SimpleNamespace(id=7, status=TaskStatus.TODO)
    task.depends_on = [7]
    task_manager_mock.get_tasks_by_ids = AsyncMock(return_value=[dep])
    stage_manager_mock.get_stages_by_task = AsyncMock(return_value=[
        SimpleNamespace(stage_index=0, node_type=StageNodeType.EXECUTION,
                        owner_id=11, name="", stage_status=StageStatus.READY),
    ])

    res = await taskService.update_task(team_id=1, caller_id=11, task_id=1, action="claim")
    assert res["success"] is False
    assert res["error_code"] == "dependency_not_met"

    assert (await taskService.claim_task(11, 1))["action"] == "skipped"
    event_manager_mock.append_event.assert_not_awaited()



# ---------------------------------------------------------------------------
# #459 三处契约（`_status_from_stages` 的 REVIEW+READY 分支 / `_is_claimed` 纯链 /
# `_claim` 只放行 READY 节点）——其中第一条的**取值**由 #466 改写：
# `REVIEW + READY` 不再派生 `REVIEWING`，而是 `WAIT_REVIEW`（待验收）；`REVIEWING` 只由
# `REVIEW + ACTIVE`（审核人已认领）派生。
#
# 三条都是「底层真值」的契约，所以每条都要有**正向对照**：
# 只钉「REVIEW+READY ⇒ WAIT_REVIEW」的话，把 `_status_from_stages` 写成一律 WAIT_REVIEW
# 也能绿；只钉「ACTIVE 不能认领」的话，把认领写成一律拒绝也能绿。
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("statuses", "expected"),
    [
        # #466：审核节点「轮到但未认领」⇒ 待验收（不是 REVIEWING，后者=验收中）
        ((StageStatus.APPROVED, StageStatus.READY), TaskStatus.WAIT_REVIEW),
        # 正向对照：执行节点同样 READY，顶层仍是待办（不能一起翻成待验收）
        ((StageStatus.READY, StageStatus.WAITING), TaskStatus.TODO),
        # 与既有两个分支对照，确认新分支没有覆盖「已认领」「已通过」
        # （已认领的审核节点 = 验收中 ⇒ 仍是 REVIEWING，与上面的待验收对照）
        ((StageStatus.APPROVED, StageStatus.ACTIVE), TaskStatus.REVIEWING),
        ((StageStatus.ACTIVE, StageStatus.WAITING), TaskStatus.IN_PROGRESS),
        ((StageStatus.APPROVED, StageStatus.APPROVED), TaskStatus.DONE),
        # 还没轮到（WAITING）不是「在审核」
        ((StageStatus.APPROVED, StageStatus.WAITING), TaskStatus.TODO),
    ],
)
def test_status_from_stages_ready_review_is_wait_review_only_for_review_nodes(
    statuses, expected
):
    """`REVIEW + READY ⇒ WAIT_REVIEW`、`REVIEW + ACTIVE ⇒ REVIEWING`，且 `EXECUTION + READY ⇒ TODO` 必须对照成立。"""
    assert taskService._status_from_stages(_chain(*statuses)) == expected


@pytest.mark.asyncio
async def test_is_claimed_answers_current_leg_not_whole_task():
    """`_is_claimed` 答「**当前这一棒**是否被认领」；`_claimed_from_stages` 答「任务是否曾开工」。

    #459 定稿口径（小马哥 03:45 方案 A）：不用 `cursor > 0` 作近似。判据必须钉住**两者答案
    可以不同**——交棒未认领窗口里 `_is_claimed=False`（当前棒没人认领）而
    `_claimed_from_stages=True`（任务早开工了）。这也正是「别顺手把两个函数统一掉」的守卫：
    任何一处合并，这条立刻红。

    同时保留「同一份链、不同顶层状态给同一答案」这层（status 分支已删）。
    """
    task = _build_task(status=TaskStatus.REVIEWING, assignee_id=11, reviewer_id=20)

    # 交棒未认领（本单核心窗口）：当前棒未认领，但任务早开工
    handed = _chain(StageStatus.APPROVED, StageStatus.READY)
    assert await taskService._is_claimed(task, handed) is False
    assert taskService._claimed_from_stages(handed) is True

    # 首棒 READY：两者都 False（没开工过，也没人认领）
    first_ready = _chain(StageStatus.READY)
    assert await taskService._is_claimed(task, first_ready) is False
    assert taskService._claimed_from_stages(first_ready) is False

    # 当前节点 ACTIVE：两者都 True
    active = _chain(StageStatus.APPROVED, StageStatus.ACTIVE)
    assert await taskService._is_claimed(task, active) is True
    assert taskService._claimed_from_stages(active) is True

    # 首棒 ACTIVE
    assert await taskService._is_claimed(task, _chain(StageStatus.ACTIVE)) is True
    assert taskService._claimed_from_stages(_chain(StageStatus.ACTIVE)) is True

    # 顶层状态不参与判定：同一份链换成 TODO / IN_PROGRESS，答案不变
    as_todo = _build_task(status=TaskStatus.TODO, assignee_id=11, reviewer_id=20, current_stage=1)
    assert await taskService._is_claimed(as_todo, handed) is False


@pytest.mark.asyncio
async def test_claim_review_ready_node_succeeds_and_keeps_reviewing(
    task_manager_mock, event_manager_mock, stage_manager_mock
):
    """审核节点 `READY`（交棒后未认领）时，审核人**能认领**，顶层仍 `REVIEWING`。

    这是 #459 的核心动作判据：旧的 `_claim` 只放行 `TODO`/`PENDING`，这种「已经 REVIEWING
    但节点还没认领」的形态根本认领不了，审核人的 `claim` 永远被拒。
    """
    task = _build_task(status=TaskStatus.REVIEWING, assignee_id=11, creator_id=11, reviewer_id=20)
    task_manager_mock.get_task = AsyncMock(return_value=task)
    stage_manager_mock.get_stages_by_task = AsyncMock(return_value=[
        SimpleNamespace(stage_index=0, node_type=StageNodeType.EXECUTION,
                        owner_id=11, name="", stage_status=StageStatus.APPROVED),
        SimpleNamespace(stage_index=1, node_type=StageNodeType.REVIEW,
                        owner_id=20, name="", stage_status=StageStatus.READY),
    ])

    res = await taskService.update_task(team_id=1, caller_id=20, task_id=1, action="claim")

    assert res["success"] is True, res
    assert res["action"] == "claimed"
    assert res["task"]["status"] == "REVIEWING"  # ACTIVE(REVIEW) 仍派生 REVIEWING
    # 节点真的推进到 ACTIVE（不是只改了主表）
    assert stage_manager_mock.update_stage_statuses.await_args.args[1] == {1: StageStatus.ACTIVE}
    kwargs = event_manager_mock.append_event.await_args.kwargs
    assert (kwargs["from_status"], kwargs["to_status"]) == (TaskStatus.REVIEWING, TaskStatus.REVIEWING)


@pytest.mark.asyncio
async def test_claim_execution_ready_node_succeeds_as_in_progress(
    task_manager_mock, event_manager_mock
):
    """正向对照：执行节点 `READY` 仍可照常认领，顶层 `TODO → IN_PROGRESS`。"""
    task = _build_task(status=TaskStatus.TODO, assignee_id=11, creator_id=11, reviewer_id=None)
    task_manager_mock.get_task = AsyncMock(return_value=task)

    res = await taskService.update_task(team_id=1, caller_id=11, task_id=1, action="claim")

    assert res["success"] is True, res
    assert res["task"]["status"] == "IN_PROGRESS"
    kwargs = event_manager_mock.append_event.await_args.kwargs
    assert (kwargs["from_status"], kwargs["to_status"]) == (TaskStatus.TODO, TaskStatus.IN_PROGRESS)


@pytest.mark.asyncio
async def test_claim_active_node_reports_already_claimed(
    task_manager_mock, event_manager_mock, stage_manager_mock
):
    """当前节点已 `ACTIVE` ⇒ 再认领要**明确说「已被认领」**，不是笼统的非法动作。

    幂等回执的分工：`claim_task`（调度侧）翻译成 skipped，`action="claim"`（显式）报错。
    这条钉住显式入口的措辞，避免把它和不存在的 READY 混成同一句「不能认领」。
    """
    task = _build_task(status=TaskStatus.IN_PROGRESS, assignee_id=11, creator_id=11, reviewer_id=None)
    task_manager_mock.get_task = AsyncMock(return_value=task)

    res = await taskService.update_task(team_id=1, caller_id=11, task_id=1, action="claim")

    assert res["success"] is False
    assert res["error_code"] == "invalid_task_action"
    assert "已被认领" in res["message"], res["message"]
    event_manager_mock.append_event.assert_not_awaited()


@pytest.mark.parametrize(
    ("status", "expected_code"),
    [
        # 搁置：链上可能仍是 READY（暂停前没开工）⇒ 必须用顶层状态显式挡
        (TaskStatus.ON_HOLD, "invalid_task_action"),
        # 终态：`update_task` 更外层就拦成 task_already_terminal，`_claim` 那层同样有兜底
        (TaskStatus.DONE, "task_already_terminal"),
        (TaskStatus.CANCELLED, "task_already_terminal"),
    ],
)
@pytest.mark.asyncio
async def test_claim_rejected_on_hold_and_terminal_states(
    task_manager_mock, event_manager_mock, status, expected_code
):
    """链上看不出来的外部闸门没被删：`ON_HOLD` / `DONE` / `CANCELLED` 仍显式拒绝认领。

    `_claim` 改成只看链之后，`ON_HOLD` 的链可能仍是 `READY`（暂停前没开工），若不再用
    顶层状态显式挡，认领就会「隔着搁置把任务开起来」；终态则连链都表现为「全 APPROVED」，
    只能靠状态区分「刚好走完」与「已终结」。
    """
    task = _build_task(status=status, assignee_id=11, creator_id=11, reviewer_id=None)
    task_manager_mock.get_task = AsyncMock(return_value=task)

    res = await taskService.update_task(team_id=1, caller_id=11, task_id=1, action="claim")

    assert res["success"] is False, f"{status.value} 状态竟可认领：{res}"
    assert res["error_code"] == expected_code, res
    event_manager_mock.append_event.assert_not_awaited()


@pytest.mark.asyncio
async def test_review_ready_window_cancel_belongs_to_creator_then_flips(
    task_manager_mock, stage_manager_mock
):
    """**A 口径三态**：审核节点 `READY`（交棒后未认领）时 ① 创建人有取消权 ② 持棒人无权
    ③ 认领后反转（取消权归持棒人、创建人失去）。

    这是任务单验收标准第 2 条「创建人能取消/搁置/恢复」的判据本身（#459 裁定为方案 A）。

    为什么不是「口径 1 的纯链判」：`_is_claimed` 该回答的是「**当前棒**有没有被认领」，而
    `cancel` 权限要的正是这个问题；`cursor > 0` 回答的是「这单有没有开工过」，把它当近似用，
    一旦引入 `READY`（轮到但未开工）就失真——交棒未认领期间创建人会失去取消权，权限漂到
    审核人。两个问题分开判（`_claimed_from_stages` 仍在判后者，供依赖闸门用）。

    三态都钉，避免「一律创建人」「一律持棒人」这类实现也能绿。
    """
    task = _build_task(status=TaskStatus.REVIEWING, assignee_id=11, creator_id=99, reviewer_id=20)
    task_manager_mock.get_task = AsyncMock(return_value=task)
    handed = [
        SimpleNamespace(stage_index=0, node_type=StageNodeType.EXECUTION,
                        owner_id=11, name="", stage_status=StageStatus.APPROVED),
        SimpleNamespace(stage_index=1, node_type=StageNodeType.REVIEW,
                        owner_id=20, name="", stage_status=StageStatus.READY),
    ]
    stage_manager_mock.get_stages_by_task = AsyncMock(return_value=list(handed))

    # ① 未认领：取消权归创建人
    assert await taskService.can_cancel(task, 99) is True, "创建人失去了取消权（权限漂移回归）"
    # ② 未认领：持棒人无权取消；原执行人也无权
    assert await taskService.can_cancel(task, 20) is False
    assert await taskService.can_cancel(task, 11) is False

    # ② hold 不收紧：未认领时既有口径是「创建人**或**持棒人」都能搁置（本单不动它）
    held = await taskService.update_task(
        team_id=1, caller_id=99, task_id=1, action="hold", note="创建人搁置，等上游",
    )
    assert held["success"] is True, held
    assert held["task"]["status"] == "ON_HOLD"

    # ③ 认领后反转：审核人认领 ⇒ 取消权归持棒人，创建人失去
    task.status = TaskStatus.REVIEWING
    claimed_chain = [
        handed[0],
        SimpleNamespace(stage_index=1, node_type=StageNodeType.REVIEW,
                        owner_id=20, name="", stage_status=StageStatus.ACTIVE),
    ]
    stage_manager_mock.get_stages_by_task = AsyncMock(return_value=claimed_chain)
    assert await taskService.can_cancel(task, 20) is True
    assert await taskService.can_cancel(task, 99) is False
    denied = await taskService.update_task(
        team_id=1, caller_id=99, task_id=1, action="cancel", note="创建人来取消",
    )
    assert denied["success"] is False
    assert denied["error_code"] == "creator_cannot_cancel_after_claim", denied


@pytest.mark.asyncio
async def test_review_red_line_blocks_creator_in_ready_window(
    task_manager_mock, event_manager_mock, stage_manager_mock
):
    """审核节点 `READY`（未认领）时，**创建人**也删不掉审核节点：红线先于权限闸门。

    这条补的是「权限不回归」下更严重的后果，也是验收人指出的判据缺口（原来只钉了
    「持棒人被拒且错误码不对」，但持棒人本来就被权限闸门挡着，**发现不了创建人真把
    审批节点删掉**）：

    - 窗口内 `_is_claimed` 为 False（A 口径）⇒ `_orchestration_denial` 对 `remove` 只放行创建人
      ⇒ **创建人是这个窗口里唯一有删节点权限的人**；
    - 若红线的判据用 `_is_claimed`（窗口内 False），创建人会通过闸门并**真的删掉**审核节点
      （`stage_index=2` 在游标之后，连「当前节点不可删」都不会兜住）——等于绕过审批；
    - 所以红线必须用 `_claimed_from_stages`（任务是否已开工），且必须**先于**权限闸门判定。

    两个下标都钉：`index=1`（当前节点，删了会被「当前节点不可删」兜成另一个错误码）与
    `index=2`（游标之后、没有任何别的守卫能兜住，红线一旦失守就是真删）。
    """
    task = _build_task(status=TaskStatus.REVIEWING, assignee_id=11, creator_id=99, reviewer_id=20)
    task_manager_mock.get_task = AsyncMock(return_value=task)
    handed = [
        SimpleNamespace(stage_index=0, node_type=StageNodeType.EXECUTION,
                        owner_id=11, name="", stage_status=StageStatus.APPROVED),
        SimpleNamespace(stage_index=1, node_type=StageNodeType.REVIEW,
                        owner_id=20, name="", stage_status=StageStatus.READY),
        SimpleNamespace(stage_index=2, node_type=StageNodeType.REVIEW,
                        owner_id=30, name="", stage_status=StageStatus.WAITING),
    ]
    stage_manager_mock.get_stages_by_task = AsyncMock(return_value=list(handed))

    for index in (1, 2):
        res = await taskService.update_task(
            team_id=1, caller_id=99, task_id=1, remove_stage_index=index,
            note=f"创建人想删审核节点 {index}",
        )
        assert res["success"] is False, f"创建人真删掉了审核节点 {index}：{res}"
        assert res["error_code"] == "cannot_remove_review_stage", (
            f"index={index} 的红线错误码退化了：{res}"
        )

    # 链一字未动（红线拦在写库之前）
    stage_manager_mock.delete_stage_and_reindex.assert_not_awaited()
    event_manager_mock.append_event.assert_not_awaited()


@pytest.mark.asyncio
async def test_review_ready_window_holder_can_reject_back_to_execution(
    task_manager_mock, event_manager_mock, stage_manager_mock
):
    """审核节点 `READY` 未认领时，持棒人（审核人）可以直接 `reject` 回执行节点。

    `reject` 只看「是不是当前持棒人」，与是否认领无关——所以顶层状态从 `TODO` 变成
    `REVIEWING` 之后这条路径必须照旧通（`REVIEWING` 本来就在允许打回的状态集里）。
    """
    task = _build_task(status=TaskStatus.REVIEWING, assignee_id=11, creator_id=11, reviewer_id=20)
    task_manager_mock.get_task = AsyncMock(return_value=task)
    stage_manager_mock.get_stages_by_task = AsyncMock(return_value=[
        SimpleNamespace(stage_index=0, node_type=StageNodeType.EXECUTION,
                        owner_id=11, name="", stage_status=StageStatus.APPROVED),
        SimpleNamespace(stage_index=1, node_type=StageNodeType.REVIEW,
                        owner_id=20, name="", stage_status=StageStatus.READY),
    ])

    denied = await taskService.update_task(
        team_id=1, caller_id=11, task_id=1, action="reject", note="我是执行人想自己打回",
    )
    assert denied["success"] is False
    assert denied["error_code"] == "not_current_stage_owner", denied

    res = await taskService.update_task(
        team_id=1, caller_id=20, task_id=1, action="reject", note="实现与需求不符",
    )
    assert res["success"] is True, res
    assert res["task"]["status"] == "IN_PROGRESS"  # 棒回到执行节点（ACTIVE）
    assert stage_manager_mock.update_stage_statuses.await_args.args[1] == {
        0: StageStatus.ACTIVE, 1: StageStatus.WAITING,
    }


@pytest.mark.asyncio
async def test_hold_on_create_resume_then_claim_chain(
    task_manager_mock, event_manager_mock, stage_manager_mock
):
    """`hold_on_create → resume → claim` 必须走通：搁置时节点 `WAITING`，`resume` 补 `READY`。

    这条是「节点 `READY` 才可认领」与「建单搁置时节点 `WAITING`」两条口径的接缝：
    如果 `resume` 不把节点补成 `READY`（或 `_claim` 仍按顶层状态放行），三步里必有一步断掉。
    """
    task = _build_task(status=TaskStatus.ON_HOLD, assignee_id=11, creator_id=11, reviewer_id=None)
    task_manager_mock.get_task = AsyncMock(return_value=task)
    held_chain = [
        SimpleNamespace(stage_index=0, node_type=StageNodeType.EXECUTION,
                        owner_id=11, name="", stage_status=StageStatus.WAITING),
    ]
    stage_manager_mock.get_stages_by_task = AsyncMock(return_value=held_chain)

    # 搁置中不能认领
    blocked = await taskService.update_task(team_id=1, caller_id=11, task_id=1, action="claim")
    assert blocked["success"] is False
    assert blocked["error_code"] == "invalid_task_action"

    resumed = await taskService.update_task(team_id=1, caller_id=11, task_id=1, action="resume")
    assert resumed["success"] is True, resumed
    assert resumed["task"]["status"] == "TODO"
    assert stage_manager_mock.update_stage_statuses.await_args.args[1] == {0: StageStatus.READY}

    # 恢复后链上补成 READY ⇒ 可认领（`resume` 的写库结果用 READY 链复现）
    stage_manager_mock.get_stages_by_task = AsyncMock(return_value=[
        SimpleNamespace(stage_index=0, node_type=StageNodeType.EXECUTION,
                        owner_id=11, name="", stage_status=StageStatus.READY),
    ])
    task.status = TaskStatus.TODO
    claimed = await taskService.update_task(team_id=1, caller_id=11, task_id=1, action="claim")
    assert claimed["success"] is True, claimed
    assert claimed["task"]["status"] == "IN_PROGRESS"


@pytest.mark.asyncio
async def test_load_stages_missing_chain_fails_explicitly(task_manager_mock, stage_manager_mock):
    """缺链 ⇒ **抛 `task_stage_missing`**（不再按 v2 字段编一条链糊过去）。

    断言的是**失败形态**：合成兜底被删掉之后，缺链必须是看得见的异常，而不是「返回了某条
    链」。若哪天有人把合成逻辑以另一种形式加回来，这条会红在「没有抛异常」。
    """
    task = _build_task(status=TaskStatus.TODO, assignee_id=11, creator_id=11, reviewer_id=None)
    stage_manager_mock.get_stages_by_task = AsyncMock(return_value=[])

    with pytest.raises(TogoException) as excinfo:
        await taskService._load_stages(task)

    assert excinfo.value.error_code == "task_stage_missing"
    # 反向检查：合成兜底若复活，这里会拿到一条 1~2 节点的链
    stage_manager_mock.get_stages_by_task.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_task_missing_chain_degrades_with_flag(
    task_manager_mock, stage_manager_mock
):
    """**只读详情缺链不失败**：返回 `stages: []` + `stages_missing: True`（小马哥 04:20 裁定）。

    缺链行让 `GET /tasks/<id>.json` 从 200 变 400，前端就是「详情打不开」，属边界外扩散；
    但静默返空也不允许（调用方分不清「数据坏了」和「本来没有节点」），所以必须带标记。

    断言同时覆盖「降级了但真降级」：`success is True`、详情字段照旧、`stages == []`、
    `stages_missing is True`。只看 `stages == []` 的话，「静默返空」也能绿。
    """
    task = _build_task(status=TaskStatus.TODO, assignee_id=11, creator_id=11, reviewer_id=None)
    task_manager_mock.get_task = AsyncMock(return_value=task)
    stage_manager_mock.get_stages_by_task = AsyncMock(return_value=[])

    res = await taskService.get_task(team_id=1, task_id=1)

    assert res["success"] is True, res
    detail = res["task"]
    assert detail["stages_missing"] is True
    assert detail["stages"] == []
    # 降级不影响详情本身（这正是不许 400 的理由）
    assert detail["id"] == 1
    assert detail["events_total"] == 0


@pytest.mark.asyncio
async def test_get_task_with_chain_reports_flag_false(
    task_manager_mock, stage_manager_mock
):
    """正向对照：有链 ⇒ `stages_missing: False` 且 `stages` 非空（字段恒存在，不是只在缺链时出现）。"""
    task = _build_task(status=TaskStatus.TODO, assignee_id=11, creator_id=11, reviewer_id=None)
    task_manager_mock.get_task = AsyncMock(return_value=task)
    # `_build_task` 已登记一条真链，这里显式给出来让判据自足
    stage_manager_mock.get_stages_by_task = AsyncMock(return_value=[
        SimpleNamespace(stage_index=0, node_type=StageNodeType.EXECUTION,
                        owner_id=11, name="", stage_status=StageStatus.READY),
    ])

    res = await taskService.get_task(team_id=1, task_id=1)

    assert res["success"] is True, res
    assert res["task"]["stages_missing"] is False
    assert len(res["task"]["stages"]) == 1


@pytest.mark.asyncio
async def test_get_task_empty_chain_without_error_is_distinguishable(
    task_manager_mock, stage_manager_mock
):
    """**标记不是「stages 为空」的同义词**：链能正常读出来但恰好 0 节点 ⇒ `stages_missing: False`。

    这是「两种数据形态必须可区分」的判据（小马哥 04:21 转李哥要求）：
    - 缺链（数据层报错）⇒ `stages_missing: True` + `stages: []`
    - 确实没有节点（`_load_stages` 正常返回空链）⇒ `stages_missing: False` + `stages: []`

    两者 `stages` 都是 `[]`，只有标记能分开。若标记改由 `len(stages) == 0` 推导，这条立刻红
    ——这正是这条判据存在的意义。
    """
    task = _build_task(status=TaskStatus.TODO, assignee_id=11, creator_id=11, reviewer_id=None)
    task_manager_mock.get_task = AsyncMock(return_value=task)
    # 模拟「数据层没有报错、就是没有节点」：直接让 `_load_stages` 正常返回空链
    with patch.object(taskService, "_load_stages", AsyncMock(return_value=[])):
        res = await taskService.get_task(team_id=1, task_id=1)

    assert res["success"] is True, res
    assert res["task"]["stages"] == []
    assert res["task"]["stages_missing"] is False, (
        "标记退化成了「stages 为空」的同义词：无法区分缺链与确实没有节点"
    )


@pytest.mark.asyncio
async def test_write_path_still_fails_explicitly_on_missing_chain(
    task_manager_mock, stage_manager_mock
):
    """**写/权限/派生路径仍显式失败**：降级只发生在只读详情，`claim` 仍然抛 `task_stage_missing`。

    这条是「降级不能蔓延」的守卫。若有人图省事把 `_load_stages` 本身改成返回 `[]`，
    写路径会拿到空链继续算（例如把「缺链」当成「没有节点」而静默放行），这条立刻红。
    """
    task = _build_task(status=TaskStatus.TODO, assignee_id=11, creator_id=11, reviewer_id=None)
    task_manager_mock.get_task = AsyncMock(return_value=task)
    stage_manager_mock.get_stages_by_task = AsyncMock(return_value=[])

    with pytest.raises(TogoException) as excinfo:
        await taskService.update_task(team_id=1, caller_id=11, task_id=1, action="claim")

    assert excinfo.value.error_code == "task_stage_missing"


# ---------------------------------------------------------------------------
# #65 返工：事件内容截断口径（面向 Agent 展示一律截断；get_task_event 例外）
# ---------------------------------------------------------------------------

# 远超 EVENT_CONTENT_MAX_CHARS(100) 的内容，用于截断断言。
_LONG_CONTENT = "打回原因：" + "很长的说明" * 30

# 截断后的期望值：前 N 字符 + 共享省略标记（全仓单一口径）。
_EXPECTED_TRUNCATED = _LONG_CONTENT[:EVENT_CONTENT_MAX_CHARS] + EVENT_TRUNCATED_SUFFIX


def _model_to_dict_with_content(obj, recurse=False):
    """model_to_dict 替身：保留 `content` 键（真实 DAL 行含 content，便于断言截断）。

    默认 autouse fixture 的替身不含 content 键，无法验证截断，故此处显式覆盖。
    """
    return {
        "id": getattr(obj, "id", None),
        "task_id": getattr(obj, "task_id", None),
        "actor_id": getattr(obj, "actor_id", None),
        "content": getattr(obj, "content", None),
        "from_status": getattr(obj, "from_status", None),
        "to_status": getattr(obj, "to_status", None),
    }


def test_serialize_event_truncates_by_default_and_flag_returns_full():
    """`_serialize_event` 默认截断 content；`truncate_content=False` 返回完整原文。"""
    event = _build_event(id=5, task_id=1, content=_LONG_CONTENT)

    with patch("playhouse.shortcuts.model_to_dict", side_effect=_model_to_dict_with_content):
        truncated = taskService._serialize_event(event)
        full = taskService._serialize_event(event, truncate_content=False)

    assert len(_LONG_CONTENT) > EVENT_CONTENT_MAX_CHARS
    assert truncated["content"] == _EXPECTED_TRUNCATED
    assert truncated["content"] != _LONG_CONTENT
    assert full["content"] == _LONG_CONTENT


@pytest.mark.asyncio
async def test_get_task_truncates_long_event_content(task_manager_mock, event_manager_mock):
    """面向 Agent 的 get_task（=get_task_detail 路径）单条事件内容超过 100 字符 ⇒ 截断。

    旧实现（直接回传完整 content）在本用例下必红。
    """
    task = _build_task(id=1, team_id=1)
    task_manager_mock.get_task = AsyncMock(return_value=task)
    event_manager_mock.list_events = AsyncMock(return_value=[
        SimpleNamespace(
            id=5, task_id=1, actor_id=8,
            from_status=TaskStatus.IN_PROGRESS, to_status=TaskStatus.IN_PROGRESS,
            content=_LONG_CONTENT,
        ),
    ])

    with patch("playhouse.shortcuts.model_to_dict", side_effect=_model_to_dict_with_content):
        result = await taskService.get_task(team_id=1, task_id=1)

    assert result["success"] is True
    assert result["task"]["events"][0]["content"] == _EXPECTED_TRUNCATED


@pytest.mark.asyncio
async def test_get_task_truncates_last_note_and_current_block_reason(
    task_manager_mock, event_manager_mock
):
    """派生字段 last_note / current_block_reason 同口径截断（它们也是事件 content）。"""
    task = _build_task(id=1, team_id=1, status=TaskStatus.ON_HOLD)
    task_manager_mock.get_task = AsyncMock(return_value=task)
    event_manager_mock.list_events = AsyncMock(return_value=[
        SimpleNamespace(
            id=5, task_id=1, actor_id=8,
            from_status=TaskStatus.IN_PROGRESS, to_status=TaskStatus.ON_HOLD,
            content=_LONG_CONTENT,
        ),
    ])
    # B4：搁置原因改为独立查库，这条独立查询同样走截断口径
    event_manager_mock.get_latest_event_with_content_by_to_status = AsyncMock(return_value=SimpleNamespace(
        id=5, task_id=1, actor_id=8,
        from_status=TaskStatus.IN_PROGRESS, to_status=TaskStatus.ON_HOLD,
        content=_LONG_CONTENT,
    ))

    with patch("playhouse.shortcuts.model_to_dict", side_effect=_model_to_dict_with_content):
        result = await taskService.get_task(team_id=1, task_id=1)

    assert result["task"]["last_note"] == _EXPECTED_TRUNCATED
    assert result["task"]["current_block_reason"] == _EXPECTED_TRUNCATED


@pytest.mark.asyncio
async def test_list_task_events_truncates_long_event_content(
    task_manager_mock, event_manager_mock
):
    """list_task_events 与 get_task 共用同一截断口径（不各写一套）。"""
    task = _build_task(id=1, team_id=1)
    task_manager_mock.get_task = AsyncMock(return_value=task)
    event_manager_mock.list_events = AsyncMock(return_value=[
        SimpleNamespace(
            id=5, task_id=1, actor_id=8,
            from_status=None, to_status=None,
            content=_LONG_CONTENT,
        ),
    ])
    event_manager_mock.count_events = AsyncMock(return_value=1)

    with patch("playhouse.shortcuts.model_to_dict", side_effect=_model_to_dict_with_content):
        result = await taskService.list_task_events(team_id=1, task_id=1)

    assert result["events"][0]["content"] == _EXPECTED_TRUNCATED


@pytest.mark.asyncio
async def test_get_task_event_keeps_full_content_as_counterpart(
    task_manager_mock, event_manager_mock
):
    """防 #66 回归：同一条超长事件，get_task_event 必须返回**完整原文**（唯一不截断入口）。"""
    event_manager_mock.get_event = AsyncMock(
        return_value=_build_event(id=5, task_id=1, actor_id=7, content=_LONG_CONTENT)
    )
    task_manager_mock.get_task = AsyncMock(return_value=_build_task(id=1, team_id=1))

    with patch("playhouse.shortcuts.model_to_dict", side_effect=_model_to_dict_with_content):
        with patch("service.taskService.gtAgentManager") as mock_agents:
            mock_agents.get_agent_by_id = AsyncMock(return_value=SimpleNamespace(display_name="阿张"))
            result = await taskService.get_task_event(team_id=1, event_id=5)

    assert result["event"]["content"] == _LONG_CONTENT
    assert result["event"]["content"] != _EXPECTED_TRUNCATED
