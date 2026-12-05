"""`tokenUsageService` 纯函数判据（#480）：脏数据解析 + 四维聚合 + 守恒不变式。

为什么这些用例不碰数据库：解析与分桶是**纯逻辑**，脏数据形态（NULL / 坏 JSON / 字符串数字 /
非对象 / 缺字段）在这里可以穷举；真库只用来验证「SQL 过滤与日期边界」，见
`tests/api/test_stats_controller/`。两层分工明确，改坏任一层都能各自报警。
"""

from __future__ import annotations

from datetime import date, datetime

import pytest

from service.tokenUsageService import (
    AgentMeta,
    GROUP_BY_VALUES,
    SKIP_INVALID_USAGE,
    SKIP_NO_TOKEN_FIELDS,
    SKIP_NULL_USAGE,
    UsageRow,
    aggregate_token_usage,
    default_window,
    parse_usage_tokens,
    resolve_window,
)


def _meta(agent_id: int, *, team_id: int = 1, name: str = "", model: str = "m@svc") -> AgentMeta:
    return AgentMeta(agent_id=agent_id, team_id=team_id, display_name=name or f"agent{agent_id}", model=model)


def _row(agent_id: int, created_at: str, usage, *, model: str = "m@svc", team_id: int = 1) -> UsageRow:
    return UsageRow(
        agent_id=agent_id,
        created_at=created_at,
        usage=usage,
        agent=_meta(agent_id, team_id=team_id, model=model),
    )


# ---------------------------------------------------------------------------
# 一、逐行解析：每一行只有「计入 / 跳过（带原因）」两种归宿
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("raw", [None, "", "   ", "\n\t "])
def test_null_or_blank_usage_is_skipped_as_null(raw):
    """`usage` 只在推理成功时写入，历史行大量是 NULL / 空串 ⇒ 一律记 `null_usage`，不报错。"""
    tokens, reason = parse_usage_tokens(raw)
    assert tokens is None
    assert reason == SKIP_NULL_USAGE


@pytest.mark.parametrize("raw", ["not json", '{"prompt_tokens": 1', "[]", '"text"', "123", "null"])
def test_invalid_json_or_non_object_is_skipped_as_invalid(raw):
    """JSON 非法、或解析出来不是对象（数组 / 字符串 / 数字 / null）都算 `invalid_usage`。"""
    tokens, reason = parse_usage_tokens(raw)
    assert tokens is None
    assert reason == SKIP_INVALID_USAGE


@pytest.mark.parametrize("payload", ['{}', '{"compact_stage": "none"}', '{"prompt_tokens": null}'])
def test_object_without_usable_token_fields_is_skipped(payload):
    """是对象但三个 token 字段都不可用 ⇒ `no_token_fields`。

    不能把这种行当「0 token」悄悄计入：否则「有这行、但没算到任何数」这件事会被静默掉，
    统计结果看起来自洽，实际漏了一批调用。
    """
    tokens, reason = parse_usage_tokens(payload)
    assert tokens is None
    assert reason == SKIP_NO_TOKEN_FIELDS


def test_valid_usage_parsed_with_string_and_float_numbers():
    """网关/老数据里 token 可能是字符串或整值浮点 ⇒ 当成同一个数，不因为它不是 int 就丢。"""
    tokens, reason = parse_usage_tokens(
        '{"prompt_tokens": "120", "completion_tokens": 30.0, "total_tokens": 150}'
    )
    assert reason is None
    assert (tokens.prompt_tokens, tokens.completion_tokens, tokens.total_tokens) == (120, 30, 150)


@pytest.mark.parametrize(
    "payload",
    [
        '{"prompt_tokens": -5}',                    # 负数：算进去会把总计拉低
        '{"prompt_tokens": true}',                  # bool 是 int 子类，必须挡掉
        '{"prompt_tokens": 1.5}',                   # 非整值浮点：token 不可能是半个
        '{"prompt_tokens": "abc"}',                 # 不可解析字符串
    ],
)
def test_non_token_like_values_are_not_counted(payload):
    """不可解释的值不算数，但仍要留下「这行被跳过了」的痕迹（`no_token_fields`）。"""
    tokens, reason = parse_usage_tokens(payload)
    assert tokens is None
    assert reason == SKIP_NO_TOKEN_FIELDS


