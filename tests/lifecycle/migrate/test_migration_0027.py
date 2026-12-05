"""0027 迁移（`rooms.pin_order` 单列）的生命周期测试（#465 首版两列 → #472 收敛为单列）。

本迁移只做一件事：给 `rooms` 加一列可空的 `pin_order`。

为什么只有一列：原方案是 `pinned_at`（置顶时间，用来排序）+ `pin_order`（预留序号）。
Operator 判定两者重复 —— 一旦支持手工上移/下移，段内顺序的真相就只能是 `pin_order`
（把后置顶的房间拖到下面时，「置顶时间」说它该在最前，两个真相源必然打架）。
所以本迁移**只加 `pin_order`**，且本文件钉住「`pinned_at` 不存在」这个负面性质：

1. 存量行不受影响：升级后老行 `pin_order` 是 NULL（= 未置顶），其它列逐列不变；
2. 表上没有 `pinned_at`：删干净，不留「只读副本」；
3. 原有约束与索引一个不少：`(team_id, name)` 唯一索引还在，`name` 仍非空；
4. 账本幂等：已记账后再跑是空操作；
5. **账本丢失后重跑仍安全**：删掉 `_migrations` 里这条记录再跑，`duplicate column name`
   被执行器识别为可忽略错误，不抛错、不写坏数据（真实可能发生：手工迁移、账本表重建）；
   裸重放 SQL 则会明确报 `duplicate column name`——失败形态清晰，不会静默改坏表；
6. 全新库一次到位：空库跑完整个链就有该列，新装与升级拿到同一 schema。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

import db

MIGRATIONS_DIR = Path(__file__).resolve().parents[3] / "assets/migrate"
MIGRATION_0027 = "0027_add_room_pin.sql"


def _migrate_before_0027(db_path: Path) -> None:
    """迁移到 0027 之前（`up_to` 是前缀开区间，27 表示 < 0027）。"""
    db.migrate_database(db_path, migrations_dir=MIGRATIONS_DIR, up_to="27")


def _seed_rooms(db_path: Path) -> None:
    """在 0027 之前的 schema 上插入存量房间（此时还没有置顶列）。

    刻意放三种形态：群聊 / 控制房 / 部门房，确保 ALTER 不会因某种 `tags` 形态出错。
    """
    with sqlite3.connect(str(db_path)) as conn:
        conn.executemany(
            "INSERT INTO rooms (team_id, name, type, initial_topic, max_turns,"
            " agent_ids, tags, i18n, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, datetime('now'), datetime('now'))",
            [
                (1, "dept-room", "GROUP", "", -1, "[1,2]", '["DEPT"]', "{}"),
                (1, "alice-control", "PRIVATE", "", -1, "[-1,7]", "[]", "{}"),
                (1, "plain-group", "GROUP", "", -1, "[7,8]", "[]", "{}"),
            ],
        )


def _columns(db_path: Path) -> dict[str, bool]:
    """{列名: 是否 NOT NULL}"""
    with sqlite3.connect(str(db_path)) as conn:
        return {
            row[1]: bool(row[3])
            for row in conn.execute("PRAGMA table_info(rooms)")
        }


def _indexes(db_path: Path) -> dict[str, bool]:
    """{索引名: 是否唯一}"""
    with sqlite3.connect(str(db_path)) as conn:
        return {
            row[1]: bool(row[2])
            for row in conn.execute("PRAGMA index_list('rooms')")
        }


def _rows(db_path: Path) -> list[tuple]:
    """存量列（不含置顶列）—— 迁移前后都能查，用来证明「其它列一字未变」。"""
    with sqlite3.connect(str(db_path)) as conn:
        return list(
            conn.execute(
                "SELECT team_id, name, type, agent_ids, tags FROM rooms ORDER BY id"
            )
        )


def _pin_values(db_path: Path) -> list[tuple]:
    """置顶列（迁移后才存在）。"""
    with sqlite3.connect(str(db_path)) as conn:
        return list(conn.execute("SELECT pin_order FROM rooms ORDER BY id"))


def test_0027_adds_nullable_pin_column(tmp_path: Path) -> None:
    """存量库升到 0027：`pin_order` 存在且可空，老行是 NULL，其它列不变，`pinned_at` 不存在。"""
    db_path = tmp_path / "test.db"
    _migrate_before_0027(db_path)
    _seed_rooms(db_path)

    columns_before = _columns(db_path)
    assert "pinned_at" not in columns_before, "0027 之前不该有 pinned_at（它从未在任何库落地过）"
    assert "pin_order" not in columns_before, "0027 之前不该有 pin_order"
    rows_before = _rows(db_path)

    applied = db.migrate_database(db_path, migrations_dir=MIGRATIONS_DIR)

    assert MIGRATION_0027 in applied
    assert applied.index(MIGRATION_0027) == 0, f"0027 之后不该还有更早的待执行迁移：{applied}"
    columns = _columns(db_path)
    assert columns["pin_order"] is False, "pin_order 必须可空：存量行是「未置顶」"
    # #472：`pinned_at` 彻底删掉，不留只读副本（存在性断言，不是「值为空」）
    assert "pinned_at" not in columns, f"`pinned_at` 应已从 rooms 移除，实际列：{sorted(columns)}"
    # 其它列的可空性没被 ALTER 改掉
    assert columns["team_id"] is True
    assert columns["name"] is True
    assert columns["type"] is True

    # 存量行 pin_order 都是 NULL，其它列逐字节未变
    assert _rows(db_path) == rows_before
    assert _pin_values(db_path) == [(None,)] * len(rows_before)


def test_0027_keeps_existing_indexes_and_uniqueness(tmp_path: Path) -> None:
    """`ALTER TABLE ADD COLUMN` 不该动索引：`(team_id, name)` 唯一仍在且真的生效。"""
    db_path = tmp_path / "test.db"
    _migrate_before_0027(db_path)
    _seed_rooms(db_path)

    db.migrate_database(db_path, migrations_dir=MIGRATIONS_DIR)

    indexes = _indexes(db_path)
    assert len(indexes) >= 1, f"rooms 至少应有 (team_id, name) 唯一索引：{indexes}"
    assert any(unique for unique in indexes.values()), f"唯一索引丢了：{indexes}"

    # 唯一约束仍然真的生效（不是「索引在但不起作用」）
    with sqlite3.connect(str(db_path)) as conn, pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO rooms (team_id, name, type, agent_ids, tags, i18n, created_at, updated_at)"
            " VALUES (1, 'dept-room', 'GROUP', '[1,2]', '[]', '{}',"
            " datetime('now'), datetime('now'))"
        )


def test_0027_is_idempotent_when_already_recorded(tmp_path: Path) -> None:
    """已记账后再跑是空操作：不报错、不重复记账。"""
    db_path = tmp_path / "test.db"
    db.migrate_database(db_path, migrations_dir=MIGRATIONS_DIR)

    applied = db.migrate_database(db_path, migrations_dir=MIGRATIONS_DIR)

    assert applied == []
    with sqlite3.connect(str(db_path)) as conn:
        recorded = [
            row[0]
            for row in conn.execute("SELECT name FROM _migrations WHERE name LIKE '0027%'")
        ]
    assert recorded == [MIGRATION_0027]


def test_0027_survives_ledger_loss(tmp_path: Path) -> None:
    """**账本丢失后重跑**（手工迁移 / 账本表被重建）：不抛错、列与数据都不变。

    这条是本文件的重点：`ALTER TABLE ADD COLUMN` 在 SQLite 里没有 `IF NOT EXISTS`，
    真幂等靠执行器把 `duplicate column name` 识别为可忽略错误。若哪天有人把这层放宽，
    这里会立刻红 —— 而不是等到某个用户的库在启动时崩掉才发现。
    """
    db_path = tmp_path / "test.db"
    db.migrate_database(db_path, migrations_dir=MIGRATIONS_DIR)
    _seed_rooms(db_path)
    columns_before = _columns(db_path)
    rows_before = _rows(db_path)

    # 模拟「代码比账本新」：删掉账本记录，让执行器再跑一次这条迁移
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute("DELETE FROM _migrations WHERE name = ?", (MIGRATION_0027,))

    applied = db.migrate_database(db_path, migrations_dir=MIGRATIONS_DIR)

    assert MIGRATION_0027 in applied, "账本删掉后应重新尝试执行"
    assert _columns(db_path) == columns_before, "重跑改变了表结构"
    assert _rows(db_path) == rows_before, "重跑改变了数据"


def test_0027_raw_replay_fails_loudly_on_duplicate_column(tmp_path: Path) -> None:
    """裸重放（不经执行器）：明确报 `duplicate column name`，不静默改坏表。

    与 `0025`（纯 UPDATE，可裸重放）不同，ALTER 类迁移在 SQLite 里无法写成可重放；
    这里钉的是**失败形态**：报的是可被识别的 `duplicate column name`，
    而不是别的错误，也不是「静默什么都不做」。
    """
    db_path = tmp_path / "test.db"
    db.migrate_database(db_path, migrations_dir=MIGRATIONS_DIR)
    columns_before = _columns(db_path)
    sql = (MIGRATIONS_DIR / MIGRATION_0027).read_text(encoding="utf-8")

    with sqlite3.connect(str(db_path)) as conn, pytest.raises(sqlite3.OperationalError) as caught:
        conn.executescript(sql)

    assert "duplicate column name" in str(caught.value).lower(), str(caught.value)
    assert _columns(db_path) == columns_before, "裸重放失败后表结构不应改变"


def test_fresh_database_has_pin_column(tmp_path: Path) -> None:
    """空库跑完整个迁移链就有该列（且没有 `pinned_at`）：新装与升级拿到同一 schema。"""
    db_path = tmp_path / "test.db"

    applied = db.migrate_database(db_path, migrations_dir=MIGRATIONS_DIR)

    assert MIGRATION_0027 in applied
    columns = _columns(db_path)
    assert "pin_order" in columns
    assert "pinned_at" not in columns, f"`pinned_at` 不该出现在任何新装库：{sorted(columns)}"
