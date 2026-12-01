from __future__ import annotations

import logging

from dal.db import gtTeamManager, gtAgentManager, gtScheduleJobManager, gtAgentHistoryManager, gtRoomMessageManager, gtRoomManager, gtAgentTaskManager, gtAgentTaskStageManager, gtAgentActivityManager, gtAgentMemoryManager
from exception import TogoException
from model.dbModel.gtAgent import GtAgent
from model.dbModel.gtDept import GtDept
from model.dbModel.gtRoom import GtRoom
from model.dbModel.gtTeam import GtTeam
from service import deptService, roomService, schedulerService, agentService, containerService, resourceService, serviceUtil
from model.coreModel.serviceStatus import ServiceStatusInfo
from util import assertUtil, fileUtil, workspaceUtil

logger = logging.getLogger(__name__)

s_status = ServiceStatusInfo(name="teamService")


@serviceUtil.service_start_wrapper(s_status)
async def startup() -> None:
    return None


@serviceUtil.service_stop_wrapper(s_status)
async def shutdown() -> None:
    return None


async def stop_team_runtime(team_id: int) -> None:
    """停止指定 Team 的运行时（调度、Agent、Room）。"""
    schedulerService.stop_scheduler_team(team_id)
    await agentService.unload_team(team_id)
    await roomService.close_team_rooms(team_id)


async def restore_team(
    team_id: int,
    *,
    workspace_root: str | None = None,
    running_task_error_message: str = "task interrupted by team runtime restart",
) -> None:
    """从数据库恢复指定 Team 的运行时。"""
    team = await gtTeamManager.get_team_by_id(team_id)
    if team is None:
        logger.warning(f"恢复 Team 运行时失败: Team ID '{team_id}' 不存在")
        return
    if not team.enabled:
        logger.info("跳过恢复已停用 Team 的运行时: team=%s", team.name)
        return

    await _sync_team_agent_status_with_dept_tree(team.id)
    await agentService.load_team_agents(team.id, workspace_root=workspace_root)
    await roomService.load_team_rooms(team.id)
    await agentService.restore_team_agents_runtime_state(
        team.id,
        running_task_error_message=running_task_error_message,
    )
    await roomService.restore_team_rooms_runtime_state(team.id)
    await schedulerService.start_scheduling(team.name)
    logger.info("Team '%s' 运行时恢复完成", team.name)


async def restart_team_runtime(
    team_id: int,
    *,
    workspace_root: str | None = None,
    running_task_error_message: str = "task interrupted by team runtime restart",
) -> None:
    """重启指定 Team 的运行时。"""
    await stop_team_runtime(team_id)
    await restore_team(
        team_id,
        workspace_root=workspace_root,
        running_task_error_message=running_task_error_message,
    )


async def hot_reload_team(name: str) -> None:
    """触发指定 Team 的热更新。"""
    team = await gtTeamManager.get_team(name)
    if team is None:
        logger.warning(f"热更新失败: Team '{name}' 不存在")
        return

    await restart_team_runtime(team.id)
    logger.info("Team '%s' 热更新后已触发调度启动", name)

    from service import messageBus
    from constants import MessageBusTopic
    messageBus.publish(MessageBusTopic.TEAM_RELOADED, team_id=team.id)
    logger.info(f"Team '{name}' 热更新完成")


async def _sync_team_agent_status_with_dept_tree(team_id: int) -> None:
    """按当前部门树同步成员在岗状态，避免未入组织树的成员进入运行时。"""
    dept_root = await deptService.get_dept_tree(team_id)
    if dept_root is None:
        return

    on_board_agent_ids, _ = dept_root.collect_dept_and_agent_ids()
    await agentService.overwrite_team_agent_employ_status(team_id, on_board_agent_ids)


async def overwrite_team_dept_tree(team_id: int, root: GtDept) -> None:
    """覆盖 Team 的部门树，并按新树同步成员在岗状态。

    部门树变更与在岗状态同步分属 deptService / agentService，编排放在 Team
    生命周期层，避免 deptService 反向依赖 agentService。
    """
    await deptService.overwrite_dept_tree(team_id, root)
    await _sync_team_agent_status_with_dept_tree(team_id)


