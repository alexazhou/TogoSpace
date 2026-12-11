"""资源路径与文件名的规范化 / 校验 / MIME 推断（#433）。

设计依据：`docs/design/2026-12-02-resource-storage/step2_technical.md` §2.1 / §3-1。

本模块是**纯函数层**：不读库、不碰磁盘（除 `is_path_within` 读 `realpath`）、不抛异常。
每个校验函数返回 `(值, 错误码)`，`错误码 is None` 表示通过——调用方（`resourceService`）
据此决定是报 `invalid_resource_path` 还是继续。

为什么校验要集中在这里：`resource_path` 同时来自 HTTP 表单、Agent 工具与 `console` 三条
入口，任何一条自己拼路径都会漏掉某类边界（软链接逃逸、`..`、反斜杠、控制字符）。
入口统一后，新增入口自动继承全部校验。
"""

from __future__ import annotations

import mimetypes
import os
from typing import Optional

#: 逻辑路径最大字符数（含前导 `/`）。512 足够容纳层级化命名，同时挡住「用超长路径撑爆索引」。
MAX_PATH_LENGTH = 512

#: 逻辑路径最大层级（`/a/b/c` 记 3 层）。限制深度是为了让前缀查询与展示都不失控；
#: 产品明确「不做目录管理」，深层嵌套只是命名习惯，不是必需能力。
MAX_PATH_DEPTH = 16

#: 控制字符（C0 段 + DEL）。路径里出现它们会污染日志、终端输出与 HTTP 头。
_CONTROL_CHARS = set(chr(code) for code in range(0x20)) | {chr(0x7F)}

#: 系统功能资源保留前缀（#526）：该前缀下的资源默认不进「设置 → 资源管理」列表与总数。
#: 放在 util 层是因为 service / dal 两层都要用它（dal 拼 `NOT LIKE` 条件），
#: 而 dal 不能反向 import service（会成环）。
SYSTEM_RESERVED_PREFIX = "/.system/"

#: 聊天图片目录（#526）：保留前缀下**唯一**允许普通上传写入的子前缀。
#: 形如 `/.system/chat/<yyyyMMdd>/<短随机前缀>_<filename>`（设计 step2 §2.2）。
CHAT_ATTACHMENT_PREFIX = "/.system/chat/"

#: 少量常见类型的扩展名修正表：`mimetypes` 在不同平台/版本上对下列扩展名的结论不一致
#: （典型：`.md` 在部分系统上没有映射、`.csv` 会退化成 `text/plain`），而它们恰好是
#: 「按 mime 前缀筛选（`text/`、`image/`）」最常被用到的几类。
_MIME_OVERRIDES: dict[str, str] = {
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".csv": "text/csv",
    ".tsv": "text/tab-separated-values",
    ".json": "application/json",
    ".jsonl": "application/x-ndjson",
    ".yaml": "application/yaml",
    ".yml": "application/yaml",
    ".toml": "application/toml",
    ".sql": "application/sql",
    ".py": "text/x-python",
    ".ts": "text/typescript",
    ".tsx": "text/typescript",
    ".go": "text/x-go",
    ".rs": "text/x-rust",
    ".sh": "application/x-sh",
    ".log": "text/plain",
    ".svg": "image/svg+xml",
    ".webp": "image/webp",
    ".avif": "image/avif",
    ".pdf": "application/pdf",
    ".7z": "application/x-7z-compressed",
}

#: 含义过泛、需要靠扩展名纠正的声明类型。`application/octet-stream` 是浏览器在
#: 无法判断时的默认值，直接入库会让「按 mime 筛选」彻底失效。
_GENERIC_DECLARED = {"", "application/octet-stream", "binary/octet-stream", "application/unknown"}


def _find_control_char(value: str) -> Optional[str]:
    for char in value:
        if char in _CONTROL_CHARS:
            return char
    return None


