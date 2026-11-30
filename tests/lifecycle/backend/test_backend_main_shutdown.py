import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

import backend_main


class TestDetectRunEnv:
    @pytest.fixture(autouse=True)
    def _not_desktop_mode(self, monkeypatch):
        """把 `appPaths.IS_DESKTOP_MODE` 显式钉成 False，**不依赖宿主环境变量**。

        该常量在 `appPaths.py` 里是 **import 时**由 `TOGOSPACE_DESKTOP == "1"` 求值一次的，
        而 `_detect_run_env()` 又**最先**判它。因此只要跑测试的 shell 带了
        `TOGOSPACE_DESKTOP=1`（例如从桌面 App 内启动的进程），下面 4 条会**稳定全红**
        （返回 "desktop"），且与并行无关——那是环境依赖，不是 flaky。
        显式钉住后，用例只测 `TOGOSPACE_RUN_ENV` / `sys.frozen` 这两条它真正关心的分支。
        """
        monkeypatch.setattr(backend_main.appPaths, "IS_DESKTOP_MODE", False)

    def test_source_by_default(self, monkeypatch):
        """没设任何环境变量时，运行环境默认按"源码方式"识别。"""
        monkeypatch.delenv("TOGOSPACE_RUN_ENV", raising=False)
        assert backend_main._detect_run_env() == "source"

    def test_docker_when_env_var_set(self, monkeypatch):
        """设了 TOGOSPACE_RUN_ENV=docker 时，运行环境识别为 docker。"""
        monkeypatch.setenv("TOGOSPACE_RUN_ENV", "docker")
        assert backend_main._detect_run_env() == "docker"

    def test_mac_app_when_frozen(self, monkeypatch):
        """打包后的程序（sys.frozen=True）且没设环境变量时，运行环境识别为 mac 应用。"""
        monkeypatch.delenv("TOGOSPACE_RUN_ENV", raising=False)
        monkeypatch.setattr(backend_main.sys, "frozen", True, raising=False)
        assert backend_main._detect_run_env() == "mac_app"

    def test_docker_priority_over_frozen(self, monkeypatch):
        """环境变量和打包标记同时存在时，环境变量优先——识别为 docker 而不是 mac 应用。"""
        monkeypatch.setenv("TOGOSPACE_RUN_ENV", "docker")
        monkeypatch.setattr(backend_main.sys, "frozen", True, raising=False)
        assert backend_main._detect_run_env() == "docker"


def test_request_shutdown_noop_when_main_loop_not_initialized(monkeypatch):
    """主循环还没初始化时请求停机，什么都不做也不报错（保证启动早期调它不会崩）。"""
    monkeypatch.setattr(backend_main, "_main_loop", None)
    monkeypatch.setattr(backend_main, "_shutdown_event", None)

    backend_main.request_shutdown()


def test_request_shutdown_uses_threadsafe_signal_when_loop_is_running(monkeypatch):
    """事件循环正在运行时，停机请求要走线程安全的 call_soon_threadsafe 去置位，而不是直接调 set。"""
    fake_loop = MagicMock()
    fake_loop.is_running.return_value = True
    fake_event = MagicMock()

    monkeypatch.setattr(backend_main, "_main_loop", fake_loop)
    monkeypatch.setattr(backend_main, "_shutdown_event", fake_event)

    backend_main.request_shutdown()

    fake_loop.call_soon_threadsafe.assert_called_once_with(fake_event.set)
    fake_event.set.assert_not_called()


def test_request_shutdown_sets_event_directly_when_loop_not_running(monkeypatch):
    """事件循环没在运行时，直接置位停机事件即可（此时没有线程安全问题）。"""
    fake_loop = MagicMock()
    fake_loop.is_running.return_value = False
    fake_event = MagicMock()

    monkeypatch.setattr(backend_main, "_main_loop", fake_loop)
    monkeypatch.setattr(backend_main, "_shutdown_event", fake_event)

    backend_main.request_shutdown()

    fake_event.set.assert_called_once_with()
    fake_loop.call_soon_threadsafe.assert_not_called()