async def create_team(
    name: str,
    config: dict | None = None,
    agents: list[GtAgent] | None = None,
    dept_tree: GtDept | None = None,
    preset_rooms: list[GtRoom] | None = None,
    auto_start: bool = True,
) -> int:
    """创建新 Team，并恢复其运行时。

    Args:
        name: 团队名称
        config: 团队配置
        agents: Agent 列表
        dept_tree: 部门树
        preset_rooms: 预置房间
        auto_start: 是否自动启动（默认 True）
    """
    workspaceUtil.assert_valid_dir_name(name, error_code="invalid_team_name")
    workspaceUtil.assert_valid_dir_names(
        (agent.name for agent in agents or []), error_code="invalid_agent_name",
    )

    if await gtTeamManager.team_exists(name):
        raise TogoException(f"Team '{name}' already exists", error_code="TEAM_EXISTS")

    # 校验工作目录路径格式
    if config and config.get("working_directory"):
        workdir = config["working_directory"]
        fileUtil.validate_absolute_path(workdir)
        fileUtil.ensure_dir(workdir)

    # 先创建 disabled 状态，初始化完成后再启用
    team = await gtTeamManager.save_team(GtTeam(
        name=name,
        config=config or {},
        enabled=False,
        deleted=0,
    ))
    team_id = team.id

    # 初始化 agents 和 dept_tree（需要 team disabled 状态）
    await agentService.overwrite_team_agents(team_id, agents or [])

    if dept_tree:
        await overwrite_team_dept_tree(team_id, dept_tree)

    if preset_rooms:
        await roomService.overwrite_team_rooms(team_id, preset_rooms)

    # 根据参数决定是否启用
    if auto_start:
        await gtTeamManager.set_team_enabled(team_id, True)
        await restore_team(team_id)

    logger.info(f"Team '{name}' 已创建")
    return team_id


async def update_team_base_info(team_id: int, working_directory: str | None = None, config_updates: dict | None = None) -> GtTeam:
    team = await gtTeamManager.get_team_by_id(team_id)
    assertUtil.assertNotNull(team, error_message=f"Team ID '{team_id}' not found", error_code="team_not_found")

    old_working_directory = workspaceUtil.get_custom_workdir(team.config)
    config = dict(team.config or {})
    if config_updates:
        config.update(config_updates)
    if working_directory is not None:
        if working_directory:
            fileUtil.validate_absolute_path(working_directory)
            fileUtil.ensure_dir(working_directory)
            config["working_directory"] = working_directory
        else:
            config.pop("working_directory", None)

    # 工作目录一变，旧容器的 bind mount 就指向了不再使用的路径（§7）。只在实际发生
    # 变更时清理，否则「顺手保存一下配置」就会把用户正在用的容器全删掉。
    # 顺序不能反：先把已加载成员切回宿主，再删容器，否则 `docker rm -f` 会打断
    # 正在使用的 stdio 连接。
    if workspaceUtil.get_custom_workdir(config) != old_working_directory:
        await agentService.switch_team_agents_to_host(team_id)
        await containerService.delete_team_containers_safely(team_id)

    team.config = config
    return await gtTeamManager.save_team(team)


async def rename_team(team_id: int, new_name: str) -> GtTeam:
    """修改 Team 名称，并同步重命名其托管工作目录。"""
    team = await gtTeamManager.get_team_by_id(team_id)
    assertUtil.assertNotNull(team, error_message=f"Team ID '{team_id}' not found", error_code="team_not_found")

    new_name = new_name.strip()
    assertUtil.assertTrue(bool(new_name), error_message="Team name must not be empty", error_code="team_name_empty")
    workspaceUtil.assert_valid_dir_name(new_name, error_code="invalid_team_name")
    existing = await gtTeamManager.get_team(new_name)
    assertUtil.assertTrue(
        existing is None or existing.id == team.id,
        error_message=f"Team '{new_name}' already exists",
        error_code="team_name_exists",
    )

    old_name = team.name
    # 托管目录移动后旧容器的 bind mount 就失效了，必须在移动前清理（§7）。
    # 自定义 working_directory 的 Team 不随改名移动目录，容器仍然有效，不必清。
    # 顺序不能反：先切回宿主，再删容器。
    if not workspaceUtil.get_custom_workdir(team.config):
        await agentService.switch_team_agents_to_host(team.id)
        await containerService.delete_team_containers_safely(team.id)

    # 先迁移目录再写库；写库失败时把目录改回去，避免两边不一致
    moved_dirs = workspaceUtil.rename_team_workdir(team.config, old_name, new_name)
    team.name = new_name
    try:
        return await gtTeamManager.save_team(team)
    except Exception:
        if moved_dirs:
            workspaceUtil.rename_team_workdir(team.config, new_name, old_name)
        raise


async def delete_team(name: str) -> None:
    """删除 Team 配置并停止对应运行时。"""
    team = await gtTeamManager.get_team(name)
    if team is not None:
        await stop_team_runtime(team.id)
        # 运行时销毁后 Agent 已全部卸载，无需再切回宿主；直接清掉该 Team 全部
        # 自建容器（§7）：容器挂的目录随即被删，留着只会变成无法进入的死容器，
        # 还会继续占用配额。
        await containerService.delete_team_containers_safely(team.id)

    await gtTeamManager.delete_team(name)

    # 团队没了，它的资源也必须一起消失：只删配置不删资源，等于把一批再也没人
    # 能列出、却能通过已知 id 访问的文件永久留在盘上（`team_<id>/` 还会被下一个
    # 复用同一 id 的团队"继承"）。放在 delete_team 之后，是因为资源清理失败不该
    # 阻断团队删除——它已经在自己的实现里把失败点降级为日志。
    if team is not None:
        await resourceService.delete_all_team_resources(team.id)

    logger.info(f"Team '{name}' 已删除")