def test_missing_fields_default_to_zero_but_row_is_counted():
    """只有一个 token 字段可解释 ⇒ 该行计入（缺失字段按 0），而不是整行丢掉。"""
    tokens, reason = parse_usage_tokens('{"total_tokens": 42}')
    assert reason is None
    assert (tokens.prompt_tokens, tokens.completion_tokens, tokens.total_tokens) == (0, 0, 42)


# ---------------------------------------------------------------------------
# 二、四维聚合：一次扫描、四张桶表、总计与分项守恒
# ---------------------------------------------------------------------------

def _mixed_rows() -> list[UsageRow]:
    return [
        _row(1, "2026-12-01 10:00:00.000001", '{"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110}'),
        _row(1, "2026-12-01 23:59:59.999999", '{"prompt_tokens": 200, "completion_tokens": 20, "total_tokens": 220}'),
        # #480 起新写入的行自带 model
        _row(2, "2026-12-02 00:00:00.000000",
             '{"prompt_tokens": 300, "completion_tokens": 30, "total_tokens": 330, "model": "new-model@svc"}',
             model="agent-model@svc", team_id=2),
        _row(2, "2026-12-02 12:00:00.000000", None),                      # 空 usage ⇒ 跳过
        _row(3, "2026-12-02 13:00:00.000000", "broken{"),                 # 坏 JSON ⇒ 跳过
        _row(3, "2026-12-02 14:00:00.000000", '{"compact_stage": "none"}'),  # 无 token 字段 ⇒ 跳过
    ]


@pytest.mark.parametrize("group_by", GROUP_BY_VALUES)
def test_total_and_items_add_up_for_every_dimension(group_by):
    """守恒不变式：`total` 必须等于该维度 `items` 逐项相加（同一批行、同一套加法）。"""
    result = aggregate_token_usage(
        _mixed_rows(), group_by=group_by,
        team_labels={1: "一队", 2: "二队"},
        agents={1: _meta(1), 2: _meta(2, team_id=2), 3: _meta(3, team_id=2)},
    )
    assert result["total"]["count"] == 3  # 三行有效 usage
    for field in ("prompt_tokens", "completion_tokens", "total_tokens", "count", "legacy_count"):
        assert sum(item[field] for item in result["items"]) == result["total"][field], field
    assert result["total"]["total_tokens"] == 110 + 220 + 330


def test_every_scanned_row_lands_in_counted_or_skipped():
    """对账口径：`rows_scanned == counted + skipped.rows`，且跳过原因分类相加一致。"""
    result = aggregate_token_usage(_mixed_rows(), group_by="day", team_labels={1: "一队"})
    assert result["rows_scanned"] == 6
    assert result["total"]["count"] == 3
    assert result["skipped"] == {"rows": 3, "null_usage": 1, "invalid_usage": 1, "no_token_fields": 1}


def test_day_buckets_use_local_date_prefix_and_sort_ascending():
    """按天分桶取 `created_at` 前 10 位（本地墙上时间），时间序列升序。"""
    result = aggregate_token_usage(_mixed_rows(), group_by="day", team_labels={})
    assert [item["key"] for item in result["items"]] == ["2026-12-01", "2026-12-02"]
    assert result["items"][0]["total_tokens"] == 330


def test_day_bucket_accepts_datetime_objects():
    """ORM 路径可能把 `created_at` 交回 datetime 对象，不能因此分桶成空字符串。"""
    rows = [UsageRow(agent_id=1, created_at=datetime(2026, 12, 3, 8, 0),
                     usage='{"total_tokens": 1}', agent=_meta(1))]
    result = aggregate_token_usage(rows, group_by="day", team_labels={})
    assert [item["key"] for item in result["items"]] == ["2026-12-03"]


def test_model_dimension_prefers_usage_model_and_counts_fallback_rows():
    """模型维度：#480 口径 —— 优先 `usage.model`，缺失才回落 `agents.model`，两条来源分开计数。"""
    result = aggregate_token_usage(
        _mixed_rows(), group_by="model",
        team_labels={}, agents={1: _meta(1), 2: _meta(2, team_id=2), 3: _meta(3, team_id=2)},
    )
    by_key = {item["key"]: item for item in result["items"]}
    assert set(by_key) == {"m@svc", "new-model@svc"}
    # agent2 那行自带 model ⇒ 落到 new-model@svc，且不算回落
    assert by_key["new-model@svc"]["total_tokens"] == 330
    assert by_key["new-model@svc"]["legacy_count"] == 0
    # 其余两行没有 usage.model ⇒ 按 agents.model 回落，并计入 legacy
    assert by_key["m@svc"]["count"] == 2
    assert by_key["m@svc"]["legacy_count"] == 2
    # 总计的 legacy 与模型维度一致（可对账）
    assert result["total"]["legacy_count"] == sum(item["legacy_count"] for item in result["items"])


