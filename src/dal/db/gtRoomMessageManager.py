from __future__ import annotations

from datetime import datetime
import peewee
from peewee import fn

from model.dbModel.gtRoomMessage import GtRoomMessage
from . import gtRoomManager


async def append_room_message(
    room_id: int,
    sender_id: int,
    content: str,
    send_time: datetime,
    insert_immediately: bool = False,
    seq: int | None = None,
    attachments_json: str | None = None,
) -> GtRoomMessage:
    """插入一条房间消息。

    `attachments_json` 是**已序列化好**的附件数组文本（`None` = 无附件）：
    序列化/解析统一收在 `model.dbModel.gtRoomMessage.dump_attachments` /
    `parse_attachments_json` 里，本层不做二次加工，避免两处各有一套收敛规则。
    """
    return await GtRoomMessage.aio_create(
        room_id=room_id,
        sender_id=sender_id,
        content=content,
        send_time=send_time,
        insert_immediately=insert_immediately,
        seq=seq,
        attachments_json=attachments_json,
    )


async def escalate_message_to_immediate(message_id: int) -> None:
    """将已发出的普通消息升级为 immediately 消息：只置 insert_immediately=True。

    不再重置 seq=NULL —— 顺序在消息发出的那一刻就已固定，升级改变的是
    「什么时候被读到」而不是「排在哪」。重置 seq 正是旧实现乱序的根源：
    升级后 seq 变 NULL，flush 时又拿到比原位置更靠后的新号，于是后发的
    immediate 消息反而排到了先发的普通消息前面。
    """
    await (
        GtRoomMessage
        .update(insert_immediately=True)
        .where(GtRoomMessage.id == message_id)  # type: ignore[attr-defined]
        .aio_execute()
    )


async def get_room_messages(
    room_id: int,
    before_id: int | None = None,
    limit: int | None = None,
) -> tuple[list[GtRoomMessage], bool]:
    query = GtRoomMessage.select().where(GtRoomMessage.room_id == room_id)
    if before_id is not None:
        query = query.where(GtRoomMessage.id < before_id)

    has_more = False
    if limit is not None:
        rows = await (
            query
            .order_by(GtRoomMessage.seq.desc(), GtRoomMessage.id.desc())
            .limit(limit + 1)
            .aio_execute()
        )
        has_more = len(rows) > limit
        if has_more:
            rows = rows[:limit]
        rows.reverse()
        return rows, has_more

    rows = await query.order_by(GtRoomMessage.seq.asc(), GtRoomMessage.id.asc()).aio_execute()
    return rows, False


async def get_room_messages_by_seq_range(
    room_id: int,
    min_seq: int,
    max_seq: int,
) -> list[GtRoomMessage]:
    """取 min_seq <= seq < max_seq 的消息（升序），用于内存窗口越界时的缺口补读。

    左闭右开：补读区间恰为 `[读游标, 内存窗口下界)`，与内存窗口首条无缝拼接、
    不重复也不留空洞。
    """
    return list(await (
        GtRoomMessage
        .select()
        .where(
            GtRoomMessage.room_id == room_id,  # type: ignore[attr-defined]
            GtRoomMessage.seq >= min_seq,  # type: ignore[attr-defined]
            GtRoomMessage.seq < max_seq,  # type: ignore[attr-defined]
        )
        .order_by(GtRoomMessage.seq.asc(), GtRoomMessage.id.asc())
        .aio_execute()
    ))


async def get_room_message_by_id(message_id: int) -> GtRoomMessage | None:
    """按主键查单条消息，用于 escalate 在内存窗口外的 DB fallback。

    **只按 id 查、不带 room 条件** —— 调用方必须自行校验 `room_id`，
    否则可用别的房间的消息 id 触发跨房间升级（越权）。
    """
    rows = await (
        GtRoomMessage
        .select()
        .where(GtRoomMessage.id == message_id)  # type: ignore[attr-defined]
        .limit(1)
        .aio_execute()
    )
    return rows[0] if rows else None


async def count_room_messages(room_id: int) -> int:
    """统计房间消息**总数**。

    内存窗口化后 `len(room.messages)` 只等于窗口大小，不再等于真实总数；
    任何需要「真实总数」的地方（如房间详情统计）必须走本方法。
    """
    return await (
        GtRoomMessage
        .select()
        .where(GtRoomMessage.room_id == room_id)  # type: ignore[attr-defined]
        .aio_count()
    )


