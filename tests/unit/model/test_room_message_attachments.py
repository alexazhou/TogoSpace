"""`GtRoomMessage.attachments` 的模型层测试（#526 引入，#530 改用 `JsonField`）。

三条不变量：

1. **对外恒为数组**：无附件 / 存量 `NULL` → `[]`（不是 `null`、不是缺键）；
2. **不再有原始列外泄**：字段名与列名一致后，消息 JSON 里不该出现任何 `*_json` 形态的键
   （判据用后缀扫描，将来新增合法字段不会被误伤）；
3. **脏数据兜底**：历史行被手写 SQL 塞过非数组（对象 / 字符串）时，序列化按无附件处理，
   宁可少显示附件也不能让一条脏行把消息列表接口打挂。

JSON ↔ TEXT 的互转由 `JsonField` 负责，**真库往返**在
`tests/unit/dal/test_gt_room_message_manager.py` 里验，不在这份纯模型用例里重复。
"""

from __future__ import annotations

from datetime import datetime

from model.dbModel.gtRoomMessage import GtRoomMessage

_ATTACHMENT = {"resource_id": 42, "filename": "screenshot.png", "mime_type": "image/png"}


def _msg(attachments=None, content: str = "hi") -> GtRoomMessage:
    return GtRoomMessage(
        id=1,
        room_id=1,
        sender_id=-1,
        content=content,
        send_time=datetime(2026, 12, 12, 9, 0, 0),
        insert_immediately=False,
        seq=0,
        attachments=attachments,
    )


def test_field_is_named_attachments_without_json_suffix():
    """列名/字段名就是名词本身（本仓 18 处 JSON 列同一口径）。"""
    field_names = {field.name for field in GtRoomMessage._meta.sorted_fields}

    assert "attachments" in field_names
    assert not [name for name in field_names if name.endswith("_json")]


def test_to_json_exposes_attachments_list():
    payload = _msg([_ATTACHMENT]).to_json()

    assert payload["attachments"] == [_ATTACHMENT]
    # 其余字段不受影响（回归护栏：别为了加附件把消息本体弄丢）
    assert payload["content"] == "hi"
    assert payload["room_id"] == 1
    assert payload["seq"] == 0


def test_to_json_without_attachments_returns_empty_list():
    payload = _msg(None).to_json()

    assert payload["attachments"] == []
    assert not [key for key in payload if key.endswith("_json")], "不得出现原始 JSON 列"


def test_non_list_value_degrades_to_empty_list():
    """脏数据兜底：对象/字符串一律当无附件（历史行可能被手写 SQL 改过）。"""
    for dirty in ({"resource_id": 1}, "not-json", "[1,2,3]"):
        assert _msg(dirty).to_json()["attachments"] == [], dirty


def test_empty_list_stays_empty_list():
    assert _msg([]).to_json()["attachments"] == []
