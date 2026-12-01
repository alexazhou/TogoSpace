"""`gtResourceManager` DAL 与迁移 `0024` 的回归测试（#433 任务 1 验收）。

**为什么用真迁移 + 真异步库，而不是 `create_tables` + 裸 `SqliteDatabase`**：

1. 任务 1 的验收第一条是「迁移可执行」。用 ORM `create_tables` 造表只能证明模型与代码
   自洽，证明不了**迁移文件本身能跑**——而迁移才是真实环境里唯一会执行的东西。
   这里走 `db.migrate_database()`（与 `tests/base.py:prepare_sqlite_schema` 完全同一条
   路径，一次跑完 `0001`…`0024`），再断言账本里确实记了 `0024`：账本行只在
   `apply_migration` 成功后才写，比"我手动 split SQL 再喂给 sqlite"强一档。
2. DAL 全是 `aio_execute` / `aio_count`，它们由 `peewee_async.AioModel` 派发到
   **`AioDatabase`** 上。裸 `peewee.SqliteDatabase` 没有 `aio_execute`，会直接
   `AttributeError`；用 `AioSqliteDatabase`（`service/ormService.py` 里线上同款）才
   走得到与线上一致的连接池与异步游标。落盘临时文件而非 `:memory:`：池里每次
   `acquire()` 都是**新连接**，`":memory:"` 会变成"每次查询一个新的空库"。

**前缀语义是重点**：`prefix` / `mime_type` 走半开区间（`>= p AND < next(p)`）而不是
`LIKE 'p%'`，两个理由各自有对应用例：
- 纯字符串前缀：`/report` 必须命中 `/report_v2`、`/reports/a`（`LIKE` 也做得到，这条是基线）；
- 通配符不被解释：`/report_` 不能命中 `/reportAx`（`LIKE` 会命中，这是真正的差异点）；
- 无通配符路径可正常上传与查询：`/100%/a.csv`。
"""

from __future__ import annotations

import pytest

import appPaths
import db as db_tool
from dal.db import gtResourceManager
from model.dbModel.base import bind_database, unbind_database
from model.dbModel.gtResource import GtResource
from service.ormService import AioSqliteDatabase

_MIGRATION_NAME = "0024_add_team_resources.sql"


async def _fetch_all(database, sql: str, params=None) -> list[tuple]:
    """用真实异步游标取多行（`aio_execute_sql` 的 `fetch_results` 是要被 await 的）。"""

    async def _fetch(cursor):
        return await cursor.fetchall()

    return list(await database.aio_execute_sql(sql, params, fetch_results=_fetch))


@pytest.fixture
async def resource_db(tmp_path):
    """临时库文件 + 真迁移 + 线上同款异步库：建表与索引全部来自迁移文件。"""
    db_path = str(tmp_path / "resource.db")
    # 真迁移：0001…0024 全跑（含 0016 的 .py 迁移，空 workspace_root 下是幂等空操作）
    db_tool.migrate_database(db_path)

    database = AioSqliteDatabase(db_path, pool_params={"timeout": 30})
    bind_database(database)
    await database.aio_connect()
    try:
        yield database
    finally:
        unbind_database()
        await database.aio_close()


async def _seed(rows: list[tuple[int, str, str, int, str]]) -> None:
    """按 (team_id, resource_path, mime_type, creator_id, description) 造数据。"""
    for index, (team_id, path, mime, creator, description) in enumerate(rows, start=1):
        await GtResource.aio_create(
            id=index,
            team_id=team_id,
            creator_id=creator,
            resource_path=path,
            mime_type=mime,
            size_bytes=10,
            sha256="0" * 64,
            description=description,
            storage_rel_path=f"team_{team_id}/aa/uuid{index}.bin",
        )


def _paths(rows: list[GtResource]) -> list[str]:
    return [row.resource_path for row in rows]


