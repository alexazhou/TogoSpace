"""tests/unit/service 共用的测试夹具。"""
from types import SimpleNamespace

import pytest

import appPaths
import db as db_tool
from model.dbModel.base import bind_database, unbind_database
from model.dbModel.gtTeam import GtTeam
from service import resourceService
from service.ormService import AioSqliteDatabase
from util import configUtil, workspaceUtil
from util.configUtil import core as config_core

#: 资源服务测试用的固定 ID（两个测试文件共用同一套造数口径）。
TEAM_ID = 1
OTHER_TEAM_ID = 2
AGENT_ID = 11
OTHER_AGENT_ID = 12


@pytest.fixture(autouse=True)
def restore_config_cache():
    """还原 configUtil 的进程级配置缓存，避免测试间串扰。

    configUtil.load() 会写入模块级缓存，而配置加载类单元测试用的是临时目录；
    不还原的话，临时目录被清理后，后续测试仍会拿到指向已删除目录的陈旧配置。
    """
    saved = (
        config_core._cached_app_config,
        config_core._cached_config_dir,
        config_core._cached_preset_dir,
    )
    yield
    (
        config_core._cached_app_config,
        config_core._cached_config_dir,
        config_core._cached_preset_dir,
    ) = saved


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