def test_unknown_agent_rows_are_kept_not_dropped():
    """agent 已被删除的历史行仍要计入（归到未知团队 / 未设置模型），否则四个维度加不平。"""
    row = UsageRow(agent_id=99, created_at="2026-12-04 09:00:00", usage='{"total_tokens": 7}', agent=None)
    result = aggregate_token_usage([row], group_by="team", team_labels={1: "一队"})
    assert result["items"][0]["key"] is None
    assert result["items"][0]["label"] == "未知团队（成员已删除）"
    assert result["items"][0]["total_tokens"] == 7

    model_result = aggregate_token_usage([row], group_by="model", team_labels={})
    assert model_result["items"][0]["key"] == ""
    assert model_result["items"][0]["label"] == "未设置"
    assert model_result["items"][0]["legacy_count"] == 1

    agent_result = aggregate_token_usage([row], group_by="agent", team_labels={})
    assert agent_result["items"][0]["label"] == "已删除成员 #99"


def test_labels_come_from_team_map_and_agent_display_name():
    rows = [
        _row(1, "2026-12-05 10:00:00", '{"total_tokens": 5}', team_id=7),
        _row(2, "2026-12-05 11:00:00", '{"total_tokens": 3}', team_id=8),
    ]
    agents = {1: _meta(1, team_id=7, name="小马哥"), 2: _meta(2, team_id=8, name="阿张")}
    team_result = aggregate_token_usage(rows, group_by="team", team_labels={7: "软件研发团队"}, agents=agents)
    labels = {item["key"]: item["label"] for item in team_result["items"]}
    assert labels[7] == "软件研发团队"
    assert labels[8] == "团队 #8"  # 团队表里没有这行也不许报错

    agent_result = aggregate_token_usage(rows, group_by="agent", team_labels={}, agents=agents)
    assert {item["label"] for item in agent_result["items"]} == {"小马哥", "阿张"}


def test_non_day_dimensions_sorted_by_total_tokens_desc():
    rows = [
        _row(1, "2026-12-05 10:00:00", '{"total_tokens": 5}'),
        _row(2, "2026-12-05 10:00:00", '{"total_tokens": 50}'),
        _row(3, "2026-12-05 10:00:00", '{"total_tokens": 500}'),
    ]
    result = aggregate_token_usage(rows, group_by="agent", team_labels={})
    assert [item["key"] for item in result["items"]] == [3, 2, 1]


def test_unsupported_group_by_raises():
    """非法维度必须在服务层就拦掉（controller 会先拦一次，这里是第二道）。"""
    with pytest.raises(ValueError):
        aggregate_token_usage([], group_by="room", team_labels={})


def test_default_window_is_30_days_inclusive():
    """缺省窗口 = 最近 30 天且含今天（`from` 与 `to` 相差 29 天）。"""
    start, end = default_window(date(2026, 12, 6))
    assert end == date(2026, 12, 6)
    assert start == date(2026, 11, 7)
    assert (end - start).days == 29


# ---------------------------------------------------------------------------
# 三、#483：已删除 agent 的模型归属 + 只给 to 时的窗口锚点
# ---------------------------------------------------------------------------

def test_deleted_agent_row_with_precise_model_keeps_its_model_bucket():
    """已删除 agent 的行，`usage.model` 仍要按**精确值**归属（#483）。

    反面即 #480 的实现：这一格被写死成空串 ⇒ 精确行进了「未设置」桶，而 `legacy_count=0`
    又声明它是精确的，两个信号互相打架。判定必须落在具体桶和 legacy 计数上，
    只看「总量守恒」这套病是看不出来的（四维照样守恒，只是归属错位）。
    """
    rows = [
        UsageRow(agent_id=99, created_at="2026-12-04 09:00:00",
                 usage='{"total_tokens": 7, "model": "precise@svc"}', agent=None),
        UsageRow(agent_id=99, created_at="2026-12-04 10:00:00",
                 usage='{"total_tokens": 3}', agent=None),  # 无 model ⇒ 才落空串
    ]
    result = aggregate_token_usage(rows, group_by="model", team_labels={})
    by_key = {item["key"]: item for item in result["items"]}

    assert set(by_key) == {"precise@svc", ""}, by_key
    assert by_key["precise@svc"]["count"] == 1
    assert by_key["precise@svc"]["total_tokens"] == 7
    assert by_key["precise@svc"]["legacy_count"] == 0, "行自带 model，不能算回落"
    assert by_key["precise@svc"]["label"] == "precise@svc"
    assert by_key[""]["count"] == 1
    assert by_key[""]["legacy_count"] == 1
    assert by_key[""]["label"] == "未设置"

    # 修这条不许把对账打破
    assert result["total"]["count"] == 2
    assert result["total"]["legacy_count"] == 1
    assert sum(item["legacy_count"] for item in result["items"]) == result["total"]["legacy_count"]


