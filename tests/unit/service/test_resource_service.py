"""`resourceService` 宿主环境回归测试（#433 任务 3 验收）。

跑法与 DAL 测试同源：真迁移建库 + `ormService.AioSqliteDatabase`（线上同款异步库），
资源根目录用 `monkeypatch` 指到 tmp（`appPaths.RESOURCES_ROOT` 在本机会指向 agent
运行时的真实 `~/.togospace`，不隔离就等于往生产目录写测试垃圾）。

覆盖的**造红点**（每条都在交付说明里给读数）：

- 写库失败 ⇒ 不得残留孤儿文件（`test_insert_failure_leaves_no_orphan_blob`）；
- 删盘失败 ⇒ 库记录必须已经删掉（`test_delete_removes_record_before_blob`）；
- 上传源 / 下载目标**不再受目录边界限制**（#442 放开）：任意宿主路径可用，软链接与
  `../` 也会被接受；保留的门槛是「源须存在且是普通文件」「目标不能是目录」「已存在且
  未开 overwrite 仍拒」；
- 跨团队 / 他人资源 ⇒ 一律 `resource_not_found` / `resource_delete_forbidden`。
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from types import SimpleNamespace

import pytest

import db as db_tool
from constants import SpecialAgent
from dal.db import gtResourceManager
from exception import TogoException
from service import resourceService
from util import configUtil

from tests.unit.service.conftest import AGENT_ID, OTHER_AGENT_ID, OTHER_TEAM_ID, TEAM_ID  # noqa: E402


def _set_limit(monkeypatch, mb: int) -> None:
    monkeypatch.setattr(
        configUtil,
        "get_app_config",
        lambda: SimpleNamespace(setting=SimpleNamespace(max_resource_size_mb=mb)),
    )


def _staging_entries(env) -> list[str]:
    staging = env.root / resourceService.STAGING_DIR_NAME
    return sorted(p.name for p in staging.iterdir()) if staging.is_dir() else []


def _team_files(env, team_id: int = TEAM_ID) -> list[str]:
    team_dir = env.root / f"team_{team_id}"
    if not team_dir.is_dir():
        return []
    return sorted(str(p.relative_to(env.root)) for p in team_dir.rglob("*") if p.is_file())


async def _upload(env, *, team_id: int = TEAM_ID, creator_id: int = AGENT_ID, **kwargs):
    params = {
        "team_id": team_id,
        "creator_id": creator_id,
        "data": b"hello,resource",
        "source_name": "sales.csv",
        "resource_path": "/reports/q4/sales.csv",
        "description": "季度数据",
    }
    params.update(kwargs)
    return await resourceService.upload_from_bytes(**params)


# ─────────────────────────────────────────────────────────────────────────────
# 入库
# ─────────────────────────────────────────────────────────────────────────────


async def test_upload_stores_record_and_blob(env):
    """happy path：库记录字段正确、文件真的落盘、摘要与大小自洽、JSON 不含内部路径。"""
    row = await _upload(env)

    assert row.team_id == TEAM_ID
    assert row.creator_id == AGENT_ID
    assert row.resource_path == "/reports/q4/sales.csv"
    assert row.size_bytes == len(b"hello,resource")
    assert len(row.sha256) == 64
    assert row.mime_type == "text/csv"
    assert row.description == "季度数据"

    abs_path = os.path.join(str(env.root), *row.storage_rel_path.split("/"))
    assert os.path.isfile(abs_path), "资源文件必须真的落盘"
    with open(abs_path, "rb") as handle:
        assert handle.read() == b"hello,resource"

    payload = row.to_json()
    assert "storage_rel_path" not in payload
    assert payload["resource_path"] == "/reports/q4/sales.csv"


async def test_upload_appends_source_name_for_bare_or_dir_path(env):
    """`resource_path` 省略或以 `/` 结尾时自动拼净化后的源文件名。"""
    bare = await _upload(env, resource_path=None)
    assert bare.resource_path == "/sales.csv"

    directory = await _upload(env, resource_path="/reports/", data=b"x", source_name="报告 v2.CSV")
    assert directory.resource_path == "/reports/报告 v2.CSV"


async def test_upload_rejects_empty_and_oversized_without_residue(env, monkeypatch):
    """空文件与超限文件都要拒，且**不留任何残留**（staging 与最终目录都干净）。"""
    with pytest.raises(TogoException) as empty:
        await _upload(env, data=b"")
    assert empty.value.error_code == resourceService.ERR_RESOURCE_EMPTY

    _set_limit(monkeypatch, 1)  # 1 MB
    with pytest.raises(TogoException) as oversized:
        await _upload(env, data=b"x" * (1024 * 1024 + 1))
    assert oversized.value.error_code == resourceService.ERR_RESOURCE_TOO_LARGE

    assert _staging_entries(env) == [], "失败路径不得在 .staging 留下临时文件"
    assert _team_files(env) == [], "失败路径不得落最终文件"
    assert await gtResourceManager.count_resources(TEAM_ID) == 0


async def test_upload_rejects_bad_resource_path(env):
    """`resource_path` 含 `..` / 反斜杠 / 连续 `//` 一律拒（防逻辑路径穿越）。"""
    for bad in ("/reports/../../etc/passwd", "/reports\\q4.csv", "/reports//q4.csv"):
        with pytest.raises(TogoException) as err:
            await _upload(env, resource_path=bad)
        assert err.value.error_code == resourceService.ERR_RESOURCE_PATH_INVALID, bad
    assert await gtResourceManager.count_resources(TEAM_ID) == 0


async def test_insert_failure_leaves_no_orphan_blob(env, monkeypatch):
    """**写删一致性造红**：写库失败时磁盘上不得留下孤儿文件。

    注入方式：把 `gtResourceManager.insert_resource` 换成直接抛异常。此时
    「原子移动已完成、库记录不存在」—— 正是最容易留下孤儿的时间窗口。
    """

    async def _boom(**kwargs):
        raise RuntimeError("db written failed")

    monkeypatch.setattr(gtResourceManager, "insert_resource", _boom)
    with pytest.raises(RuntimeError):
        await _upload(env)

    assert _team_files(env) == [], "写库失败必须删掉已落盘的文件"
    assert _staging_entries(env) == []
    assert await gtResourceManager.count_resources(TEAM_ID) == 0


async def test_upload_from_host_path_accepts_paths_outside_workdir(env):
    """宿主上传：#442 起源路径可以在团队工作目录外，门槛只剩「存在且是普通文件」。

    三向都钉住，避免把「放开边界」做成「把校验整段删掉」：
    - 工作目录内 ⇒ 接受（原有行为）；
    - 目录外（`env.workspace/secret.txt`）⇒ **现在也接受**并真的入库；
    - 软链接指向目录外 ⇒ 按 `realpath` 后的落点判，是普通文件 ⇒ 接受（不再拦"逃逸"）；
    - 反向：目录、不存在的路径 ⇒ 仍拒 `resource_source_invalid`。
    """
    inside = env.agent_workdir / "notes.md"
    inside.write_text("content", encoding="utf-8")
    row = await resourceService.upload_from_host_path(
        team_id=TEAM_ID,
        creator_id=AGENT_ID,
        file_path=str(inside),
        resource_path=None,
    )
    assert row.resource_path == "/notes.md"
    assert row.mime_type.startswith("text/markdown") or row.mime_type == "text/markdown"

    # 目录外 ⇒ 允许
    outside = env.workspace / "secret.txt"
    outside.write_text("top secret", encoding="utf-8")
    outside_row = await resourceService.upload_from_host_path(
        team_id=TEAM_ID, creator_id=AGENT_ID, file_path=str(outside)
    )
    assert outside_row.resource_path == "/secret.txt"
    assert outside_row.size_bytes == len(b"top secret")

    # 软链接逃逸 ⇒ 不再拒（realpath 后是普通文件）
    escape = env.agent_workdir / "innocent.csv"
    escape.symlink_to(outside)
    linked_row = await resourceService.upload_from_host_path(
        team_id=TEAM_ID, creator_id=AGENT_ID, file_path=str(escape)
    )
    assert linked_row.size_bytes == len(b"top secret")

    # 保留项：目录不接受
    with pytest.raises(TogoException) as directory:
        await resourceService.upload_from_host_path(
            team_id=TEAM_ID, creator_id=AGENT_ID, file_path=str(env.workspace)
        )
    assert directory.value.error_code == resourceService.ERR_RESOURCE_SOURCE_INVALID

    # 保留项：不存在的路径不接受
    with pytest.raises(TogoException) as missing:
        await resourceService.upload_from_host_path(
            team_id=TEAM_ID,
            creator_id=AGENT_ID,
            file_path=str(env.workspace / "does-not-exist.txt"),
        )
    assert missing.value.error_code == resourceService.ERR_RESOURCE_SOURCE_INVALID

    assert await gtResourceManager.count_resources(TEAM_ID) == 3, "三份合法源都应入库"


# ─────────────────────────────────────────────────────────────────────────────
# 查询 / 下载 / 删除
# ─────────────────────────────────────────────────────────────────────────────


async def test_list_and_get_resource(env):
    await _upload(env, resource_path="/reports/a.csv", source_name="a.csv")
    await _upload(env, resource_path="/reports/b.csv", source_name="b.csv")
    await _upload(env, resource_path="/other/c.csv", source_name="c.csv")

    page = await resourceService.list_resources(TEAM_ID, prefix="/reports")
    assert [item["resource_path"] for item in page["items"]] == [
        "/reports/b.csv",
        "/reports/a.csv",
    ]
    assert page["total"] == 2

    one = await resourceService.get_resource(TEAM_ID, page["items"][0]["id"])
    assert one["resource_path"] == "/reports/b.csv"


async def test_download_to_agent_writes_outside_workdir_and_keeps_guards(env):
    """下载目标：#442 起可落到 Agent 工作目录外，保留「非目录 / overwrite」两条门槛。"""
    row = await _upload(env, resource_path="/reports/a.csv", source_name="a.csv", data=b"payload")

    result = await resourceService.download_to_agent(
        team_id=TEAM_ID, agent_workdir=str(env.agent_workdir), resource_id=row.id
    )
    saved = env.agent_workdir / "a.csv"
    assert result["path"] == str(saved.resolve())
    assert saved.read_bytes() == b"payload"

    # 已存在且未开 overwrite ⇒ 拒
    with pytest.raises(TogoException) as existed:
        await resourceService.download_to_agent(
            team_id=TEAM_ID, agent_workdir=str(env.agent_workdir), resource_id=row.id
        )
    assert existed.value.error_code == resourceService.ERR_RESOURCE_EXISTS

    # 开了 overwrite ⇒ 覆盖成功
    result2 = await resourceService.download_to_agent(
        team_id=TEAM_ID,
        agent_workdir=str(env.agent_workdir),
        resource_id=row.id,
        overwrite=True,
    )
    assert result2["path"] == str(saved.resolve())

    # 相对路径越界（跳出 agent_workdir，连团队目录也出了）⇒ 现在允许
    escaped = await resourceService.download_to_agent(
        team_id=TEAM_ID,
        agent_workdir=str(env.agent_workdir),
        resource_id=row.id,
        dest_path="../../../escape.csv",
        overwrite=True,
    )
    assert escaped["path"] == str((env.workspace / "escape.csv").resolve())
    assert (env.workspace / "escape.csv").read_bytes() == b"payload"

    # 绝对路径落在工作目录外（含不存在的父目录）⇒ 允许，父目录自动创建
    absolute = env.workspace / "elsewhere" / "deep" / "b.csv"
    abs_result = await resourceService.download_to_agent(
        team_id=TEAM_ID,
        agent_workdir=str(env.agent_workdir),
        resource_id=row.id,
        dest_path=str(absolute),
    )
    assert abs_result["path"] == str(absolute.resolve())
    assert absolute.read_bytes() == b"payload"

    # 保留项：目标是目录 ⇒ 拒（目录也在工作目录外时同样拒）
    with pytest.raises(TogoException) as is_dir:
        await resourceService.download_to_agent(
            team_id=TEAM_ID,
            agent_workdir=str(env.agent_workdir),
            resource_id=row.id,
            dest_path=str(env.workspace),
            overwrite=True,
        )
    assert is_dir.value.error_code == resourceService.ERR_RESOURCE_DEST_INVALID


