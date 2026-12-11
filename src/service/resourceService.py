"""团队资源服务（#433，设计任务 3–4）。

设计依据：`docs/design/2026-12-02-resource-storage/step2_technical.md` §2.1 / §3。

**物理布局**

    <RESOURCES_ROOT>/                 # appPaths.RESOURCES_ROOT（派生自 STORAGE_ROOT）
    ├── .staging/                     # 上传临时区；startup 只回收过期残留（#436）
    └── team_<team_id>/<uuid前2位>/<uuid><ext>

**写删一致性（两个方向都守）**

- 写：先落 `.staging/<uuid>.tmp` → 校验非空/超限 → 算 SHA-256 → `os.replace` 原子移入
  最终路径 → 写库；**写库失败必须删盘**，否则留下一份谁都查不到的孤儿文件。
- 删：**先删库再删盘**。反过来的话，删盘成功、删库失败会留下「列表里有、下载 404」
  的鬼记录；先删库后即使删盘失败，最多是磁盘上一份无人引用的文件（可被后续清扫）。

**路径的边界在哪里（#442 起放开的两条与仍保留的一条）**

上传源与下载目标**不再限定在团队工作目录 / Agent 工作目录内**：`ln -s /etc/hosts x.csv`、
`download_resource(..., dest_path="/tmp/out.csv")`、`dest_path="../../x.csv"` 都会被接受
（Operator 2026-12-03 明确授权放开，理由是 Agent 侧本来就能用别的方式搬运同样的文件，
只拦目录边界只增加了使用成本）。**这两条不再做边界判定，不要在实现里补一层等价拦截。**

**但容器模式仍保留自己的挂载边界**（`_require_within_mount`）：`upload_from_agent` /
`download_to_agent_env` 的挂载支路在调用下面这两个宿主函数之前，会要求映射出来的宿主
路径落在该 Agent 的挂载目录内（`/workspace/self` ↔ `agent_workdir`、`/workspace/team_shared`
↔ `shared`）。否则容器里的 Agent 用 `/workspace/self/../../../etc/hosts` 就能读写宿主任意
路径——那是「容器隔离失效」，不是 Operator 要放开的那两条。

仍保留的边界是**资源库内部**那一条：`storage_rel_path` 从库里读回来要再验一次
`blob_path`（`storage_rel_path` 必须规范且落在 `resources_root` 内）——库被外部改过 /
迁移异常时，不能让一个 `../..` 直接把删除、读取操作指到别处。那里同样用 `realpath`，
因为判别目标是「真实落点」而不是字面路径。

**不在本层做的事**

- 不做 HTTP 分块输出与 `Content-Disposition`（`resourceController`，任务 7）；
- 不做 Agent 工具签名与 console 命令（`tools.py`，任务 6）；
- 不做 MIME 的安全性降级（那是「对外输出」的策略，任务 7 按响应头处理）。
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import logging
import os
import shutil
import tarfile
import time
import uuid
from typing import Callable, Optional

import appPaths
from constants import CONTAINER_SELF_MOUNT_PATH, CONTAINER_SHARED_MOUNT_PATH, ExecEnv, SpecialAgent
from dal.db import gtResourceManager, gtTeamManager
from exception import TogoException
from model.coreModel.serviceStatus import ServiceStatusInfo
from model.dbModel.gtResource import GtResource
from service import serviceUtil
from service.containerService.dockerCli import DockerCli, DockerCliError
from util import configUtil, resourceUtil, workspaceUtil

logger = logging.getLogger(__name__)

s_status = ServiceStatusInfo(name="resourceService")

#: 上传临时目录（相对 RESOURCES_ROOT）。隐藏目录，避免与 `team_<id>/` 同名冲突。
STAGING_DIR_NAME = ".staging"

#: `.staging/` 残留的**过期判定阈值**（秒）：只有 mtime 早于「现在 − 该阈值」的条目才会被
#: `_clean_staging()` 删除（#436）。
#:
#: 为什么需要阈值而不是「启动就清空」：`.staging/` 在 `STORAGE_ROOT` 下，而 `STORAGE_ROOT`
#: 可能被**多个进程/实例共享**（并行测试就是日常的多进程场景）。无条件清空会把别的进程
#: **正在写**的临时文件删掉，那个进程的 `os.replace` 随即 `FileNotFoundError`（实测过
#: `POST upload.json` 500）。所以只能回收「明显已经没人管」的残留。
#:
#: 为什么是 30 分钟：需要覆盖「一次入库的最长耗时」。一次入库 = 写临时盘 + 非空/超限校验 +
#: SHA-256 + `os.replace`；单文件上限由 `max_resource_size_mb` 配置（默认 50MB）约束，
#: 其中最慢的一步是容器环境的 `docker cp` TAR 流传输。以文档量级估：50MB 即便按 10MB/s
#: 的慢盘算也只有 5 秒级，30 分钟留了两个数量级以上的余量，同时还能让真正的残留（被杀进程
#: 留下的 ≤50MB 文件）在半小时内被回收。阈值取得过大（如 24h）会让残留占盘过久，取得过小
#: （如 1 分钟）则会把「慢盘 + 大文件 + CPU 争抢」下的正常入库误判成残留。
STAGING_STALE_SECONDS = 30 * 60

# ── 错误码：tools / controller 直接复用这些常量，不要各写一份字面量 ──────────────
ERR_RESOURCE_NOT_FOUND = "resource_not_found"
ERR_RESOURCE_BLOB_MISSING = "resource_blob_missing"
ERR_RESOURCE_EMPTY = "resource_empty"
ERR_RESOURCE_TOO_LARGE = "resource_too_large"
ERR_RESOURCE_PATH_INVALID = "resource_path_invalid"
ERR_RESOURCE_SOURCE_INVALID = "resource_source_invalid"
ERR_RESOURCE_DEST_INVALID = "resource_dest_invalid"
ERR_RESOURCE_EXISTS = "resource_exists"
ERR_RESOURCE_DELETE_FORBIDDEN = "resource_delete_forbidden"
ERR_TEAM_NOT_FOUND = "team_not_found"
ERR_CONTAINER_UNAVAILABLE = "container_unavailable"
#: 写进了系统保留前缀（`/.system/`）但不是聊天附件子目录（#526）。
ERR_RESOURCE_PATH_RESERVED = "resource_path_reserved"
#: 聊天消息附件校验失败（#526）：数量超限 / 不是图片 / 不属于本团队。
ERR_CHAT_ATTACHMENT_TOO_MANY = "chat_attachment_too_many"
ERR_CHAT_ATTACHMENT_NOT_IMAGE = "chat_attachment_not_image"

#: 系统功能资源保留前缀（#526，设计 step2 §2.2）：不进入「设置 → 资源管理」列表与总数。
#: 常量本体在 `util.resourceUtil`（dal 层拼过滤条件也要用，见那里的说明），此处只是
#: 本模块内的别名，避免调用方为了用一次常量跨层 import。
SYSTEM_RESERVED_PREFIX = resourceUtil.SYSTEM_RESERVED_PREFIX
#: 聊天图片目录（`/.system/chat/<yyyyMMdd>/<短随机前缀>_<filename>`）。
#:
#: 它是对外上传接口**唯一**放行的 `/.system/` 子前缀：聊天图片由前端经公开上传接口
#: 直接写入这里（契约 step2 §3.1「发送时上传到 `/.system/chat/`」，不新造上传接口），
#: 因此不能整段禁掉 `/.system/`；而其余 `/.system/**` 一律拒绝——保留前缀的用途是
#: 「让系统资源不混进用户资源列表」，不是「给客户端一块任意可写的隐藏空间」。
CHAT_ATTACHMENT_PREFIX = resourceUtil.CHAT_ATTACHMENT_PREFIX

#: 单条消息允许携带的图片数量上限（契约 step2 §2.3，前端同口径做预校验）。
MAX_CHAT_ATTACHMENT_COUNT = 4

#: 允许作为聊天附件发送的 MIME（与前端 `useChatImageAttachments` 的 accept 列表一致）。
#: 只放浏览器可直接渲染的四种：HEIC 等未转换格式前端已拦，服务端不认。
CHAT_ATTACHMENT_MIME_ALLOWLIST = frozenset({
    "image/png",
    "image/jpeg",
    "image/webp",
    "image/gif",
})

#: TAR 头部/填充块的开销余量：判断「超限」时给 `docker cp` 的封装留这点字节，
#: 免得 50 MB 的文件因为 512 字节对齐块被判成超限。
_TAR_SLACK_BYTES = 1024 * 1024

#: `docker cp` 单次读容器的超时（秒）。与容器创建的超时同量级。
_CONTAINER_COPY_TIMEOUT_SEC = 120.0

#: 从容器读数据时的单次读取块。
_READ_CHUNK = 64 * 1024

#: 配置缺失/非法时的兜底上限（MB）。与 `SettingConfig.max_resource_size_mb` 默认值一致。
DEFAULT_MAX_RESOURCE_SIZE_MB = 50

#: 受限的扩展名长度：`resource_path` 允许奇怪文件名，但落盘扩展名只保留短的字母数字。
_MAX_EXT_LEN = 16

#: 单次上传读盘的块大小（SHA-256 与复制共用）。
_CHUNK_SIZE = 1024 * 1024

#: 「配置的上限非法」告警只打一次（每次上传都打会把日志刷满）。
_bad_limit_warned = False


def _reset() -> None:
    """纯清理：正常 shutdown 与启动失败回滚共用；幂等。

    本服务没有进程内缓存，唯一的「状态」是告警去重标记，一并复位，避免 shutdown
    后再 startup 时静默不再告警。
    """
    global _bad_limit_warned
    _bad_limit_warned = False


@serviceUtil.service_start_wrapper(s_status, on_error=_reset)
async def startup() -> None:
    """建目录（含 `.staging/`）并回收**过期**的残留临时文件。

    残留来源是「进程在 `.staging` 写完、`os.replace` 之前被杀」：那种文件既没有库记录
    也没有最终路径，只能靠启动清扫回收——不扫就会一直占盘且永远没人引用。

    只回收**超过 `STAGING_STALE_SECONDS` 未修改**的条目：`STORAGE_ROOT` 可能被多个进程
    共享，无条件清空会删掉别人正在写的临时文件（#436）。
    """
    root = resources_root()
    os.makedirs(root, exist_ok=True)
    os.makedirs(_staging_dir(), exist_ok=True)
    removed = await asyncio.to_thread(_clean_staging)
    if removed:
        logger.info("resourceService: 清理 .staging 过期残留 %d 项", removed)


@serviceUtil.service_stop_wrapper(s_status)
async def shutdown() -> None:
    _reset()


# ─────────────────────────────────────────────────────────────────────────────
# 路径与配置
# ─────────────────────────────────────────────────────────────────────────────


def resources_root() -> str:
    """资源物理根目录。

    **每次调用都读 `appPaths` 模块属性**（而不是 `from appPaths import RESOURCES_ROOT`）：
    测试要 monkeypatch 到临时目录，模块级常量早绑会让人误以为隔离了、实际写进了
    `STORAGE_ROOT`（本机是被 agent 运行时设置过的真实目录）。
    """
    return appPaths.RESOURCES_ROOT


def _staging_dir() -> str:
    return os.path.join(resources_root(), STAGING_DIR_NAME)


def _team_dir(team_id: int) -> str:
    return os.path.join(resources_root(), f"team_{int(team_id)}")


def max_resource_size_bytes() -> int:
    """单文件大小上限（字节）。配置非法（≤0）时回落默认值并告警一次。"""
    global _bad_limit_warned
    try:
        configured = int(configUtil.get_app_config().setting.max_resource_size_mb)
    except Exception:  # 配置未就绪（服务单测 / 早期启动）按默认值走
        return DEFAULT_MAX_RESOURCE_SIZE_MB * 1024 * 1024
    if configured <= 0:
        if not _bad_limit_warned:
            _bad_limit_warned = True
            logger.warning(
                "max_resource_size_mb=%r 非法（须为正整数），回落默认 %d MB",
                configured,
                DEFAULT_MAX_RESOURCE_SIZE_MB,
            )
        return DEFAULT_MAX_RESOURCE_SIZE_MB * 1024 * 1024
    return configured * 1024 * 1024


def blob_path(storage_rel_path: str) -> str:
    """`storage_rel_path` → 宿主绝对路径，并再验一次边界（库里也可能有坏值）。

    库里这个字段只应由 `_storage_rel_path()` 写入（`team_<id>/<2位>/<uuid><ext>`），
    所以「绝对路径 / 空段 / `.` / `..`」本身就是坏数据，一律拒而不是"尽量解释"：
    `os.path.join(root, *"/etc/passwd".split("/"))` 会静默变成 `root/etc/passwd`
    （看起来安全，实际把一次数据损坏变成了一次读写合法路径），不如直接失败。
    """
    segments = storage_rel_path.split("/") if storage_rel_path else []
    if (
        not segments
        or os.path.isabs(storage_rel_path)
        or any(segment in ("", ".", "..") for segment in segments)
    ):
        raise TogoException(
            error_message=f"资源存储路径非法，拒绝访问: {storage_rel_path!r}",
            error_code=ERR_RESOURCE_PATH_INVALID,
        )
    root = resources_root()
    candidate = os.path.join(root, *segments)
    if not resourceUtil.is_path_within(candidate, root):
        raise TogoException(
            error_message=f"资源存储路径非法，拒绝访问: {storage_rel_path}",
            error_code=ERR_RESOURCE_PATH_INVALID,
        )
    return candidate


def _storage_rel_path(team_id: int, token: str, file_name: str) -> str:
    """`team_<id>/<uuid前2位>/<uuid><ext>`（用 `/` 分隔，跨平台一致，落盘时再转）。"""
    return f"team_{int(team_id)}/{token[:2]}/{token}{_ext_of(file_name)}"


def _ext_of(file_name: str) -> str:
    """取落盘用的扩展名：只保留短的字母数字扩展名，其余丢弃。

    `resource_path` 允许 `报告 v2.tar.gz` 这类名字，但**落盘只要一个安全后缀**——
    扩展名会参与后续 `mimetypes` 推断，把整段 `.gz;rm -rf` 拼进文件名毫无意义还有风险。
    """
    ext = os.path.splitext(resourceUtil.sanitize_file_name(file_name)[0] or "")[1].lower()
    if not ext or len(ext) > _MAX_EXT_LEN or not ext[1:].isalnum():
        return ""
    return ext


def is_system_reserved_path(resource_path: str) -> bool:
    """路径是否落在系统保留前缀 `/.system/` 下（`/.system` 本身也算，防「差一层斜杠」绕过）。"""
    path = resource_path or ""
    return path == SYSTEM_RESERVED_PREFIX.rstrip("/") or path.startswith(SYSTEM_RESERVED_PREFIX)


def is_user_writable_path(resource_path: str) -> bool:
    """普通上传能否写入该路径。

    保留前缀下**只**放行聊天附件子目录；其余 `/.system/**` 一律不可写。
    注意这里判的是 `normalize_resource_path` 之后的规范形（恒以 `/` 开头、无 `.`/`..`
    段、无 `//`），所以 `/.system/../x.png` 这类逃逸在规范化阶段就已被拒。
    """
    if not is_system_reserved_path(resource_path):
        return True
    return resource_path.startswith(CHAT_ATTACHMENT_PREFIX)


async def _team_workdir(team_id: int) -> str:
    """团队工作目录（宿主视角），用于校验上传源 / 下载目标是否越界。"""
    gt_team = await gtTeamManager.get_team_by_id(team_id)
    if gt_team is None:
        raise TogoException(
            error_message=f"Team ID '{team_id}' 不存在",
            error_code=ERR_TEAM_NOT_FOUND,
        )
    resolved_root = workspaceUtil.resolve_workspace_root(None)
    return workspaceUtil.resolve_team_workdir(gt_team.name, gt_team.config, resolved_root)


# ─────────────────────────────────────────────────────────────────────────────
# 磁盘小工具（同步实现，调用点包 `asyncio.to_thread`）
# ─────────────────────────────────────────────────────────────────────────────


def _clean_staging(now: Optional[float] = None) -> int:
    """删除 `.staging/` 下**已过期**（mtime 早于 `now - STAGING_STALE_SECONDS`）的条目。

    返回删除数量；不跟随软链接（软链接按链接自身判定 mtime，`unlink` 只删链接）。

    `now` 只给单测注入时钟用：过期判定的边界（刚好等于阈值的条目）要能精确构造，
    靠 `time.sleep` 去等阈值既不快也不可靠。生产调用点不传。

    为什么不是「删全部」：见 `STAGING_STALE_SECONDS` 的注释——共享 `STORAGE_ROOT` 时，
    别的进程正在写的 `.tmp` 会被无条件清空删掉，它的 `os.replace` 随即失败。
    `FileNotFoundError` 单独接住：并发的另一个进程可能已经把同一个条目清掉，
    那不是错误，也不该计进返回值。
    """
    staging = _staging_dir()
    if not os.path.isdir(staging):
        return 0
    cutoff = (time.time() if now is None else now) - STAGING_STALE_SECONDS
    removed = 0
    for entry in os.listdir(staging):
        path = os.path.join(staging, entry)
        try:
            if os.lstat(path).st_mtime > cutoff:
                # 刚被写过 ⇒ 可能正被别的进程使用，本轮不回收
                continue
            if os.path.isdir(path) and not os.path.islink(path):
                shutil.rmtree(path)
            else:
                os.unlink(path)
        except FileNotFoundError:
            continue
        except OSError:
            logger.warning("清理 .staging 残留失败: %s", path, exc_info=True)
            continue
        removed += 1
    return removed


def _write_bytes(path: str, data: bytes) -> int:
    with open(path, "wb") as handle:
        handle.write(data)
    return len(data)


def _copy_file(source: str, target: str) -> int:
    shutil.copyfile(source, target)
    return os.path.getsize(target)


def _sha256_of(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(_CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_unlink(path: str) -> bool:
    """删除单个文件；已不存在也算成功（幂等）。失败只告警，不抛。"""
    try:
        os.unlink(path)
        return True
    except FileNotFoundError:
        return True
    except OSError:
        logger.warning("删除资源文件失败，需人工清理: %s", path, exc_info=True)
        return False


def _remove_tree(path: str) -> bool:
    """递归删除目录；不存在算成功。"""
    if not os.path.lexists(path):
        return True
    try:
        shutil.rmtree(path)
        return True
    except OSError:
        logger.warning("删除资源目录失败，需人工清理: %s", path, exc_info=True)
        return False


# ─────────────────────────────────────────────────────────────────────────────
# 入库主干
# ─────────────────────────────────────────────────────────────────────────────

Writer = Callable[[str], int]


async def _ingest(
    *,
    team_id: int,
    creator_id: int,
    resource_path: Optional[str],
    source_name: str,
    description: str,
    declared_mime: Optional[str],
    writer: Writer,
    allow_system_path: bool = False,
) -> GtResource:
    """通用入库流程：staging 写入 → 校验 → 摘要 → 原子移动 → 写库（失败删盘）。

    `allow_system_path=False`（所有对外上传入口的默认值）时，`/.system/` 保留前缀
    只有聊天附件子目录 `/.system/chat/` 可写，其余一律拒绝（#526）。
    """
    safe_name, name_error = resourceUtil.sanitize_file_name(source_name)
    if name_error or not safe_name:
        raise TogoException(
            error_message=f"源文件名不合法（{name_error or '为空'}）",
            error_code=ERR_RESOURCE_PATH_INVALID,
        )

    normalized, path_error = resourceUtil.normalize_resource_path(resource_path, safe_name)
    if path_error or not normalized:
        raise TogoException(
            error_message=f"资源路径不合法（{path_error or '为空'}）",
            error_code=ERR_RESOURCE_PATH_INVALID,
        )

    if not allow_system_path and not is_user_writable_path(normalized):
        raise TogoException(
            error_message=(
                f"资源路径 '{normalized}' 落在系统保留前缀 '{SYSTEM_RESERVED_PREFIX}' 下，"
                f"不允许普通上传写入（仅 '{CHAT_ATTACHMENT_PREFIX}' 子目录为聊天图片开放）"
            ),
            error_code=ERR_RESOURCE_PATH_RESERVED,
        )

    os.makedirs(_staging_dir(), exist_ok=True)
    token = uuid.uuid4().hex
    staging_path = os.path.join(_staging_dir(), f"{token}.tmp")

    try:
        size = await asyncio.to_thread(writer, staging_path)
        if size <= 0:
            raise TogoException(
                error_message="资源内容为空，不接受空文件",
                error_code=ERR_RESOURCE_EMPTY,
            )
        limit = max_resource_size_bytes()
        if size > limit:
            raise TogoException(
                error_message=(
                    f"资源大小 {size} 字节超过单文件上限 {limit} 字节"
                    f"（{limit // (1024 * 1024)} MB）"
                ),
                error_code=ERR_RESOURCE_TOO_LARGE,
            )
        digest = await asyncio.to_thread(_sha256_of, staging_path)
        mime_type = resourceUtil.detect_mime_type(safe_name, declared_mime)

        rel_path = _storage_rel_path(team_id, token, safe_name)
        final_path = blob_path(rel_path)
        await asyncio.to_thread(os.makedirs, os.path.dirname(final_path), exist_ok=True)
        try:
            await asyncio.to_thread(os.replace, staging_path, final_path)
        except FileNotFoundError:
            # `os.replace` 的 ENOENT 有两种**同形**成因，`rename(2)` 只给 errno、分不出来：
            #   1) 自己刚写的 staging 临时文件被并发的 `_clean_staging` 回收 / 被对端进程消费；
            #   2) 目标团队目录 `team_<id>/` 被并发的团队删除整目录删掉。
            # 两者的可重试性**相反**（前者可重试、后者重试还会重建已删团队目录），因此
            # **不给错误码、不改错误契约**：只留一条可检索标记，异常照旧冒泡
            # （HTTP 500、`error_code` 仍为 null）。
            # 标记名只承载**观察**（在 `replace` 这一步拿到 ENOENT），不宣称成因、不宣称可重试性。
            # 只打 `team_id` + 文件名：绝对路径是用户真实数据目录，不能进日志。
            logger.warning(
                "ingest_replace_enoent team=%s file=%s",
                team_id,
                os.path.basename(staging_path),
            )
            raise
    except BaseException:
        # 失败路径上 staging 与 final 只能有一个存在：
        #   - 写入/校验阶段失败：staging 残留 ⇒ 删 staging；
        #   - `os.replace` 已成功但后面还要写库（本 try 之后）⇒ 由下面的分支处理。
        await asyncio.to_thread(_safe_unlink, staging_path)
        raise

    try:
        return await gtResourceManager.insert_resource(
            team_id=team_id,
            creator_id=creator_id,
            resource_path=normalized,
            mime_type=mime_type,
            size_bytes=size,
            sha256=digest,
            description=(description or "").strip(),
            storage_rel_path=rel_path,
        )
    except BaseException:
        # 写库失败 ⇒ 必须删盘，否则留下一份没有任何库记录的孤儿文件。
        await asyncio.to_thread(_safe_unlink, final_path)
        raise


async def upload_from_bytes(
    *,
    team_id: int,
    creator_id: int,
    data: bytes,
    source_name: str,
    resource_path: Optional[str] = None,
    description: str = "",
    mime_type: Optional[str] = None,
    allow_system_path: bool = False,
) -> GtResource:
    """从内存字节入库（HTTP multipart 上传走这里）。"""
    if not data:
        raise TogoException(
            error_message="资源内容为空，不接受空文件",
            error_code=ERR_RESOURCE_EMPTY,
        )
    return await _ingest(
        team_id=team_id,
        creator_id=creator_id,
        resource_path=resource_path,
        source_name=source_name,
        description=description,
        declared_mime=mime_type,
        writer=lambda path: _write_bytes(path, data),
        allow_system_path=allow_system_path,
    )


async def upload_from_host_path(
    *,
    team_id: int,
    creator_id: int,
    file_path: str,
    resource_path: Optional[str] = None,
    description: str = "",
    mime_type: Optional[str] = None,
    allow_system_path: bool = False,
) -> GtResource:
    """从宿主路径入库（Agent 在宿主环境上传走这里）。

    源路径可以是宿主上**任意位置**（不再要求落在团队工作目录内，#442）：唯一的门槛是
    「存在且是普通文件」。软链接按 `realpath` 之后的落点判，所以指向普通文件的软链接
    也会被接受。
    """
    source = os.path.realpath(os.path.expanduser(file_path))
    if not os.path.isfile(source):
        raise TogoException(
            error_message=f"上传源不存在或不是普通文件: {file_path}",
            error_code=ERR_RESOURCE_SOURCE_INVALID,
        )
    return await _ingest(
        team_id=team_id,
        creator_id=creator_id,
        resource_path=resource_path,
        source_name=os.path.basename(source),
        description=description,
        declared_mime=mime_type,
        writer=lambda path: _copy_file(source, path),
        allow_system_path=allow_system_path,
    )


# ─────────────────────────────────────────────────────────────────────────────
# 查询 / 下载 / 删除
# ─────────────────────────────────────────────────────────────────────────────


async def _require_resource(team_id: int, resource_id: int) -> GtResource:
    """取单条；不存在或不属于该团队一律 `resource_not_found`。

    统一错误码是刻意的：分开报「不存在」和「不是你团队的」等于告诉调用方
    「这个 id 在别处存在」，给跨团队枚举提供了免费的探查信号。
    """
    resource = await gtResourceManager.get_resource(team_id, int(resource_id))
    if resource is None:
        raise TogoException(
            error_message=f"资源不存在: {resource_id}",
            error_code=ERR_RESOURCE_NOT_FOUND,
        )
    return resource


async def get_resource(team_id: int, resource_id: int) -> dict:
    """按 `(team_id, id)` 取元数据（对外 JSON，不含 `storage_rel_path`）。"""
    resource = await _require_resource(team_id, resource_id)
    return resource.to_json()


async def list_resources(
    team_id: int,
    *,
    prefix: Optional[str] = None,
    mime_type: Optional[str] = None,
    creator_id: Optional[int] = None,
    keyword: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
    include_system: bool = False,
) -> dict:
    """分页列表 + 同口径总数（`items` / `total` 一次给全，调用方不用再算）。

    `include_system=False`（默认）时排除系统保留前缀 `/.system/%`（#526）：聊天图片
    不进「设置 → 资源管理」。列表与总数**必须**传同一个值，否则会出现「列表不含、
    总数含」的对不上读数。
    """
    rows = await gtResourceManager.list_resources(
        team_id,
        prefix=prefix,
        mime_type=mime_type,
        creator_id=creator_id,
        keyword=keyword,
        limit=limit,
        offset=offset,
        include_system=include_system,
    )
    total = await gtResourceManager.count_resources(
        team_id,
        prefix=prefix,
        mime_type=mime_type,
        creator_id=creator_id,
        keyword=keyword,
        include_system=include_system,
    )
    return {
        "items": [row.to_json() for row in rows],
        "total": total,
        "limit": max(0, int(limit)),
        "offset": max(0, int(offset)),
    }


async def build_chat_attachments(team_id: int, resource_ids: list[int]) -> list[dict]:
    """把前端传来的 `resource_ids` 校验并构造成**可信**的附件元信息列表（#526）。

    校验四件事（设计 step2 §2.3-1，全部以服务端 `resources` 表为准，不信前端传的
    path/mime）：

    1. 数量：去重后不超过 `MAX_CHAT_ATTACHMENT_COUNT`；
    2. 归属：每个 id 都必须属于当前团队 —— 跨团队与不存在统一报 `resource_not_found`，
       避免用报错文案当「这个 id 在别处存在」的探查信号（与 `_require_resource` 同口径）；
    3. 类型：`mime_type` 命中图片白名单；
    4. 元信息：`filename` 取 `resource_path` 末段、`mime_type` 取库里记录（去参数、小写）。

    返回顺序与入参一致（同一张图重复出现只保留一次，按首次出现的位置）。
    """
    unique_ids: list[int] = []
    for raw_id in resource_ids or []:
        try:
            resource_id = int(raw_id)
        except (TypeError, ValueError):
            raise TogoException(
                error_message=f"资源 ID 不是整数: {raw_id!r}",
                error_code=ERR_RESOURCE_PATH_INVALID,
            )
        if resource_id <= 0:
            raise TogoException(
                error_message=f"资源 ID 必须是正整数: {resource_id}",
                error_code=ERR_RESOURCE_PATH_INVALID,
            )
        if resource_id not in unique_ids:
            unique_ids.append(resource_id)

    if not unique_ids:
        return []
    if len(unique_ids) > MAX_CHAT_ATTACHMENT_COUNT:
        raise TogoException(
            error_message=(
                f"单条消息最多携带 {MAX_CHAT_ATTACHMENT_COUNT} 张图片，"
                f"本次提交了 {len(unique_ids)} 个资源"
            ),
            error_code=ERR_CHAT_ATTACHMENT_TOO_MANY,
        )

    rows = await gtResourceManager.get_resources_by_ids(team_id, unique_ids)
    missing = [resource_id for resource_id in unique_ids if resource_id not in rows]
    if missing:
        raise TogoException(
            error_message=f"资源不存在或不属于当前团队: {missing}",
            error_code=ERR_RESOURCE_NOT_FOUND,
        )

    attachments: list[dict] = []
    for resource_id in unique_ids:
        row = rows[resource_id]
        base_mime = (row.mime_type or "").split(";", 1)[0].strip().lower()
        if base_mime not in CHAT_ATTACHMENT_MIME_ALLOWLIST:
            raise TogoException(
                error_message=(
                    f"资源 {resource_id} 的类型 '{row.mime_type}' 不是可发送的图片类型"
                    f"（仅支持 {'/'.join(sorted(CHAT_ATTACHMENT_MIME_ALLOWLIST))}）"
                ),
                error_code=ERR_CHAT_ATTACHMENT_NOT_IMAGE,
            )
        attachments.append({
            "resource_id": row.id,
            "filename": os.path.basename(row.resource_path or ""),
            "mime_type": base_mime,
        })
    return attachments


async def download_to_agent(
    *,
    team_id: int,
    agent_workdir: str,
    resource_id: int,
    dest_path: Optional[str] = None,
    overwrite: bool = False,
) -> dict:
    """把资源文件复制到指定路径（省略 `dest_path` 时落在 Agent 工作区），返回落地路径。

    `dest_path` 相对则相对 `agent_workdir`；绝对路径可以指向宿主上**任意位置**
    （不再要求落在 Agent 工作目录内，#442）。仍保留：目标不能是目录、已存在且未显式
    `overwrite` 仍拒。
    """
    resource = await _require_resource(team_id, resource_id)
    source = blob_path(resource.storage_rel_path)
    if not os.path.isfile(source):
        raise TogoException(
            error_message=f"资源文件已丢失，请重新上传: {resource.resource_path}",
            error_code=ERR_RESOURCE_BLOB_MISSING,
        )

    root = os.path.realpath(agent_workdir)
    default_name = resource.resource_path.rsplit("/", 1)[-1]
    raw_target = dest_path or default_name
    target = raw_target if os.path.isabs(raw_target) else os.path.join(root, raw_target)
    target = os.path.realpath(target)
    if os.path.isdir(target):
        raise TogoException(
            error_message=f"下载目标是一个目录，请指定文件名: {target}",
            error_code=ERR_RESOURCE_DEST_INVALID,
        )
    if os.path.exists(target) and not overwrite:
        raise TogoException(
            error_message=f"目标文件已存在，如需覆盖请显式开启 overwrite: {target}",
            error_code=ERR_RESOURCE_EXISTS,
        )

    await asyncio.to_thread(os.makedirs, os.path.dirname(target), exist_ok=True)
    await asyncio.to_thread(shutil.copyfile, source, target)
    return {"resource": resource.to_json(), "path": target}


async def delete_resource(*, team_id: int, resource_id: int, actor_id: int) -> dict:
    """删除资源：Agent 只能删自己创建的，Operator（`-1`）可删任意。

    顺序是**先删库、后删盘**：见模块 docstring。
    """
    resource = await _require_resource(team_id, resource_id)
    # `SpecialAgent` 是普通 `Enum`（不是 IntEnum），`actor_id != SpecialAgent.OPERATOR`
    # 会**恒真**（`-1 == enum 成员` 永远为假）⇒ Operator 反而删不了任何资源。
    # 必须比 `.value`（仓里 agentTurnRunner / taskService 同写法）。
    if actor_id != SpecialAgent.OPERATOR.value and resource.creator_id != actor_id:
        raise TogoException(
            error_message=(
                f"只能删除自己创建的资源（资源 {resource_id} 的创建者为 "
                f"{resource.creator_id}，调用者 {actor_id}）"
            ),
            error_code=ERR_RESOURCE_DELETE_FORBIDDEN,
        )

    removed = await gtResourceManager.delete_resource(team_id, resource_id)
    if removed != 1:
        # 并发删除：`_require_resource` 之后被别人删掉了，按「不存在」返回，不当异常。
        raise TogoException(
            error_message=f"资源不存在: {resource_id}",
            error_code=ERR_RESOURCE_NOT_FOUND,
        )
    blob_removed = await asyncio.to_thread(_safe_unlink, blob_path(resource.storage_rel_path))
    if not blob_removed:
        logger.warning(
            "资源记录已删除但文件残留（团队 %s 资源 %s）: %s",
            team_id,
            resource_id,
            resource.storage_rel_path,
        )
    return {"deleted": 1, "blob_removed": blob_removed}


async def open_content(team_id: int, resource_id: int) -> tuple[GtResource, str]:
    """给 HTTP `content` 接口用的「元数据 + 绝对路径」；文件缺失报 `resource_blob_missing`。

    只负责定位，不做分块读：流式输出与响应头策略属于对外入口（任务 7）。
    """
    resource = await _require_resource(team_id, resource_id)
    path = blob_path(resource.storage_rel_path)
    if not os.path.isfile(path):
        raise TogoException(
            error_message=f"资源文件已丢失，请重新上传: {resource.resource_path}",
            error_code=ERR_RESOURCE_BLOB_MISSING,
        )
    return resource, path


# ─────────────────────────────────────────────────────────────────────────────
# 团队生命周期联动（任务 5 的服务侧实现）
# ─────────────────────────────────────────────────────────────────────────────


async def delete_all_team_resources(team_id: int) -> dict:
    """清空某团队的全部资源：库记录 + 物理目录（团队删除 / 数据清空共用）。

    先删库再删目录：目录删失败不影响「团队已不存在」这个结论，剩下的孤儿文件
    由下次 startup 的 `.staging` 清扫之外的人工/运维处理，并在日志里留痕。
    整个 `team_<id>/` 目录直接删，比按 `storage_rel_path` 逐个删更彻底——
    库里没有记录的历史遗留文件（旧版本、异常中断）也能一次清掉。
    """
    storage_paths = await gtResourceManager.list_all_storage_paths(team_id)
    records = await gtResourceManager.delete_by_team(team_id)
    dir_removed = await asyncio.to_thread(_remove_tree, _team_dir(team_id))
    logger.info(
        "清空团队资源: team_id=%s, 记录=%d, 文件=%d, 目录已删=%s",
        team_id,
        records,
        len(storage_paths),
        dir_removed,
    )
    return {
        "records": records,
        "files": len(storage_paths),
        "dir_removed": dir_removed,
    }


# ─────────────────────────────────────────────────────────────────────────────
# 容器环境桥接（任务 4）
#
# 三路分派，先看路径再看环境：
#   1. 宿主（`ExecEnv.HOST`）：直接读宿主路径（任意宿主路径，#442 起不再限定工作目录）；
#   2. 受管容器的两个挂载点：`/workspace/self` → `agent_workdir`、
#      `/workspace/team_shared` → `<team_workdir>/shared`，**映射回宿主处理**，
#      不绕 docker（挂载点本来就是同一份文件）；`team_shared` 只允许读，不允许写；
#   3. 容器私有路径 / 外部容器：`docker cp` 的 TAR 流双向传输。
# ─────────────────────────────────────────────────────────────────────────────


def _under(container_path: str, mount: str) -> Optional[str]:
    """`container_path` 在 `mount` 之下时返回相对部分（`""` 表示就是挂载点本身）。"""
    if container_path == mount:
        return ""
    prefix = mount.rstrip("/") + "/"
    if container_path.startswith(prefix):
        return container_path[len(prefix):]
    return None


def map_container_path_to_host(
    container_path: str,
    *,
    agent_workdir: str,
    shared_workdir: str,
) -> tuple[Optional[str], Optional[str]]:
    """把受管容器的挂载路径映射回宿主，返回 `(宿主路径, 挂载名)`；非挂载返回 `(None, None)`。

    只映射**两个已知挂载点**，不做任何"猜"：
    - `/workspace/self` → Agent 私有目录；
    - `/workspace/team_shared` → 团队共享目录。
    其余路径（`/tmp/x`、`/app/data` 等）属于容器私有空间，必须走 `docker cp`。
    """
    relative = _under(container_path, CONTAINER_SELF_MOUNT_PATH)
    if relative is not None:
        if not relative:
            return None, None  # 目录本身不能当文件传
        return os.path.join(agent_workdir, *relative.split("/")), "self"
    relative = _under(container_path, CONTAINER_SHARED_MOUNT_PATH)
    if relative is not None:
        if not relative:
            return None, None
        return os.path.join(shared_workdir, *relative.split("/")), "shared"
    return None, None


def _require_within_mount(
    host_path: str, root: str, *, message: str, error_code: str
) -> None:
    """容器模式下的挂载边界（#442）。

    宿主侧的目录边界已按 Operator 授权去掉（任意宿主路径都可上传/下载），但**容器里的
    Agent 只应看到它自己挂载的那两个目录**：`/workspace/self/../../../etc/hosts` 映射回
    宿主就是 `<agent_workdir>/../../../etc/hosts`，若这里不再判一次，容器隔离在这条通道
    上就等于没有——那超出了「去掉上传源/下载目标限制」的授权范围。

    宿主模式（`ExecEnv.HOST`）不走本函数。
    """
    if resourceUtil.is_path_within(os.path.realpath(host_path), os.path.realpath(root)):
        return
    raise TogoException(error_message=message, error_code=error_code)


def extract_single_tar_member(
    payload: bytes,
    *,
    limit_bytes: int,
) -> tuple[str, bytes]:
    """从 `docker cp <cid>:<path> -` 的 TAR 流里取出唯一成员，逐项拦截。

    为什么必须自己解析而不是"解包后看结果"：`docker cp` 对目录、软链接是**正常的
    成功返回**（它会把目录打包、把软链接打成 symlink 成员）。不先看 Header 的话，
    `upload_resource('/etc')` 会得到一个"上传成功、内容是空"的假象，而
    `upload_resource('/工作目录/link_to_setting.json')` 会把 symlink 目标的内容
    当作资源内容落地——两条路都能绕过宿主侧的 `realpath` 检查（那是宿主路径，
    压进 TAR 之后就没有路径语义了）。
    """
    try:
        with tarfile.open(fileobj=io.BytesIO(payload), mode="r:") as archive:
            members = archive.getmembers()
            if not members:
                raise TogoException(
                    error_message="容器内路径不是可上传的文件（空归档）",
                    error_code=ERR_RESOURCE_SOURCE_INVALID,
                )
            if len(members) > 1:
                raise TogoException(
                    error_message=(
                        f"容器内路径不是单个文件（归档含 {len(members)} 个成员），"
                        "请指定具体文件路径"
                    ),
                    error_code=ERR_RESOURCE_SOURCE_INVALID,
                )
            member = members[0]
            if member.isdir():
                raise TogoException(
                    error_message=f"不支持上传目录: {member.name}",
                    error_code=ERR_RESOURCE_SOURCE_INVALID,
                )
            if member.issym() or member.islnk():
                raise TogoException(
                    error_message=(
                        f"不支持上传软链接: {member.name}"
                        "（软链接可以指向容器内任意位置，等同于绕过路径校验）"
                    ),
                    error_code=ERR_RESOURCE_SOURCE_INVALID,
                )
            if not member.isfile():
                raise TogoException(
                    error_message=f"不支持上传非普通文件（设备/管道等）: {member.name}",
                    error_code=ERR_RESOURCE_SOURCE_INVALID,
                )
            if member.size <= 0:
                raise TogoException(
                    error_message="资源内容为空，不接受空文件",
                    error_code=ERR_RESOURCE_EMPTY,
                )
            if member.size > limit_bytes:
                raise TogoException(
                    error_message=(
                        f"资源大小 {member.size} 字节超过单文件上限 {limit_bytes} 字节"
                        f"（{limit_bytes // (1024 * 1024)} MB）"
                    ),
                    error_code=ERR_RESOURCE_TOO_LARGE,
                )
            extracted = archive.extractfile(member)
            assert extracted is not None  # isfile() 已保证可解出
            data = extracted.read()
    except TogoException:
        raise
    except tarfile.TarError as exc:
        raise TogoException(
            error_message=f"容器内文件读取失败（TAR 解析错误）: {exc}",
            error_code=ERR_RESOURCE_SOURCE_INVALID,
        ) from exc

    if len(data) != member.size:
        raise TogoException(
            error_message=(
                f"容器内文件读取不完整（声明 {member.size} 字节，实读 {len(data)} 字节）"
            ),
            error_code=ERR_RESOURCE_SOURCE_INVALID,
        )
    # 只取 basename：`docker cp` 会带上容器内的目录结构，落盘名不该沿用。
    return os.path.basename(member.name) or "resource.bin", data


def build_single_file_tar(file_name: str, data: bytes) -> bytes:
    """构造只含一个普通文件的 TAR，供 `docker cp - <cid>:<dir>` 使用。"""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        info = tarfile.TarInfo(name=file_name)
        info.size = len(data)
        info.mode = 0o644
        archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


async def _read_container_tar(
    cli: DockerCli,
    container_id: str,
    container_path: str,
    *,
    limit_bytes: int,
) -> bytes:
    """`docker cp <cid>:<path> -` 读回 TAR 字节，超过 `limit + 余量` 立即中止。

    **超时与取消都按进程组回收**：直接复用 `DockerCli._terminate`（它处理
    `start_new_session=True` 的整组 kill + wait 回收），不在这里另写一套。
    读取是分块的：超过上限就杀掉子进程、不再往下读——否则一个 10 GB 的容器内文件
    会先把内存吃光再报"超限"。
    """
    argv = [cli.binary_path, "cp", f"{container_id}:{container_path}", "-"]
    process = await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        # 独立进程组：超时要按组杀（docker 派生的孙进程仍持有 stdout 管道）。
        start_new_session=True,
    )
    hard_cap = limit_bytes + _TAR_SLACK_BYTES
    collected = bytearray()
    try:
        while True:
            chunk = await asyncio.wait_for(
                process.stdout.read(_READ_CHUNK), timeout=_CONTAINER_COPY_TIMEOUT_SEC
            )
            if not chunk:
                break
            collected += chunk
            if len(collected) > hard_cap:
                await DockerCli._terminate(process)
                raise TogoException(
                    error_message=(
                        f"容器内文件超过单文件上限 {limit_bytes} 字节"
                        f"（{limit_bytes // (1024 * 1024)} MB），已中止读取"
                    ),
                    error_code=ERR_RESOURCE_TOO_LARGE,
                )
        stderr_bytes = await asyncio.wait_for(
            process.stderr.read(), timeout=_CONTAINER_COPY_TIMEOUT_SEC
        )
        await asyncio.wait_for(process.wait(), timeout=_CONTAINER_COPY_TIMEOUT_SEC)
    except asyncio.TimeoutError:
        await DockerCli._terminate(process)
        raise TogoException(
            error_message=f"从容器读取文件超时（{_CONTAINER_COPY_TIMEOUT_SEC}s）: {container_path}",
            error_code=ERR_CONTAINER_UNAVAILABLE,
        ) from None
    except asyncio.CancelledError:
        await DockerCli._terminate(process)
        raise
    except BaseException:
        await DockerCli._terminate(process)
        raise

    if process.returncode != 0:
        message = (stderr_bytes or b"").decode("utf-8", errors="replace").strip()
        raise TogoException(
            error_message=(
                f"容器内文件读取失败（docker cp 退出码 {process.returncode}）"
                f"{': ' + message if message else ''}"
            ),
            error_code=ERR_RESOURCE_SOURCE_INVALID,
        )
    return bytes(collected)


def _container_target(agent_id: int) -> tuple[ExecEnv, Optional[str]]:
    """读取 Agent 当前执行环境；容器环境必须带容器 ID。"""
    from service import agentService  # 延迟导入：避免与 funcToolService 形成导入环

    state = agentService.get_exec_env_state(agent_id)
    if state.exec_env != ExecEnv.CONTAINER:
        return ExecEnv.HOST, None
    if not state.current_container_id:
        raise TogoException(
            error_message=f"Agent {agent_id} 处于容器环境但缺少容器 ID，无法定位文件",
            error_code=ERR_CONTAINER_UNAVAILABLE,
        )
    return ExecEnv.CONTAINER, state.current_container_id


def _docker_cli() -> DockerCli:
    from service import containerService  # 延迟导入：保持模块导入期无 docker 依赖

    return containerService.get_cli()


async def _upload_from_container(
    *,
    team_id: int,
    creator_id: int,
    container_id: str,
    container_path: str,
    resource_path: Optional[str],
    description: str,
    mime_type: Optional[str],
    limit_bytes: int,
) -> GtResource:
    payload = await _read_container_tar(
        _docker_cli(), container_id, container_path, limit_bytes=limit_bytes
    )
    source_name, data = extract_single_tar_member(payload, limit_bytes=limit_bytes)
    return await _ingest(
        team_id=team_id,
        creator_id=creator_id,
        resource_path=resource_path,
        source_name=source_name,
        description=description,
        declared_mime=mime_type,
        writer=lambda path: _write_bytes(path, data),
    )


async def upload_from_agent(
    *,
    team_id: int,
    creator_id: int,
    agent_id: int,
    file_path: str,
    agent_workdir: str,
    resource_path: Optional[str] = None,
    description: str = "",
    mime_type: Optional[str] = None,
) -> GtResource:
    """Agent 侧上传的统一入口：按执行环境与路径分派（见本节开头的三路分派）。"""
    exec_env, container_id = _container_target(agent_id)
    if exec_env == ExecEnv.HOST:
        return await upload_from_host_path(
            team_id=team_id,
            creator_id=creator_id,
            file_path=file_path,
            resource_path=resource_path,
            description=description,
            mime_type=mime_type,
        )

    assert container_id is not None
    shared_workdir = workspaceUtil.resolve_shared_workdir(await _team_workdir(team_id))
    host_path, mount = map_container_path_to_host(
        file_path, agent_workdir=agent_workdir, shared_workdir=shared_workdir
    )
    if mount is not None:
        assert host_path is not None
        # 挂载点就是同一份文件：直接按宿主路径处理，不必绕 docker。
        # `resource_path` 传原值（不拿容器路径兜底）：`/workspace/self/x` 是容器内部
        # 布局，漏进逻辑路径会让同一次上传在容器/宿主两种环境下得到不同的路径。
        if mount == "self":
            _require_within_mount(
                host_path,
                agent_workdir,
                message=(
                    f"容器内上传源必须位于 {CONTAINER_SELF_MOUNT_PATH} 内: {file_path}"
                ),
                error_code=ERR_RESOURCE_SOURCE_INVALID,
            )
        else:
            _require_within_mount(
                host_path,
                shared_workdir,
                message=(
                    f"容器内上传源必须位于 {CONTAINER_SHARED_MOUNT_PATH} 内: {file_path}"
                ),
                error_code=ERR_RESOURCE_SOURCE_INVALID,
            )
        return await upload_from_host_path(
            team_id=team_id,
            creator_id=creator_id,
            file_path=host_path,
            resource_path=resource_path,
            description=description,
            mime_type=mime_type,
        )

    if not os.path.isabs(file_path):
        raise TogoException(
            error_message=(
                f"容器内上传必须使用绝对路径（收到相对路径 {file_path!r}）："
                "相对路径会按容器的工作目录解释，宿主侧无法判定它到底指向哪里"
            ),
            error_code=ERR_RESOURCE_SOURCE_INVALID,
        )
    return await _upload_from_container(
        team_id=team_id,
        creator_id=creator_id,
        container_id=container_id,
        container_path=file_path,
        resource_path=resource_path,
        description=description,
        mime_type=mime_type,
        limit_bytes=max_resource_size_bytes(),
    )


async def _container_path_exists(cli: DockerCli, container_id: str, path: str) -> bool:
    """`docker exec test -e`：退出码 1 表示不存在（不算错误），其余错误照抛。"""
    try:
        await cli.run(["exec", container_id, "test", "-e", path], timeout_sec=30.0)
        return True
    except DockerCliError as exc:
        if exc.returncode == 1:
            return False
        raise TogoException(
            error_message=f"容器内路径探测失败: {exc.error_message}",
            error_code=ERR_CONTAINER_UNAVAILABLE,
        ) from exc


async def download_to_agent_env(
    *,
    team_id: int,
    agent_id: int,
    agent_workdir: str,
    resource_id: int,
    dest_path: Optional[str] = None,
    overwrite: bool = False,
) -> dict:
    """Agent 侧下载的统一入口：宿主 / 受管容器挂载 / 容器私有路径三路分派。"""
    resource = await _require_resource(team_id, resource_id)
    exec_env, container_id = _container_target(agent_id)
    if exec_env == ExecEnv.HOST:
        return await download_to_agent(
            team_id=team_id,
            agent_workdir=agent_workdir,
            resource_id=resource_id,
            dest_path=dest_path,
            overwrite=overwrite,
        )

    assert container_id is not None
    shared_workdir = workspaceUtil.resolve_shared_workdir(await _team_workdir(team_id))
    default_name = resource.resource_path.rsplit("/", 1)[-1]
    raw_target = dest_path or default_name
    host_path, mount = map_container_path_to_host(
        raw_target, agent_workdir=agent_workdir, shared_workdir=shared_workdir
    )
    if mount == "shared":
        raise TogoException(
            error_message=(
                "`/workspace/team_shared` 是团队共享目录，不允许写入资源"
                "（请下载到 `/workspace/self` 下）"
            ),
            error_code=ERR_RESOURCE_DEST_INVALID,
        )
    if mount == "self":
        assert host_path is not None
        _require_within_mount(
            host_path,
            agent_workdir,
            message=(
                f"容器内下载目标必须位于 {CONTAINER_SELF_MOUNT_PATH} 内: {raw_target}"
            ),
            error_code=ERR_RESOURCE_DEST_INVALID,
        )
        return await download_to_agent(
            team_id=team_id,
            agent_workdir=agent_workdir,
            resource_id=resource_id,
            dest_path=host_path,
            overwrite=overwrite,
        )
    if not os.path.isabs(raw_target):
        # 相对路径默认落在 Agent 私有工作区（与宿主环境语义一致）。
        # 容器模式下这条同样会写到宿主：`../../x.csv` 必须一样拦在挂载目录内。
        _require_within_mount(
            os.path.join(agent_workdir, raw_target),
            agent_workdir,
            message=(
                f"容器内下载目标必须位于 {CONTAINER_SELF_MOUNT_PATH} 内: {raw_target}"
            ),
            error_code=ERR_RESOURCE_DEST_INVALID,
        )
        return await download_to_agent(
            team_id=team_id,
            agent_workdir=agent_workdir,
            resource_id=resource_id,
            dest_path=raw_target,
            overwrite=overwrite,
        )

    return await _download_to_container(
        resource=resource,
        container_id=container_id,
        container_path=raw_target,
        overwrite=overwrite,
    )


async def _download_to_container(
    *,
    resource: GtResource,
    container_id: str,
    container_path: str,
    overwrite: bool,
) -> dict:
    """把资源文件以 TAR 流送进容器（`docker cp - <cid>:<dir>`）。"""
    source = blob_path(resource.storage_rel_path)
    if not os.path.isfile(source):
        raise TogoException(
            error_message=f"资源文件已丢失，请重新上传: {resource.resource_path}",
            error_code=ERR_RESOURCE_BLOB_MISSING,
        )
    cli = _docker_cli()
    if not overwrite and await _container_path_exists(cli, container_id, container_path):
        raise TogoException(
            error_message=f"容器内目标已存在，如需覆盖请显式开启 overwrite: {container_path}",
            error_code=ERR_RESOURCE_EXISTS,
        )

    file_name = os.path.basename(container_path) or resource.resource_path.rsplit("/", 1)[-1]
    data = await asyncio.to_thread(lambda: open(source, "rb").read())
    tar_bytes = build_single_file_tar(file_name, data)
    target_dir = os.path.dirname(container_path) or "/"
    try:
        await cli.run(
            ["cp", "-", f"{container_id}:{target_dir}"],
            timeout_sec=_CONTAINER_COPY_TIMEOUT_SEC,
            stdin_data=tar_bytes,
        )
    except DockerCliError as exc:
        raise TogoException(
            error_message=f"写入容器失败: {exc.error_message}",
            error_code=ERR_CONTAINER_UNAVAILABLE,
        ) from exc
    return {
        "resource": resource.to_json(),
        "path": f"{container_id}:{container_path}",
        "container_id": container_id,
    }
