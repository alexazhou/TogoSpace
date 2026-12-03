from unittest.mock import AsyncMock, MagicMock, patch
import pytest
from constants import ScheduleJobType, StageNodeType, StageStatus, TaskStatus
from service.funcToolService.tools import finish_action
from service.roomService.core import ToolCallContext


# 造数登记表：`task.id` → 与该任务顶层状态自洽的节点链（dict 形态，`_stage_field` 兼容）。
# #459 之后 `_is_claimed` 只看链（不再看 `task.status`），且缺链会抛
# `task_stage_missing`——所以协作任务用例必须**真造一条链**，不能靠空链兜底。
_STAGE_CHAINS: dict = {}


@pytest.fixture(autouse=True)
def _stage_manager_mock():
    """#417：`taskService.can_cancel` 变 async 且内部要读节点链（`_is_claimed` 同源）。

    链由 `_make_collab_context()` 按「顶层状态 ↔ 节点状态」真值表登记到 `_STAGE_CHAINS`；
    这里只负责按 task_id 取出来喂给 `taskService`。
    """
    _STAGE_CHAINS.clear()
    with patch("service.taskService.gtAgentTaskStageManager") as mock_stages:
        mock_stages.get_stages_by_task = AsyncMock(
            side_effect=lambda task_id: _STAGE_CHAINS.get(task_id, [])
        )
        yield mock_stages


def _stage_chain_for(task) -> list[dict]:
    """按顶层状态造自洽节点链（节点构成与迁移 `0022` 一致）。

    `DONE` ⇒ 全 `APPROVED`；当前节点 `IN_PROGRESS`/`REVIEWING`（已认领）⇒ `ACTIVE`；
    `PENDING` ⇒ `WAITING`（闸门未放行）；其余（`TODO` 等，轮到未认领）⇒ `READY`。
    """
    cursor = max(0, task.current_stage or 0)
    specs = [(StageNodeType.EXECUTION, task.assignee_id)]
    if task.reviewer_id is not None:
        specs.append((StageNodeType.REVIEW, task.reviewer_id))
    rows: list[dict] = []
    for index, (node_type, owner_id) in enumerate(specs):
        if task.status == TaskStatus.DONE or index < cursor:
            stage_status = StageStatus.APPROVED
        elif index > cursor:
            stage_status = StageStatus.WAITING
        elif task.status in (TaskStatus.IN_PROGRESS, TaskStatus.REVIEWING):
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


def _make_context(has_content: bool) -> ToolCallContext:
    """构造一个模拟的 ToolCallContext。

    #307 起判定源是 `has_spoken_in_turn(agent_id)`（「这个 agent 在本房间发过言」），
    不再是 `current_turn_has_content`（「调度器当前 turn 有内容」）——后者在房间已不在
    该 agent 的 turn 上时是假 False。这两个 mock 属性都保持与 `has_content` 一致，
    避免其它测试误读旧字段。
    """
    room = MagicMock()
    room.name = "test_room"
    room.current_turn_has_content = has_content
    room.has_spoken_in_turn = MagicMock(return_value=has_content)
    room.handle_finish_request = AsyncMock(return_value=True)
    return ToolCallContext(agent_id=1, team_id=1, chat_room=room)


