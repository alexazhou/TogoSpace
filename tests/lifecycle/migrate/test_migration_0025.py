"""0025 迁移（历史控制房补 `CONTROL` 标签）的生命周期测试（#464 判据 C+D）。

本迁移只做一件事：把存量「控制房」（`type='PRIVATE'` + `agent_ids` 含 OPERATOR(-1) +
含至少一个非负 agent）的 `tags` 补上 `CONTROL`。本文件钉住 5 件事：

1. **命中口径与既有判据对齐**：`get_operator_control_room()` 认哪些行，迁移就补哪些行；
2. **不误伤**：GROUP、agent-agent 的 PRIVATE、已是 `DEPT` 的房间、非法 JSON 行 —— 一条都不动，
   且已有 tag（如 `DEPT`）原样保留（`json_insert` 只追加）
3. **幂等**：迁移记账后再跑 `applied == []`、tags 一个字节不变；**手工重跑同一条 SQL** 也不产生
   重复 `CONTROL`（本仓要求「脚本需自行保证幂等」，账本只是第一层）
4. **升级路径**：老库（迁移到 0024 为止、控制房 tags 为空）跑完整迁移后自动带上标签，
   无人工步骤 —— 这就是 D 的「靠迁移账本自动生效」
5. **全新库**：空库一次迁完不报错（没有存量行时迁移是空操作，不能因此炸）
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

import db

MIGRATIONS_DIR = Path(__file__).resolve().parents[3] / "assets/migrate"
MIGRATION_0025 = "0025_backfill_control_room_tag.sql"

#: `(id, name, type, agent_ids, tags)`。
#: id 1-3 是控制房（两种成员顺序都要命中）；4-8 是绝不能被改动的对照行。
_SEEDS = [
    (1, "ctrl_a", "PRIVATE", "[-1, 11]", "[]"),
    (2, "ctrl_b", "PRIVATE", "[22, -1]", "[]"),            # 顺序颠倒也算
    (3, "ctrl_with_dept", "PRIVATE", "[-1, 33]", '["DEPT"]'),  # 已有 tag 要保留
    (4, "plain_dm", "PRIVATE", "[11, 22]", "[]"),           # agent-agent 私聊：不是控制房
    (5, "dept_group", "GROUP", "[-1, 11, 22]", '["DEPT"]'),  # 群 + DEPT：不是控制房
    (6, "operator_only", "PRIVATE", "[-1]", "[]"),          # 只有操作者：无从定位，不补
    (7, "already_tagged", "PRIVATE", "[-1, 44]", '["CONTROL"]'),  # 已标：幂等锚点
    (8, "broken_json", "PRIVATE", "[-1, 55]", "not-json"),  # 非法 tags：跳过，不能写坏
]


def _migrate_up_to_0024(db_path: Path) -> None:
    """迁移到 0024 为止（`up_to` 是前缀开区间，25 表示 < 0025）。"""
    db.migrate_database(db_path, migrations_dir=MIGRATIONS_DIR, up_to="25")


def _seed_rooms(db_path: Path) -> None:
    with sqlite3.connect(db_path) as conn:
        for room_id, name, room_type, agent_ids, tags in _SEEDS:
            conn.execute(
                "INSERT INTO rooms (id, team_id, name, type, agent_ids, tags, updated_at) "
                "VALUES (?, 1, ?, ?, ?, ?, '2026-01-01 00:00:00')",
                (room_id, name, room_type, agent_ids, tags),
            )
        conn.commit()


def _tags_by_id(db_path: Path) -> dict[int, str]:
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute("SELECT id, tags FROM rooms ORDER BY id").fetchall()
    return {row[0]: row[1] for row in rows}


@pytest.fixture()
def old_db(tmp_path: Path) -> Path:
    """一个「升级前」的库：结构到 0024、存量控制房 tags 为空。"""
    db_path = tmp_path / "legacy.db"
    _migrate_up_to_0024(db_path)
    _seed_rooms(db_path)
    return db_path


# --------------------------------------------------------------------------- #
# ① 命中口径 + 不误伤
# --------------------------------------------------------------------------- #


def test_backfills_only_control_rooms(old_db: Path) -> None:
    """控制房被补 `CONTROL`；其他行的 tags 一个字节都不变。"""
    before = _tags_by_id(old_db)

    applied = db.migrate_database(old_db, migrations_dir=MIGRATIONS_DIR)
    assert MIGRATION_0025 in applied, applied

    after = _tags_by_id(old_db)

    # 控制房：补上标签
    for room_id in (1, 2):
        assert "CONTROL" in after[room_id], f"房间 {room_id} 没被补标签：{after[room_id]!r}"
    # 已有 DEPT 的控制房：DEPT 保留 + 追加 CONTROL
    assert "DEPT" in after[3] and "CONTROL" in after[3], after[3]
    # 对照行：完全不变
    for room_id in (4, 5, 6, 7, 8):
        assert after[room_id] == before[room_id], (
            f"房间 {room_id} 被误改：{before[room_id]!r} → {after[room_id]!r}"
        )


def test_does_not_touch_non_private_or_agent_only_rooms(old_db: Path) -> None:
    """GROUP 房、agent-agent 私聊房、只有操作者的私聊房都不该带 CONTROL（逐条可指认）。"""
    db.migrate_database(old_db, migrations_dir=MIGRATIONS_DIR)
    after = _tags_by_id(old_db)

    assert "CONTROL" not in after[4], "agent-agent 私聊房被误标成控制房"
    assert "CONTROL" not in after[5], "GROUP 房被误标成控制房"
    assert "CONTROL" not in after[6], "只有操作者的异常行被误标"


# --------------------------------------------------------------------------- #
# ② 幂等（两层：账本 + SQL 自身）
# --------------------------------------------------------------------------- #


def test_not_reapplied_when_ledgered(old_db: Path) -> None:
    """已记账后再跑：`applied == []`、tags 不变。"""
    db.migrate_database(old_db, migrations_dir=MIGRATIONS_DIR)
    after_first = _tags_by_id(old_db)

    applied = db.migrate_database(old_db, migrations_dir=MIGRATIONS_DIR)

    assert applied == [], f"迁移被重复执行：{applied}"
    assert _tags_by_id(old_db) == after_first


def test_sql_itself_is_repeatable(old_db: Path) -> None:
    """**绕过账本**直接重放同一条 SQL：不产生重复 `CONTROL`（幂等不依赖账本）。"""
    db.migrate_database(old_db, migrations_dir=MIGRATIONS_DIR)
    after_first = _tags_by_id(old_db)

    sql = (MIGRATIONS_DIR / MIGRATION_0025).read_text(encoding="utf-8")
    with sqlite3.connect(old_db) as conn:
        conn.executescript(sql)
        conn.commit()

    assert _tags_by_id(old_db) == after_first, "重放 SQL 改变了 tags（不幂等）"


# --------------------------------------------------------------------------- #
# ③ 升级路径 / 全新库
# --------------------------------------------------------------------------- #


def test_upgrade_path_needs_no_manual_step(old_db: Path) -> None:
    """老库跑完整迁移后，控制房自动带上标签 —— 升级不需要人工步骤（D）。"""
    # 升级前：待补的控制房（1/2/3）确实都没有 CONTROL（id=7 是刻意预置的「已标记」行，
    # 它带着 CONTROL 是预期的幂等锚点，不参与这条断言）
    before = _tags_by_id(old_db)
    for room_id in (1, 2, 3):
        assert "CONTROL" not in before[room_id], f"造数错了：升级前房间 {room_id} 已有标签"

    db.migrate_database(old_db, migrations_dir=MIGRATIONS_DIR)

    tags = _tags_by_id(old_db)
    assert "CONTROL" in tags[1] and "CONTROL" in tags[2], tags


def test_fresh_db_migrates_without_error(tmp_path: Path) -> None:
    """空库一次迁完不报错（没有存量行时本迁移是空操作）。"""
    fresh = tmp_path / "fresh.db"

    applied = db.migrate_database(fresh, migrations_dir=MIGRATIONS_DIR)

    assert MIGRATION_0025 in applied, applied