async def test_delete_requires_ownership_and_removes_blob(env):
    row = await _upload(env)
    blob = os.path.join(str(env.root), *row.storage_rel_path.split("/"))
    assert os.path.isfile(blob)

    with pytest.raises(TogoException) as forbidden:
        await resourceService.delete_resource(
            team_id=TEAM_ID, resource_id=row.id, actor_id=OTHER_AGENT_ID
        )
    assert forbidden.value.error_code == resourceService.ERR_RESOURCE_DELETE_FORBIDDEN
    assert os.path.isfile(blob), "被拒绝的删除不得动文件"

    assert await resourceService.delete_resource(
        team_id=TEAM_ID, resource_id=row.id, actor_id=AGENT_ID
    ) == {"deleted": 1, "blob_removed": True}
    assert not os.path.exists(blob)
    assert await gtResourceManager.count_resources(TEAM_ID) == 0


async def test_operator_can_delete_any_resource(env):
    """Operator（`-1`）可删他人资源。

    这条同时挡住一个真踩过的坑：`SpecialAgent` 是普通 `Enum`（不是 IntEnum），
    `actor_id != SpecialAgent.OPERATOR` 恒真 ⇒ Operator 反而删不了任何东西。
    """
    row = await _upload(env)
    assert await resourceService.delete_resource(
        team_id=TEAM_ID, resource_id=row.id, actor_id=SpecialAgent.OPERATOR.value
    ) == {"deleted": 1, "blob_removed": True}


