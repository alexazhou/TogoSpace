import logging

from service import messageBus
from service.messageBus import EventBusMessage
from service import agentService, roomService as chat_room, serviceUtil
from dal.db import gtScheduleJobManager, gtTeamManager
from constants import AgentStatus, MessageBusTopic, RoomState, ScheduleJobType, SpecialAgent, ScheduleState
from model.coreModel.serviceStatus import ServiceStatusInfo
from model.dbModel.gtAgent import GtAgent
from util import configUtil

logger = logging.getLogger(__name__)

_schedule_state: ScheduleState = ScheduleState.STOPPED
_schedule_not_running_reason: str = ""  # 调度未运行原因，仅在非 RUNNING 状态时可能有值

s_status = ServiceStatusInfo(name="schedulerService")


def get_schedule_state() -> ScheduleState:
    return _schedule_state


def get_schedule_not_running_reason() -> str:
    """获取调度未运行原因，仅在非 RUNNING 状态时可能有值。"""
    return _schedule_not_running_reason


def _publish_state_change() -> None:
    """发布调度状态变更事件。"""
    messageBus.publish(
        MessageBusTopic.SCHEDULE_STATE_CHANGED,
        schedule_state=_schedule_state.name,
        not_running_reason=_schedule_not_running_reason,
    )


def _reset() -> None:
    """纯资源清理：``shutdown()`` 的清理体；幂等。

    退订事件、停止所有 Agent 消费协程并复位调度状态。
    """
    global _schedule_state, _schedule_not_running_reason
    messageBus.unsubscribe(MessageBusTopic.ROOM_STATUS_CHANGED, _on_room_status_changed)
    for agent in agentService.get_all_agents():
        agent.stop_consumer_task()
    _schedule_state = ScheduleState.STOPPED
    _schedule_not_running_reason = ""
    logger.info("Scheduler 已停止运行")
    for runtime_room in chat_room.get_all_rooms():
        logger.info(f"\n{runtime_room.format_log()}")


def _unsubscribe() -> None:
    """收窄的启动回滚：``startup()`` 只申请「订阅」这一项资源，失败时只退订。

    回滚动作刻意不越出 ``startup`` 的申请范围（不退订之外的停 consumer/遍历房间属 ``shutdown`` 职责），
    保持 on_error 与「启动失败必回滚自身已申请资源」一一对应；幂等。
    """
    messageBus.unsubscribe(MessageBusTopic.ROOM_STATUS_CHANGED, _on_room_status_changed)


@serviceUtil.service_start_wrapper(s_status, on_error=_unsubscribe)
async def startup() -> None:
    """初始化调度器，订阅事件。需在 team 恢复完成后手动调用 start_schedule() 开启调度。"""
    # 幂等订阅：先退订再订阅，确保 ROOM_STATUS_CHANGED 回调只注册一次。
    messageBus.unsubscribe(MessageBusTopic.ROOM_STATUS_CHANGED, _on_room_status_changed)
    messageBus.subscribe(MessageBusTopic.ROOM_STATUS_CHANGED, _on_room_status_changed)


async def start_schedule() -> None:
    """检查前置条件并尝试开启调度。成功切到 RUNNING 并激活所有 team，否则切到 BLOCKED。"""
    global _schedule_state, _schedule_not_running_reason
    if configUtil.get_app_config().setting.demo_mode.read_only:
        _schedule_state = ScheduleState.BLOCKED
        _schedule_not_running_reason = "演示模式已冻结数据"
        logger.info("调度闸门已阻塞: state=%s, reason=%s", _schedule_state.value, _schedule_not_running_reason)
        _publish_state_change()
        return
    if configUtil.is_initialized():
        _schedule_state = ScheduleState.RUNNING
        _schedule_not_running_reason = ""
        logger.info("调度闸门已开启: state=%s", _schedule_state.value)
        _publish_state_change()
        await start_scheduling(team_name=None)
    else:
        _schedule_state = ScheduleState.BLOCKED
        _schedule_not_running_reason = "未配置大模型服务，请到后台配置大模型服务"
        logger.info("调度闸门已阻塞: state=%s, reason=%s", _schedule_state.value, _schedule_not_running_reason)
        _publish_state_change()


def stop_schedule(reason: str = "") -> None:
    """显式停止调度。

    Args:
        reason: 停止/阻塞原因，可选。
    """
    global _schedule_state, _schedule_not_running_reason
    _schedule_state = ScheduleState.BLOCKED if reason else ScheduleState.STOPPED
    _schedule_not_running_reason = reason
    logger.info("调度闸门已停止/阻塞: state=%s, reason=%s", _schedule_state.value, _schedule_not_running_reason)
    _publish_state_change()


def stop_agent_task(agent_id: int) -> None:
    """停止 Agent 对应的消费 task。"""
    try:
        agent = agentService.get_agent(agent_id)
    except KeyError:
        return
    agent.stop_consumer_task()