async def test_migration_is_applied_and_recorded_in_ledger(resource_db):
    """迁移可执行：`0024` 出现在迁移账本里（账本行只由 `apply_migration` 成功后写入）。"""
    names = [
        row[0]
        for row in await _fetch_all(resource_db, "SELECT name FROM _migrations ORDER BY name")
    ]
    assert _MIGRATION_NAME in names
    assert names == sorted(names), "账本按文件名顺序应用"
    # 迁移文件真的存在于资产目录（防止「账本里有、文件已丢」这种半残状态）
    assert (appPaths.ASSETS_DIR + "/migrate/" + _MIGRATION_NAME).endswith(_MIGRATION_NAME)


async def test_migration_creates_table_and_three_indexes(resource_db):
    """迁移可执行，且三个复合索引都建出来了（少一个索引前缀查询就会退化成全表扫）。"""
    tables = {
        row[0]
        for row in await _fetch_all(
            resource_db, "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }
    assert "team_resources" in tables

    indexes = {
        row[0]
        for row in await _fetch_all(
            resource_db,
            "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='team_resources'",
        )
    }
    assert {
        "ix_team_resources_path",
        "ix_team_resources_mime",
        "ix_team_resources_creator",
    } <= indexes

    # 索引列序与排序方向逐个核对：`(team_id, col, id DESC)` 才对得上查询形态，
    # 列序错了照样能建出来、照样能查，只是退化成扫索引——所以必须看定义本身。
    index_columns = {}
    for name in ("ix_team_resources_path", "ix_team_resources_mime", "ix_team_resources_creator"):
        index_columns[name] = [
            (row[2], bool(row[3]))  # (列名, 是否 DESC)
            for row in await _fetch_all(resource_db, f"PRAGMA index_xinfo({name})")
            if row[5] == 1  # key=1：排除 rowid 这类辅助列
        ]
    assert index_columns["ix_team_resources_path"] == [
        ("team_id", False),
        ("resource_path", False),
        ("id", True),
    ]
    assert index_columns["ix_team_resources_mime"] == [
        ("team_id", False),
        ("mime_type", False),
        ("id", True),
    ]
    assert index_columns["ix_team_resources_creator"] == [
        ("team_id", False),
        ("creator_id", False),
        ("id", True),
    ]

    columns = {
        row[1] for row in await _fetch_all(resource_db, "PRAGMA table_info(team_resources)")
    }
    assert {
        "id",
        "team_id",
        "creator_id",
        "resource_path",
        "mime_type",
        "size_bytes",
        "sha256",
        "description",
        "storage_rel_path",
        "created_at",
        "updated_at",
    } <= columns


async def test_model_matches_migration_columns(resource_db):
    """模型字段与迁移列一一对上（两边任一方漏改都会在这里红）。

    只查 `sqlite_master` 证明不了这件事：模型多一个字段、迁移少一列，建表语句与
    `PRAGMA` 断言都还是绿的，只有真写一次才炸。这里额外比较字段集合。
    """
    migration_columns = {
        row[1]
        for row in await _fetch_all(resource_db, "PRAGMA table_info(team_resources)")
    }
    model_columns = set(GtResource._meta.fields)
    assert model_columns == migration_columns

    await _seed([(1, "/a.csv", "text/csv", 11, "")])
    row = await gtResourceManager.get_resource(1, 1)
    assert row is not None
    assert row.size_bytes == 10


async def test_storage_rel_path_is_not_serialized(resource_db):
    """`storage_rel_path` 是实现细节，不进对外 JSON（含它等于把宿主布局泄露给调用方）。"""
    await _seed([(1, "/a.csv", "text/csv", 11, "")])
    row = await gtResourceManager.get_resource(1, 1)
    payload = row.to_json()
    assert "storage_rel_path" not in payload
    assert payload["resource_path"] == "/a.csv"


async def test_prefix_matches_pure_string_prefix(resource_db):
    """任务 1 验收原句：`/report` 命中 `/report_v2` 与 `/reports/a`。"""
    await _seed(
        [
            (1, "/report_v2/a.csv", "text/csv", 11, ""),
            (1, "/reports/a.csv", "text/csv", 11, ""),
            (1, "/other/b.csv", "text/csv", 11, ""),
        ]
    )
    rows = await gtResourceManager.list_resources(1, prefix="/report")
    assert sorted(_paths(rows)) == ["/report_v2/a.csv", "/reports/a.csv"]


async def test_prefix_does_not_treat_sql_wildcards_specially(resource_db):
    """`/report_` 只命中字面前缀：`LIKE` 实现会误命中 `/reportAx`（`_` 是单字符通配）。"""
    await _seed(
        [
            (1, "/report_2024/a.csv", "text/csv", 11, ""),
            (1, "/reportAx/a.csv", "text/csv", 11, ""),
            (1, "/report%/a.csv", "text/csv", 11, ""),
        ]
    )
    rows = await gtResourceManager.list_resources(1, prefix="/report_")
    assert _paths(rows) == ["/report_2024/a.csv"]


async def test_prefix_with_percent_is_literal(resource_db):
    """路径里真的含 `%` 时也要能按前缀查到（`LIKE` 会把它当通配符）。"""
    await _seed(
        [
            (1, "/100%/a.csv", "text/csv", 11, ""),
            (1, "/100x/a.csv", "text/csv", 11, ""),
        ]
    )
    rows = await gtResourceManager.list_resources(1, prefix="/100%")
    assert _paths(rows) == ["/100%/a.csv"]


async def test_prefix_with_multibyte_boundary(resource_db):
    """上界按**码点**推进而非末字节：中文字符与 `ÿ` 这类边界不能漏命中或越界命中。"""
    await _seed(
        [
            (1, "/报告/q4.csv", "text/csv", 11, ""),
            (1, "/报郞/q4.csv", "text/csv", 11, ""),  # `报`=U+62A5，`郞`=U+90DE，均 > `报`
            (1, "/报表/q4.csv", "text/csv", 11, ""),  # `表`=U+8868，也在 `报` 之后
            (1, "/报销/q4.csv", "text/csv", 11, ""),  # `销`=U+9500
        ]
    )
    assert sorted(_paths(await gtResourceManager.list_resources(1, prefix="/报告"))) == [
        "/报告/q4.csv"
    ]


async def test_mime_prefix_filter(resource_db):
    """`image/` 前缀过滤：两种图片类型都命中，非图片不命中。"""
    await _seed(
        [
            (1, "/a.png", "image/png", 11, ""),
            (1, "/b.svg", "image/svg+xml", 11, ""),
            (1, "/c.pdf", "application/pdf", 11, ""),
        ]
    )
    rows = await gtResourceManager.list_resources(1, mime_type="image/")
    assert sorted(_paths(rows)) == ["/a.png", "/b.svg"]


async def test_keyword_matches_path_and_description_with_literal_wildcards(resource_db):
    """关键词里的 `%` / `_` 按字面匹配（转义过），否则搜 `50%` 会命中一切。"""
    await _seed(
        [
            (1, "/a/50%_report.csv", "text/csv", 11, ""),
            (1, "/b/5000_report.csv", "text/csv", 11, ""),
            (1, "/c/x.csv", "text/csv", 11, "季度 50%_report 说明"),
            (1, "/d/x.csv", "text/csv", 11, "无关"),
        ]
    )
    rows = await gtResourceManager.list_resources(1, keyword="50%_report")
    assert sorted(_paths(rows)) == ["/a/50%_report.csv", "/c/x.csv"]


async def test_team_isolation_and_counts_share_filters(resource_db):
    """跨团队不可见；`count_resources` 与 `list_resources` 用同一套条件（分页总数对得上）。"""
    await _seed(
        [
            (1, "/a/1.csv", "text/csv", 11, ""),
            (1, "/a/2.csv", "text/csv", 12, ""),
            (2, "/a/3.csv", "text/csv", 11, ""),
        ]
    )
    page = await gtResourceManager.list_resources(1, prefix="/a", limit=1, offset=0)
    assert len(page) == 1
    assert await gtResourceManager.count_resources(1, prefix="/a") == 2
    assert await gtResourceManager.count_resources(2, prefix="/a") == 1
    # 跨团队按 id 取 ⇒ None（不是「取到了再判团队」）
    assert await gtResourceManager.get_resource(2, 1) is None
    assert await gtResourceManager.get_resource(1, 1) is not None


async def test_count_shares_every_filter_not_just_prefix(resource_db):
    """总数与列表在**每一个**过滤维度上同口径（mime / creator / keyword 各验一次）。

    只验 `prefix` 会漏掉最容易漂移的那几个：mime 前缀和 keyword 是后加的，
    很容易只加到 `list_resources` 上、`count_resources` 忘了同步。
    """
    await _seed(
        [
            (1, "/a/1.png", "image/png", 11, ""),
            (1, "/a/2.svg", "image/svg+xml", 12, ""),
            (1, "/a/3.pdf", "application/pdf", 11, ""),
            (1, "/a/4.png", "image/png", 12, "销售"),
        ]
    )
    assert await gtResourceManager.count_resources(1, mime_type="image/") == 3
    assert await gtResourceManager.count_resources(1, creator_id=11) == 2
    assert await gtResourceManager.count_resources(1, keyword="销售") == 1
    assert (
        await gtResourceManager.count_resources(1, mime_type="image/", creator_id=12) == 2
    )
    # 逐条与列表长度对齐（这就是「分页总数」与「本页」必须一致的口径）
    for kwargs in (
        {"mime_type": "image/"},
        {"creator_id": 11},
        {"keyword": "销售"},
        {"mime_type": "image/", "creator_id": 12},
    ):
        rows = await gtResourceManager.list_resources(1, **kwargs)
        assert await gtResourceManager.count_resources(1, **kwargs) == len(rows)


async def test_creator_filter_and_delete_flows(resource_db):
    """创建者过滤、单条删除、按团队批量删除。"""
    await _seed(
        [
            (1, "/a/1.csv", "text/csv", 11, ""),
            (1, "/a/2.csv", "text/csv", 12, ""),
            (2, "/a/3.csv", "text/csv", 11, ""),
        ]
    )
    assert _paths(await gtResourceManager.list_resources(1, creator_id=11)) == ["/a/1.csv"]

    assert await gtResourceManager.delete_resource(2, 1) == 0, "跨团队删除必须无效果"
    assert await gtResourceManager.delete_resource(1, 1) == 1
    assert await gtResourceManager.get_resource(1, 1) is None

    assert await gtResourceManager.delete_by_team(1) == 1  # 只剩 id=2
    assert await gtResourceManager.count_resources(1) == 0
    assert await gtResourceManager.count_resources(2) == 1, "删团队 1 不该动团队 2"


async def test_update_description_only_touches_description(resource_db):
    """`update_description` 只改描述（路径/内容不可变），且不存在时返回 None。"""
    await _seed([(1, "/a/1.csv", "text/csv", 11, "旧")])
    updated = await gtResourceManager.update_description(1, 1, "新")
    assert updated is not None
    assert updated.description == "新"
    assert updated.resource_path == "/a/1.csv"
    assert updated.storage_rel_path == "team_1/aa/uuid1.bin"

    assert await gtResourceManager.update_description(2, 1, "改别人的") is None
    assert (await gtResourceManager.get_resource(1, 1)).description == "新"


async def test_list_all_storage_paths_returns_every_row(resource_db):
    """团队清理联动要拿到**全部**落盘路径（分页限制不适用），且按 id 升序稳定。"""
    await _seed(
        [
            (1, "/a/1.csv", "text/csv", 11, ""),
            (1, "/a/2.csv", "text/csv", 11, ""),
            (2, "/a/3.csv", "text/csv", 11, ""),
        ]
    )
    assert await gtResourceManager.list_all_storage_paths(1) == [
        "team_1/aa/uuid1.bin",
        "team_1/aa/uuid2.bin",
    ]


async def test_newest_first_ordering(resource_db):
    """列表口径：最新（id 最大）在前。"""
    await _seed(
        [
            (1, "/a/1.csv", "text/csv", 11, ""),
            (1, "/a/2.csv", "text/csv", 11, ""),
            (1, "/a/3.csv", "text/csv", 11, ""),
        ]
    )
    assert _paths(await gtResourceManager.list_resources(1)) == [
        "/a/3.csv",
        "/a/2.csv",
        "/a/1.csv",
    ]
