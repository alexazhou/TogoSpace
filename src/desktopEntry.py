"""桌面模式后端入口（Tauri sidecar）。

职责只有四件事，业务代码零改动：
1. 从环境变量读取桌面参数（缺失/非法时报错退出）
2. 在内存中覆盖 SettingConfig：bind_host 以配置文件为准（#487）、强制开启 token 鉴权
3. 通过 stdout 单行 marker 向 Rust 外壳汇报启动阶段（迁移开始/结束、就绪、错误）
4. 监听 stdin EOF：父进程退出（含被 kill -9）时 OS 关闭管道，后端据此优雅停机

启动编排完全复用 backend_main.main()，本模块不复制任何业务启动流程。
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import threading
from dataclasses import dataclass
from typing import Mapping, TextIO

# litellm 在 import 时会同步请求远程价格表；backend_main 顶部已设置，这里提前设置作为防御。
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

import appPaths
import backend_main
from util import configUtil

MARKER_PREFIX = "[TOGO] "

DESKTOP_ENV_FLAG = "TOGOSPACE_DESKTOP"
DESKTOP_ENV_PORT = "TOGOSPACE_DESKTOP_PORT"
DESKTOP_ENV_TOKEN = "TOGOSPACE_DESKTOP_TOKEN"
DESKTOP_ENV_PARENT_PID = "TOGOSPACE_PARENT_PID"

# 只在配置里的 bind_host 缺失/空白时使用（配置损坏的兜底），不再是强制值（#487）。
FALLBACK_BIND_HOST = "127.0.0.1"

# 可预期的启动失败分类，供 Rust 侧按 code 展示不同文案。
ERROR_INVALID_ENV = 1
ERROR_LISTEN_FAILED = 2
ERROR_CONFIG_LOAD_FAILED = 3
ERROR_STARTUP_FAILED = 4

_logger = logging.getLogger(__name__)


class DesktopParamError(Exception):
    """桌面参数缺失或非法。"""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class DesktopParams:
    port: int
    token: str
    parent_pid: int | None


# ── 输出编码 ─────────────────────────────────────────────────────────────────

def _configure_output_encoding() -> None:
    """把 stdout/stderr 固定成 UTF-8，并给不可编码字符留兜底（#245）。

    Windows 上冻结体的 stdout 走 ANSI 代码页（控制台/管道默认 cp1252），而 marker 的
    message 是中文 ⇒ `print` 抛 `UnicodeEncodeError`，错误处理器自己再崩，进程以 1 退出，
    真实失败原因完全看不到（#243 实测：`encodings\\cp1252.py:19 encode` → exit 1）。

    这里只改「怎么写」，不改「写什么」：
    - `encoding="utf-8"`：Rust 外壳按 UTF-8 解析 marker 行，中文可读；
    - `errors="backslashreplace"`：万一终端仍不支持，退化成 `\\uXXXX` 也不抛异常 ——
      宁可少显示字符，也不能让输出异常吞掉真实错误与退出码语义。

    幂等；在 `main()` 第一行调用，先于任何 marker 输出。流被替换成非 TextIO
    （测试捕获、`pythonw` 下 stdout 为 None 等）时静默跳过。
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="backslashreplace")
        except (OSError, ValueError) as exc:  # 流已关闭/不可重配置：保持默认编码
            _logger.warning("输出流切换 UTF-8 失败（继续用默认编码）: %s", exc)


# ── stdout marker 协议 ───────────────────────────────────────────────────────

def _emit_marker(payload: str) -> None:
    """输出单行 marker：固定前缀、不换行拆分、立即 flush。

    Rust 侧按行匹配该前缀驱动启动状态机，格式必须保持稳定。

    编码二层兜底（#245）：正常路径已在 `main()` 里把 stdout 切到 UTF-8；万一字符仍编不出来
    （流不可重配置、终端字符集特殊），退化成 ASCII 转义直接写字节。marker 写失败只记日志、
    绝不向上抛 —— 否则错误路径的 `return 2` 会被输出异常顶成 exit 1，真实原因反而丢失。
    """
    line = f"{MARKER_PREFIX}{payload}"
    try:
        print(line, flush=True)
    except UnicodeEncodeError:
        buffer = getattr(sys.stdout, "buffer", None)
        if buffer is not None:
            try:
                buffer.write(line.encode("ascii", "backslashreplace") + b"\n")
                buffer.flush()
            except (OSError, ValueError):
                pass
    except (OSError, ValueError):
        pass
    _logger.info("%s%s", MARKER_PREFIX, payload)