@pytest.mark.parametrize("group_by", GROUP_BY_VALUES)
def test_deleted_agent_rows_still_conserve_across_dimensions(group_by):
    """「已删除 agent + 精确 model」的行在四个维度里仍要逐项加得平（#483 回归护栏）。"""
    rows = [
        UsageRow(agent_id=99, created_at="2026-12-04 09:00:00",
                 usage='{"prompt_tokens": 4, "completion_tokens": 3, "total_tokens": 7,'
                       ' "model": "precise@svc"}', agent=None),
        UsageRow(agent_id=99, created_at="2026-12-04 10:00:00", usage='{"total_tokens": 5}', agent=None),
        _row(1, "2026-12-04 11:00:00", '{"total_tokens": 11}'),  # 在线 agent 的对照行
    ]
    result = aggregate_token_usage(rows, group_by=group_by, team_labels={1: "一队"})
    assert result["total"]["count"] == 3
    assert result["total"]["total_tokens"] == 7 + 5 + 11
    for field in ("prompt_tokens", "completion_tokens", "total_tokens", "count", "legacy_count"):
        assert sum(item[field] for item in result["items"]) == result["total"][field], field


def test_window_anchors_at_to_when_only_to_given():
    """只给 `to`：窗口以 `to` 为右端往前推 30 天（#483）。

    旧实现拿「今天」当 `from` 缺省值 ⇒ `to` 早于 today−29 时被判成区间反向而 400，
    而用户本意只是「看截止到这一天的一个月」。
    """
    start, end = resolve_window(None, "2026-02-05", today=date(2026, 12, 6))
    assert (start, end) == (date(2026, 1, 7), date(2026, 2, 5))
    assert (end - start).days == 29


def test_only_to_far_before_today_is_no_longer_rejected():
    """`to` 远早于 today−29 也必须 200 语义（旧实现会抛 invalid_date_range）。"""
    assert resolve_window(None, "2025-01-01", today=date(2026, 12, 6)) == (
        date(2024, 12, 3), date(2025, 1, 1),
    )


def test_blank_from_string_is_treated_as_missing():
    """`from=`（空串）与不给 `from` 同义：仍以 `to` 为锚点。"""
    assert resolve_window("", "2026-02-05", today=date(2026, 12, 6)) == (date(2026, 1, 7), date(2026, 2, 5))
    assert resolve_window("   ", "2026-02-05", today=date(2026, 12, 6)) == (date(2026, 1, 7), date(2026, 2, 5))


def test_only_from_keeps_to_as_today():
    """只给 `from`：右端仍是今天（与 #480 一致，未改）。"""
    assert resolve_window("2026-02-01", None, today=date(2026, 12, 6)) == (
        date(2026, 2, 1), date(2026, 12, 6),
    )


def test_both_missing_is_still_last_30_days():
    """两端都不给：仍是最近 30 天（锚点推导不能把默认窗口改掉）。"""
    assert resolve_window(None, None, today=date(2026, 12, 6)) == default_window(date(2026, 12, 6))


def test_explicit_reverse_range_still_raises():
    """两端都给了且写反 ⇒ 仍然报错（这是真的写反了，不能靠推导掩盖）。"""
    with pytest.raises(ValueError, match="不能晚于"):
        resolve_window("2026-03-01", "2026-02-01", today=date(2026, 12, 6))


def test_bad_date_format_raises():
    """非法日期格式照旧抛 ValueError（由 controller 转 400 invalid_date_range）。"""
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        resolve_window("2026/02/01", None, today=date(2026, 12, 6))
