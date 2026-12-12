from __future__ import annotations

import logging
from datetime import datetime

import peewee

from .base import DbModelBase, JsonField

logger = logging.getLogger(__name__)


class AttachmentListField(JsonField):
    """`attachments` 列的**读边界**收口（#532）：只放行 dict 元素。

    #530 把裸 `TextField` 换成 `JsonField` 后，读值直接透传 JSON，原先手写
    `parse_attachments_json` 的「逐条收敛」能力随之消失：`attachments='[1,2,3]'`
    这类脏行（只能人工改库 / 历史遗留产生）会原样透出，`promptBuilder._format_attachment_line`
    调 `item.get(...)` 直接抛 `AttributeError`，把整轮 prompt 渲染打挂。

    写路径（`build_chat_attachments`）已有严格校验，所以**不在写侧再 normalize**，
    只在读这一处收口：

    - 非 list（对象 / 解析出的 dict）→ `[]`，等价「无附件」；
    - list 内非 dict 元素丢弃，合法元素保留（脏元素不连累同一条消息里的真附件）；
    - `NULL` 仍返回 `None`，由 `to_json()` 统一兜成 `[]`（「无附件存 NULL」这条契约不变）。
    """

    def python_value(self, value):
        data = super().python_value(value)
        if data is None:
            return None
        if not isinstance(data, list):
            return []
        return [item for item in data if isinstance(item, dict)]


class GtRoomMessage(DbModelBase):
    room_id: int = peewee.IntegerField(null=False)
    sender_id: int = peewee.IntegerField(null=True)
    content: str = peewee.TextField(null=False)
    send_time: datetime = peewee.DateTimeField(null=False)
    insert_immediately: bool = peewee.BooleanField(null=False, default=False)
    # V20: 消息在房间内的显示顺序。immediately 消息在注入前为 NULL，注入时由 agentTurnRunner 赋值。
    seq: int | None = peewee.IntegerField(null=True, default=None)

    # 0029: 附件元信息数组（#526 引入，#530 列名定为 `attachments`）。
    # 形状 `[{resource_id, filename, mime_type}]`；`NULL` = 无附件。
    # 用仓内 `JsonField`（TEXT ↔ JSON 自动互转，与 `i18n` / `config` / `tags` / `depends_on`
    # 等 18 处 JSON 列同一口径）：**列名就是名词本身，不带 `_json` 后缀，也不需要手写
    # dump/parse 与 `JSON_EXCLUDE` 补丁** —— 这些补丁原本只是为了绕开「裸 TextField 会把
    # JSON 文本原样吐进接口」这个问题，换 JsonField 后问题本身不存在了。
    #
    # 只存 `resource_id` / `filename` / `mime_type`，不 JOIN `resources` 表：消息列表是最高频
    # 的读路径，为展示文件名去 JOIN 一次资源表并不划算，而资源被物理删除后「知道这里原本
    # 有一张图」反而是有用信息（前端据此渲染占位图，设计 step2 §2.1）。
    #
    # 读边界用 `AttachmentListField`（#532）：脏行里的非 dict 元素在**读**时被过滤，
    # 不让 `[1,2,3]` 这种人工改库产生的行把 prompt 渲染打挂。
    attachments: list[dict] | None = AttachmentListField(null=True)

    # 非数据库字段，不持久化；由业务代码在创建或恢复消息时手动赋值
    sender_display_name: str = ""

    def to_json(self) -> dict:
        """序列化：`attachments` 恒为数组（无附件 / 存量 `NULL` 一律 `[]`）。

        只做这一件事 —— 字段名与列名一致后，不再需要 `pop` 原始列、也不再需要
        `JSON_EXCLUDE`。`None`（存量消息、以及显式写成 NULL 的行）必须兜成 `[]`：
        契约要求「无附件」是空数组而不是 `null`，前端归一化只认数组。

        同时挡一层「不是数组的脏数据」（历史上被人手写 SQL 塞过对象/字符串）：
        非 list 一律按无附件返回，宁可少显示附件，也不能让一条脏行把消息列表接口打挂。
        """
        payload = super().to_json()
        attachments = self.attachments
        payload["attachments"] = attachments if isinstance(attachments, list) else []
        return payload

    class Meta:
        table_name = "room_messages"