async def test_delete_removes_record_before_blob(env, monkeypatch):
    """**写删一致性造红（反方向）**：删盘失败时库记录必须已经删掉。

    注入方式：让 `_safe_unlink` 返回 False（模拟删盘失败）。此时记录已删、文件残留，
    正是「先删库后删盘」这个顺序要保证的形态：不留下「列表里有、下载 404」的鬼记录。
    """
    row = await _upload(env)
    blob = os.path.join(str(env.root), *row.storage_rel_path.split("/"))

    monkeypatch.setattr(resourceService, "_safe_unlink", lambda path: False)
    result = await resourceService.delete_resource(
        team_id=TEAM_ID, resource_id=row.id, actor_id=AGENT_ID
    )

    assert result == {"deleted": 1, "blob_removed": False}
    assert await gtResourceManager.count_resources(TEAM_ID) == 0, "库记录必须已删"
    assert os.path.isfile(blob), "本用例刻意让文件残留"


async def test_cross_team_access_is_not_found(env):
    """跨团队一律 `resource_not_found`（不泄露「该 id 在别的团队存在」）。"""
    row = await _upload(env)

    for coro in (
        resourceService.get_resource(OTHER_TEAM_ID, row.id),
        resourceService.delete_resource(
            team_id=OTHER_TEAM_ID, resource_id=row.id, actor_id=AGENT_ID
        ),
        resourceService.download_to_agent(
            team_id=OTHER_TEAM_ID,
            agent_workdir=str(env.other_workdir),
            resource_id=row.id,
        ),
        resourceService.open_content(OTHER_TEAM_ID, row.id),
    ):
        with pytest.raises(TogoException) as err:
            await coro
        assert err.value.error_code == resourceService.ERR_RESOURCE_NOT_FOUND

    assert await gtResourceManager.count_resources(TEAM_ID) == 1, "跨团队操作不得改原团队数据"