@pytest.mark.asyncio
async def test_main_waits_for_shutdown_event_and_runs_cleanup(monkeypatch):
    """完整跑一遍启动与停机：服务按固定顺序启动并监听端口，收到停机请求后按相反顺序清理并移除 pid 文件。"""
    fake_setting = SimpleNamespace(
        bind_host="127.0.0.1",
        bind_port=8080,
        db_path="/tmp/test.db",
        workspace_root="/tmp/workspace",
        demo_mode=SimpleNamespace(read_only=False),
        auth=SimpleNamespace(enabled=True),  # #277：main 新增读 auth.enabled（告警判据）
    )
    fake_app_config = SimpleNamespace(setting=fake_setting)

    fake_server = MagicMock()

    startup_calls: list[str] = []
    cleanup_calls: list[str] = []

    async def _record_startup(name: str) -> None:
        startup_calls.append(name)

    async def _record_shutdown(name: str) -> None:
        cleanup_calls.append(name)

    monkeypatch.setattr(backend_main, "_setup_logger", lambda: None)
    monkeypatch.setattr(backend_main, "_remove_pid", lambda: cleanup_calls.append("remove_pid"))
    monkeypatch.setattr(backend_main.llmApiUtil, "init", lambda: None)
    monkeypatch.setattr(backend_main.configUtil, "load", lambda config_dir=None: fake_app_config)
    monkeypatch.setattr(backend_main.configUtil, "get_app_config", lambda: fake_app_config)
    monkeypatch.setattr(backend_main.configUtil, "is_initialized", lambda: True)
    monkeypatch.setattr(backend_main.gtTeamManager, "get_all_teams", AsyncMock(return_value=[]))
    monkeypatch.setattr(
        backend_main.tornado.httpserver,
        "HTTPServer",
        MagicMock(return_value=fake_server),
    )

    migrate_calls: list[tuple[str, dict]] = []

    def _fake_migrate_database(db_path: str, **kwargs) -> None:
        migrate_calls.append((db_path, kwargs))
        startup_calls.append("migrateDatabase")

    monkeypatch.setattr(backend_main, "has_pending_migrations", lambda _path: False)
    monkeypatch.setattr(backend_main, "migrate_database", _fake_migrate_database)

    async def _message_bus_startup():
        await _record_startup("messageBus")

    async def _llm_service_startup():
        await _record_startup("llmService")

    async def _func_tool_service_startup():
        await _record_startup("funcToolService")

    async def _orm_service_startup(_db_path: str, **_kwargs):
        await _record_startup("ormService")

    async def _persistence_service_startup():
        await _record_startup("persistenceService")

    async def _agent_service_startup():
        await _record_startup("agentService")

    async def _room_service_startup():
        await _record_startup("roomService")

    async def _scheduler_service_startup():
        await _record_startup("schedulerService")

    async def _preset_service_startup():
        await _record_startup("presetService")

    async def _agent_service_shutdown():
        await _record_shutdown("agentService")

    async def _persistence_service_shutdown():
        await _record_shutdown("persistenceService")

    async def _orm_service_shutdown():
        await _record_shutdown("ormService")

    async def _message_bus_shutdown():
        await _record_shutdown("messageBus")

    monkeypatch.setattr(backend_main.messageBus, "startup", _message_bus_startup)
    monkeypatch.setattr(backend_main.llmService, "startup", _llm_service_startup)
    monkeypatch.setattr(backend_main.funcToolService, "startup", _func_tool_service_startup)
    monkeypatch.setattr(backend_main.ormService, "startup", _orm_service_startup)
    monkeypatch.setattr(backend_main.persistenceService, "startup", _persistence_service_startup)
    monkeypatch.setattr(backend_main.agentService, "startup", _agent_service_startup)
    monkeypatch.setattr(backend_main.roomService, "startup", _room_service_startup)
    monkeypatch.setattr(backend_main.schedulerService, "startup", _scheduler_service_startup)
    monkeypatch.setattr(backend_main.presetService, "startup", _preset_service_startup)
    monkeypatch.setattr(backend_main.presetService, "import_from_app_config", AsyncMock())
    monkeypatch.setattr(backend_main.teamService, "restore_team", AsyncMock())
    monkeypatch.setattr(backend_main.schedulerService, "start_schedule", AsyncMock())
    monkeypatch.setattr(backend_main.skillService, "startup", lambda: None)
    monkeypatch.setattr(backend_main.skillService, "shutdown", lambda: None)

    monkeypatch.setattr(backend_main.schedulerService, "shutdown", lambda: cleanup_calls.append("schedulerService"))
    monkeypatch.setattr(backend_main.agentService, "shutdown", _agent_service_shutdown)
    monkeypatch.setattr(backend_main.persistenceService, "shutdown", _persistence_service_shutdown)
    monkeypatch.setattr(backend_main.ormService, "shutdown", _orm_service_shutdown)
    monkeypatch.setattr(backend_main.funcToolService, "shutdown", lambda: cleanup_calls.append("funcToolService"))
    monkeypatch.setattr(backend_main.roomService, "shutdown", lambda: cleanup_calls.append("roomService"))
    monkeypatch.setattr(backend_main.llmService, "shutdown", lambda: cleanup_calls.append("llmService"))
    monkeypatch.setattr(backend_main.messageBus, "shutdown", _message_bus_shutdown)

    task = asyncio.create_task(backend_main.main(config_dir="/tmp/config", port=9090))
    await asyncio.sleep(0)
    backend_main.request_shutdown()
    await task

    fake_server.listen.assert_called_once_with(9090, "127.0.0.1")
    fake_server.stop.assert_called_once_with()
    assert migrate_calls == [
        ("/tmp/test.db", {"workspace_root": "/tmp/workspace", "verbose": True}),
    ]
    assert startup_calls == [
        "migrateDatabase",
        "messageBus",
        "llmService",
        "funcToolService",
        "ormService",
        "persistenceService",
        "agentService",
        "roomService",
        "schedulerService",
        "presetService",
    ]
    assert cleanup_calls == [
        "schedulerService",
        "agentService",
        "persistenceService",
        "ormService",
        "funcToolService",
        "roomService",
        "llmService",
        "messageBus",
        "remove_pid",
    ]
    assert backend_main._main_loop is None
    assert backend_main._shutdown_event is None


