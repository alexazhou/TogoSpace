"""0028 迁移（`agents.avatar` 字符串列）的生命周期测试（#517 引入、#518 改为字符串形态）。

本迁移只做一件事：给 `agents` 加一列可空的 `avatar TEXT`，值为 `<kind>:<payload>`
（`NULL` = 未设置 ⇒ 前端走名字哈希；`builtin:044` = 内置素材；`user:` 等未来形态）。

#518 把它从首版的 `avatar_index INTEGER` 改写过来。**为什么可以改写而不是加 0029**：
该迁移从未在任何持久库执行过（运行库 `_migrations` 停在 `0027`），也没随发布包出去。
下面第二组用例就钉「列类型是 TEXT，不是 INTEGER」——如果有人把 0029 补丁那条路走回来，
这里会立刻红。

产品硬线是「加字段不许让存量 Agent 的头像洗牌」，所以除了数据结构，还要钉两条：
1. 存量行迁移后 `avatar` 一律是 **NULL**（= 未设置 ⇒ 前端继续走哈希）；
2. 其它列逐列不变（ALTER 不动存量数据）。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

import db

MIGRATIONS_DIR = Path(__file__).resolve().parents[3] / "assets/migrate"
MIGRATION_0028 = "0028_add_agent_avatar.sql"


def _migrate_before_0028(db_path: Path) -> None:
    """迁移到 0028 之前（`up_to` 是前缀开区间，28 表示 < 0028）。"""
    db.migrate_database(db_path, migrations_dir=MIGRATIONS_DIR, up_to="28")


def _seed_agents(db_path: Path) -> None:
    """在 0028 之前的 schema 上插入存量 Agent（此时还没有头像列）。

    刻意放三种形态：默认值行、带 i18n.display_name 行、已离职行 —— 覆盖 ALTER 可能踩到的
    不同取值形态；`employee_number` 有唯一索引，所以每行给不同编号。
    """
    with sqlite3.connect(str(db_path)) as conn:
        conn.executemany(
            "INSERT INTO agents (team_id, employee_number, name, role_template_id,"
            " model, driver, employ_status, i18n, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, datetime('now'), datetime('now'))",
            [
                (1, 1, "alice", 3, "", "NATIVE", "ON_BOARD", "{}"),
                (1, 2, "bob", 3, "gpt-x", "TSP", "ON_BOARD", '{"display_name": {"zh-CN": "鲍勃"}}'),
                (1, 3, "carol", 4, "", "NATIVE", "OFF_BOARD", "{}"),
            ],
        )


def _columns(db_path: Path) -> dict[str, bool]:
    """{列名: 是否 NOT NULL}"""
    with sqlite3.connect(str(db_path)) as conn:
        return {row[1]: bool(row[3]) for row in conn.execute("PRAGMA table_info(agents)")}


def _column_types(db_path: Path) -> dict[str, str]:
    """{列名: 声明类型}"""
    with sqlite3.connect(str(db_path)) as conn:
        return {row[1]: (row[2] or "").upper() for row in conn.execute("PRAGMA table_info(agents)")}


def _rows(db_path: Path) -> list[tuple]:
    """存量列（不含头像列）—— 迁移前后都能查，用来证明「其它列一字未变」。"""
    with sqlite3.connect(str(db_path)) as conn:
        return list(
            conn.execute(
                "SELECT team_id, employee_number, name, role_template_id, model, driver,"
                " employ_status, i18n FROM agents ORDER BY id"
            )
        )


def _avatar_values(db_path: Path) -> list[tuple]:
    """头像列（迁移后才存在）。"""
    with sqlite3.connect(str(db_path)) as conn:
        return list(conn.execute("SELECT avatar FROM agents ORDER BY id"))


def test_0028_adds_nullable_avatar_column(tmp_path: Path) -> None:
    """存量库升到 0028：`avatar` 存在且可空，老行是 NULL，其它列不变。"""
    db_path = tmp_path / "test.db"
    _migrate_before_0028(db_path)
    _seed_agents(db_path)

    columns_before = _columns(db_path)
    assert "avatar" not in columns_before, "0028 之前不该有 avatar"
    assert "avatar_index" not in columns_before, "0028 之前不该有 avatar_index（首版已按 #518 改写掉）"
    rows_before = _rows(db_path)

    applied = db.migrate_database(db_path, migrations_dir=MIGRATIONS_DIR)

    assert MIGRATION_0028 in applied
    assert applied.index(MIGRATION_0028) == 0, f"0028 之后不该还有更早的待执行迁移：{applied}"
    columns = _columns(db_path)
    assert columns["avatar"] is False, "avatar 必须可空：「未设置」与「设为某张」是两种状态"
    # 其它列的可空性没被 ALTER 改掉
    assert columns["team_id"] is True
    assert columns["name"] is True
    assert columns["employee_number"] is True

    # 存量行一律 NULL（= 未设置，前端继续走名字哈希 ⇒ 头像不洗牌）
    assert _avatar_values(db_path) == [(None,)] * len(rows_before)
    # 其它列逐值未变
    assert _rows(db_path) == rows_before


def test_0028_column_is_text_not_integer(tmp_path: Path) -> None:
    """**#518 的关键断言**：列声明类型是 TEXT（字符串形态），不是 INTEGER。

    `avatar` 要能装 `<kind>:<payload>`（`builtin:044`、未来的 `user:123`）。
    若有人把这条迁移改回 INTEGER，或者另加一条 0029 做类型补丁，这里会红；
    同时断言不存在 `avatar_index` 中转列（改写方案不留残壳）。
    """
    db_path = tmp_path / "test.db"
    db.migrate_database(db_path, migrations_dir=MIGRATIONS_DIR)

    types = _column_types(db_path)
    assert types["avatar"] in {"TEXT", "VARCHAR", "CHAR"}, f"avatar 应为文本列，实际 {types['avatar']!r}"
    assert "avatar_index" not in types, f"不该保留 INTEGER 中转列：{sorted(types)}"


def test_0028_stores_and_reads_back_full_ref(tmp_path: Path) -> None:
    """列能原样存下带前缀的引用串（不是只装得下数字）。"""
    db_path = tmp_path / "test.db"
    db.migrate_database(db_path, migrations_dir=MIGRATIONS_DIR)
    _seed_agents(db_path)

    with sqlite3.connect(str(db_path)) as conn:
        conn.execute("UPDATE agents SET avatar = ? WHERE name = 'alice'", ("builtin:044",))

    assert _avatar_values(db_path)[0] == ("builtin:044",)
    # 未来形态的**编码**能进列（写入路径是否放行是 API 层的事，不归迁移管）
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute("UPDATE agents SET avatar = ? WHERE name = 'bob'", ("user:123",))
    assert _avatar_values(db_path)[1] == ("user:123",)


def test_0028_keeps_existing_indexes_and_uniqueness(tmp_path: Path) -> None:
    """`ALTER TABLE ADD COLUMN` 不该动索引：`(team_id, name)` 与唯一索引都还在且真的生效。"""
    db_path = tmp_path / "test.db"
    _migrate_before_0028(db_path)
    _seed_agents(db_path)

    db.migrate_database(db_path, migrations_dir=MIGRATIONS_DIR)

    with sqlite3.connect(str(db_path)) as conn:
        indexes = {row[1]: bool(row[2]) for row in conn.execute("PRAGMA index_list('agents')")}
    assert "agents_team_id_name" in indexes, f"普通索引丢了：{indexes}"
    assert indexes.get("agents_team_id_employee_number") is True, f"唯一索引丢了：{indexes}"

    # 唯一约束仍然真的生效（不是「索引在但不起作用」）
    with sqlite3.connect(str(db_path)) as conn, pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO agents (team_id, employee_number, name, role_template_id,"
            " created_at, updated_at)"
            " VALUES (1, 1, 'alice-dup', 3, datetime('now'), datetime('now'))"
        )


def test_0028_is_idempotent_when_already_recorded(tmp_path: Path) -> None:
    """已记账后再跑是空操作：不报错、不重复记账。"""
    db_path = tmp_path / "test.db"
    db.migrate_database(db_path, migrations_dir=MIGRATIONS_DIR)

    applied = db.migrate_database(db_path, migrations_dir=MIGRATIONS_DIR)

    assert applied == []
    with sqlite3.connect(str(db_path)) as conn:
        recorded = [
            row[0] for row in conn.execute("SELECT name FROM _migrations WHERE name LIKE '0028%'")
        ]
    assert recorded == [MIGRATION_0028]


def test_0028_survives_ledger_loss(tmp_path: Path) -> None:
    """**账本丢失后重跑**：执行器把 `duplicate column name` 视为可忽略，不抛错、不改数据。

    真实可能发生：手工迁移过、账本表被重建、或用户拿旧账本配新代码。若哪天有人把这层
    放宽，这里会立刻红 —— 而不是等到某个用户的库在启动时崩掉才发现。
    """
    db_path = tmp_path / "test.db"
    db.migrate_database(db_path, migrations_dir=MIGRATIONS_DIR)
    _seed_agents(db_path)
    columns_before = _columns(db_path)
    rows_before = _rows(db_path)

    with sqlite3.connect(str(db_path)) as conn:
        conn.execute("DELETE FROM _migrations WHERE name = ?", (MIGRATION_0028,))

    applied = db.migrate_database(db_path, migrations_dir=MIGRATIONS_DIR)

    assert MIGRATION_0028 in applied, "账本删掉后应重新尝试执行"
    assert _columns(db_path) == columns_before, "重跑改变了表结构"
    assert _rows(db_path) == rows_before, "重跑改变了数据"


def test_0028_raw_replay_fails_loudly_on_duplicate_column(tmp_path: Path) -> None:
    """裸重放（不经执行器）：明确报 `duplicate column name`，不静默改坏表。"""
    db_path = tmp_path / "test.db"
    db.migrate_database(db_path, migrations_dir=MIGRATIONS_DIR)
    columns_before = _columns(db_path)
    sql = (MIGRATIONS_DIR / MIGRATION_0028).read_text(encoding="utf-8")

    with sqlite3.connect(str(db_path)) as conn, pytest.raises(sqlite3.OperationalError) as caught:
        conn.executescript(sql)

    assert "duplicate column name" in str(caught.value).lower(), str(caught.value)
    assert _columns(db_path) == columns_before, "裸重放失败后表结构不应改变"


def test_fresh_database_has_avatar_column(tmp_path: Path) -> None:
    """空库跑完整个迁移链就有该列：新装与升级拿到同一 schema。"""
    db_path = tmp_path / "test.db"

    applied = db.migrate_database(db_path, migrations_dir=MIGRATIONS_DIR)

    assert MIGRATION_0028 in applied
    columns = _columns(db_path)
    assert "avatar" in columns
    assert columns["avatar"] is False