async def _on_room_status_changed(msg: EventBusMessage) -> None:
    """订阅 ROOM_STATUS_CHANGED：need_scheduling=True 时创建任务记录并在需要时启动消费协程。"""
    if not msg.payload["need_scheduling"]:
        return

    if _schedule_state != ScheduleState.RUNNING:
        return

    agent_id: int = msg.payload["current_turn_agent_id"]
    room_id: int = msg.payload["gt_room"].id

    assert SpecialAgent.value_of(agent_id) is None, \
        f"need_scheduling=True must not be set for special agents: agent_id={agent_id}, room_id={room_id}"

    agent = agentService.get_agent(agent_id)

    # 去重：检查数据库中是否已有该房间的 PENDING/FAILED 任务
    if await gtScheduleJobManager.has_pending_room_job(agent_id, room_id, include_failed=True):
        logger.debug(f"跳过重复任务创建: agent_id={agent_id}, room_id={room_id}")
        if agent.status != AgentStatus.FAILED:
            agent.start_consumer_task()
        return

    # 创建任务记录
    await gtScheduleJobManager.create_job(
        agent_id,
        ScheduleJobType.ROOM_MESSAGE,
        {"room_id": room_id},
    )

    if agent.status != AgentStatus.FAILED:
        agent.start_consumer_task()


async def _ensure_scheduling_room_jobs(team_name: str | None = None) -> None:
    """阶段 1b：为处于 SCHEDULING 状态的房间幂等补齐缺失的 ROOM_MESSAGE 任务。

    兜住两类窄窗口（B318）：
    1) 停机前 `rooms.turn_pos` 已落库，但异步 `messageBus` 尚未 `create_job` 即崩溃
       ⇒ 房间重启后是 SCHEDULING，却没有对应调度任务，消费协程起来也无事可做；
    2) 调度闸门 BLOCKED 期间已激活的房间，闸门切回 RUNNING 时补建任务。
    已有同房 PENDING / FAILED 任务时不重复创建（`include_failed=True` 保持与运行期去重口径一致）。
    """
    for room in chat_room.get_all_rooms():
        if team_name is not None and room.team_name != team_name:
            continue
        if room.state != RoomState.SCHEDULING:
            continue
        turn_agent_id = room.get_current_turn_agent_id()
        if SpecialAgent.value_of(turn_agent_id) is not None:
            continue
        if await gtScheduleJobManager.has_pending_room_job(turn_agent_id, room.room_id, include_failed=True):
            continue
        logger.info(
            "补齐缺失的房间调度任务: room=%s, agent_id=%s", room.key, turn_agent_id,
        )
        await gtScheduleJobManager.create_job(
            turn_agent_id,
            ScheduleJobType.ROOM_MESSAGE,
            {"room_id": room.room_id},
        )


async def _start_agents_with_unfinished_jobs(team_name: str | None = None) -> None:
    """阶段 2：批量查出存在未完成任务（PENDING / RUNNING / FAILED）的 Agent 并逐个拉起。

    无未完成任务的空闲 Agent **不启动**：`JobConsumer.consume()` 进循环会先写一次
    `ACTIVE` 活动记录再退回 `IDLE`，盲目全量拉起会凭空产生 2n 条活动记录与前端闪烁。
    本阶段只在启动/重载期调用，故 FAILED 也拉起重跑；运行期房间事件仍不自动拉起 FAILED
    （见 `_on_room_status_changed`，B318 §2.3）。
    """
    agents = agentService.get_all_agents()
    if not agents:
        return
    if team_name is not None:
        team = await gtTeamManager.get_team(team_name)
        if team is None:
            return
        agents = [a for a in agents if a.gt_agent.team_id == team.id]
    if not agents:
        return

    agent_ids = [a.gt_agent.id for a in agents if a.gt_agent.id is not None]
    active_ids = await gtScheduleJobManager.get_agent_ids_with_unfinished_jobs(agent_ids)
    for agent in agents:
        if agent.gt_agent.id in active_ids:
            agent.start_consumer_task()


async def start_scheduling(team_name: str | None = None) -> None:
    """统一开始调度入口：先恢复全部房间状态（m），再拉起有未完成任务的 Agent（n）。

    两阶段职责正交（B318）：阶段 1 `activate_rooms` 只还原房间状态、阶段 1b 幂等补齐
    缺失的房间任务，阶段 2 按 Agent 维度批量拉起。仅在 RUNNING 状态下执行。
    """
    if _schedule_state != ScheduleState.RUNNING:
        logger.info("调度闸门未开启，跳过房间激活: state=%s, team=%s", _schedule_state.value, team_name or "ALL")
        return
    await chat_room.activate_rooms(team_name)
    await _ensure_scheduling_room_jobs(team_name)
    await _start_agents_with_unfinished_jobs(team_name)
    logger.info("开始调度完成: team=%s", team_name or "ALL")


@serviceUtil.service_stop_wrapper(s_status)
def shutdown() -> None:
    """清空调度状态。"""
    _reset()


def stop_scheduler_team(team_id: int) -> None:
    """停止指定 Team 的所有运行中消费 task。"""
    team_agents = agentService.get_team_agents(team_id)
    for agent in team_agents:
        agent.stop_consumer_task()
    logger.info(f"Team ID={team_id} 的 {len(team_agents)} 个 Agent 已停止")