def _single_line(message: str) -> str:
    return " ".join(str(message).splitlines())


def emit_migration_start() -> None:
    _emit_marker("MIGRATION_START")


def emit_migration_end() -> None:
    _emit_marker("MIGRATION_END")


def emit_ready(host: str, port: int) -> None:
    _emit_marker(f"READY url=http://{host}:{port}")


def emit_error(code: int, message: str) -> None:
    _emit_marker(f"ERROR code={code} message={_single_line(message)}")


# ── 参数读取 ─────────────────────────────────────────────────────────────────

def _read_desktop_params(env: Mapping[str, str] | None = None) -> DesktopParams:
    """从环境变量读取并校验桌面模式参数。"""
    values = os.environ if env is None else env

    if values.get(DESKTOP_ENV_FLAG) != "1":
        raise DesktopParamError(
            ERROR_INVALID_ENV,
            f"{DESKTOP_ENV_FLAG} 必须为 1（当前进程不是由桌面外壳拉起的）",
        )

    raw_port = (values.get(DESKTOP_ENV_PORT) or "").strip()
    try:
        port = int(raw_port)
    except ValueError as exc:
        raise DesktopParamError(ERROR_INVALID_ENV, f"{DESKTOP_ENV_PORT} 不是合法端口: {raw_port!r}") from exc
    if not 1 <= port <= 65535:
        raise DesktopParamError(ERROR_INVALID_ENV, f"{DESKTOP_ENV_PORT} 超出端口范围: {port}")

    token = (values.get(DESKTOP_ENV_TOKEN) or "").strip()
    if not token:
        raise DesktopParamError(ERROR_INVALID_ENV, f"{DESKTOP_ENV_TOKEN} 不能为空")

    parent_pid: int | None = None
    raw_parent_pid = (values.get(DESKTOP_ENV_PARENT_PID) or "").strip()
    if raw_parent_pid:
        try:
            parent_pid = int(raw_parent_pid)
        except ValueError:
            parent_pid = None  # 仅用于诊断，非法值忽略

    return DesktopParams(port=port, token=token, parent_pid=parent_pid)


# ── 配置覆盖 ─────────────────────────────────────────────────────────────────

def _apply_desktop_overrides(params: DesktopParams) -> bool:
    """在已加载的 AppConfig 上应用桌面模式强制项。

    - `bind_host`：**桌面形态的缺省值是 127.0.0.1，显式配置优先**（#487，Operator 2026-12-06 定）：
      - 配置文件里**没写** `bind_host`（新装 = 模板不含该键）⇒ 只监听本机，
        即「装完默认不对局域网开放」；
      - 配置文件里**写了** ⇒ 按用户的值走：写 `0.0.0.0` 即对局域网开放（手机经
        `http://<本机局域网IP>:<port>/mobile.html` + 托盘「复制访问 Token」登录），
        写 `127.0.0.1` 即关掉对外监听；
      - 写了但是空串/空白 ⇒ 配置损坏，回落 127.0.0.1 并告警
        （Tornado 的 `listen(address="")` 语义是「监听全部网卡」，不能让坏配置静默开放）。

      **为什么不改 `configTypes.py` 的全局默认**：那个 `bind_host="0.0.0.0"` 同时服务
      Docker / 服务器形态（容器外访问依赖它）。桌面形态的差异化只落在本入口，
      全局默认与非桌面形态行为一律不变。
    - `bind_port` 仍取外壳传入的端口（只影响本次进程，不落盘）。
    - `auth.enabled` / `auth.token` 需要落盘，浏览器访问同一后端时也使用同一 token。
      桌面模式**始终**强制开启鉴权，与 `bind_host` 取值无关。

    Returns:
        是否写回了 setting.json（只有鉴权项确实变化时才写，避免每次启动都改文件）。
    """
    setting = configUtil.get_app_config().setting

    explicit = "bind_host" in getattr(setting, "model_fields_set", set())
    configured_host = (getattr(setting, "bind_host", "") or "").strip()
    if not explicit:
        # 新装/未配置：桌面形态默认只监听本机（模板不再写 bind_host，见 #487）
        setting.bind_host = FALLBACK_BIND_HOST
    elif not configured_host:
        _logger.warning(
            "[桌面] setting.json 的 bind_host 为空，回落 %s（空串会让 HTTP 服务监听全部网卡）",
            FALLBACK_BIND_HOST,
        )
        setting.bind_host = FALLBACK_BIND_HOST
    else:
        setting.bind_host = configured_host
    setting.bind_port = params.port

    auth_persisted_changed = False
    if not setting.auth.enabled:
        setting.auth.enabled = True
        auth_persisted_changed = True
    if setting.auth.token != params.token:
        setting.auth.token = params.token
        auth_persisted_changed = True

    if auth_persisted_changed:
        configUtil.update_setting(lambda current: None)
    return auth_persisted_changed


