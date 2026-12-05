import { requestJson, withSearch } from './client';

/** Token 用量统计（#480 接口）支持的聚合维度。`day` 是时间序列，其余是排行。 */
export type TokenUsageGroupBy = 'day' | 'team' | 'agent' | 'model';

export const TOKEN_USAGE_GROUP_BY: readonly TokenUsageGroupBy[] = ['day', 'team', 'agent', 'model'];

/** 一个分桶的用量。`legacy_count` = 该桶里「模型归属靠回落得来」的行数（#480 口径）。 */
export interface TokenUsageBucket {
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  count: number;
  legacy_count: number;
}

/** 排行/趋势里的一行；`key` 是维度取值（day 为 `YYYY-MM-DD`，team/agent 为 id，model 为标识）。 */
export interface TokenUsageItem extends TokenUsageBucket {
  key: string | number | null;
  label: string;
}

/** 区间内被跳过的行：`usage` 缺失 / 非法 / 没有可解析的 token 字段（三分类由后端给）。 */
export interface TokenUsageSkipped {
  rows: number;
  null_usage: number;
  invalid_usage: number;
  no_token_fields: number;
}

export interface TokenUsageFilters {
  team_id: number | null;
  agent_id: number | null;
}

export interface TokenUsageResponse {
  success: boolean;
  group_by: TokenUsageGroupBy;
  /** `YYYY-MM-DD`，含端点。 */
  from: string;
  to: string;
  filters: TokenUsageFilters;
  total: TokenUsageBucket;
  items: TokenUsageItem[];
  skipped: TokenUsageSkipped;
  /** 只在带 items 的查询里出现（用于对账：`rows_scanned == total.count + skipped.rows`）。 */
  rows_scanned?: number;
  elapsed_ms: number;
}

export interface TokenUsageQuery {
  groupBy: TokenUsageGroupBy;
  /** **两个日期都要传**：后端缺省窗口是「最近 30 天」，只传 to 会让 from 落到缺省值上（#480 实测语义）。 */
  from: string;
  to: string;
  teamId?: number | null;
  agentId?: number | null;
}

function toNumber(value: unknown): number {
  const parsed = Number(value ?? 0);
  return Number.isFinite(parsed) ? parsed : 0;
}

export async function getTokenUsage(query: TokenUsageQuery): Promise<TokenUsageResponse> {
  const data = await requestJson<Record<string, unknown>>(
    withSearch('/stats/token-usage.json', {
      group_by: query.groupBy,
      from: query.from,
      to: query.to,
      team_id: query.teamId ?? undefined,
      agent_id: query.agentId ?? undefined,
    }),
  );

  const rawTotal = (data.total ?? {}) as Record<string, unknown>;
  const rawSkipped = (data.skipped ?? {}) as Record<string, unknown>;
  const rawFilters = (data.filters ?? {}) as Record<string, unknown>;
  const rawItems = Array.isArray(data.items) ? (data.items as Record<string, unknown>[]) : [];

  return {
    success: data.success !== false,
    group_by: (String(data.group_by ?? query.groupBy) as TokenUsageGroupBy),
    from: String(data.from ?? query.from),
    to: String(data.to ?? query.to),
    filters: {
      team_id: rawFilters.team_id === null || rawFilters.team_id === undefined ? null : toNumber(rawFilters.team_id),
      agent_id: rawFilters.agent_id === null || rawFilters.agent_id === undefined ? null : toNumber(rawFilters.agent_id),
    },
    total: {
      prompt_tokens: toNumber(rawTotal.prompt_tokens),
      completion_tokens: toNumber(rawTotal.completion_tokens),
      total_tokens: toNumber(rawTotal.total_tokens),
      count: toNumber(rawTotal.count),
      legacy_count: toNumber(rawTotal.legacy_count),
    },
    items: rawItems.map((item) => ({
      key: (item.key ?? null) as string | number | null,
      label: String(item.label ?? ''),
      prompt_tokens: toNumber(item.prompt_tokens),
      completion_tokens: toNumber(item.completion_tokens),
      total_tokens: toNumber(item.total_tokens),
      count: toNumber(item.count),
      legacy_count: toNumber(item.legacy_count),
    })),
    skipped: {
      rows: toNumber(rawSkipped.rows),
      null_usage: toNumber(rawSkipped.null_usage),
      invalid_usage: toNumber(rawSkipped.invalid_usage),
      no_token_fields: toNumber(rawSkipped.no_token_fields),
    },
    rows_scanned: data.rows_scanned === undefined ? undefined : toNumber(data.rows_scanned),
    elapsed_ms: toNumber(data.elapsed_ms),
  };
}
