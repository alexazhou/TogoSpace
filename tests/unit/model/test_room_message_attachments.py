"""`GtRoomMessage` 附件序列化 / 解析的单元测试（#526）。

三条不变量：

1. **读路径绝不打挂**：`NULL` / 坏 JSON / 非数组 / 条目缺键，一律降级成「没有附件」
   或「少一条附件」，不能让一条脏数据把整个消息列表接口变成 500；
2. **对外只出结构化数组**：`to_json()` 输出 `attachments: [...]`，不出现
   `attachments_json` 原始字符串（HTTP 历史与 WS 推送都走这一处）；
3. **写入收敛**：`dump_attachments` 对空列表存 `NULL` 而不是 `'[]'`，并丢弃不合形条目。
"""

from __future__ import annotations

import json
from datetime import datetime

from model.dbModel.gtRoomMessage import (
    GtRoomMessage,
    dump_attachments,
    parse_attachments_json,
)

_ATTACHMENT = {"resource_id": 42, "filename": "screenshot.png", "mime_type": "image/png"}


def _msg(attachments_json: str | None = None, content: str = "hi") -> GtRoomMessage:
    return GtRoomMessage(
        id=1,
        room_id=1,
        sender_id=-1,
        content=content,
        send_time=datetime(2026, 12, 12, 9, 0, 0),
        insert_immediately=False,
        seq=0,
        attachments_json=attachments_json,
    )


def test_parse_returns_empty_for_missing_or_broken_values():
    assert parse_attachments_json(None) == []
    assert parse_attachments_json("") == []
    assert parse_attachments_json("not-json") == []
    assert parse_attachments_json('{"resource_id": 1}') == [], "非数组一律当无附件"
    assert parse_attachments_json("[1, 2, 3]") == [], "条目不是对象则整条丢弃"


def test_parse_drops_only_malformed_entries():
    payload = json.dumps([
        _ATTACHMENT,
        {"resource_id": 0, "filename": "x.png", "mime_type": "image/png"},      # id 非法
        {"resource_id": "7", "filename": "x.png", "mime_type": "image/png"},    # id 非整数
        {"resource_id": 8, "filename": "", "mime_type": "image/png"},           # 文件名空
        {"resource_id": 9, "filename": "y.png"},                                # 缺 mime
    ])
    assert parse_attachments_json(payload) == [_ATTACHMENT]


def test_parse_strips_unknown_keys():
    payload = json.dumps([{**_ATTACHMENT, "storage_rel_path": "team_1/aa/x.png"}])
    assert parse_attachments_json(payload) == [_ATTACHMENT], "多余键不得透出"


def test_dump_uses_null_for_empty_and_dedups_malformed():
    assert dump_attachments(None) is None
    assert dump_attachments([]) is None, "空列表必须存 NULL，不能存 '[]'"
    assert dump_attachments([{"resource_id": 0}]) is None, "全是不合形条目也存 NULL"

    dumped = dump_attachments([_ATTACHMENT])
    assert json.loads(dumped) == [_ATTACHMENT]


def test_dump_and_parse_roundtrip():
    assert parse_attachments_json(dump_attachments([_ATTACHMENT])) == [_ATTACHMENT]


def test_to_json_exposes_attachments_and_hides_raw_column():
    payload = _msg(dump_attachments([_ATTACHMENT])).to_json()

    assert payload["attachments"] == [_ATTACHMENT]
    assert "attachments_json" not in payload
    # 其余字段不受影响（回归护栏：别为了加附件把消息本体弄丢）
    assert payload["content"] == "hi"
    assert payload["room_id"] == 1
    assert payload["seq"] == 0


def test_to_json_without_attachments_returns_empty_list():
    payload = _msg(None).to_json()
    assert payload["attachments"] == []
    assert "attachments_json" not in payload