def _make_collab_context(
    agent_task_status: TaskStatus = TaskStatus.DONE,
    agent_id: int = 1,
    assignee_id: int = 1,
    reviewer_id: int | None = None,
    creator_id: int = 2,
) -> tuple[ToolCallContext, MagicMock]:
    """构造协作任务模式的 ToolCallContext（含 schedule_job 和 mock agent_task）。"""
    schedule_job = MagicMock()
    schedule_job.job_type = ScheduleJobType.TODO_TASK
    schedule_job.task_data = {"agent_task_id": 42}
    agent_task = MagicMock()
    agent_task.id = 42  # 与 `schedule_job.task_data["agent_task_id"]` 一致，供链登记表做 key
    agent_task.title = "测试任务"
    agent_task.status = agent_task_status
    agent_task.assignee_id = assignee_id
    agent_task.reviewer_id = reviewer_id
    agent_task.creator_id = creator_id
    # v3 接力游标：MagicMock 不设这个属性会返回 MagicMock（恒真/恒不等），
    # 让 `taskService.can_cancel` 的「当前持棒人」判定失去意义。默认口径与迁移 0022
    # 一致：REVIEWING 且设有验收人 ⇒ 棒在验收人手上；其余 ⇒ 在执行人手上。
    agent_task.current_stage = 1 if (agent_task_status == TaskStatus.REVIEWING and reviewer_id is not None) else 0
    agent_task.current_owner_id = (
        reviewer_id if (agent_task_status == TaskStatus.REVIEWING and reviewer_id is not None) else assignee_id
    )
    _STAGE_CHAINS[agent_task.id] = _stage_chain_for(agent_task)
    return ToolCallContext(agent_id=agent_id, team_id=1, chat_room=None, schedule_job=schedule_job), agent_task


@pytest.mark.asyncio
async def test_finish_normal_has_content() -> None:
    """已发言，不带参数 → 成功。"""
    ctx = _make_context(has_content=True)
    result = await finish_action(_context=ctx)
    assert result["success"] is True


@pytest.mark.asyncio
async def test_finish_no_content_with_confirm() -> None:
    """未发言，confirm_no_need_talk=true → 成功（跳过）。"""
    ctx = _make_context(has_content=False)
    result = await finish_action(_context=ctx, confirm_no_need_talk=True)
    assert result["success"] is True


@pytest.mark.asyncio
async def test_finish_no_content_without_confirm() -> None:
    """未发言，不带参数 → 报错，给出分步指引。"""
    ctx = _make_context(has_content=False)
    result = await finish_action(_context=ctx)
    assert result["success"] is False
    assert "finish 失败" in result["message"]
    assert "未在收到消息的房间" in result["message"]
    assert "send_chat_msg" in result["message"]
    assert "confirm_no_need_talk=true" in result["message"]


@pytest.mark.asyncio
async def test_finish_has_content_with_confirm() -> None:
    """已发言，confirm_no_need_talk=true → 报错，阻止惯性使用。"""
    ctx = _make_context(has_content=True)
    result = await finish_action(_context=ctx, confirm_no_need_talk=True)
    assert result["success"] is False
    assert "已经通过 send_chat_msg 发过消息" in result["message"]
    assert "confirm_no_need_talk" in result["message"]


@pytest.mark.asyncio
async def test_finish_no_context() -> None:
    """无上下文 → 报错。"""
    result = await finish_action(_context=None)
    assert result["success"] is False
    assert "上下文" in result["message"]


@pytest.mark.asyncio
async def test_finish_collaboration_task_no_room() -> None:
    """协作任务模式：任务已更新（非 TODO）→ finish 成功。"""
    ctx, mock_task = _make_collab_context(TaskStatus.DONE)
    with patch("service.funcToolService.tools.gtAgentTaskManager.get_task", AsyncMock(return_value=mock_task)):
        result = await finish_action(_context=ctx)
    assert result["success"] is True
    assert "已结束了本轮行动" in result["message"]


@pytest.mark.asyncio
async def test_finish_collaboration_task_still_todo() -> None:
    """协作任务模式：assignee 任务仍为 TODO → finish 失败，提示先更新任务（含 ON_HOLD 选项）。"""
    ctx, mock_task = _make_collab_context(TaskStatus.TODO, agent_id=1, assignee_id=1)
    with patch("service.funcToolService.tools.gtAgentTaskManager.get_task", AsyncMock(return_value=mock_task)):
        result = await finish_action(_context=ctx)
    assert result["success"] is False
    assert "TODO" in result["message"]
    assert "update_task" in result["message"]
    assert 'action="hold"' in result["message"]