async def count_room_messages_since(room_id: int, seq: int) -> int:
    """统计房间内 `seq >= seq` 的消息条数（#516：Operator 未读数）。

    与 `count_room_messages` 的区别是带下界：读游标的语义是「下一条待读的 seq」，
    所以未读 = `[游标, +∞)` 的条数。用 `COUNT(*)` 而不是 `max_seq - 游标`，
    是因为 seq 并非永久连续（清空/删除后可能留缺口），差值会把缺口算成未读。
    """
    return await (
        GtRoomMessage
        .select()
        .where(  # type: ignore[attr-defined]
            (GtRoomMessage.room_id == room_id)  # type: ignore[attr-defined]
            & (GtRoomMessage.seq >= seq)  # type: ignore[attr-defined]
        )
        .aio_count()
    )


async def count_room_messages_since_by_room_ids(read_index_by_room: dict[int, int]) -> dict[int, int]:
    """批量统计「每个房间 `seq >= 各自游标`」的消息条数（#516）。

    房间列表接口一次要算出所有房间的 Operator 未读；每房间阈值不同，逐房间
    `COUNT(*)` 会变成 N+1 次查询，因此拼成一条带 OR 条件的 GROUP BY。
    返回值只包含**有未读**的房间（未命中行按 0 处理）。
    """
    if not read_index_by_room:
        return {}

    condition = None
    for room_id, seq in read_index_by_room.items():
        one = (GtRoomMessage.room_id == room_id) & (GtRoomMessage.seq >= seq)  # type: ignore[attr-defined]
        condition = one if condition is None else (condition | one)

    rows = await (
        GtRoomMessage
        .select(  # type: ignore[attr-defined]
            GtRoomMessage.room_id.alias("room_id"),  # type: ignore[attr-defined]
            fn.COUNT(GtRoomMessage.id).alias("cnt"),  # type: ignore[attr-defined]
        )
        .where(condition)  # type: ignore[attr-defined]
        .group_by(GtRoomMessage.room_id)  # type: ignore[attr-defined]
        .aio_execute()
    )
    counts: dict[int, int] = {}
    for row in rows:
        room_id = getattr(row, "room_id", None)
        count = getattr(row, "cnt", None)
        if room_id is None or count is None:
            continue
        counts[int(room_id)] = int(count)
    return counts


async def get_last_message_seq(room_id: int) -> int | None:
    """返回房间内最大的 seq；房间没有消息时返回 None（#516）。"""
    row = await (
        GtRoomMessage
        .select(fn.MAX(GtRoomMessage.seq).alias("max_seq"))  # type: ignore[attr-defined]
        .where(GtRoomMessage.room_id == room_id)  # type: ignore[attr-defined]
        .aio_first()
    )
    if row is None:
        return None
    max_seq = getattr(row, "max_seq", None)
    return int(max_seq) if max_seq is not None else None


async def get_last_messages_by_room_ids(room_ids: list[int]) -> list[GtRoomMessage]:
    """批量获取多个房间的最后一条消息，保持 room_ids 原始顺序。"""
    if not room_ids:
        return []

    room_message_fields = tuple(GtRoomMessage._meta.sorted_fields)
    window = peewee.Window(
        partition_by=[GtRoomMessage.room_id],
        order_by=[
            GtRoomMessage.seq.desc(),
            GtRoomMessage.id.desc(),
        ],
    ).alias("last_message_window")
    ranked_messages = (
        GtRoomMessage
        .select(
            *room_message_fields,
            fn.ROW_NUMBER().over(window).alias("rn"),
        )
        .where(GtRoomMessage.room_id.in_(room_ids))  # type: ignore[attr-defined]
        .window(window)
        .alias("ranked_messages")
    )
    rows = list(await (
        GtRoomMessage
        .select(
            *[getattr(ranked_messages.c, field.name) for field in room_message_fields],
        )
        .from_(ranked_messages)
        .where(ranked_messages.c.rn == 1)
        .aio_execute()
    ))
    row_map = {row.room_id: row for row in rows}
    return [row_map[room_id] for room_id in room_ids if room_id in row_map]


async def delete_messages_by_team(team_id: int) -> int:
    """删除 Team 下所有房间的消息记录，返回删除数量。"""
    rooms = await gtRoomManager.get_rooms_by_team(team_id)
    room_ids = [room.id for room in rooms if room.id is not None]
    if not room_ids:
        return 0
    return await (
        GtRoomMessage
        .delete()
        .where(GtRoomMessage.room_id.in_(room_ids))  # type: ignore[attr-defined]
        .aio_execute()
    )