async def test_open_content_reports_missing_blob(env):
    row = await _upload(env)
    blob = os.path.join(str(env.root), *row.storage_rel_path.split("/"))
    os.unlink(blob)

    resource, path = None, None
    with pytest.raises(TogoException) as err:
        resource, path = await resourceService.open_content(TEAM_ID, row.id)
    assert err.value.error_code == resourceService.ERR_RESOURCE_BLOB_MISSING
    assert resource is None and path is None


# ─────────────────────────────────────────────────────────────────────────────
# 路径边界与生命周期
# ─────────────────────────────────────────────────────────────────────────────


def test_blob_path_rejects_escape(env):
    """库里的 `storage_rel_path` 被写成 `../..` 时，读路径必须崩而不是照读。"""
    for bad in ("../etc/passwd", "team_1/../../x", "/etc/passwd"):
        with pytest.raises(TogoException) as err:
            resourceService.blob_path(bad)
        assert err.value.error_code == resourceService.ERR_RESOURCE_PATH_INVALID, bad


def _age(path, seconds: int) -> None:
    """把条目 mtime 改成「`seconds` 秒之前」，用于精确构造过期/未过期两种残留。"""
    stamp = time.time() - seconds
    os.utime(path, (stamp, stamp))


async def test_startup_cleans_staging_leftovers(env):
    """startup 回收**过期**的 `.staging` 残留（否则永久占盘且无人引用）。

    #436 起判定加了年龄阈值（`STAGING_STALE_SECONDS`）：被杀进程留下的残留早就不再有
    mtime 更新，所以这条用例把 mtime 推到阈值之外 —— 它验的是「过期残留确实会被回收」
    这一侧；「新鲜条目不许动」那一侧见下一条用例，两条必须成对（只测这一侧的话，
    「一个都不删」也能绿）。
    """
    staging = env.root / resourceService.STAGING_DIR_NAME
    staging.mkdir()
    (staging / "leftover.tmp").write_bytes(b"x")
    (staging / "sub").mkdir()
    (staging / "sub" / "nested.tmp").write_bytes(b"y")
    stale = resourceService.STAGING_STALE_SECONDS + 60
    _age(staging / "leftover.tmp", stale)
    _age(staging / "sub", stale)

    await resourceService.startup()
    try:
        assert sorted(p.name for p in staging.iterdir()) == []
    finally:
        await resourceService.shutdown()  # 保证 s_status 回到非活跃态，别污染同 worker 的生命周期用例


