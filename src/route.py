import datetime
import os

import tornado.web

import appPaths
from controller import roleTemplateController, agentController, roomController, wsController, teamController, deptController, configController, activityController, settingController, systemController, initController, superviseController, thirdPartyController, taskController, mcpController, resourceController, statsController

_FRONTEND_DIST = os.path.join(appPaths.ASSETS_DIR, "frontend")


class _SPAHandler(tornado.web.StaticFileHandler):
    """Vue SPA fallback：文件不存在时回退到 index.html。"""

    # 「入口壳」文件：文件名固定、内容每次构建都变，必须强 no-store —— 否则浏览器会继续
    # 用缓存里的旧入口，去引用已经换名的 chunk（表现为白屏 / 旧样式）。
    # #493：mobile.html 之前漏在这份名单外，走的是 StaticFileHandler 默认缓存
    # （Etag + Last-Modified、没有 Cache-Control），重建后普通刷新会吃到旧入口。
    # #494：manifest.webmanifest 同理 —— 它同样是「文件名固定、内容会变」的壳文件，
    # 灰度更新 start_url / 图标 / theme_color 时不能被缓存挡住（PWA 启动时才读它）。
    # 只列没有内容哈希的壳文件；`/assets/<hash>.js`、`/pwa/icon-*.png` 这类固定资源仍按默认缓存。
    _SHELL_FILES = frozenset({"index.html", "mobile.html", "manifest.webmanifest"})

    @staticmethod
    def _is_shell_path(path: str) -> bool:
        return path in ("", "/") or path in _SPAHandler._SHELL_FILES

    async def get(self, path: str, include_body: bool = True) -> None:
        try:
            await super().get(path, include_body)
        except tornado.web.HTTPError as e:
            if e.status_code == 404:
                await super().get("index.html", include_body)
            else:
                raise

    def get_cache_time(self, path: str, modified: datetime.datetime | None, mime_type: str) -> int:
        # SPA 壳文件不缓存，保证每次都拿到最新页面（避免浏览器继续引用旧 bundle）
        if self._is_shell_path(path):
            return 0
        return super().get_cache_time(path, modified, mime_type)

    def set_extra_headers(self, path: str) -> None:
        if self._is_shell_path(path):
            # 对 SPA 壳文件使用强 no-store，避免浏览器继续复用旧页面。
            self.set_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
            self.set_header("Pragma", "no-cache")
            self.set_header("Expires", "0")
            self.clear_header("Etag")
            self.clear_header("Last-Modified")


tornado_settings = {
    'debug': False,
    'compress_response': True,
    # WebSocket 心跳配置（Tornado 内置）
    'websocket_ping_interval': 30,   # 每 30 秒发送一次 ping
    'websocket_ping_timeout': 30,     # 30 秒未收到 pong 则关闭连接（不能超过 ping_interval）
}