@pytest.mark.asyncio
async def test_finish_collaboration_task_still_in_progress() -> None:
    """协作任务模式：assignee 任务仍为 IN_PROGRESS → finish 失败，提示先更新任务。"""
    ctx, mock_task = _make_collab_context(TaskStatus.IN_PROGRESS, agent_id=1, assignee_id=1)
    with patch("service.funcToolService.tools.gtAgentTaskManager.get_task", AsyncMock(return_value=mock_task)):
        result = await finish_action(_context=ctx)
    assert result["success"] is False
    assert "IN_PROGRESS" in result["message"]
    assert "update_task" in result["message"]


@pytest.mark.asyncio
async def test_finish_collaboration_task_manager_reviewing_blocked() -> None:
    """协作任务模式：reviewer 任务为 REVIEWING 未处理 → finish 失败，提示完成验收。"""
    ctx, mock_task = _make_collab_context(TaskStatus.REVIEWING, agent_id=2, assignee_id=1, reviewer_id=2)
    with patch("service.funcToolService.tools.gtAgentTaskManager.get_task", AsyncMock(return_value=mock_task)):
        result = await finish_action(_context=ctx)
    assert result["success"] is False
    assert "reviewing" in result["message"].lower()
    assert "update_task" in result["message"]


@pytest.mark.asyncio
async def test_finish_collaboration_task_assignee_reviewing_passes() -> None:
    """协作任务模式：assignee 已提交 REVIEWING → finish 成功（等待 reviewer 验收）。"""
    ctx, mock_task = _make_collab_context(TaskStatus.REVIEWING, agent_id=1, assignee_id=1, reviewer_id=2)
    with patch("service.funcToolService.tools.gtAgentTaskManager.get_task", AsyncMock(return_value=mock_task)):
        result = await finish_action(_context=ctx)
    assert result["success"] is True


# ─── 取消权限：回执不得教无权者去调用必然被拒的 CANCELLED ───────────────────
# 取消权限 = 验收人或创建人（`taskService.update_task` 的 `→CANCELLED` 分支，
# 实测无权时报 `permission_denied`）。执行人通常两者都不是，照旧文案去调用会拿到
# permission_denied → finish_action 再被拒 → agentTurnRunner 重试耗尽 → Agent FAILED。


@pytest.mark.asyncio
async def test_finish_receipt_omits_cancel_command_when_no_permission() -> None:
    """无权取消（棒在我手上，但任务尚未认领且不是我建的）⇒ 回执不得出现 CANCELLED。

    #417 的取消权两段式：认领前只有创建人、认领后只有当前持棒人。这里的形态是
    「TODO + 棒在我手 + 创建人不是我」⇒ `still_holding=True`（finish 必须被拒），
    但 `can_cancel=False`（还没认领，只有创建人能取消）。
    """
    ctx, mock_task = _make_collab_context(
        TaskStatus.TODO, agent_id=1, assignee_id=1, reviewer_id=None, creator_id=2,
    )
    with patch("service.funcToolService.tools.gtAgentTaskManager.get_task", AsyncMock(return_value=mock_task)):
        result = await finish_action(_context=ctx)

    assert result["success"] is False
    assert "CANCELLED" not in result["message"]
    assert "你无权自行取消任务" in result["message"]
    # 退路必须真能通过 finish_action：任务仍未完结时只有 hold 能放行
    assert 'action="hold"' in result["message"]


@pytest.mark.asyncio
async def test_finish_receipt_offers_cancel_command_when_holder() -> None:
    """有权取消（v3：认领后**当前持棒人**可取消）⇒ 回执必须给出 CANCELLED 指令。

    反向检查：避免用「一律删掉取消指令」的空实现蒙过上面那条用例。
    """
    ctx, mock_task = _make_collab_context(
        TaskStatus.IN_PROGRESS, agent_id=1, assignee_id=1, reviewer_id=None, creator_id=1,
    )
    with patch("service.funcToolService.tools.gtAgentTaskManager.get_task", AsyncMock(return_value=mock_task)):
        result = await finish_action(_context=ctx)

    assert result["success"] is False
    assert 'action="cancel"' in result["message"]
    assert "你无权自行取消任务" not in result["message"]