async def test_startup_keeps_fresh_staging_entries_from_other_processes(env):
    """**#436 的造红判据**：新鲜条目（可能正被别的进程写）一个都不许删。

    `STORAGE_ROOT` 可能被多个进程共享（并行测试就是多进程场景）。旧实现无条件清空
    `.staging/`，实测导致另一个进程的 `_ingest` 在 `os.replace` 处
    `FileNotFoundError`（`POST upload.json` 500）。这条用例模拟「另一进程正在写」：
    文件存在且 mtime 是刚刚。
    """
    staging = env.root / resourceService.STAGING_DIR_NAME
    staging.mkdir()
    inflight = staging / "other-process.tmp"
    inflight.write_bytes(b"in flight")
    nested_dir = staging / "other-process-dir"
    nested_dir.mkdir()
    (nested_dir / "part.tmp").write_bytes(b"y")

    removed = await asyncio.to_thread(resourceService._clean_staging)

    assert removed == 0, "新鲜的临时条目被当成残留删掉了"
    assert inflight.exists(), "另一进程正在写的临时文件被删 ⇒ 它的 os.replace 会 FileNotFoundError"
    assert (nested_dir / "part.tmp").exists()


async def test_clean_staging_reclaims_only_entries_past_the_threshold(env):
    """阈值两侧的**边界**：刚过期（阈值 +1s）被删，未过期（阈值 −1s）留下。

    与前两条互补：前两条各自只看一侧，这条把两侧放在**同一次调用**里比，能抓出
    「阈值方向写反」或「整段跳过」这类错误（那种错在前两条里会表现为一条红一条绿，
    但若两条的构造同时错了方向，仍可能双绿）。
    """
    staging = env.root / resourceService.STAGING_DIR_NAME
    staging.mkdir()
    stale = staging / "stale.tmp"
    fresh = staging / "fresh.tmp"
    stale.write_bytes(b"old")
    fresh.write_bytes(b"new")
    _age(stale, resourceService.STAGING_STALE_SECONDS + 1)
    _age(fresh, resourceService.STAGING_STALE_SECONDS - 1)

    removed = await asyncio.to_thread(resourceService._clean_staging)

    assert removed == 1, f"应只回收过期那一条，实际回收 {removed} 条"
    assert not stale.exists(), "超过阈值的残留没有被回收（清理功能被削弱了）"
    assert fresh.exists(), "未过期的条目被误删"


async def test_clean_staging_symlink_uses_link_own_mtime(env):
    """软链接按**链接自身**的 mtime 判定，且只 `unlink` 链接、不动目标。"""
    staging = env.root / resourceService.STAGING_DIR_NAME
    staging.mkdir()
    target = env.root / "team_1" / "real.bin"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"keep me")
    link = staging / "link.tmp"
    link.symlink_to(target)
    # 必须 `follow_symlinks=False`：默认的 `os.utime` 会把目标文件的 mtime 改掉，
    # 而实现是按**链接自身**的 mtime 判定的（`os.lstat`）—— 用默认值这条用例会
    # 「测的是目标、判的是链接」，两种实现都能绿，等于没判据（本轮实测踩到）。
    stamp = time.time() - (resourceService.STAGING_STALE_SECONDS + 60)
    os.utime(link, (stamp, stamp), follow_symlinks=False)

    removed = await asyncio.to_thread(resourceService._clean_staging)

    assert removed == 1
    assert not link.exists() and not link.is_symlink()
    assert target.exists(), "清理软链接时把目标文件删了"