async def set_team_enabled(team_id: int, enabled: bool) -> None:
    """设置 Team 的启用状态。

    如果状态未变化则跳过操作（避免重复加载/卸载）。
    """
    team = await gtTeamManager.get_team_by_id(team_id)
    assertUtil.assertNotNull(team, error_message=f"Team ID '{team_id}' not found", error_code="team_not_found")

    # 状态未变化时跳过
    if team.enabled == enabled:
        logger.info(f"Team '{team.name}' 已经处于 {'启用' if enabled else '停用'} 状态，跳过操作")
        return

    await gtTeamManager.set_team_enabled(team_id, enabled)

    team_name = team.name
    if enabled:
        await restore_team(team_id)
    else:
        await stop_team_runtime(team_id)

    logger.info(f"Team '{team_name}' {'已启用' if enabled else '已停用'}")


async def clear_team_data(team_id: int) -> dict[str, int]:
    """清空团队运行数据（消息、历史、任务）。

    保留团队配置（成员、房间结构、部门结构）。

    Returns:
        删除统计 {"tasks": n, "histories": n, "messages": n, ..., "memories": n, "resources": n}
    """
    # 1. 停止运行时
    await stop_team_runtime(team_id)

    # 2. 清空数据库（按依赖顺序）
    jobs_deleted = await gtScheduleJobManager.delete_jobs_by_team(team_id)
    await gtAgentTaskStageManager.delete_stages_by_team(team_id)
    agent_jobs_deleted = await gtAgentTaskManager.delete_tasks_by_team(team_id)
    histories_deleted = await gtAgentHistoryManager.delete_history_by_team(team_id)
    messages_deleted = await gtRoomMessageManager.delete_messages_by_team(team_id)
    activities_deleted = await gtAgentActivityManager.delete_activities_by_team(team_id)
    # 长期记忆随团队数据一起清空：重置后 Agent 必须彻底回到初始态，不残留旧项目规则
    memories_deleted = await gtAgentMemoryManager.delete_memories_by_team(team_id)
    # 资源也属于「团队运行数据」：清空后团队回到干净初始态，物理文件一并删掉
    # （`team_<id>/` 整目录删，库里没记录的历史遗留文件也能一次性清掉）。
    resources_deleted = (await resourceService.delete_all_team_resources(team_id))["records"]

    # 3. 删除所有非 DEPT 房间（保留部门树管理的房间）
    all_rooms = await gtRoomManager.get_rooms_by_team(team_id)
    non_dept_ids = [r.id for r in all_rooms if r.id is not None and "DEPT" not in (r.tags or [])]
    rooms_deleted = await gtRoomManager.delete_rooms_by_ids(non_dept_ids) if non_dept_ids else 0

    # 4. 重置存留 DEPT 房间的运行时状态（agent_read_index / speaker_index）
    #    消息删除后 seq 从 0 重新分配，若不重置读取位置，agent 的 read_index 仍指向旧
    #    位置（如 {7: 1, 8: 2}），导致初始系统消息（seq=0）被跳过，房间激活后无任何调度。
    await gtRoomManager.reset_room_runtime_state(team_id)

    result = {
        "tasks": jobs_deleted + agent_jobs_deleted,
        "histories": histories_deleted,
        "messages": messages_deleted,
        "rooms": rooms_deleted,
        "activities": activities_deleted,
        "memories": memories_deleted,
        "resources": resources_deleted,
    }

    logger.info(f"Team ID={team_id} 数据已清空: {result}")
    return result


async def clear_agent_data(agent_id: int) -> dict[str, int]:
    """清除指定 Agent 的历史记录。

    清除后触发 Agent 所在 Team 的热更新，重建运行态。

    Returns:
        删除统计 {"histories": n, "memories": n}
    """
    agent = await gtAgentManager.get_agent_by_id(agent_id)
    if agent is None:
        raise TogoException(f"Agent ID '{agent_id}' not found", "agent_not_found")

    team = await gtTeamManager.get_team_by_id(agent.team_id)
    if team is None:
        raise TogoException(f"Team ID '{agent.team_id}' not found for agent", "team_not_found")

    histories_deleted = await gtAgentHistoryManager.delete_history_by_agent(agent_id)
    # 长期记忆属于「Agent 历史数据」的一部分：清除后必须回到空白初始态
    memories_deleted = await gtAgentMemoryManager.delete_memories_by_agent(agent_id)

    result = {"histories": histories_deleted, "memories": memories_deleted}
    logger.info("Agent ID=%d 历史数据已清除: %s", agent_id, result)

    await hot_reload_team(team.name)
    return result