# ── stdin 存活探针 ───────────────────────────────────────────────────────────

def _install_stdin_probe(
    on_eof=backend_main.request_shutdown,
    stream: TextIO | None = None,
) -> threading.Thread:
    """启动 stdin 读取线程：读到 EOF 即请求后端优雅停机。

    这是跨平台不留孤儿进程的主机制：父进程退出/被强杀后 OS 关闭管道，
    子进程读到 EOF 后自行收尾，无需信号。
    """
    source = sys.stdin if stream is None else stream

    def _probe() -> None:
        try:
            while source.read(4096):
                pass
        except Exception:
            pass
        _logger.info("[退出] stdin 已关闭（父进程退出），请求后端停机")
        on_eof()

    thread = threading.Thread(target=_probe, name="desktop-stdin-probe", daemon=True)
    thread.start()
    return thread


# ── 启动编排 ─────────────────────────────────────────────────────────────────

def _build_callbacks() -> backend_main.StartupCallbacks:
    return backend_main.StartupCallbacks(
        on_migration_start=emit_migration_start,
        on_migration_end=emit_migration_end,
        on_ready=emit_ready,
    )


async def _run_backend(params: DesktopParams) -> None:
    task = asyncio.create_task(
        backend_main.main(port=params.port, callbacks=_build_callbacks())
    )
    # backend_main.main 在第一个 await 之前已设置 _main_loop / _shutdown_event；
    # 让出一轮事件循环后再启动探针，保证 EOF 触发的 request_shutdown 不会落空。
    await asyncio.sleep(0)
    _install_stdin_probe()
    await task


def main() -> int:
    _configure_output_encoding()  # 输出编码：必须先于任何 marker
    try:
        params = _read_desktop_params()
    except DesktopParamError as exc:
        emit_error(exc.code, exc.message)
        return 2

    try:
        # 桌面引导也是"启动引导"：外壳（tauri/src-tauri/src/lib.rs setup + config.rs load_or_create）
        # 只建目录、写 desktop.json，不写 setting.json；首次启动时 load() 纯读会直接报错，
        # 所以这里先把默认配置目录就绪，再读配置。
        configUtil.ensure_config_dir(appPaths.CONFIG_DIR)
        configUtil.load()
        _apply_desktop_overrides(params)
    except Exception as exc:  # noqa: BLE001 — 启动期任何配置异常都要转成可读错误
        emit_error(ERROR_CONFIG_LOAD_FAILED, f"配置加载失败: {exc}")
        return 2

    try:
        asyncio.run(_run_backend(params))
    except OSError as exc:
        emit_error(ERROR_LISTEN_FAILED, f"服务监听失败: {exc}")
        return 2
    except Exception as exc:  # noqa: BLE001 — 启动期异常以 marker 上报给外壳
        _logger.exception("桌面模式后端启动失败")
        emit_error(ERROR_STARTUP_FAILED, f"后端启动失败: {exc}")
        return 2

    return 0


if __name__ == "__main__":
    sys.exit(main())
