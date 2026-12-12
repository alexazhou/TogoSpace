"""`gtRoomMessageManager` 附件列的**真库往返**测试（#530）。

为什么单独有这份：`attachments` 换成了仓内 `JsonField`（TEXT ↔ JSON 自动互转），
「Python list 进库、库里的文本、再读出来还是 list」这条链只在真库上才成立 ——
用 mock 掉 DAL 的用例（`tests/unit/service/test_room_message_store.py`）证明不了
`db_value` / `python_value` 真的接上了。这里用真迁移 + 线上同款异步库跑一遍。

同时钉两条契约：
1. 无附件写 `NULL`（不用 `'[]'` 占位：两种「无附件」写法混在一列里，之后任何
   `attachments IS NULL` 的统计都会漏一半行）；
2. 存量 `NULL` 行经 `to_json()` 序列化成 `[]`（不是 `null`，也不是缺键）。
"""

from __future__ import annotations

from datetime import datetime

import pytest

import db as db_tool
from dal.db import gtRoomMessageManager
from model.dbModel.base import bind_database, unbind_database
from model.dbModel.gtRoomMessage import GtRoomMessage
from service.ormService import AioSqliteDatabase

MIGRATION_0029 = "0029_add_room_message_attachments.sql"
_ATTACHMENTS = [
    {"resource_id": 42, "filename": "screenshot.png", "mime_type": "image/png"},
    {"resource_id": 43, "filename": "b.webp", "mime_type": "image/webp"},
]


@pytest.fixture
async def message_db(tmp_path):
    """临时库文件 + 真迁移 + 线上同款异步库（建表全部来自迁移文件）。"""
    db_path = str(tmp_path / "room_message.db")
    db_tool.migrate_database(db_path)

    database = AioSqliteDatabase(db_path, pool_params={"timeout": 30})
    bind_database(database)
    await database.aio_connect()
    try:
        yield database
    finally:
        unbind_database()
        await database.aio_close()


async def test_migration_creates_attachments_column_and_records_ledger(message_db):
    async def _fetch(cursor):
        return await cursor.fetchall()

    columns = await message_db.aio_execute_sql(
        "SELECT name, type, \"notnull\" FROM pragma_table_info('room_messages')",
        fetch_results=_fetch,
    )
    by_name = {row[0]: (row[1], bool(row[2])) for row in columns}
    assert "attachments" in by_name, "列名必须是不带 _json 后缀的 attachments"
    assert by_name["attachments"] == ("TEXT", False), "JsonField 落成可空 TEXT 列"
    assert "attachments_json" not in by_name, "改名窗口内不得留下旧列"

    ledger = await message_db.aio_execute_sql(
        "SELECT name FROM _migrations WHERE name = ?", (MIGRATION_0029,), fetch_results=_fetch
    )
    assert ledger == [(MIGRATION_0029,)]


async def test_attachments_roundtrip_through_real_db(message_db):
    """写入 → 库里是 JSON 文本 → 读回是 list → to_json 仍是同一个 list。"""
    created = await gtRoomMessageManager.append_room_message(
        room_id=1,
        sender_id=-1,
        content="",
        send_time=datetime(2026, 12, 12, 9, 0, 0),
        insert_immediately=False,
        seq=0,
        attachments=_ATTACHMENTS,
    )
    assert created.id is not None

    loaded = await gtRoomMessageManager.get_room_message_by_id(created.id)
    assert loaded is not None
    assert loaded.attachments == _ATTACHMENTS, "JsonField 必须把 TEXT 解回 list"
    assert loaded.to_json()["attachments"] == _ATTACHMENTS
    # 对外 JSON 里不得出现 `*_json` 形态的原始列
    assert not [key for key in loaded.to_json() if key.endswith("_json")]


