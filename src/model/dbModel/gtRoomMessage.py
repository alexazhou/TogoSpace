from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any

import peewee

from .base import DbModelBase

logger = logging.getLogger(__name__)

#: 单条附件记录里**唯一被承认**的三个键（设计 step2 §2.1）。
#: 落库时按这个顺序序列化、读出时按这个顺序重建——多出来的键丢掉，缺键的条目整条丢掉。
ATTACHMENT_KEYS = ("resource_id", "filename", "mime_type")


def _normalize_attachment(raw: Any) -> dict | None:
    """把一条附件记录收敛成 `{resource_id, filename, mime_type}`；不合形返回 None。

    读库路径上必须容忍脏数据（手写 SQL、未来版本回滚都会留下它）：解析失败只能
    降级成「这条消息没有附件」，绝不能让一条坏附件把整个消息列表接口打挂。
    """
    if not isinstance(raw, dict):
        return None
    resource_id = raw.get("resource_id")
    if isinstance(resource_id, bool) or not isinstance(resource_id, int) or resource_id <= 0:
        return None
    filename = raw.get("filename")
    mime_type = raw.get("mime_type")
    if not isinstance(filename, str) or not filename:
        return None
    if not isinstance(mime_type, str) or not mime_type:
        return None
    return {"resource_id": resource_id, "filename": filename, "mime_type": mime_type}


def parse_attachments_json(raw: str | None) -> list[dict]:
    """解析 `attachments_json` 列的值；`None` / 坏 JSON / 非数组一律返回 `[]`。

    单独抽成模块级函数（而不是模型方法）是为了让**写入前的校验**与**读出后的解析**
    共用同一份收敛规则：两边各写一套迟早会出现「存进去 5 个、读出来 4 个」。
    """
    if raw is None or raw == "":
        return []
    if isinstance(raw, (list, dict)):
        # peewee 的 JsonField 形态也会走到这里（历史库/未来字段类型变更），统一按数组处理
        payload: Any = raw
    else:
        try:
            payload = json.loads(raw)
        except (TypeError, ValueError) as exc:
            logger.warning("attachments_json parse failed, treated as empty: error=%s", exc)
            return []
    if not isinstance(payload, list):
        return []
    items: list[dict] = []
    for entry in payload:
        normalized = _normalize_attachment(entry)
        if normalized is not None:
            items.append(normalized)
    return items


def dump_attachments(items: list[dict] | None) -> str | None:
    """把附件列表序列化成 `attachments_json` 列值；空列表存 `NULL`（= 无附件）。

    存 `NULL` 而不是 `'[]'`：老消息全是 `NULL`，两种「无附件」写法混在一列里，
    之后任何 `attachments_json IS NULL` 的统计都会漏掉一半行。
    """
    if not items:
        return None
    cleaned = [item for item in (_normalize_attachment(raw) for raw in items) if item is not None]
    if not cleaned:
        return None
    return json.dumps(cleaned, ensure_ascii=False, sort_keys=True)


class GtRoomMessage(DbModelBase):
    room_id: int = peewee.IntegerField(null=False)
    sender_id: int = peewee.IntegerField(null=True)
    content: str = peewee.TextField(null=False)
    send_time: datetime = peewee.DateTimeField(null=False)
    insert_immediately: bool = peewee.BooleanField(null=False, default=False)
    # V20: 消息在房间内的显示顺序。immediately 消息在注入前为 NULL，注入时由 agentTurnRunner 赋值。
    seq: int | None = peewee.IntegerField(null=True, default=None)

    # 0029: 附件元信息数组（JSON 文本）。`NULL` = 无附件（#526）。
    # 只存 `resource_id` / `filename` / `mime_type`，不 JOIN `resources` 表：消息列表
    # 是最高频的读路径，为展示文件名去 JOIN 一次资源表并不划算，而资源被物理删除后
    # 「知道这里原本有一张图」反而是有用的信息（前端据此渲染占位图，设计 step2 §2.1）。
    attachments_json: str | None = peewee.TextField(null=True, default=None)

    # 非数据库字段，不持久化；由业务代码在创建或恢复消息时手动赋值
    sender_display_name: str = ""

    #: 原始列不进对外 JSON（见 `to_json`：基类 `model_to_dict(exclude=...)` 收字符串
    #: 不生效，与 `GtResource` 是同一个坑，因此自己 pop）。
    JSON_EXCLUDE = ["attachments_json"]

    @property
    def attachments(self) -> list[dict]:
        """结构化附件列表：`[{resource_id, filename, mime_type}]`，无附件为 `[]`。"""
        return parse_attachments_json(self.attachments_json)

    def to_json(self) -> dict:
        """序列化：输出 `attachments` 数组，丢掉 `attachments_json` 原始字符串。

        HTTP 历史接口、DTO 转换与 WebSocket 推送都经由 `json_dump`→`to_json`，
        改这一处即可让两条路径口径一致（设计 step2 §2.1-2）。
        """
        payload = super().to_json()
        payload.pop("attachments_json", None)
        payload["attachments"] = self.attachments
        return payload

    class Meta:
        table_name = "room_messages"
