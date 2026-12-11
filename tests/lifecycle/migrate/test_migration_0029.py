"""0029 迁移（`room_messages.attachments_json`）的生命周期测试（#526）。

本迁移只做一件事：给 `room_messages` 加一列可空的 `attachments_json TEXT`，存结构化
附件数组的 JSON 文本（`[{resource_id, filename, mime_type}]`）。

产品硬线是「老库升级后消息照常可读、不洗牌」，所以除了结构，还要钉三条：

1. 账本里确实记上 `0029`（账本行只有在 `apply_migration` 成功后才写，比手动 split SQL 强）；
2. 存量消息的 `attachments_json` 一律 **NULL**（= 无附件 ⇒ 接口序列化成 `[]`），
   其它列逐列不变（ALTER 不动存量数据）；
3. 重复迁移幂等（升级中断后重跑不会卡住，也不会重复加列）。

列类型必须是 TEXT 而不是别的（如 JSON/JSONB）：SQLite 是动态类型，但本仓读路径
（`parse_attachments_json`）按「文本 → json.loads」解析，声明类型是给后来人的契约。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import db

from model.dbModel.gtRoomMessage import GtRoomMessage, parse_attachments_json

MIGRATIONS_DIR = Path(__file__).resolve().parents[3] / "assets/migrate"
MIGRATION_0029 = "0029_add_room_message_attachments.sql"


def _migrate_before_0029(db_path: Path) -> None:
    """迁移到 0029 之前（`up_to` 是开区间，29 表示 < 0029）。"""
    db.migrate_database(db_path, migrations_dir=MIGRATIONS_DIR, up_to="29")


def _seed_messages(db_path: Path) -> None:
    """在 0029 之前的 schema 上插入历史消息（此时还没有附件列）。"""
    with sqlite3.connect(str(db_path)) as conn:
        conn.executemany(
            "INSERT INTO room_messages (room_id, sender_id, content, send_time,"
            " insert_immediately, seq, created_at, updated_at)"
            " VALUES (?, ?, ?, '2026-12-11 10:00:00.000000', 0, ?,"
            " '2026-12-11 10:00:00.000000', '2026-12-11 10:00:00.000000')",
            [
                (1, -1, "历史消息一", 0),
                (1, 7, "历史消息二", 1),
            ],
        )


def _columns(db_path: Path) -> dict[str, tuple[str, bool]]:
    """{列名: (声明类型, 是否 NOT NULL)}"""
    with sqlite3.connect(str(db_path)) as conn:
        return {row[1]: ((row[2] or "").upper(), bool(row[3])) for row in conn.execute("PRAGMA table_info(room_messages)")}


def _applied(db_path: Path) -> list[str]:
    with sqlite3.connect(str(db_path)) as conn:
        return [row[0] for row in conn.execute("SELECT name FROM _migrations ORDER BY name")]


def _rows(db_path: Path) -> list[tuple]:
    with sqlite3.connect(str(db_path)) as conn:
        return list(
            conn.execute(
                "SELECT room_id, sender_id, content, send_time, insert_immediately, seq"
                " FROM room_messages ORDER BY seq"
            )
        )


def _attachments_column(db_path: Path) -> list[tuple]:
    with sqlite3.connect(str(db_path)) as conn:
        return list(conn.execute("SELECT attachments_json FROM room_messages ORDER BY seq"))


def test_migration_adds_nullable_text_column_and_records_ledger(tmp_path):
    db_path = tmp_path / "migrate_0029.db"
    _migrate_before_0029(db_path)
    assert MIGRATION_0029 not in _applied(db_path)
    assert "attachments_json" not in _columns(db_path)

    _seed_messages(db_path)
    before = _rows(db_path)

    applied = db.migrate_database(db_path, migrations_dir=MIGRATIONS_DIR)

    assert MIGRATION_0029 in applied
    assert MIGRATION_0029 in _applied(db_path)
    columns = _columns(db_path)
    assert columns["attachments_json"] == ("TEXT", False), "必须是可空 TEXT 列"
    # 存量行：附件列一律 NULL（= 无附件），其它列逐列不变
    assert _attachments_column(db_path) == [(None,), (None,)]
    assert _rows(db_path) == before


def test_migration_is_idempotent_on_rerun(tmp_path):
    """重跑迁移：不报错、不重复记账、数据不变（升级中断后重跑必须安全）。"""
    db_path = tmp_path / "migrate_0029_rerun.db"
    _migrate_before_0029(db_path)
    _seed_messages(db_path)

    db.migrate_database(db_path, migrations_dir=MIGRATIONS_DIR)
    rows_after_first = _rows(db_path)

    second = db.migrate_database(db_path, migrations_dir=MIGRATIONS_DIR)
    assert second == [], "第二次迁移不应再应用任何文件"
    assert _applied(db_path).count(MIGRATION_0029) == 1
    assert _rows(db_path) == rows_after_first


def test_historical_rows_serialize_to_empty_attachments(tmp_path):
    """老消息经模型序列化后 `attachments` 是 `[]`，且原始列不外泄。

    这是「老库升级后历史消息接口返回 `attachments: []`」的最小可判定形态：
    直接对同一行的 `NULL` 值走读路径（`parse_attachments_json` → `to_json`）。
    """
    db_path = tmp_path / "migrate_0029_serialize.db"
    _migrate_before_0029(db_path)
    _seed_messages(db_path)
    db.migrate_database(db_path, migrations_dir=MIGRATIONS_DIR)

    message = GtRoomMessage(
        id=1,
        room_id=1,
        sender_id=-1,
        content="历史消息一",
        send_time=__import__("datetime").datetime(2026, 12, 11, 10, 0, 0),
        insert_immediately=False,
        seq=0,
        attachments_json=None,
    )

    assert message.attachments == []
    assert parse_attachments_json(None) == []

    payload = message.to_json()
    assert payload["attachments"] == []
    assert "attachments_json" not in payload, "原始 JSON 字符串不得出现在接口返回里"