application = tornado.web.Application([
    # Global config
    (r"/config/frontend.json",                       configController.ConfigHandler),
    (r"/config/directories.json",                    configController.DirectoriesHandler),

    # LLM Config
    (r"/config/llm.json",                            settingController.LlmConfigHandler),
    (r"/config/provider_types.json",                 settingController.ProviderTypesHandler),
    (r"/config/llm_test.json",                       settingController.LlmTestHandler),
    (r"/config/language.json",                       settingController.LanguageHandler),
    (r"/config/skills/list.json",                   settingController.SkillListHandler),
    (r"/config/tools/list.json",                    settingController.ToolListHandler),
    (r"/config/third_party_services.json",           thirdPartyController.ThirdPartyServicesConfigHandler),
    (r"/config/third_party_services/deepseek/test.json", thirdPartyController.DeepSeekSearchTestHandler),
    (r"/config/third_party_services/xiaomi_mimo/test.json", thirdPartyController.XiaomiMiMoSearchTestHandler),

    # MCP 服务管理（#277）：GET 列表 / save 新增覆盖 / delete 删除 / enable 启停。
    # 业务校验全在 mcpRegistryService（Controller 不复制规则）。
    (r"/mcp/servers.json",                           mcpController.McpServerListHandler),
    (r"/mcp/servers/save.json",                      mcpController.McpServerSaveHandler),
    (r"/mcp/servers/delete.json",                    mcpController.McpServerDeleteHandler),
    (r"/mcp/servers/enable.json",                    mcpController.McpServerEnableHandler),

    # System Status & Quick Init
    (r"/system/status.json",                         systemController.SystemStatusHandler),
    (r"/system/check_update.json",                   systemController.CheckUpdateHandler),
    (r"/system/update_config.json",                  systemController.UpdateConfigHandler),
    (r"/system/schedule/resume.json",                systemController.SystemScheduleResumeHandler),
    (r"/system/database/backup.json",                systemController.SystemDatabaseBackupHandler),
    (r"/config/quick_init.json",                     initController.QuickInitHandler),

    # Role templates
    (r"/role_templates/list.json",                   roleTemplateController.RoleTemplateListHandler),
    (r"/role_templates/create.json",                 roleTemplateController.RoleTemplateCreateHandler),
    (r"/role_templates/([^/]+).json",               roleTemplateController.RoleTemplateDetailHandler),
    (r"/role_templates/([^/]+)/modify.json",         roleTemplateController.RoleTemplateModifyHandler),
    (r"/role_templates/([^/]+)/delete.json",         roleTemplateController.RoleTemplateDeleteHandler),

    # Agents (运行时成员)
    (r"/agents/list.json",                          agentController.AgentListHandler),
    (r"/agents/(\d+).json",                         agentController.AgentDetailByIdHandler),
    (r"/agents/(\d+)/tasks.json",                   agentController.AgentTasksHandler),
    (r"/agents/(\d+)/containers.json",              agentController.AgentContainersHandler),
    (r"/agents/(\d+)/memories.json",                agentController.AgentMemoriesHandler),
    (r"/agents/(\d+)/error_message.json",           agentController.AgentErrorMessageHandler),
    (r"/tasks/(\d+).json",                          taskController.TaskDetailHandler),
    (r"/tasks/(\d+)/events.json",                   taskController.TaskEventsHandler),
    (r"/agents/(\d+)/resume.json",                  agentController.AgentResumeHandler),
    (r"/agents/(\d+)/stop.json",                    agentController.AgentStopHandler),
    (r"/agents/(\d+)/compact.json",                 agentController.AgentCompactHandler),
    (r"/agents/(\d+)/clear_data.json",              agentController.AgentClearDataHandler),
    (r"/agents/(\d+)/modify_properties.json",       agentController.AgentModifyPropertiesHandler),
    (r"/agents/(\d+)/control_room.json",            agentController.AgentControlRoomHandler),
    (r"/agents/(\d+)/supervise.json",               superviseController.AgentSuperviseHandler),
    (r"/teams/(\d+)/agents/save.json",              agentController.TeamAgentsSaveHandler),
    (r"/teams/(\d+)/agents/([^/]+).json",           agentController.AgentDetailHandler),

    # Room (运行时)
    (r"/rooms/list.json",                           roomController.RoomListHandler),
    (r"/rooms/last_messages.json",                  roomController.RoomLastMessagesHandler),
    (r"/rooms/(\d+)/messages/list.json",            roomController.RoomMessagesHandler),
    (r"/rooms/(\d+)/messages/send.json",            roomController.RoomMessagesHandler),
    (r"/rooms/(\d+)/read.json",                      roomController.RoomReadHandler),
    (r"/rooms/(\d+)/messages/(\d+)/escalate_to_immediate.json", roomController.EscalateMessageToImmediateHandler),

    # WebSocket
    (r"/ws/events.json",                            wsController.EventsWsHandler),

    # Team (配置管理)
    (r"/teams/list.json",                           teamController.TeamListHandler),
    (r"/teams/create.json",                         teamController.TeamCreateHandler),
    (r"/teams/(\d+).json",                          teamController.TeamDetailHandler),
    (r"/teams/(\d+)/tasks.json",                    agentController.TeamTasksHandler),
    (r"/teams/(\d+)/export_preset.json",            teamController.TeamPresetExportHandler),
    (r"/teams/(\d+)/modify.json",                   teamController.TeamModifyHandler),
    (r"/teams/(\d+)/delete.json",                   teamController.TeamDeleteHandler),
    (r"/teams/(\d+)/set_enabled.json",              teamController.TeamSetEnabledHandler),
    (r"/teams/(\d+)/clear_data.json",               teamController.TeamClearDataHandler),

    # Team Rooms (配置管理)
    (r"/teams/(\d+)/rooms/list.json",               roomController.TeamRoomsHandler),
    (r"/teams/(\d+)/rooms/create.json",             roomController.TeamRoomCreateHandler),
    (r"/teams/(\d+)/rooms/(\d+).json",              roomController.TeamRoomDetailHandler),
    (r"/teams/(\d+)/rooms/(\d+)/wait_idle.json",     roomController.TeamRoomWaitIdleHandler),
    (r"/teams/(\d+)/rooms/(\d+)/modify.json",       roomController.TeamRoomModifyHandler),
    (r"/teams/(\d+)/rooms/(\d+)/pin.json",          roomController.TeamRoomPinHandler),
    (r"/teams/(\d+)/rooms/(\d+)/pin/move.json",     roomController.TeamRoomMovePinHandler),
    (r"/teams/(\d+)/rooms/(\d+)/delete.json",       roomController.TeamRoomDeleteHandler),
    (r"/teams/(\d+)/rooms/(\d+)/agents/list.json",  roomController.TeamRoomAgentsHandler),
    (r"/teams/(\d+)/rooms/(\d+)/agents/modify.json",roomController.TeamRoomAgentsModifyHandler),

    # Team Resources（资源管理，#434）
    (r"/teams/(\d+)/resources/list.json",           resourceController.TeamResourceListHandler),
    (r"/teams/(\d+)/resources/upload.json",         resourceController.TeamResourceUploadHandler),
    (r"/teams/(\d+)/resources/(\d+).json",          resourceController.TeamResourceDetailHandler),
    (r"/teams/(\d+)/resources/(\d+)/content",       resourceController.TeamResourceContentHandler),
    (r"/teams/(\d+)/resources/(\d+)/delete.json",   resourceController.TeamResourceDeleteHandler),

    # Dept Tree
    (r"/teams/(\d+)/dept_tree.json",                deptController.DeptTreeDetailHandler),
    (r"/teams/(\d+)/dept_tree/update.json",         deptController.DeptTreeUpdateHandler),

    # Stats（只读统计，#480）
    (r"/stats/token-usage.json",                     statsController.TokenUsageStatsHandler),

    # Activities
    (r"/activities.json",                            activityController.ActivitiesHandler),
    (r"/agents/(\d+)/activities.json",               activityController.AgentActivitiesHandler),
    (r"/teams/(\d+)/activities.json",                activityController.TeamActivitiesHandler),

    # 前端静态文件（必须放最后，SPA fallback）
    (r"/(.*)", _SPAHandler, {"path": _FRONTEND_DIST, "default_filename": "index.html"}),

], **tornado_settings)  # type: ignore [arg-type]