def sanitize_file_name(raw: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    """净化单个文件名：剥离两种路径分隔符，拒绝空名与控制字符。

    返回 `(文件名, None)` 或 `(None, "invalid_file_name")`。

    **只取末段**而不是整体拒绝：调用方拿到的往往是 `a/b/c.csv` 或 `C:\\tmp\\c.csv`
    这类「路径的最后一段才是文件名」的输入，剥离比报错更符合调用直觉；但剥离后为空
    （`"/"`、`".."`）或含控制字符时必须拒绝，不能拼出一个无语义的资源路径。
    """
    if raw is None:
        return None, "invalid_file_name"
    name = str(raw).replace("\\", "/")
    name = name.rsplit("/", 1)[-1].strip()
    if not name or name in (".", ".."):
        return None, "invalid_file_name"
    if _find_control_char(name) is not None:
        return None, "invalid_file_name"
    return name, None


def normalize_resource_path(
    raw: Optional[str], source_file_name: Optional[str]
) -> tuple[Optional[str], Optional[str]]:
    """把用户给的逻辑路径规范化为「恒以 `/` 开头、以文件名结尾」的形态。

    规则（技术文档 §3-1）：
    - 省略 / 空串 / 只有 `/` ⇒ 用净化后的源文件名，落成 `/<filename>`；
    - 以 `/` 结尾（如 `/reports/`）⇒ 视为目录前缀，自动拼上源文件名；
    - 其余形态原样保留（但统一补前导 `/`）。

    一律拒绝：反斜杠、连续 `//`、`.` 或 `..` 段、控制字符、超过 `MAX_PATH_LENGTH`
    字符、超过 `MAX_PATH_DEPTH` 层。

    返回 `(规范化路径, None)` 或 `(None, "invalid_resource_path" | "invalid_file_name")`。
    注意「以 `/` 结尾」不是错误而是**约定用法**（调用方只关心目录），这一点与
    「`..` 段」等真错误必须区分开，否则正常用法会被当非法输入拒掉。
    """
    name, name_error = sanitize_file_name(source_file_name)

    text = "" if raw is None else str(raw).strip()
    # 「需要靠源文件名补齐」的三种形态：空、只有 `/`、以 `/` 结尾。只有在这三种形态下
    # 源文件名才参与拼接，因此也只有这时才要求它合法（显式给了完整路径时它不参与拼接）。
    needs_source_name = text in ("", "/") or text.endswith("/")
    if needs_source_name and name_error is not None:
        return None, name_error
    if text in ("", "/"):
        return f"/{name}", None

    if "\\" in text:
        return None, "invalid_resource_path"
    if _find_control_char(text) is not None:
        return None, "invalid_resource_path"
    if "//" in text:
        return None, "invalid_resource_path"

    if not text.startswith("/"):
        text = "/" + text
    if text.endswith("/"):
        text = text + name
    if text.endswith("/"):
        return None, "invalid_resource_path"

    segments = text[1:].split("/")
    if any(segment in ("", ".", "..") for segment in segments):
        return None, "invalid_resource_path"
    if len(segments) > MAX_PATH_DEPTH:
        return None, "invalid_resource_path"
    if len(text) > MAX_PATH_LENGTH:
        return None, "invalid_resource_path"
    return text, None


def detect_mime_type(file_name: str, declared_mime: Optional[str] = None) -> str:
    """推断 MIME 类型：扩展名修正表 → 声明的具体类型 → `mimetypes` → 兜底。

    顺序有讲究：**扩展名优先于声明值**，只为了纠正「声明值为通用流类型」这一种情况
    （浏览器上传 `.csv` 常给 `application/octet-stream`）。若声明值本身是具体类型
    （如 `image/png`），则尊重声明——那是调用方明确表达的意图。
    """
    declared = (declared_mime or "").split(";", 1)[0].strip().lower()
    ext = os.path.splitext(file_name or "")[1].lower()

    if ext in _MIME_OVERRIDES:
        # 扩展名可靠时不采信通用声明值；声明值若是别的具体类型，说明调用方有意指定
        # （例如 `.dat` 文件声明 `image/png`），仍然留给下面的分支尊重声明。
        if declared in _GENERIC_DECLARED or declared == _MIME_OVERRIDES[ext]:
            return _MIME_OVERRIDES[ext]

    if declared and declared not in _GENERIC_DECLARED:
        return declared

    guessed, _encoding = mimetypes.guess_type(file_name or "")
    if guessed:
        return guessed
    if ext in _MIME_OVERRIDES:
        return _MIME_OVERRIDES[ext]
    return "application/octet-stream"


def is_path_within(path: str, root: str) -> bool:
    """`path` 的 `realpath` 是否落在 `root` 的 `realpath` 之内（防软链接逃逸）。

    必须用 `realpath` 而不是 `abspath`：`abspath` 只做字符串拼接，软链接指向
    `setting.json` 时它会一本正经地报告「在目录内」，于是上传接口可以把配置文件
    搬进资源库。相等也允许（`path == root`）：调用方通常已排除该情况，这里不做
    额外假设，判定只回答「是否越界」。
    """
    if not path or not root:
        return False
    try:
        real_path = os.path.realpath(path)
        real_root = os.path.realpath(root)
    except OSError:
        return False
    if real_path == real_root:
        return True
    return real_path.startswith(real_root.rstrip(os.sep) + os.sep)