@pytest.mark.asyncio
async def test_main_restores_team_and_blocks_schedule_in_demo_readonly(monkeypatch):
    """演示只读模式下：启动时恢复已有团队，并在调度闸门处直接 stop_schedule("演示模式已冻结数据") 阻止定时任务（全程不调 start_schedule）；停机只做常规 shutdown()。"""
    fake_setting = SimpleNamespace(
        bind_host="127.0.0.1",
        bind_port=8080,
        db_path="/tmp/test.db",
        workspace_root="/tmp/workspace",
        demo_mode=SimpleNamespace(read_only=True),
        auth=SimpleNamespace(enabled=True),  # #277：main 新增读 auth.enabled（告警判据）
    )
    fake_app_config = SimpleNamespace(setting=fake_setting)

    fake_server = MagicMock()
    startup_calls: list[str] = []
    cleanup_calls: list[str] = []

    async def _record_startup(name: str) -> None:
        startup_calls.append(name)

    async def _record_shutdown(name: str) -> None:
        cleanup_calls.append(name)

    monkeypatch.setattr(backend_main, "_setup_logger", lambda: None)
    monkeypatch.setattr(backend_main, "_remove_pid", lambda: cleanup_calls.append("remove_pid"))
    monkeypatch.setattr(backend_main.llmApiUtil, "init", lambda: None)
    monkeypatch.setattr(backend_main.configUtil, "load", lambda config_dir=None: fake_app_config)
    monkeypatch.setattr(backend_main.configUtil, "get_app_config", lambda: fake_app_config)
    monkeypatch.setattr(backend_main.gtTeamManager, "get_all_teams", AsyncMock(return_value=[SimpleNamespace(id=1)]))
    monkeypatch.setattr(
        backend_main.tornado.httpserver,
        "HTTPServer",
        MagicMock(return_value=fake_server),
    )
    monkeypatch.setattr(backend_main, "has_pending_migrations", lambda _path: False)
    monkeypatch.setattr(backend_main, "migrate_database", MagicMock())

    async def _message_bus_startup():
        await _record_startup("messageBus")

    async def _llm_service_startup():
        await _record_startup("llmService")

    async def _func_tool_service_startup():
        await _record_startup("funcToolService")

    async def _orm_service_startup(_db_path: str, **_kwargs):
        await _record_startup("ormService")

    async def _persistence_service_startup():
        await _record_startup("persistenceService")

    async def _agent_service_startup():
        await _record_startup("agentService")

    async def _room_service_startup():
        await _record_startup("roomService")

    async def _scheduler_service_startup():
        await _record_startup("schedulerService")

    async def _preset_service_startup():
        await _record_startup("presetService")

    async def _agent_service_shutdown():
        await _record_shutdown("agentService")

    async def _persistence_service_shutdown():
        await _record_shutdown("persistenceService")

    async def _orm_service_shutdown():
        await _record_shutdown("ormService")

    async def _message_bus_shutdown():
        await _record_shutdown("messageBus")

    restore_team = AsyncMock()
    start_schedule = AsyncMock()
    stop_schedule = MagicMock(side_effect=lambda reason="": cleanup_calls.append(f"stop_schedule:{reason}"))

    monkeypatch.setattr(backend_main.messageBus, "startup", _message_bus_startup)
    monkeypatch.setattr(backend_main.llmService, "startup", _llm_service_startup)
    monkeypatch.setattr(backend_main.funcToolService, "startup", _func_tool_service_startup)
    monkeypatch.setattr(backend_main.ormService, "startup", _orm_service_startup)
    monkeypatch.setattr(backend_main.persistenceService, "startup", _persistence_service_startup)
    monkeypatch.setattr(backend_main.agentService, "startup", _agent_service_startup)
    monkeypatch.setattr(backend_main.roomService, "startup", _room_service_startup)
    monkeypatch.setattr(backend_main.schedulerService, "startup", _scheduler_service_startup)
    monkeypatch.setattr(backend_main.presetService, "startup", _preset_service_startup)
    monkeypatch.setattr(backend_main.presetService, "import_from_app_config", AsyncMock())
    monkeypatch.setattr(backend_main.teamService, "restore_team", restore_team)
    monkeypatch.setattr(backend_main.schedulerService, "start_schedule", start_schedule)
    monkeypatch.setattr(backend_main.schedulerService, "stop_schedule", stop_schedule)
    monkeypatch.setattr(backend_main.skillService, "startup", lambda: None)
    monkeypatch.setattr(backend_main.skillService, "shutdown", lambda: None)

    monkeypatch.setattr(backend_main.schedulerService, "shutdown", lambda: cleanup_calls.append("schedulerService"))
    monkeypatch.setattr(backend_main.agentService, "shutdown", _agent_service_shutdown)
    monkeypatch.setattr(backend_main.persistenceService, "shutdown", _persistence_service_shutdown)
    monkeypatch.setattr(backend_main.ormService, "shutdown", _orm_service_shutdown)
    monkeypatch.setattr(backend_main.funcToolService, "shutdown", lambda: cleanup_calls.append("funcToolService"))
    monkeypatch.setattr(backend_main.roomService, "shutdown", lambda: cleanup_calls.append("roomService"))
    monkeypatch.setattr(backend_main.llmService, "shutdown", lambda: cleanup_calls.append("llmService"))
    monkeypatch.setattr(backend_main.messageBus, "shutdown", _message_bus_shutdown)

    task = asyncio.create_task(backend_main.main(config_dir="/tmp/config", port=9090))
    await asyncio.sleep(0)
    backend_main.request_shutdown()
    await task

    restore_team.assert_awaited_once_with(
        1,
        workspace_root="/tmp/workspace",
        running_task_error_message="task interrupted by process restart",
    )
    start_schedule.assert_not_awaited()
    stop_schedule.assert_called_once_with("演示模式已冻结数据")
    fake_server.listen.assert_called_once_with(9090, "127.0.0.1")
    assert startup_calls == [
        "messageBus",
        "llmService",
        "funcToolService",
        "ormService",
        "persistenceService",
        "agentService",
        "roomService",
        "schedulerService",
        "presetService",
    ]
