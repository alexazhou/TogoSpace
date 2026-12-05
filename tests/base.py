"""所有测试用例的基类，负责统一初始化和清理所有 service 的全局状态。"""
import asyncio
import contextlib
import hashlib
import inspect
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest.mock as mock
import urllib.parse
import urllib.request

import db as db_tool
import service.messageBus as messageBus
import service.roomService as roomService
import service.agentService as agentService
import service.funcToolService as funcToolService
import service.schedulerService as scheduler
import service.persistenceService as persistenceService
import service.ormService as ormService
import service.llmService as llmService
import service.skillService as skillService
import service.presetService as presetService
import service.teamService as teamService
import service.roleTemplateService as roleTemplateService
import service.resourceService as resourceService
from dal.db import gtAgentManager, gtTeamManager, gtRoomManager, gtRoleTemplateManager
from model.dbModel.gtAgent import GtAgent
from model.dbModel.gtRoom import GtRoom
from model.dbModel.gtRoomMessage import GtRoomMessage
from util.configUtil.configTypes import AgentPreset
from util import configUtil
from util.llmApiUtil import OpenAIMessage, OpenAIToolCall
from mock_llm_server import (
    MockLLMServer,
    MOCK_LLM_HOST,
    get_mock_llm_api_url,
    get_mock_llm_anthropic_url,
)
from go_mock import GoMockServer, get_go_mock_url
from constants import OpenaiApiRole, EmployStatus, RoomType, SpecialAgent

_SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "../src"))
#: go 驱动的共享剧本目录（`#446` 原型：api / integration 用例共用一份 `api` 剧本）
_MOCK_SCRIPTS_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "mock_scripts"))

_BACKEND_READY_TIMEOUT = 20
_BASE_BACKEND_PORT = 18080
_BASE_MOCK_LLM_PORT = 19876

# 禁止系统代理（如 Surge）拦截本地回环流量，防止旧连接复用导致健康检查和 LLM 调用挂起。
os.environ.setdefault("NO_PROXY", "127.0.0.1,localhost")
os.environ.setdefault("no_proxy", "127.0.0.1,localhost")


def _cancel_all_tasks(loop: asyncio.AbstractEventLoop) -> None:
    """取消事件循环上的所有待处理 task（与 asyncio.run 的清理逻辑一致）。"""
    tasks = [t for t in asyncio.all_tasks(loop) if not t.done()]
    if not tasks:
        return
    for task in tasks:
        task.cancel()
    loop.run_until_complete(asyncio.gather(*tasks, return_exceptions=True))


def _get_worker_offset() -> int:
    worker_id = os.environ.get("PYTEST_XDIST_WORKER")
    if worker_id and worker_id.startswith("gw"):
        try:
            return int(worker_id[2:])
        except ValueError:
            return 0
    return 0


def _get_backend_port() -> int:
    return _BASE_BACKEND_PORT + _get_worker_offset()


def _get_mock_llm_port() -> int:
    return _BASE_MOCK_LLM_PORT + _get_worker_offset()


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _make_isolated_config_dir(source_dir: str, class_key: str) -> str:
    """把 ``source_dir`` 复制到 per-worker 临时目录，返回临时目录路径。

    为什么必须复制而不是原地用：会写配置的接口（`POST /config/llm.json`、
    `/config/quick_init.json`、`/system/update_config.json` 等）走的是
    `configUtil.update_setting()` → `_save_setting_to_file()` 真实写盘链路，
    没有「只改内存」的模式。原地写会改到受版本控制的 tracked 文件，teardown 没执行
    （Ctrl-C / kill / 用例失败提前退出）就永久留下脏文件。

    必须连同 ``role_templates/`` 与 ``teams/`` 一起复制：`ServiceTestCase._load_config`
    会把同一个 config 目录**同时**当作 preset 目录传给 `configUtil.load(preset_dir=...)`，
    只复制 `setting.json` 会让 role_templates / teams 加载为空。

    目录名带 worker 标识与类标识，避免 xdist 并行时不同 worker 撞同一目录。
    """
    worker = os.environ.get("PYTEST_XDIST_WORKER", "main")
    class_hash = hashlib.md5(class_key.encode("utf-8")).hexdigest()[:10]
    parent = os.path.join(tempfile.gettempdir(), f"togospace-test-config-{worker}")
    os.makedirs(parent, exist_ok=True)
    return tempfile.mkdtemp(prefix=f"{class_hash}-", dir=parent)


def _no_proxy_urlopen(request: urllib.request.Request, timeout: float):
    """不使用系统代理打开 URL，避免 Surge 等代理工具干扰本地 HTTP 健康检查。"""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return opener.open(request, timeout=timeout)


