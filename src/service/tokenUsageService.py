"""Token 用量统计（#480）：按天 / 团队 / agent / 模型四个维度聚合 `agent_histories.usage`。

设计要点（为什么这样做，而不是在 SQL 里一把 `GROUP BY`）：

1. **脏数据必须在解析层兜住，不能在 SQL 里炸**。`usage` 是历史遗留的 TEXT 列，真实库实测
   27 万行里 14.6 万行是 NULL/空串（`usage` 只在 LLM 推理成功那一刻才写）。用
   `json_extract` 聚合必须先 `json_valid` 兜一层，但即便如此：字段是字符串数字（`"123"`）、
   `null`、负数、非对象 JSON 都无法表达成「跳过并计数」。所以这里把行**流式**读出来，
   用 `parse_usage_tokens` 逐行判定，并且**每一行只有三种归宿**：计入、跳过（带原因）、
   计入但 0 token——三者计数相加恒等于区间内总行数（可对账）。
2. **一次遍历算四个维度**。四个维度只是「同一个累加器按不同 key 分桶」，分四趟扫表既慢又
   容易算出四个不一样的总计。这里一次流式扫描同时累加四张桶表 + 总计，`total` 与任一维度的
   `sum(items)` 必然相等（同一批行、同一套加法），这本身就是一条可断言的不变式。
3. **不 materialize 全表**。按 `id` keyset 分块（每块 20000 行）读，内存峰值与区间行数无关。
   分块条件 `id > last_id ORDER BY id` 让 SQLite 走 rowid 顺序扫描，不会因分页重复全表扫描。
4. **模型维度优先 `usage.model`、回落 `agents.model`**（#480 口径变更）：历史行没有 `model`，
   按 agent **当前**模型归属；新写入的行自带 `model`，精确。两条来源的行数分开计数
   （`legacy_count`），避免把「回落值」当成精确值展示。

不改写入侧以外的东西：本模块只读，不建表、不写库、不触发热重载。
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Iterable, Mapping

from service import ormService
from util import i18nUtil

logger = logging.getLogger(__name__)

#: 支持的维度。`day` 是时间序列（按日期升序），其余按 total_tokens 降序。
GROUP_BY_VALUES: tuple[str, ...] = ("day", "team", "agent", "model")

#: 分块大小：块越大越快、峰值内存越高。2 万行 ≈ 单块 usage 文本 ~4MB，实测 27 万行 14 块完成。
_CHUNK_SIZE = 20000

async def _fetch_all(cursor) -> list:
    """`aio_execute_sql` 的结果取值器。

    peewee_async 的 `fetch_results` 必须是 **async** 可调用对象（它对 cursor 用 await），
    直接传内置 `list` 会报 `'Cursor' object is not iterable`——aiosqlite 的游标只能 async 取。
    """
    return await cursor.fetchall()


#: 默认统计窗口（含今天）。
DEFAULT_WINDOW_DAYS = 30

#: `usage` 行的三种归宿（口径写在这里，报告与前端文案都以此为准）。
SKIP_NULL_USAGE = "null_usage"          # usage 为 NULL / 空串
SKIP_INVALID_USAGE = "invalid_usage"    # JSON 非法，或解析出来不是对象
SKIP_NO_TOKEN_FIELDS = "no_token_fields"  # 是对象，但三个 token 字段都缺失/不可解析


@dataclass
class UsageBucket:
    """一个分桶：三项 token 求和 + 计入行数 + 其中「模型归属是回落得来的」行数。

    `legacy_count` 是**行属性**（这一行有没有 `usage.model`），所以在任何维度里都记账：
    对 `model` 维度它直接就是「该模型下有多少行是猜的」，对 `day` / `team` / `agent`
    维度它是「这一桶里有多少行的模型归属不精确」——便于前端在任一视图上提示口径。
    """

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    count: int = 0
    legacy_count: int = 0

    def add(self, tokens: "ParsedUsage", *, legacy: bool = False) -> None:
        self.prompt_tokens += tokens.prompt_tokens
        self.completion_tokens += tokens.completion_tokens
        self.total_tokens += tokens.total_tokens
        self.count += 1
        if legacy:
            self.legacy_count += 1

    def as_dict(self) -> dict[str, int]:
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "count": self.count,
            "legacy_count": self.legacy_count,
        }


@dataclass(frozen=True)
class ParsedUsage:
    """一行 `usage` 解析出的 token 三项（缺失字段按 0 计）。"""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    #: 该行自带的模型标识（#480 起新写入的行才有）；`None` ⇒ 需要按 `agents.model` 回落。
    model: str | None = None


@dataclass
class SkipStats:
    null_usage: int = 0
    invalid_usage: int = 0
    no_token_fields: int = 0

    def add(self, reason: str) -> None:
        setattr(self, reason, getattr(self, reason) + 1)

    @property
    def rows(self) -> int:
        return self.null_usage + self.invalid_usage + self.no_token_fields

    def as_dict(self) -> dict[str, int]:
        return {
            "rows": self.rows,
            "null_usage": self.null_usage,
            "invalid_usage": self.invalid_usage,
            "no_token_fields": self.no_token_fields,
        }


@dataclass(frozen=True)
class AgentMeta:
    """报告中 label 与回落归属需要的 agent 快照（只读、不缓存）。"""

    agent_id: int
    team_id: int
    display_name: str
    model: str


def _as_token_int(value: Any) -> int | None:
    """把 usage 里的 token 字段归一成非负整数；不可解释时返回 None（**不猜、不吞成 0**）。

    为什么这么严：`0` 和「这个字段根本不可解释」在统计里必须区分——前者是真实的 0，
    后者说明这一行的 usage 只坏了一部分，调用方需要知道有这类行（计入 `no_token_fields`）。
    """
    if isinstance(value, bool):  # bool 是 int 的子类，先挡掉
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, float):
        if value < 0 or value != int(value):
            return None
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            parsed = float(text)
        except ValueError:
            return None
        if parsed < 0 or parsed != int(parsed):
            return None
        return int(parsed)
    return None


def parse_usage_tokens(raw: Any) -> tuple[ParsedUsage | None, str | None]:
    """解析一行 `usage`，返回 `(tokens, skip_reason)`，两者有且只有一个为 None。

    口径（与报告 §脏数据一致）：
      - `None` / 空串 / 纯空白 ⇒ `null_usage`（`usage` 只在推理成功时写入，历史行大量如此）；
      - JSON 非法、或解析结果不是对象（如 `[]`、`"x"`、`123`）⇒ `invalid_usage`；
      - 是对象但 `prompt_tokens` / `completion_tokens` / `total_tokens` 全都不可解释
        ⇒ `no_token_fields`（不把整行当成 0 计算，否则「有行但没算」会被静默掉）。
    """
    if raw is None:
        return None, SKIP_NULL_USAGE
    if isinstance(raw, (bytes, bytearray)):
        try:
            raw = raw.decode("utf-8")
        except UnicodeDecodeError:
            return None, SKIP_INVALID_USAGE
    if isinstance(raw, str):
        if not raw.strip():
            return None, SKIP_NULL_USAGE
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            return None, SKIP_INVALID_USAGE
    else:
        # 极少数情况下驱动会把已解析的对象交回来（例如从 ORM 实例取值）
        data = raw

    if not isinstance(data, dict):
        return None, SKIP_INVALID_USAGE

    prompt = _as_token_int(data.get("prompt_tokens"))
    completion = _as_token_int(data.get("completion_tokens"))
    total = _as_token_int(data.get("total_tokens"))
    if prompt is None and completion is None and total is None:
        return None, SKIP_NO_TOKEN_FIELDS

    model_raw = data.get("model")
    model = model_raw.strip() if isinstance(model_raw, str) and model_raw.strip() else None
    return (
        ParsedUsage(
            prompt_tokens=prompt or 0,
            completion_tokens=completion or 0,
            total_tokens=total or 0,
            model=model,
        ),
        None,
    )


def _day_key(created_at: Any) -> str:
    """按**本地时间**的日期分桶。

    `created_at` 由 `datetime.now()` 写入（本地墙上时间，`YYYY-MM-DD HH:MM:SS.ffffff`），
    因此取前 10 个字符就是本地日期——不做时区换算，与库里其它按日期过滤的代码口径一致。
    """
    if isinstance(created_at, datetime):
        return created_at.strftime("%Y-%m-%d")
    return str(created_at or "")[:10]


@dataclass
class _Accumulator:
    """一次扫描里同时维护四张桶表 + 总计。"""

    buckets: dict[str, dict[Any, UsageBucket]] = field(
        default_factory=lambda: {name: {} for name in GROUP_BY_VALUES}
    )
    total: UsageBucket = field(default_factory=UsageBucket)
    skipped: SkipStats = field(default_factory=SkipStats)
    rows_scanned: int = 0

    def _bucket(self, group_by: str, key: Any) -> UsageBucket:
        table = self.buckets[group_by]
        bucket = table.get(key)
        if bucket is None:
            bucket = table[key] = UsageBucket()
        return bucket

    def feed(self, row: "UsageRow") -> None:
        """喂一行：先解析，再按四个维度分桶。解析失败只记跳过原因，不中断扫描。"""
        self.rows_scanned += 1
        tokens, skip_reason = parse_usage_tokens(row.usage)
        if tokens is None:
            self.skipped.add(skip_reason or SKIP_INVALID_USAGE)
            return

        meta = row.agent
        # `legacy_count` 的语义：这一行没有 `usage.model`，模型归属是「按 agents.model 回落」
        # 得来的（不精确）。总计与 model 维度用同一个判定，才能对账：
        # `sum(model_items.legacy_count) == total.legacy_count`。
        legacy_model = tokens.model is None
        self.total.add(tokens, legacy=legacy_model)

        day = _day_key(row.created_at)
        self._bucket("day", day).add(tokens, legacy=legacy_model)

        if meta is None:
            # agent 已被删除（历史行还在）：团队/名字都无从归属，归入「未知」桶，
            # 而不是丢掉——丢掉会让四个维度的 sum 与其它维度对不上。
            #
            # 但「模型」这一格不能跟着一起写死空串：`usage.model` 是**行自带的精确值**，
            # 与 agent 是否还存在无关。若这里固定写 `""`，一行「已删除 agent + 精确 model」
            # 就会同时出现「进了未设置桶」和「legacy_count=0 声明它精确」两个互相打架的信号
            # （#483 由验收人指出）。故与在线分支保持同一表达式：精确值优先，没有才空串。
            self._bucket("team", None).add(tokens, legacy=legacy_model)
            self._bucket("agent", row.agent_id).add(tokens, legacy=legacy_model)
            self._bucket("model", tokens.model or "").add(tokens, legacy=legacy_model)
            return

        self._bucket("team", meta.team_id).add(tokens, legacy=legacy_model)
        self._bucket("agent", row.agent_id).add(tokens, legacy=legacy_model)
        self._bucket("model", tokens.model or (meta.model or "")).add(tokens, legacy=legacy_model)


@dataclass(frozen=True)
class UsageRow:
    """扫描到的原始行（只带聚合需要的四列）。"""

    agent_id: int
    created_at: Any
    usage: Any
    agent: AgentMeta | None


def aggregate_token_usage(
    rows: Iterable[UsageRow],
    *,
    group_by: str,
    team_labels: Mapping[int, str],
    agents: Mapping[int, AgentMeta] | None = None,
    include_items: bool = True,
) -> dict[str, Any]:
    """纯函数：把行流聚合成契约里的 `{total, items, skipped}`（不发 SQL、不读配置）。

    单独抽出来是为了能在单测里直接喂脏数据（NULL / 坏 JSON / 字符串数字 / 非对象），
    不必为每条边界去造一个库。
    """
    acc = _Accumulator()
    for row in rows:
        acc.feed(row)
    return _finalize(
        acc, group_by=group_by, team_labels=team_labels, agents=agents, include_items=include_items
    )


def _finalize(
    acc: _Accumulator,
    *,
    group_by: str,
    team_labels: Mapping[int, str],
    agents: Mapping[int, AgentMeta] | None = None,
    include_items: bool = True,
) -> dict[str, Any]:
    """把累加器转成响应片段（同步 / 异步两条扫描路径共用，保证口径只有一份）。"""
    if group_by not in GROUP_BY_VALUES:
        raise ValueError(f"unsupported group_by: {group_by}")

    # `total` 用「计入行」累加出来的值；与任一维度逐项相加必然相等（同一批行、同一套加法）。
    result: dict[str, Any] = {
        "total": acc.total.as_dict(),
        "skipped": acc.skipped.as_dict(),
    }
    if not include_items:
        return result

    items: list[dict[str, Any]] = []
    for key, bucket in acc.buckets[group_by].items():
        items.append({
            "key": key,
            "label": _label_for(group_by, key, team_labels, agents),
            **bucket.as_dict(),
        })

    if group_by == "day":
        items.sort(key=lambda item: str(item["key"]))
    else:
        # 其余维度按用量降序；同量按 key 稳定排序，避免前端每次刷新顺序抖动。
        items.sort(key=lambda item: (-item["total_tokens"], str(item["key"])))
    result["items"] = items
    result["rows_scanned"] = acc.rows_scanned
    return result


def _label_for(
    group_by: str,
    key: Any,
    team_labels: Mapping[int, str],
    agents: Mapping[int, "AgentMeta"] | None = None,
) -> str:
    """各维度的可读名。空值一律给明确的文案，不给空串（前端要能直接显示）。"""
    if group_by == "day":
        return str(key)
    if group_by == "team":
        if key is None:
            return "未知团队（成员已删除）"
        return team_labels.get(key) or f"团队 #{key}"
    if group_by == "model":
        return str(key) if key else "未设置"
    meta = (agents or {}).get(key)
    return meta.display_name if meta else f"已删除成员 #{key}"


async def _load_agent_meta() -> tuple[dict[int, AgentMeta], dict[int, str]]:
    """一次性读入 agent / team 快照（两张表都是小表：几十行量级）。"""
    db = ormService.get_db()
    agent_rows = await db.aio_execute_sql(
        "SELECT id, team_id, name, model, i18n FROM agents", fetch_results=_fetch_all
    )
    team_rows = await db.aio_execute_sql("SELECT id, name, i18n FROM teams", fetch_results=_fetch_all)

    team_labels: dict[int, str] = {}
    for team_id, name, i18n_raw in team_rows:
        team_labels[int(team_id)] = _display_name(i18n_raw, name)

    agents: dict[int, AgentMeta] = {}
    for agent_id, team_id, name, model, i18n_raw in agent_rows:
        agents[int(agent_id)] = AgentMeta(
            agent_id=int(agent_id),
            team_id=int(team_id),
            display_name=_display_name(i18n_raw, name),
            model=model or "",
        )
    return agents, team_labels


def _display_name(i18n_raw: Any, fallback: str) -> str:
    """从 `i18n.display_name` 取当前语言的显示名，取不到回落到内部 name。"""
    try:
        payload = json.loads(i18n_raw) if isinstance(i18n_raw, str) and i18n_raw.strip() else {}
    except ValueError:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    try:
        resolved = i18nUtil.extract_i18n_str(payload.get("display_name"), default=fallback)
    except RuntimeError:
        # 配置未加载（单测/离线脚本直接调 service）时 `configUtil.get_language()` 会抛；
        # 这类场景不该让「取不到显示名」升级成 500 —— 回落内部 name 即可。
        resolved = None
    return resolved or fallback


async def _scan_rows(
    *,
    start: datetime,
    end_exclusive: datetime,
    team_id: int | None,
    agent_id: int | None,
    agents: Mapping[int, AgentMeta],
):
    """按 `id` keyset 分块扫描区间内的行（异步生成器：逐块读、逐块喂，内存与区间大小无关）。"""
    db = ormService.get_db()
    where = ["created_at >= ?", "created_at < ?"]
    base_params: list[Any] = [start.strftime("%Y-%m-%d %H:%M:%S"), end_exclusive.strftime("%Y-%m-%d %H:%M:%S")]
    if agent_id is not None:
        where.append("agent_id = ?")
        base_params.append(int(agent_id))
    if team_id is not None:
        where.append("agent_id IN (SELECT id FROM agents WHERE team_id = ?)")
        base_params.append(int(team_id))
    where_sql = " AND ".join(where)

    last_id = 0
    while True:
        sql = (
            "SELECT id, agent_id, created_at, usage FROM agent_histories"
            f" WHERE {where_sql} AND id > ? ORDER BY id LIMIT ?"
        )
        rows = await db.aio_execute_sql(sql, (*base_params, last_id, _CHUNK_SIZE), fetch_results=_fetch_all)
        if not rows:
            return
        for row_id, row_agent_id, created_at, usage in rows:
            last_id = int(row_id)
            yield UsageRow(
                agent_id=int(row_agent_id),
                created_at=created_at,
                usage=usage,
                agent=agents.get(int(row_agent_id)),
            )
        if len(rows) < _CHUNK_SIZE:
            return


def _parse_date(raw: str | None, *, field_name: str, default: date) -> date:
    """解析 `YYYY-MM-DD`；非法时抛 `ValueError`（由 controller 转成 400）。"""
    if raw is None or not str(raw).strip():
        return default
    try:
        return datetime.strptime(str(raw).strip(), "%Y-%m-%d").date()
    except ValueError as exc:
        raise ValueError(f"{field_name} 需为 YYYY-MM-DD 格式，收到：{raw}") from exc


def default_window(today: date | None = None) -> tuple[date, date]:
    """缺省窗口：最近 30 天（含今天）。"""
    base = today or date.today()
    return base - timedelta(days=DEFAULT_WINDOW_DAYS - 1), base


def resolve_window(
    date_from: str | None,
    date_to: str | None,
    today: date | None = None,
) -> tuple[date, date]:
    """把 `from` / `to` 参数解析成统计窗口（纯函数，便于单测；非法值抛 `ValueError`）。

    口径：
    - 两端都不给 ⇒ 最近 30 天（含今天）；
    - **只给 `to`** ⇒ 窗口以 `to` 为右端往前推 30 天。不能拿「今天」当 `from` 缺省值：
      否则 `to` 早于 today−29 时 `from > to`，用户本意的「截止到这一天的一个月」会变成 400
      `invalid_date_range`（#483 由验收人指出）；
    - 只给 `from` ⇒ `to` 仍取今天；
    - 两端都给 ⇒ 不做推导，`from > to` 一律报错（这是真的写反了）。
    """
    default_from, default_to = default_window(today)
    end_date = _parse_date(date_to, field_name="to", default=default_to)
    if date_from is None or not str(date_from).strip():
        start_date = end_date - timedelta(days=DEFAULT_WINDOW_DAYS - 1)
    else:
        start_date = _parse_date(date_from, field_name="from", default=default_from)
    if start_date > end_date:
        raise ValueError(f"from（{start_date}）不能晚于 to（{end_date}）")
    return start_date, end_date


async def query_token_usage(
    *,
    group_by: str,
    date_from: str | None = None,
    date_to: str | None = None,
    team_id: int | None = None,
    agent_id: int | None = None,
) -> dict[str, Any]:
    """统计入口：解析窗口 → 扫行 → 聚合，返回契约里的响应体（不含 `success`，由 controller 补）。

    日期口径：`from` / `to` 都是**本地日期且含端点**，内部转成半开区间
    `[from 00:00:00, to+1day 00:00:00)` —— 库里 `created_at` 带微秒，用 `<= to 23:59:59`
    会漏掉 `23:59:59.5` 这类行。
    """
    if group_by not in GROUP_BY_VALUES:
        raise ValueError(f"group_by 只支持 {' / '.join(GROUP_BY_VALUES)}，收到：{group_by}")

    start_date, end_date = resolve_window(date_from, date_to)

    start = datetime.combine(start_date, datetime.min.time())
    end_exclusive = datetime.combine(end_date + timedelta(days=1), datetime.min.time())

    agents, team_labels = await _load_agent_meta()
    acc = _Accumulator()
    async for row in _scan_rows(
        start=start,
        end_exclusive=end_exclusive,
        team_id=team_id,
        agent_id=agent_id,
        agents=agents,
    ):
        acc.feed(row)
    aggregated = _finalize(acc, group_by=group_by, team_labels=team_labels, agents=agents)

    aggregated.update({
        "group_by": group_by,
        "from": start_date.isoformat(),
        "to": end_date.isoformat(),
        "filters": {"team_id": team_id, "agent_id": agent_id},
    })
    return aggregated
