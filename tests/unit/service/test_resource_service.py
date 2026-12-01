"""`resourceService` 宿主环境回归测试（#433 任务 3 验收）。

跑法与 DAL 测试同源：真迁移建库 + `ormService.AioSqliteDatabase`（线上同款异步库），
资源根目录用 `monkeypatch` 指到 tmp（`appPaths.RESOURCES_ROOT` 在本机会指向 agent
运行时的真实 `~/.togospace`，不隔离就等于往生产目录写测试垃圾）。

覆盖的**造红点**（每条都在交付说明里给读数）：

- 写库失败 ⇒ 不得残留孤儿文件（`test_insert_failure_leaves_no_orphan_blob`）；
- 删盘失败 ⇒ 库记录必须已经删掉（`test_delete_removes_record_before_blob`）；
- 上传源越界（含软链接逃逸 `ln -s ../../secret`）⇒ 拒绝；
- 下载目标越界 ⇒ 拒绝；已存在且未开 overwrite ⇒ 拒绝；
- 跨团队 / 他人资源 ⇒ 一律 `resource_not_found` / `resource_delete_forbidden`。
"""

from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

import appPaths
import db as db_tool
from constants import SpecialAgent
from dal.db import gtResourceManager
from exception import TogoException
from model.dbModel.base import bind_database, unbind_database
from model.dbModel.gtTeam import GtTeam
from service import resourceService
from service.ormService import AioSqliteDatabase
from util import configUtil, workspaceUtil

TEAM_ID = 1
OTHER_TEAM_ID = 2
AGENT_ID = 11
OTHER_AGENT_ID = 12


@pytest.fixture
async def env(tmp_path, monkeypatch):
    """真库 + 隔离的资源根/工作区 + 两个团队行。"""
    db_path = str(tmp_path / "resource.db")
    db_tool.migrate_database(db_path)
    database = AioSqliteDatabase(db_path, pool_params={"timeout": 30})
    bind_database(database)
    await database.aio_connect()

    resources_root = tmp_path / "resources"
    resources_root.mkdir()
    monkeypatch.setattr(appPaths, "RESOURCES_ROOT", str(resources_root))

    workspace_root = tmp_path / "workspace"
    monkeypatch.setattr(workspaceUtil, "resolve_workspace_root", lambda _=None: str(workspace_root))
    monkeypatch.setattr(
        configUtil,
        "get_app_config",
        lambda: SimpleNamespace(setting=SimpleNamespace(max_resource_size_mb=50)),
    )

    await GtTeam.aio_create(id=TEAM_ID, name="team_a", config={})
    await GtTeam.aio_create(id=OTHER_TEAM_ID, name="team_b", config={})

    team_workdir = workspace_root / "team_a"
    (team_workdir / "agent" / "阿张").mkdir(parents=True)
    (team_workdir / "shared").mkdir()
    other_workdir = workspace_root / "team_b"
    other_workdir.mkdir(parents=True)

    try:
        yield SimpleNamespace(
            db=database,
            root=resources_root,
            workspace=workspace_root,
            team_workdir=team_workdir,
            agent_workdir=team_workdir / "agent" / "阿张",
            other_workdir=other_workdir,
        )
    finally:
        unbind_database()
        await database.aio_close()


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


async def test_upload_from_host_path_happy_and_outside_rejected(env):
    """宿主上传：工作目录内的文件可以；目录外的文件 / 软链接逃逸一律拒。"""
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

    outside = env.workspace / "secret.txt"
    outside.write_text("top secret", encoding="utf-8")
    with pytest.raises(TogoException) as err:
        await resourceService.upload_from_host_path(
            team_id=TEAM_ID, creator_id=AGENT_ID, file_path=str(outside)
        )
    assert err.value.error_code == resourceService.ERR_RESOURCE_SOURCE_INVALID

    # 软链接逃逸：链接文件本身在工作目录内，realpath 指向目录外 ⇒ 必须拒
    escape = env.agent_workdir / "innocent.csv"
    escape.symlink_to(outside)
    with pytest.raises(TogoException) as linked:
        await resourceService.upload_from_host_path(
            team_id=TEAM_ID, creator_id=AGENT_ID, file_path=str(escape)
        )
    assert linked.value.error_code == resourceService.ERR_RESOURCE_SOURCE_INVALID

    assert await gtResourceManager.count_resources(TEAM_ID) == 1, "只有第一个合法文件入库"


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


async def test_download_to_agent_uses_resource_name_and_guards_dest(env):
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

    # 目标越界（跳出 agent_workdir）⇒ 拒
    with pytest.raises(TogoException) as escape:
        await resourceService.download_to_agent(
            team_id=TEAM_ID,
            agent_workdir=str(env.agent_workdir),
            resource_id=row.id,
            dest_path="../../escape.csv",
            overwrite=True,
        )
    assert escape.value.error_code == resourceService.ERR_RESOURCE_DEST_INVALID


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


async def test_startup_cleans_staging_leftovers(env):
    """startup 清掉上次进程残留的 `.staging` 文件（否则永久占盘且无人引用）。"""
    staging = env.root / resourceService.STAGING_DIR_NAME
    staging.mkdir()
    (staging / "leftover.tmp").write_bytes(b"x")
    (staging / "sub").mkdir()
    (staging / "sub" / "nested.tmp").write_bytes(b"y")

    await resourceService.startup()
    try:
        assert sorted(p.name for p in staging.iterdir()) == []
    finally:
        await resourceService.shutdown()  # 保证 s_status 回到非活跃态，别污染同 worker 的生命周期用例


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
