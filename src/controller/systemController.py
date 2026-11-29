import logging
import os

from controller.baseController import BaseHandler
from constants import ScheduleState
from service import ormService, schedulerService, updateService
from util import configUtil, frontendLog
from version import __version__

logger = logging.getLogger(__name__)


class SystemStatusHandler(BaseHandler):
    """GET /system/status.json — 返回系统运行状态（含初始化状态）。"""

    async def get(self):
        initialized = configUtil.is_initialized()
        schedule_state = schedulerService.get_schedule_state()
        not_running_reason = schedulerService.get_schedule_not_running_reason()
        setting = configUtil.get_app_config().setting
        demo_mode = setting.demo_mode

        response = {
            "initialized": initialized,
            "auth_enabled": setting.auth.enabled,
            "schedule_state": schedule_state,
            "not_running_reason": not_running_reason,
            "language": configUtil.get_language(),
            "demo_mode": demo_mode.enabled,
            "freeze_data": demo_mode.read_only,
            "read_only": demo_mode.read_only,
            "hide_sensitive_info": demo_mode.hide_sensitive,
            "development_mode": setting.development_mode,
            # 前端日志桥开关（#197）：前端据此决定是否往 ws 发 console 日志。
            # 权威判定在**后端**（写入时再读一次环境变量），这里只是让前端少发无用流量。
            "frontend_debug": frontendLog.frontend_debug_enabled(),
            "version": __version__,
            "auto_check_update": setting.auto_check_update,
            "light_theme": setting.light_theme,
            "dark_theme": setting.dark_theme,
        }
        if initialized:
            response["default_llm_server"] = setting.default_models.primary
        else:
            response["message"] = "当前未配置大模型服务"

        self.return_json(response)


class SystemScheduleResumeHandler(BaseHandler):
    """POST /system/schedule/resume.json — 尝试恢复调度。"""

    async def post(self):
        await schedulerService.start_schedule()
        schedule_state = schedulerService.get_schedule_state()
        not_running_reason = schedulerService.get_schedule_not_running_reason()
        if schedule_state != ScheduleState.RUNNING:
            self.return_with_error(
                error_code="schedule_not_running",
                error_desc=not_running_reason or "调度未恢复",
            )
        self.return_success(
            schedule_state=schedule_state,
            not_running_reason=not_running_reason,
        )


class SystemDatabaseBackupHandler(BaseHandler):
    """POST /system/database/backup.json — 备份当前数据库文件。"""

    async def post(self):
        backup_path = ormService.backup_database()
        self.return_success(
            backup_path=backup_path,
            backup_file_name=os.path.basename(backup_path),
        )


class CheckUpdateHandler(BaseHandler):
    """GET /system/check_update.json — 检查 GitHub 最新版本。"""

    async def get(self):
        force = self.get_argument("force", "false").lower() == "true"
        result = await updateService.check_for_update(force=force)
        self.return_json(result)


class UpdateConfigHandler(BaseHandler):
    """POST /system/update_config.json — 修改自动检查更新、主题等系统设置。"""

    async def post(self):
        import json
        body = json.loads(self.request.body)
        auto_check = body.get("auto_check_update")
        light_theme = body.get("light_theme")
        dark_theme = body.get("dark_theme")

        def _apply(s) -> None:
            if auto_check is not None:
                s.auto_check_update = bool(auto_check)
            if isinstance(light_theme, str) and light_theme.strip():
                s.light_theme = light_theme.strip()
            if isinstance(dark_theme, str) and dark_theme.strip():
                s.dark_theme = dark_theme.strip()

        if auto_check is not None or light_theme is not None or dark_theme is not None:
            configUtil.update_setting(_apply)
        setting = configUtil.get_app_config().setting
        self.return_success(
            auto_check_update=setting.auto_check_update,
            light_theme=setting.light_theme,
            dark_theme=setting.dark_theme,
        )
