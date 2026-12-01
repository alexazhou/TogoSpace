"""团队资源服务（#433，设计任务 3–4）。

设计依据：`docs/design/2026-12-02-resource-storage/step2_technical.md` §2.1 / §3。

**物理布局**

    <RESOURCES_ROOT>/                 # appPaths.RESOURCES_ROOT（派生自 STORAGE_ROOT）
    ├── .staging/                     # 上传临时区；startup 清空残留
    └── team_<team_id>/<uuid前2位>/<uuid><ext>

**写删一致性（两个方向都守）**

- 写：先落 `.staging/<uuid>.tmp` → 校验非空/超限 → 算 SHA-256 → `os.replace` 原子移入
  最终路径 → 写库；**写库失败必须删盘**，否则留下一份谁都查不到的孤儿文件。
- 删：**先删库再删盘**。反过来的话，删盘成功、删库失败会留下「列表里有、下载 404」
  的鬼记录；先删库后即使删盘失败，最多是磁盘上一份无人引用的文件（可被后续清扫）。

**为什么路径校验用 `realpath`**

`resource_path` 决定的是**逻辑**路径，但上传源是宿主/容器里的**真实**路径。软链接
`ln -s ../../setting.json report.csv` 在 `abspath` 下完全合法，`realpath` 才能看出
它逃出了团队工作目录。同理，`storage_rel_path` 从库里读回来也要再验一次边界
（库被外部改过 / 迁移异常时，不能让一个 `../..` 直接把删除操作指到别处）。

**不在本层做的事**

- 不做 HTTP 分块输出与 `Content-Disposition`（`resourceController`，任务 7）；
- 不做 Agent 工具签名与 console 命令（`tools.py`，任务 6）；
- 不做 MIME 的安全性降级（那是「对外输出」的策略，任务 7 按响应头处理）。
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import shutil
import uuid
from typing import Callable, Optional

import appPaths
from constants import SpecialAgent
from dal.db import gtResourceManager, gtTeamManager
from exception import TogoException
from model.coreModel.serviceStatus import ServiceStatusInfo
from model.dbModel.gtResource import GtResource
from service import serviceUtil
from util import configUtil, resourceUtil, workspaceUtil

logger = logging.getLogger(__name__)

s_status = ServiceStatusInfo(name="resourceService")

#: 上传临时目录（相对 RESOURCES_ROOT）。隐藏目录，避免与 `team_<id>/` 同名冲突。
STAGING_DIR_NAME = ".staging"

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
    """建目录（含 `.staging/`）并清掉上次进程残留的临时文件。

    残留来源是「进程在 `.staging` 写完、`os.replace` 之前被杀」：那种文件既没有库记录
    也没有最终路径，只能靠启动清扫回收——不扫就会一直占盘且永远没人引用。
    """
    root = resources_root()
    os.makedirs(root, exist_ok=True)
    os.makedirs(_staging_dir(), exist_ok=True)
    removed = await asyncio.to_thread(_clean_staging)
    if removed:
        logger.info("resourceService: 清理 .staging 残留 %d 项", removed)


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


def _clean_staging() -> int:
    """删除 `.staging/` 下所有条目，返回删除数量（不跟随软链接）。"""
    staging = _staging_dir()
    if not os.path.isdir(staging):
        return 0
    removed = 0
    for entry in os.listdir(staging):
        path = os.path.join(staging, entry)
        try:
            if os.path.isdir(path) and not os.path.islink(path):
                shutil.rmtree(path)
            else:
                os.unlink(path)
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
) -> GtResource:
    """通用入库流程：staging 写入 → 校验 → 摘要 → 原子移动 → 写库（失败删盘）。"""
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
        await asyncio.to_thread(os.replace, staging_path, final_path)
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
    )


async def upload_from_host_path(
    *,
    team_id: int,
    creator_id: int,
    file_path: str,
    resource_path: Optional[str] = None,
    description: str = "",
    mime_type: Optional[str] = None,
) -> GtResource:
    """从宿主路径入库（Agent 在宿主环境上传走这里）。

    源文件必须落在**团队工作目录**内（含 `shared/` 与 `agent/<name>/`）：只校验
    「存在且是普通文件」等于允许 Agent 用 `upload_resource` 把 `setting.json`、
    `data.db` 或宿主上任意文件搬进团队可见区。
    """
    source = os.path.realpath(os.path.expanduser(file_path))
    team_workdir = os.path.realpath(await _team_workdir(team_id))
    if not resourceUtil.is_path_within(source, team_workdir):
        raise TogoException(
            error_message=(
                f"上传源必须位于团队工作目录内: {file_path}"
                f"（团队工作目录 {team_workdir}）"
            ),
            error_code=ERR_RESOURCE_SOURCE_INVALID,
        )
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
) -> dict:
    """分页列表 + 同口径总数（`items` / `total` 一次给全，调用方不用再算）。"""
    rows = await gtResourceManager.list_resources(
        team_id,
        prefix=prefix,
        mime_type=mime_type,
        creator_id=creator_id,
        keyword=keyword,
        limit=limit,
        offset=offset,
    )
    total = await gtResourceManager.count_resources(
        team_id,
        prefix=prefix,
        mime_type=mime_type,
        creator_id=creator_id,
        keyword=keyword,
    )
    return {
        "items": [row.to_json() for row in rows],
        "total": total,
        "limit": max(0, int(limit)),
        "offset": max(0, int(offset)),
    }


async def download_to_agent(
    *,
    team_id: int,
    agent_workdir: str,
    resource_id: int,
    dest_path: Optional[str] = None,
    overwrite: bool = False,
) -> dict:
    """把资源文件复制到 Agent 工作区，返回落地路径。

    `dest_path` 相对则相对 `agent_workdir`；绝对路径也**必须落在其内**——否则这个
    工具就成了「把任意团队资源写到宿主任意位置」的跳板。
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
    if not resourceUtil.is_path_within(target, root):
        raise TogoException(
            error_message=(
                f"下载目标必须位于 Agent 工作目录内: {dest_path}（工作目录 {root}）"
            ),
            error_code=ERR_RESOURCE_DEST_INVALID,
        )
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