async def test_delete_all_team_resources_clears_records_and_directory(env):
    await _upload(env, resource_path="/a/1.csv", source_name="1.csv")
    await _upload(env, resource_path="/a/2.csv", source_name="2.csv")
    other = await _upload(
        env, team_id=OTHER_TEAM_ID, resource_path="/a/3.csv", source_name="3.csv"
    )

    result = await resourceService.delete_all_team_resources(TEAM_ID)
    assert result["records"] == 2
    assert result["files"] == 2
    assert result["dir_removed"] is True
    assert not (env.root / f"team_{TEAM_ID}").exists()
    assert await gtResourceManager.count_resources(TEAM_ID) == 0
    assert await gtResourceManager.get_resource(OTHER_TEAM_ID, other.id) is not None


# ─────────────────────────────────────────────────────────────────────────────
# `os.replace` 的 ENOENT 标记（#437 B）
#
# 背景：`os.replace` 的 ENOENT 有两种**同形**成因（staging 被并发回收 / 目标团队目录被
# 并发删除），`rename(2)` 分不出来，且两者可重试性相反 ⇒ **不给错误码、不改契约**，
# 只留一条可检索标记，异常照旧冒泡（500 + `error_code` null）。
# ─────────────────────────────────────────────────────────────────────────────


async def test_replace_enoent_logs_marker_and_reraises(env, monkeypatch, caplog):
    """`os.replace` 拿到 ENOENT ⇒ 留标记、抛的仍是 `FileNotFoundError`、失败路径干净。

    构造方式（确定性、不靠真竞态）：把 `_sha256_of` 包一层，算完摘要后删掉 staging 文件
    —— 正是「摘要算完、`os.replace` 之前」那个窗口，即并发 `_clean_staging` 回收它的时刻。

    造红点：删掉 `logger.warning` ⇒ 标记断言红；把 `raise` 换成 `raise TogoException(...)`
    ⇒ 异常类型断言红（HTTP 也会从 500 静默变成 400）。
    """
    original_sha256 = resourceService._sha256_of

    def digest_then_vanish(path: str) -> str:
        value = original_sha256(path)
        os.unlink(path)
        return value

    monkeypatch.setattr(resourceService, "_sha256_of", digest_then_vanish)

    with caplog.at_level(logging.WARNING, logger=resourceService.__name__):
        with pytest.raises(FileNotFoundError) as excinfo:
            await _upload(env)

    # 判据③：异常类型仍是原始的 FileNotFoundError（没有被包成 TogoException）
    assert not isinstance(excinfo.value, TogoException)

    # 判据①：恰好一条标记，且只带 team_id + 文件名
    messages = [
        record.getMessage()
        for record in caplog.records
        if "ingest_replace_enoent" in record.getMessage()
    ]
    assert len(messages) == 1, messages
    assert f"team={TEAM_ID}" in messages[0]
    assert ".tmp" in messages[0]

    # 不打绝对路径（用户真实数据目录不得进日志）
    assert str(env.root) not in messages[0]

    # 失败路径仍然干净：staging 无残留、无最终文件、无库记录
    assert _staging_entries(env) == []
    assert _team_files(env) == []
    assert await gtResourceManager.count_resources(TEAM_ID) == 0


async def test_successful_upload_does_not_log_replace_marker(env, caplog):
    """反向对照：正常入库**不得**出现该标记（否则「每次都打一行」也能满足判据①）。"""
    with caplog.at_level(logging.WARNING, logger=resourceService.__name__):
        await _upload(env)

    assert [
        record.getMessage()
        for record in caplog.records
        if "ingest_replace_enoent" in record.getMessage()
    ] == []


# ─────────────────────────────────────────────────────────────────────────────
# #526 聊天图片：`/.system/` 保留前缀 + 资源列表隔离 + 附件校验
# ─────────────────────────────────────────────────────────────────────────────

#: 一段最小的 PNG 头（内容无意义，`detect_mime_type` 只看扩展名）。
_PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 8


async def _upload_chat_image(env, *, name: str = "shot.png", team_id: int = TEAM_ID, day: str = "20261212"):
    return await _upload(
        env,
        team_id=team_id,
        resource_path=f"/.system/chat/{day}/ab12_{name}",
        source_name=name,
        data=_PNG_BYTES,
        description="",
    )