def _assert_port_ready(
    url: str,
    service_name: str,
    timeout: float = 1.0,
    method: str = "GET",
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> None:
    """就绪定义：请求 HTTP URL 且返回 200。"""
    try:
        request = urllib.request.Request(
            url,
            data=data,
            headers=headers or {},
            method=method,
        )
        with _no_proxy_urlopen(request, timeout=timeout) as resp:
            if resp.status != 200:
                raise RuntimeError(
                    f"{service_name} 健康检查失败：{method} {url} => {resp.status}"
                )
    except Exception as exc:
        raise RuntimeError(
            f"{service_name} 健康检查失败：{method} {url} => {exc}"
        ) from exc


def _assert_tcp_ready(host: str, port: int, service_name: str, timeout: float = 1.0) -> None:
    deadline = time.time() + timeout
    last_exc: Exception | None = None
    while time.time() < deadline:
        try:
            with socket.create_connection((host, port), timeout=0.3):
                return
        except Exception as exc:
            last_exc = exc
            time.sleep(0.05)
    raise RuntimeError(f"{service_name} TCP 健康检查失败：{host}:{port} => {last_exc or 'timeout'}")


def _wait_port_released(host: str, port: int, timeout: float = 3.0) -> None:
    """等待端口释放（用于 teardown 后确保端口可用）。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                s.bind((host, port))
                # 绑定成功说明端口已释放
                return
        except OSError:
            time.sleep(0.1)
    # 超时不报错，让下一个测试自己处理


class ServiceTestCase:
    """基础测试类：统一管理测试类级别的初始化与清理。

    类级生命周期由 setup_class / teardown_class 管理。
    子类按需在 async_setup_class / async_teardown_class 中初始化 service。

    后端子进程支持：
        requires_backend = True   — 在整个测试类前后自动启动/停止后端子进程
        requires_mock_llm = True  — 同时自动启动/停止 Mock LLM 服务（驱动见 mock_llm_driver）

    配置目录选择：
        use_custom_config = True  — 使用测试类自己的 config/ 目录
        use_custom_config = False — 使用 tests/config/ 默认配置目录

    启动完成后可通过 self.backend_base_url / self.backend_port 访问服务地址。
    """

    requires_backend: bool = False
    requires_mock_llm: bool = False
    use_custom_config: bool = False

    # mock LLM 驱动：
    # - "go"（默认）：子进程 llm_mock_server（Go），响应由受版本控制的声明式剧本 YAML 表达；
    #   启动时会断言端口 owner 就是本次拉起的 Go 进程。
    # - "python"：进程内 Tornado mock（tests/mock_llm_server.py），响应由测试代码
    #   `set_mock_response()` 逐条入队。**仅为 #446 原型保留对照用**，目标形态下删除。
    mock_llm_driver: str = "go"
    mock_llm_mock_dir: str = _MOCK_SCRIPTS_DIR  # go 驱动：含 server.yaml 与 scripts/ 的目录
    mock_llm_script_id: str = "api"  # go 驱动：本测试类使用的剧本 id（决定响应 URL）

    backend_port: int = None
    backend_base_url: str = None
    _backend_proc: subprocess.Popen = None
    _backend_config_dir: str = None
    _source_config_dir: str = None
    _isolated_config_dir: str = None

    #: 后端子进程要用的 `STORAGE_ROOT`（资源 / 日志 / 工作区的根）。
    #: **为空 ⇒ 本基座建一个临时根并负责删除**；子类显式赋值则不覆盖、也不删（归子类自己清理），
    #: 例：`tests/api/test_ws_frontend_log` 要按它推算 `logs/backend/frontend/frontend.log` 的盘上路径。
    _storage_root: str = ""
    #: 该临时根是否由本基座创建 —— 只删自己建的（`mkdtemp` 不会自动删）。
    _owns_storage_root: bool = False

    mock_llm_server = None  # MockLLMServer（python 驱动）| GoMockServer（go 驱动）

    @classmethod
    def _get_test_db_path(cls) -> str:
        worker_id = os.environ.get("PYTEST_XDIST_WORKER")
        class_key = f"{cls.__module__}.{cls.__name__}"
        class_hash = hashlib.md5(class_key.encode("utf-8")).hexdigest()[:10]
        if worker_id:
            return f"/tmp/teamagent_tests_{worker_id}_{class_hash}.db"
        return f"/tmp/teamagent_tests_{class_hash}.db"

    @property
    def test_db_path(self) -> str:
        return self._get_test_db_path()

    # ------------------------------------------------------------------
    # LLM Patching (In-Process Mocking)
    # ------------------------------------------------------------------

    @contextlib.contextmanager
    def patch_infer(self, responses: list[dict] = None, handler=None):
        """统一封装对 llmService.infer / infer_stream 的 Mock 注入。

        同时 patch infer 和 infer_stream：compact / agentTurnRunner 都调用
        infer_stream，视觉兜底仍调用 infer；三者共享同一个 mock 队列。
        
        用法 (简化字典):
            with self.patch_infer(responses=[{"content": "你好"}]):
                await ...

        用法 (工具调用):
            with self.patch_infer(responses=[{
                "tool_calls": [{"name": "send_chat_msg", "arguments": {"msg": "hi"}}]
            }]):
                await ...
        """
        target = "service.agentService.core.llmService.infer"
        target_stream = "service.agentService.core.llmService.infer_stream"

        async def _to_infer_result(value):
            if isinstance(value, llmService.InferResult):
                return value
            return llmService.InferResult.success(value)

        if responses is not None:
            # 将简化字典序列转换为 Mock 对象序列
            mock_responses = [llmService.InferResult.success(self.normalize_to_mock(r)) for r in responses]
            m = mock.AsyncMock(side_effect=mock_responses)
            with mock.patch(target, m), mock.patch(target_stream, m) as p:
                yield p
        elif handler is not None:
            async def _wrapped_handler(*args, **kwargs):
                kwargs.pop("on_progress", None)
                kwargs.pop("on_status_event", None)
                try:
                    value = await handler(*args, **kwargs)
                except Exception as e:
                    return llmService.InferResult.failure(e)
                return await _to_infer_result(value)

            with mock.patch(target, side_effect=_wrapped_handler), \
                 mock.patch(target_stream, side_effect=_wrapped_handler) as p:
                yield p
        else:
            default = mock.AsyncMock(return_value=llmService.InferResult.success(self.normalize_to_mock({"content": "ok"})))
            with mock.patch(target, default), mock.patch(target_stream, default) as p:
                yield p

    def normalize_to_mock(self, data: dict):
        """将简化格式的响应字典转换为完整的 Mock 响应对象。"""
        if isinstance(data, (mock.MagicMock, mock.AsyncMock)):
            return data

        content = data.get("content")
        tool_calls_raw = data.get("tool_calls", [])
        tool_calls = []

        for tc in tool_calls_raw:
            args = tc.get("arguments", {})
            if isinstance(args, dict):
                args = json.dumps(args, ensure_ascii=False)
            tool_calls.append(OpenAIToolCall(
                id=tc.get("id", f"call_{int(time.time() * 1000)}"),
                function={"name": tc["name"], "arguments": args}
            ))

        msg = OpenAIMessage(
            role=OpenaiApiRole.ASSISTANT,
            content=content,
            tool_calls=tool_calls if tool_calls else None
        )

        # 模拟结构: resp.choices[0].message, resp.usage
        mock_resp = mock.MagicMock()
        mock_choice = mock.MagicMock()
        mock_choice.message = msg
        mock_resp.choices = [mock_choice]
        mock_resp.usage = None
        return mock_resp

    # ------------------------------------------------------------------
    # 类级别生命周期
    # ------------------------------------------------------------------

    _class_loop: asyncio.AbstractEventLoop = None

    @classmethod
    def setup_class(cls):
        # 创建类级别事件循环，确保 setup 与 teardown 共用同一个 loop，
        # 避免 TSP 等驱动的 asyncio 资源跨循环后无法正常关闭。
        cls._class_loop = asyncio.new_event_loop()
        try:
            cls._load_config()
            cls.cleanup_sqlite_files()
            cls.prepare_sqlite_schema()
            if cls.requires_mock_llm:
                cls._start_mock_llm()
            if cls.requires_backend:
                cls._start_backend()
            cls._run_on_class_loop(cls.async_setup_class())
        except Exception:
            # 兜底重置进程内 service 全局：async_setup_class 半途失败时也可能已启动了部分服务。
            with contextlib.suppress(Exception):
                cls._run_on_class_loop(cls._reset_in_process_services())
            cls._safe_cleanup_external_dependencies()
            cls._close_class_loop()
            raise

    @classmethod
    def teardown_class(cls):
        # 先执行子类清理，再关闭外部依赖，保证清理阶段仍可访问服务。
        teardown_error: Exception | None = None
        try:
            cls._run_on_class_loop(cls.async_teardown_class())
        except Exception as exc:
            teardown_error = exc
        finally:
            # 兜底重置进程内 service 全局：service 的清理此前完全依赖子类自觉 shutdown，
            # 漏一个（尤其 ormService）就会把状态污染给同 worker 的后续测试类。这里做一次
            # 防御性停机，把「漏 shutdown」从跨类静默污染降级为可自愈。
            with contextlib.suppress(Exception):
                cls._run_on_class_loop(cls._reset_in_process_services())
            if hasattr(cls, "_config_patcher"):
                cls._config_patcher.stop()
            cls._safe_cleanup_external_dependencies()
            cls._close_class_loop()
            # 自建自删：只删本基座建的临时根；子类自建的（`_owns_storage_root=False`）归子类清理。
            if cls._owns_storage_root and cls._storage_root:
                shutil.rmtree(cls._storage_root, ignore_errors=True)
                cls._storage_root = ""
                cls._owns_storage_root = False
        if teardown_error is not None:
            raise teardown_error

    @classmethod
    async def async_setup_class(cls):
        """子类可按需重写：类级别异步初始化。"""

    @classmethod
    async def async_teardown_class(cls):
        """子类可按需重写：类级别异步清理。"""

    # 停机顺序参照 backend_main 的 shutdown 顺序：先停上层再停底层，保证依赖关系正确。
    _IN_PROCESS_SHUTDOWN_ORDER = (
        "scheduler",
        "agentService",
        "persistenceService",
        "ormService",
        "funcToolService",
        "skillService",
        "resourceService",
        "roomService",
        "llmService",
        "messageBus",
        "presetService",
        "teamService",
        "roleTemplateService",
    )

    @classmethod
    async def _reset_in_process_services(cls):
        """防御性停机：把进程内 service 的全局状态复位到 Stopped。

        service 的全局状态在同一 worker 内是共享的，只要某个测试类漏了 shutdown，后续
        测试类的 startup 就会撞上 SERVICE_ALREADY_STARTED。这里按 backend_main 的顺序
        逐个 shutdown，并对每个服务单独吞掉异常，保证某个服务清理失败不会影响其余服务复位。
        """
        modules = {
            "scheduler": scheduler,
            "agentService": agentService,
            "persistenceService": persistenceService,
            "ormService": ormService,
            "funcToolService": funcToolService,
            "skillService": skillService,
            "resourceService": resourceService,
            "roomService": roomService,
            "llmService": llmService,
            "messageBus": messageBus,
            "presetService": presetService,
            "teamService": teamService,
            "roleTemplateService": roleTemplateService,
        }
        for name in cls._IN_PROCESS_SHUTDOWN_ORDER:
            try:
                result = modules[name].shutdown()
                if inspect.isawaitable(result):
                    await result
            except Exception:
                # 兜底清理不应掩盖真正的测试失败原因，逐个吞掉异常继续。
                continue

    @classmethod
    def _start_mock_llm(cls):
        if cls.mock_llm_driver == "go":
            cls._start_go_mock_llm()
            return
        if cls.mock_llm_driver != "python":
            raise RuntimeError(f"未知的 mock_llm_driver={cls.mock_llm_driver!r}")
        port = _get_mock_llm_port()
        _wait_port_released(MOCK_LLM_HOST, port)
        cls.mock_llm_server = MockLLMServer(port=port)
        cls.mock_llm_server.start()
        _assert_port_ready(
            get_mock_llm_api_url(port=port),
            "MockLLM",
            timeout=10.0,
            method="POST",
            data=b"{}",
            headers={"Content-Type": "application/json"},
        )

    @classmethod
    def _start_go_mock_llm(cls):
        """拉起 Go llm_mock_server 子进程，并禁止同进程内再起 Python mock。

        守卫是本驱动的取证手段之一：即使有人（或后续改动）回到 `requires_mock_llm`
        的 Python 分支，`MockLLMServer.start` 也会直接报错，而不是静默双重启动。
        """
        if not cls.mock_llm_mock_dir or not cls.mock_llm_script_id:
            raise RuntimeError(
                "go 驱动必须同时声明 mock_llm_mock_dir 与 mock_llm_script_id"
            )
        port = _get_mock_llm_port()
        _wait_port_released(MOCK_LLM_HOST, port)
        cls.mock_llm_server = GoMockServer(
            port=port,
            mock_dir=cls.mock_llm_mock_dir,
            script_id=cls.mock_llm_script_id,
        )
        cls.mock_llm_server.start()
        cls._python_mock_guard = mock.patch.object(
            MockLLMServer,
            "start",
            side_effect=AssertionError(
                "go 驱动模式下禁止启动 Python MockLLMServer（tests/mock_llm_server.py）"
            ),
        )
        cls._python_mock_guard.start()

    @classmethod
    def _stop_mock_llm(cls):
        guard = getattr(cls, "_python_mock_guard", None)
        if guard is not None:
            with contextlib.suppress(Exception):
                guard.stop()
            cls._python_mock_guard = None
        if cls.mock_llm_server is not None:
            cls.mock_llm_server.stop()
            cls.mock_llm_server = None

    @classmethod
    def set_mock_response(cls, response: dict, room: str | None = None) -> None:
        """设置 Mock LLM Server 的响应，推入队列。

        Args:
            response: 响应内容，支持：
                - 简化格式：{"tool_calls": [{"name": "xxx", "arguments": "..."}]}
                - 简化格式：{"content": "..."}
                - 完整格式：{"choices": [{"message": {...}}]}
            room: 目标房间名。给定时推入该房间**专属队列**，只有判定属于该房间的
                LLM 请求才会消费它（避免并行/多房间场景下响应被别的房间取走）；
                省略时推入**全局队列**（分流前语义）。⚠️ 给定 `room` 同时开启**房间隔离**：
                解析不出房间名的请求一律 500 `mock_room_unresolved`（不回落全局），
                用完必须 `clear_mock_room(room)` 反注册。
        """
        url = f"http://{MOCK_LLM_HOST}:{cls.mock_llm_server.port}/set_response"
        payload: dict = {"response": response}
        if room:
            payload["room"] = room
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with _no_proxy_urlopen(req, timeout=2) as resp:
            if resp.status != 200:
                raise RuntimeError(f"设置 Mock LLM 响应失败: {resp.status}")

    @classmethod
    def get_mock_response(cls, room: str | None = None) -> dict | None:
        """从 Mock LLM Server 响应队列获取下一个响应。

        Args:
            room: 目标房间名。给定时只从该房间专属队列取；省略时从全局队列取
                （与分流前一致）。

        Returns:
            响应字典，队列为空时返回 None
        """
        url = f"http://{MOCK_LLM_HOST}:{cls.mock_llm_server.port}/get_response"
        if room:
            url = f"{url}?room={urllib.parse.quote(room)}"
        req = urllib.request.Request(url, method="GET")
        with _no_proxy_urlopen(req, timeout=2) as resp:
            if resp.status != 200:
                raise RuntimeError(f"获取 Mock LLM 响应失败: {resp.status}")
            data = json.loads(resp.read().decode("utf-8"))
            return data.get("response")

    @classmethod
    def get_mock_room_queues(cls) -> dict:
        """读 Mock Server 的房间队列注册表（房间名 → 剩余条数）。"""
        url = f"http://{MOCK_LLM_HOST}:{cls.mock_llm_server.port}/room_queues"
        with _no_proxy_urlopen(urllib.request.Request(url, method="GET"), timeout=2) as resp:
            return json.loads(resp.read().decode("utf-8"))["rooms"]

    @classmethod
    def clear_mock_room(cls, room: str) -> None:
        """反注册该房间专属队列并清空（teardown 必调：注册表进程级，残留会污染后续用例）。"""
        url = f"http://{MOCK_LLM_HOST}:{cls.mock_llm_server.port}/room_queues?room={urllib.parse.quote(room)}"
        with _no_proxy_urlopen(urllib.request.Request(url, method="DELETE"), timeout=2) as resp:
            if resp.status != 200:
                raise RuntimeError(f"反注册 Mock 房间队列失败: {resp.status}")

    @classmethod
    def _load_config(cls):
        """配置选择机制：
        - 若 use_custom_config = True，使用测试类自己的 config/ 目录
        - 否则使用 tests/config/ 默认配置目录

        选定目录后会被**复制**到 per-worker 临时目录，后续所有读写都指向临时副本，
        保证测试写配置时不会改到受版本控制的 tracked 文件（见 `_make_isolated_config_dir`）。
        """
        # 确定使用的配置目录
        if cls.use_custom_config:
            test_file = sys.modules[cls.__module__].__file__
            test_dir = os.path.dirname(os.path.abspath(test_file))
            source_config_dir = os.path.join(test_dir, "config")
        else:
            source_config_dir = os.path.join(os.path.dirname(__file__), "config")

        if not os.path.isdir(source_config_dir):
            return

        class_key = f"{cls.__module__}.{cls.__name__}"
        config_dir = _make_isolated_config_dir(source_config_dir, class_key)
        shutil.copytree(source_config_dir, config_dir, dirs_exist_ok=True)

        cls._source_config_dir = source_config_dir
        cls._isolated_config_dir = config_dir
        cls._backend_config_dir = config_dir

        # 强制重写配置中的 DB 路径为 worker 专属路径
        db_path = cls._get_test_db_path()
        original_load = configUtil.load

        def patched_load(path=None, preset_dir=None, force_reload=False):
            cfg = original_load(path or cls._backend_config_dir, preset_dir=preset_dir or cls._backend_config_dir, force_reload=force_reload)
            cfg.setting.db_path = db_path
            if cls.requires_mock_llm:
                mock_port = _get_mock_llm_port()
                for provider in cfg.setting.llm_providers:
                    for protocol in ["openai", "anthropic"]:
                        if cls.mock_llm_driver == "go":
                            # Go mock 的 URL 由剧本 id 决定（/mock/{id}/v1/...）
                            url = get_go_mock_url(cls.mock_llm_script_id, port=mock_port, protocol=protocol)
                        elif protocol == "anthropic":
                            url = get_mock_llm_anthropic_url(port=mock_port)
                        else:
                            url = get_mock_llm_api_url(port=mock_port)
                        provider.urls[protocol] = url
            return cfg

        cls._config_patcher = mock.patch("util.configUtil.load", side_effect=patched_load)
        cls._config_patcher.start()

    @classmethod
    def cleanup_sqlite_files(cls) -> None:
        """删除测试 DB 文件（含后端子进程使用的 DB），并清空 agent 缓存。"""
        gtAgentManager.clear_agent_cache()  # 避免缓存污染测试间数据
        paths = [cls._get_test_db_path()]
        setting = configUtil.load(cls._backend_config_dir).setting
        path = setting.db_path
        if path:
            paths.append(path if os.path.isabs(path) else os.path.abspath(os.path.join(_SRC_DIR, path)))
        for p in paths:
            with contextlib.suppress(FileNotFoundError):
                os.remove(p)

    @classmethod
    def prepare_sqlite_schema(cls) -> None:
        """为测试预创建数据库 schema，避免依赖 ormService 启动时自动建表。"""
        paths = [cls._get_test_db_path()]
        setting = configUtil.load(cls._backend_config_dir).setting
        path = setting.db_path
        if path:
            paths.append(path if os.path.isabs(path) else os.path.abspath(os.path.join(_SRC_DIR, path)))

        for p in dict.fromkeys(paths):
            db_tool.migrate_database(p)

    @classmethod
    def _start_backend(cls):
        """启动后端子进程，等待 HTTP 服务就绪。"""
        port = _get_backend_port()
        _wait_port_released("127.0.0.1", port)

        env = os.environ.copy()
        env["PYTHONPATH"] = _SRC_DIR
        env["TEAMAGENT_ENV"] = "test"
        env["TEAMAGENT_DB_PATH"] = cls._get_test_db_path()

        # `STORAGE_ROOT` **必须显式覆盖**，不能靠继承：`env` 是从宿主环境复制的，而宿主
        # （agent 运行时 / 开发机）的 `STORAGE_ROOT` 指向真实数据目录（`~/.togospace` 是
        # `dev_storage_root` 的 symlink，被 `.gitignore` 挡住 ⇒ `git status` 看不见污染）。
        # 不覆盖时后端子进程会把 `resources/` `logs/` `workspace/` 全写进真实目录，
        # `logs/backend/gtsp/gt-agent-*.log` 一天几千个就是这么来的（`#438`）。
        #
        # 规则：**子类显式给了 `_storage_root` 就尊重**（它会按该路径推算盘上文件位置），
        # 没给才兜底到自建临时根；自建的由 `teardown_class` 删除（`mkdtemp` 不自动删）。
        # 注意判据不能看 `os.environ["STORAGE_ROOT"]`——那里的值就是宿主继承来的真实目录。
        if not cls._storage_root:
            cls._storage_root = tempfile.mkdtemp(prefix="teamagent-api-storage-")
            cls._owns_storage_root = True
        env["STORAGE_ROOT"] = cls._storage_root

        if cls._backend_config_dir:
            env["TEAMAGENT_PRESET_DIR"] = cls._backend_config_dir

        if cls.requires_mock_llm:
            env["TEAMAGENT_MOCK_LLM_PORT"] = str(_get_mock_llm_port())
            # go 驱动的剧本按 id 寻址（`/mock/{id}/v1/...`）：后端子进程必须知道用哪个剧本，
            # 否则 `core.py` 只会拼出 python 驱动那条无前缀 URL。
            if cls.mock_llm_driver == "go" and cls.mock_llm_script_id:
                env["TEAMAGENT_MOCK_LLM_SCRIPT_ID"] = cls.mock_llm_script_id


        cmd = [sys.executable, os.path.join(_SRC_DIR, "backend_main.py"), "--port", str(port)]
        if cls._backend_config_dir:
            cmd += ["--config-dir", cls._backend_config_dir]

        proc = subprocess.Popen(
            cmd,
            cwd=_SRC_DIR,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )

        base_url = f"http://127.0.0.1:{port}"
        deadline = time.time() + _BACKEND_READY_TIMEOUT
        while time.time() < deadline:
            if proc.poll() is not None:
                output = cls._tail_text(cls._read_process_output(proc))
                raise RuntimeError(
                    f"后端进程提前退出（code={proc.returncode}）\n{output}"
                )
            try:
                _assert_tcp_ready("127.0.0.1", port, "后端", timeout=0.3)
                break
            except RuntimeError:
                pass
            time.sleep(0.05)
        else:
            with contextlib.suppress(Exception):
                proc.terminate()
            with contextlib.suppress(Exception):
                proc.wait(timeout=5)
            with contextlib.suppress(Exception):
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=2)
            output = cls._tail_text(cls._read_process_output(proc))
            raise RuntimeError(f"后端服务在 {_BACKEND_READY_TIMEOUT}s 内未就绪\n{output}")

        cls._backend_proc = proc
        cls.backend_port = port
        cls.backend_base_url = base_url

    @classmethod
    def _stop_backend(cls):
        """终止后端子进程并清理类属性。"""
        if cls._backend_proc is not None:
            with contextlib.suppress(Exception):
                if cls._backend_proc.poll() is None:
                    cls._backend_proc.terminate()
                    cls._backend_proc.wait(timeout=5)
                else:
                    cls._backend_proc.wait(timeout=1)
            with contextlib.suppress(Exception):
                if cls._backend_proc.poll() is None:
                    cls._backend_proc.kill()
                    cls._backend_proc.wait(timeout=2)
            cls._backend_proc = None
            cls.backend_port = None
            cls.backend_base_url = None
            cls._backend_config_dir = None

    @classmethod
    def _safe_cleanup_external_dependencies(cls):
        """尽最大努力清理外部依赖；用于 setup/teardown 的 finally 路径。"""
        if hasattr(cls, "_config_patcher"):
            with contextlib.suppress(Exception):
                cls._config_patcher.stop()
            with contextlib.suppress(Exception):
                delattr(cls, "_config_patcher")
        if cls.requires_backend:
            with contextlib.suppress(Exception):
                cls._stop_backend()
        if cls.requires_mock_llm:
            with contextlib.suppress(Exception):
                cls._stop_mock_llm()
        cls._safe_cleanup_isolated_config_dir()

    @classmethod
    def _safe_cleanup_isolated_config_dir(cls):
        """删除 `_load_config` 创建的临时配置目录副本。

        必须在后端进程停掉之后调用：后端子进程的 `--config-dir` 指向这个目录，
        进程未退出就删目录会留下「进程还在、配置没了」的不一致状态。

        删除失败不影响测试结论（tmpdir 由系统兜底回收），但会留下目录垃圾，
        所以这里用 ``suppress`` 而不是让异常冒泡改变测试结果。
        """
        config_dir = cls._isolated_config_dir
        if not config_dir:
            return
        cls._isolated_config_dir = None
        cls._source_config_dir = None
        if not os.path.isdir(config_dir):
            return
        with contextlib.suppress(Exception):
            shutil.rmtree(config_dir)

    @staticmethod
    def _read_process_output(proc: subprocess.Popen) -> str:
        if proc.stdout is None:
            return ""
        try:
            out = proc.stdout.read()
        except Exception:
            return ""
        if isinstance(out, bytes):
            return out.decode("utf-8", errors="replace")
        return out or ""

    @staticmethod
    def _tail_text(text: str, max_lines: int = 30) -> str:
        if not text:
            return "(无输出)"
        lines = text.strip().splitlines()
        return "\n".join(lines[-max_lines:])

    @classmethod
    def _run_on_class_loop(cls, coro):
        """在类级别事件循环上运行协程，保证 setup/teardown 共用同一 loop。"""
        if not inspect.isawaitable(coro):
            return
        loop = cls._class_loop
        if loop is None or loop.is_closed():
            asyncio.run(coro)
            return
        loop.run_until_complete(coro)

    @classmethod
    def _close_class_loop(cls):
        """关闭类级别事件循环。"""
        loop = cls._class_loop
        cls._class_loop = None
        if loop is not None and not loop.is_closed():
            try:
                _cancel_all_tasks(loop)
                loop.run_until_complete(loop.shutdown_asyncgens())
            finally:
                loop.close()

    @classmethod
    def _run_maybe_async(cls, result):
        """同步桥接 awaitable：优先使用类级别事件循环，否则回退到 asyncio.run。"""
        if not inspect.isawaitable(result):
            return
        loop = getattr(cls, "_class_loop", None)
        if loop is not None and not loop.is_closed():
            loop.run_until_complete(result)
        else:
            asyncio.run(result)

    @staticmethod
    async def wait_until(
        predicate,
        timeout: float = 2.0,
        interval: float = 0.05,
        message: str = "等待条件成立超时",
    ) -> None:
        """轮询等待条件成立，避免在测试里写固定长 sleep。"""
        deadline = time.monotonic() + timeout
        while True:
            if predicate():
                return
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AssertionError(message)
            await asyncio.sleep(min(interval, remaining))

    @staticmethod
    async def create_room(
        team_name: str,
        room_name: str,
        agent_names: list[str],
        initial_topic: str = "",
        room_type: RoomType = RoomType.GROUP,
        max_rounds: int = -1,
    ) -> None:
        """测试辅助：通过生产 API（gtRoomManager.save_room + load_all_rooms）创建或更新房间。

        **复用同名房间时显式清空其消息与读游标**，保证每个用例都从「空房间」起步。

        为什么必须显式清：用例间复用同名房间（如 "general" / "test_room"）时，
        旧实现靠 `load_all_rooms` 只造空壳的缺陷「顺带」清空了内存视图 ——
        但库里消息仍在，`activate_scheduling` 又补写一条 seq=0（正是生产事故那个 bug）。
        该缺陷修掉后装载会如实恢复历史，若不在这里显式清，用例就会读到上一个用例的残留。
        """
        gt_team = await gtTeamManager.get_team(team_name)
        assert gt_team is not None, f"Team '{team_name}' 不存在"
        agents = await gtAgentManager.get_team_agents_by_names(gt_team.id, agent_names)
        agent_ids = [a.id for a in agents]
        gt_room = await gtRoomManager.get_room_by_team_and_name(gt_team.id, room_name)
        if gt_room is None:
            gt_room = GtRoom(
                team_id=gt_team.id,
                name=room_name,
                type=room_type,
                initial_topic=initial_topic,
                max_rounds=max_rounds,
                agent_ids=agent_ids,
                biz_id=None,
                tags=[],
            )
        else:
            gt_room.type = room_type
            gt_room.initial_topic = initial_topic
            gt_room.max_rounds = max_rounds
            gt_room.agent_ids = agent_ids
        saved_room = await gtRoomManager.save_room(gt_room)
        # 从「空房间」起步：清消息 + 清读游标/发言位
        await (
            GtRoomMessage
            .delete()
            .where(GtRoomMessage.room_id == saved_room.id)  # type: ignore[attr-defined]
            .aio_execute()
        )
        await gtRoomManager.update_room_state(saved_room.id, {}, None)
        await roomService.load_all_rooms()

    @staticmethod
    async def convert_to_gt_agents(team_id: int, configs: list[AgentPreset]) -> list[GtAgent]:
        """测试辅助：将 AgentPreset 列表转换为 GtAgent 列表（包含角色模板解析）。"""
        agents = []
        for cfg in configs:
            rt_id = await gtRoleTemplateManager.resolve_role_template_id_by_name(cfg.role_template)
            agents.append(GtAgent(
                team_id=team_id,
                name=cfg.name,
                role_template_id=rt_id,
                model=cfg.model or "",
                driver=cfg.driver,
                employ_status=EmployStatus.ON_BOARD,
            ))
        return agents

    @staticmethod
    async def convert_to_gt_rooms(team_id: int, configs: list) -> list[GtRoom]:
        def infer_room_type(agent_names: list[str]) -> RoomType:
            ai_count = len([agent_name for agent_name in agent_names if SpecialAgent.value_of(agent_name) != SpecialAgent.OPERATOR])
            if any(SpecialAgent.value_of(agent_name) == SpecialAgent.OPERATOR for agent_name in agent_names) and ai_count == 1:
                return RoomType.PRIVATE
            return RoomType.GROUP

        rooms = []
        for cfg in configs:
            agent_names = list(cfg.agents)
            agent_ids = [
                agent.id
                for agent in await gtAgentManager.get_team_agents_by_names(
                    team_id,
                    agent_names,
                )
            ]
            rooms.append(GtRoom(
                id=getattr(cfg, "id", None),
                team_id=team_id,
                name=cfg.name,
                type=infer_room_type(agent_names),
                initial_topic=cfg.initial_topic,
                max_rounds=cfg.max_rounds,
                agent_ids=agent_ids,
                biz_id=getattr(cfg, "biz_id", None),
                tags=list(getattr(cfg, "tags", [])),
            ))
        return rooms
