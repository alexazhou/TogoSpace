"""团队资源 DAL（#433，表 `resources`）。

设计依据：`docs/design/2026-12-02-resource-storage/step2_technical.md` §2.2 / §3-1。

本层只做存取，**不做权限与路径校验**（那些在 `resourceService`）。唯一需要在这里
正确处理的是**前缀过滤的字符串语义**：

`prefix` / `mime_type` 前缀一律走 B-Tree 友好的**半开区间**（`col >= p AND col < next(p)`），
不用 `LIKE 'p%'`。理由有两条，都不是风格问题：

1. `LIKE` 里的 `_` 与 `%` 是通配符。`resource_path` 允许出现 `_` 与 `%`（如 `/report_2024%`），
   用 `LIKE` 会把它们当通配符，`prefix="/report_"` 就会误命中 `/reportX`；
2. `LIKE 'p%'` 在 SQLite 里只有 `case_sensitive_like=ON` 且列上有合适 collation 时才可能
   用索引，而 `>= / <` 是纯范围扫描，直接命中 `(team_id, *, id DESC)` 复合索引。

`_next_prefix` 的实现用**码点 +1**，不是「末字节 +1」。SQLite 的 TEXT 比较是 BINARY
（逐字节 memcmp），而 UTF-8 恰好是**保序编码**（码点大的字节序列也大），所以按码点推进
得到的上界与逐字节比较一致；反过来「末字节 +1」会产出非法 UTF-8（如 `0xBF`→`0xC0`、
或把三字节字符的尾字节推成新的首字节），既解不回 `str`，在某些位置还会推错。
末字符已是 `U+10FFFF`（或被代理对的半个）时无上界，返回 `None`。
"""

from __future__ import annotations

from typing import Any, Optional

import peewee

from model.dbModel.gtResource import GtResource
from util import resourceUtil


def _next_prefix(prefix: str) -> Optional[str]:
    """返回字符串前缀的**开区间上界**（末字符码点 +1）；无上界时返回 `None`。

    例：`"/rep"` → `"/req"`；`"/报告"` → `"/报郞"`（按码点推进，仍是合法 UTF-8）。
    为什么不用「末字节 +1」：`"/¿"` 的末字节 `0xBF` 加一会变成非法续字节 `0xC0`，
    `"/报"` 的末字节 `0xA5` 加一虽合法但已不是同一个字符的编码位置。UTF-8 保序，
    所以按码点推进给出的上界与 SQLite 的逐字节 BINARY 比较完全一致。
    """
    if not prefix:
        return None
    last = prefix[-1]
    code = ord(last)
    if 0xD800 <= code <= 0xDFFF or code >= 0x10FFFF:  # 代理对半 / 已是最大码点
        return None
    return prefix[:-1] + chr(code + 1)


def _prefix_condition(column: Any, prefix: Optional[str]) -> Any:
    """把前缀翻译成半开区间条件；`prefix` 为空 = 不过滤（返回 `None`）。"""
    if not prefix:
        return None
    upper = _next_prefix(prefix)
    if upper is None:
        return column >= prefix
    return (column >= prefix) & (column < upper)


def _like_escape(value: str) -> str:
    """转义 `LIKE` 元字符（配合 `ESCAPE '\\'`），让关键词里的 `%`/`_` 按字面匹配。"""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def apply_filters(
    query: Any,
    *,
    prefix: Optional[str] = None,
    mime_type: Optional[str] = None,
    creator_id: Optional[int] = None,
    keyword: Optional[str] = None,
    include_system: bool = False,
) -> Any:
    """给查询追加过滤条件（`list_resources` 与 `count_resources` **共用**同一份构造）。

    共用是刻意的：分页列表与「跨页总数」若各写一套条件，迟早出现「列表 3 条、总数 5 条」
    这种对不上的读数，而两边单测各自都能过。

    `include_system=False`（默认）排除系统保留前缀 `/.system/%`（#526）：聊天图片等
    系统功能资源不混进「设置 → 资源管理」。要按路径显式查那批资源时传 True ——
    注意 `prefix="/.system/"` 单独给**不足以**取到它们，两个条件会叠加成空集。
    """
    condition = _prefix_condition(GtResource.resource_path, prefix)
    if condition is not None:
        query = query.where(condition)

    if not include_system:
        # `NOT LIKE '/.system/%'`：SQLite 里 NULL 行不会命中 LIKE，也就不受影响。
        query = query.where(
            peewee.SQL("resource_path NOT LIKE ?", (f"{resourceUtil.SYSTEM_RESERVED_PREFIX}%",))
        )

    mime_condition = _prefix_condition(GtResource.mime_type, mime_type)
    if mime_condition is not None:
        query = query.where(mime_condition)

    if creator_id is not None:
        query = query.where(GtResource.creator_id == creator_id)

    if keyword:
        pattern = f"%{_like_escape(keyword)}%"
        # peewee 3.19 的 `SQL.__init__(sql, params)` 只收两个位置参数：参数必须打包成一个序列。
        query = query.where(
            peewee.SQL(
                "(resource_path LIKE ? ESCAPE '\\' OR description LIKE ? ESCAPE '\\')",
                (pattern, pattern),
            )
        )
    return query