async def test_system_reserved_prefix_rejects_normal_upload(env):
    """普通上传写不进 `/.system/`（除聊天子目录），且失败路径不留残留。"""
    for bad in ("/.system/x.png", "/.system", "/.system/private/a.png", "/.system/chatx/a.png"):
        with pytest.raises(TogoException) as err:
            await _upload(env, resource_path=bad, source_name="x.png", data=_PNG_BYTES)
        assert err.value.error_code == resourceService.ERR_RESOURCE_PATH_RESERVED, bad
        assert resourceService.SYSTEM_RESERVED_PREFIX in err.value.error_message

    assert _staging_entries(env) == [], "被拒路径不得在 .staging 留下临时文件"
    assert _team_files(env) == [], "被拒路径不得落最终文件"
    assert await gtResourceManager.count_resources(TEAM_ID) == 0


async def test_chat_attachment_prefix_is_uploadable(env):
    """`/.system/chat/` 是对外上传唯一放行的保留子前缀（否则前端发图必然 400）。"""
    row = await _upload_chat_image(env)

    assert row.resource_path == "/.system/chat/20261212/ab12_shot.png"
    assert row.mime_type == "image/png"
    assert _team_files(env), "文件必须真的落盘（不是只写库）"


async def test_list_and_count_exclude_system_resources_by_default(env):
    """聊天图片默认不进「资源管理」列表与总数；`include_system=True` 才看得到。"""
    normal = await _upload(env)
    chat = await _upload_chat_image(env)

    default = await resourceService.list_resources(TEAM_ID)
    assert [item["id"] for item in default["items"]] == [normal.id]
    assert default["total"] == 1

    included = await resourceService.list_resources(TEAM_ID, include_system=True)
    assert {item["id"] for item in included["items"]} == {normal.id, chat.id}
    assert included["total"] == 2

    # 只给 prefix="/.system/" 拿不到系统资源：默认排除条件与它叠加成空集（契约写明的行为）
    assert (await resourceService.list_resources(TEAM_ID, prefix="/.system/"))["total"] == 0


async def test_build_chat_attachments_uses_server_side_metadata(env):
    """附件元信息一律来自 `resources` 表：文件名取 `resource_path` 末段、类型取库里记录。"""
    row = await _upload_chat_image(env)

    attachments = await resourceService.build_chat_attachments(TEAM_ID, [row.id])

    assert attachments == [{
        "resource_id": row.id,
        "filename": "ab12_shot.png",
        "mime_type": "image/png",
    }]


async def test_build_chat_attachments_enforces_count_limit_before_db(env):
    """数量上限：超过 4 个先被拦（**在查库之前**，不需要这些 id 真实存在）。"""
    with pytest.raises(TogoException) as err:
        await resourceService.build_chat_attachments(TEAM_ID, [1, 2, 3, 4, 5])

    assert err.value.error_code == resourceService.ERR_CHAT_ATTACHMENT_TOO_MANY
    assert "4" in err.value.error_message


async def test_build_chat_attachments_dedups_ids(env):
    row = await _upload_chat_image(env)

    attachments = await resourceService.build_chat_attachments(TEAM_ID, [row.id, row.id, row.id])

    assert len(attachments) == 1
    assert attachments[0]["resource_id"] == row.id


async def test_build_chat_attachments_rejects_cross_team_resource(env):
    """跨团队引用与「不存在」同口径：`resource_not_found`（不泄露 id 在别处存在）。"""
    other_team_row = await _upload_chat_image(env, team_id=OTHER_TEAM_ID)

    with pytest.raises(TogoException) as err:
        await resourceService.build_chat_attachments(TEAM_ID, [other_team_row.id])

    assert err.value.error_code == resourceService.ERR_RESOURCE_NOT_FOUND


async def test_build_chat_attachments_rejects_non_image_mime(env):
    """非图片（如 PDF）不得作为聊天附件——判据取自库里的 MIME，不信前端声明。"""
    pdf = await _upload(env, resource_path="/report.pdf", source_name="report.pdf", data=b"%PDF-1.4")

    with pytest.raises(TogoException) as err:
        await resourceService.build_chat_attachments(TEAM_ID, [pdf.id])

    assert err.value.error_code == resourceService.ERR_CHAT_ATTACHMENT_NOT_IMAGE
    assert pdf.mime_type in err.value.error_message


async def test_build_chat_attachments_empty_input_returns_empty(env):
    assert await resourceService.build_chat_attachments(TEAM_ID, []) == []