async def test_message_without_attachments_stores_null_and_serializes_empty(message_db):
    created = await gtRoomMessageManager.append_room_message(
        room_id=1,
        sender_id=-1,
        content="纯文本",
        send_time=datetime(2026, 12, 12, 9, 1, 0),
        insert_immediately=False,
        seq=1,
    )

    async def _fetch(cursor):
        return await cursor.fetchall()

    rows = await message_db.aio_execute_sql(
        "SELECT attachments FROM room_messages WHERE id = ?", (created.id,), fetch_results=_fetch
    )
    assert rows == [(None,)], "无附件必须存 NULL，不能存 '[]'"

    loaded = await gtRoomMessageManager.get_room_message_by_id(created.id)
    assert loaded is not None
    assert loaded.to_json()["attachments"] == [], "存量/无附件消息对外是 []，不是 null"


async def test_legacy_null_row_serializes_to_empty_list(message_db):
    """老库升级后遗留的 NULL 行（不经过 append_room_message）：读出来仍是 `[]`。"""

    async def _fetch(cursor):
        return await cursor.fetchall()

    await message_db.aio_execute_sql(
        "INSERT INTO room_messages (room_id, sender_id, content, send_time, insert_immediately,"
        " seq, attachments, created_at, updated_at)"
        " VALUES (1, -1, '历史消息', '2026-12-11 10:00:00.000000', 0, 0, NULL,"
        " '2026-12-11 10:00:00.000000', '2026-12-11 10:00:00.000000')",
        fetch_results=_fetch,
    )
    rows = await GtRoomMessage.select().aio_execute()
    message = list(rows)[0]

    assert message.attachments is None
    assert message.to_json()["attachments"] == []


async def _insert_raw_attachments(message_db, raw_sql_literal: str) -> GtRoomMessage:
    """绕过写路径校验，手写 SQL 把脏值塞进 `attachments` 列（模拟人工改库 / 历史遗留）。"""

    async def _fetch(cursor):
        return await cursor.fetchall()

    await message_db.aio_execute_sql(
        "INSERT INTO room_messages (room_id, sender_id, content, send_time, insert_immediately,"
        " seq, attachments, created_at, updated_at)"
        " VALUES (1, -1, '纯图片', '2026-12-12 10:00:00.000000', 0, 0,"
        f" {raw_sql_literal}, '2026-12-12 10:00:00.000000', '2026-12-12 10:00:00.000000')",
        fetch_results=_fetch,
    )
    rows = await GtRoomMessage.select().order_by(GtRoomMessage.id.desc()).limit(1).aio_execute()
    return list(rows)[0]


async def test_dirty_attachments_degrade_to_empty_list_on_read(message_db):
    """#532 复现路径：`attachments='[1,2,3]'` / JSON 对象行读出来必须退化成 `[]`，而不是原样透出。

    原样透出会让 `build_turn_update_prompt` → `_format_attachment_line` 调
    `item.get(...)` 抛 `AttributeError`，把整轮 prompt 渲染打挂。
    """
    from service.agentService.promptBuilder import build_turn_update_prompt

    for raw in ("'[1,2,3]'", """'{"resource_id": 7}'"""):
        message = await _insert_raw_attachments(message_db, raw)

        assert message.attachments == [], f"非 dict 元素/非数组必须在读边界被过滤：{raw}"
        assert message.to_json()["attachments"] == []
        prompt = build_turn_update_prompt("测试房间", [message], exclude_agent_id=0)
        assert "[附件:" not in prompt, f"全是脏元素时等价于「无附件」，不得渲染附件行：{raw}"


async def test_mixed_dirty_and_valid_elements_keep_only_dicts(message_db):
    """脏元素不得连累同一条消息里的真附件：过滤后形状仍是 `list[dict]`，prompt 正常出附件行。"""
    from service.agentService.promptBuilder import build_turn_update_prompt

    message = await _insert_raw_attachments(
        message_db,
        """'[{"resource_id": 7, "filename": "脏行里的真图.png", "mime_type": "image/png"}, 1, "x", null]'""",
    )

    assert message.attachments == [
        {"resource_id": 7, "filename": "脏行里的真图.png", "mime_type": "image/png"}
    ]
    assert all(isinstance(item, dict) for item in message.attachments)
    prompt = build_turn_update_prompt("测试房间", [message], exclude_agent_id=0)
    assert "[附件: resource_id=7" in prompt
    assert "脏行里的真图.png" in prompt