async def insert_resource(
    *,
    team_id: int,
    creator_id: int,
    resource_path: str,
    mime_type: str,
    size_bytes: int,
    sha256: str,
    description: str,
    storage_rel_path: str,
) -> GtResource:
    """插入一条资源记录并返回带主键的模型实例。

    显式逐字段传参（不用 `**kwargs`）：字段名写错时在调用点就是 TypeError，
    而不是在 DAL 里静默忽略一个多余键。
    """
    resource = GtResource(
        team_id=team_id,
        creator_id=creator_id,
        resource_path=resource_path,
        mime_type=mime_type,
        size_bytes=size_bytes,
        sha256=sha256,
        description=description or "",
        storage_rel_path=storage_rel_path,
    )
    await resource.aio_save(force_insert=True)
    return resource


async def get_resource(team_id: int, resource_id: int) -> Optional[GtResource]:
    """按 `(team_id, id)` 取单条。

    **必须带 `team_id`**：只按 id 取会让跨团队访问变成「取到了再判断」，
    多一处可漏的分支；条件里带 team 则跨团队天然返回 None（服务层统一报
    `resource_not_found`，不泄露「该 id 在别的团队存在」）。
    """
    return await GtResource.aio_get_or_none(
        (GtResource.id == resource_id) & (GtResource.team_id == team_id)
    )


async def update_description(
    team_id: int, resource_id: int, description: str
) -> Optional[GtResource]:
    """只允许改 `description`（内容与路径不可变：step1 §2「只读不覆盖」）。"""
    resource = await get_resource(team_id, resource_id)
    if resource is None:
        return None
    resource.description = description or ""
    await resource.aio_save(only=[GtResource.description])
    return resource


async def delete_resource(team_id: int, resource_id: int) -> int:
    """删除单条，返回受影响行数（0 = 不存在或不属于该团队）。"""
    return await (
        GtResource.delete()
        .where((GtResource.id == resource_id) & (GtResource.team_id == team_id))
        .aio_execute()
    )


async def delete_by_team(team_id: int) -> int:
    """删除某团队全部资源记录，返回行数（团队清理联动用）。"""
    return await GtResource.delete().where(GtResource.team_id == team_id).aio_execute()


async def list_resources(
    team_id: int,
    *,
    prefix: Optional[str] = None,
    mime_type: Optional[str] = None,
    creator_id: Optional[int] = None,
    keyword: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
    include_system: bool = False,
) -> list[GtResource]:
    """按团队列资源（最新在前）。`limit`/`offset` 由调用方定，本层只做边界收敛。"""
    limit = max(0, int(limit))
    offset = max(0, int(offset))
    query = GtResource.select().where(GtResource.team_id == team_id)
    query = apply_filters(
        query, prefix=prefix, mime_type=mime_type, creator_id=creator_id, keyword=keyword,
        include_system=include_system,
    )
    query = query.order_by(GtResource.id.desc()).limit(limit).offset(offset)
    return list(await query.aio_execute())


async def count_resources(
    team_id: int,
    *,
    prefix: Optional[str] = None,
    mime_type: Optional[str] = None,
    creator_id: Optional[int] = None,
    keyword: Optional[str] = None,
    include_system: bool = False,
) -> int:
    """与 `list_resources` **同一套过滤条件**的总数（跨页总数，不是本页条数）。"""
    query = GtResource.select().where(GtResource.team_id == team_id)
    query = apply_filters(
        query, prefix=prefix, mime_type=mime_type, creator_id=creator_id, keyword=keyword,
        include_system=include_system,
    )
    return await query.aio_count()


async def get_resources_by_ids(team_id: int, resource_ids: list[int]) -> dict[int, GtResource]:
    """批量按 id 取本团队资源，返回 `{resource_id: GtResource}`（缺的键就是不存在/跨团队）。

    调用方（#526 聊天附件校验）每幕最多 4 个 id，但仍走一条 `IN (...)` 而不是 N 次单查：
    这条路径在每次发图消息时都会走，N+1 的成本没必要留着，且批量取天然带团队条件，
    跨团队 id 直接落成「缺键」，与「不存在」同一口径（不泄露 id 在别处存在）。
    """
    ids = [int(rid) for rid in resource_ids]
    if not ids:
        return {}
    rows = await (
        GtResource.select()
        .where(GtResource.team_id == team_id, GtResource.id.in_(ids))  # type: ignore[attr-defined]
        .aio_execute()
    )
    return {row.id: row for row in rows}


async def list_all_storage_paths(team_id: int) -> list[str]:
    """某团队全部 `storage_rel_path`（团队清理联动删盘用；只取这一列，不整行读）。"""
    query = (
        GtResource.select(GtResource.storage_rel_path)
        .where(GtResource.team_id == team_id)
        .order_by(GtResource.id.asc())
    )
    return [row.storage_rel_path for row in await query.aio_execute()]
