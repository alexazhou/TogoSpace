/**
 * Token 用量统计页（#481）的纯逻辑层：数量格式化、日期窗口、总计对账。
 *
 * 抽成纯函数的理由：这三件事都是「一旦算错，页面看上去仍然正常」的静默错误——
 * 数字缩写了但单位搞错、日期窗口差一天、总计与分项对不上。必须能在单测里直接钉住，
 * 而不是靠在浏览器里肉眼看。
 */

import type { TokenUsageBucket, TokenUsageItem } from '../../api/stats';

export type TokenUsageRangePreset = 'today' | 'last7' | 'last30' | 'custom';

export interface DateRange {
  /** `YYYY-MM-DD`，含端点。 */
  from: string;
  /** `YYYY-MM-DD`，含端点。 */
  to: string;
}

export interface TokenUsageBucketSums {
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  count: number;
  legacy_count: number;
}

/** 本地日期 → `YYYY-MM-DD`（**不能用 `toISOString()`**：那是 UTC，东八区会少一天）。 */
export function toLocalIsoDate(value: Date): string {
  const year = value.getFullYear();
  const month = String(value.getMonth() + 1).padStart(2, '0');
  const day = String(value.getDate()).padStart(2, '0');
  return `${year}-${month}-${day}`;
}

/** 按「日历天」加减，避免 `setHours` 相加在夏令时/跨月边界上错位。 */
export function addLocalDays(base: Date, delta: number): Date {
  const shifted = new Date(base.getFullYear(), base.getMonth(), base.getDate());
  shifted.setDate(shifted.getDate() + delta);
  return shifted;
}

/**
 * 预设窗口 → `[from, to]`（两端都含）。
 *
 * `last7` / `last30` 都**含今天**：近 7 天 = 今天 + 前 6 天。这和后端缺省
 * 「最近 30 天（含今天）」是同一口径（`tokenUsageService.default_window`）。
 */
export function buildDateRange(preset: TokenUsageRangePreset, today: Date = new Date()): DateRange {
  const todayIso = toLocalIsoDate(today);
  switch (preset) {
    case 'today':
      return { from: todayIso, to: todayIso };
    case 'last7':
      return { from: toLocalIsoDate(addLocalDays(today, -6)), to: todayIso };
    case 'last30':
      return { from: toLocalIsoDate(addLocalDays(today, -29)), to: todayIso };
    case 'custom':
    default:
      return { from: todayIso, to: todayIso };
  }
}

/** `YYYY-MM-DD` 是否合法（严格校验，`2026-02-31` 判非法）。 */
export function isValidIsoDate(value: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) {
    return false;
  }
  const [year, month, day] = value.split('-').map(Number);
  const parsed = new Date(year, month - 1, day);
  return parsed.getFullYear() === year && parsed.getMonth() === month - 1 && parsed.getDate() === day;
}

/** 自定义窗口校验：返回错误码（`null` = 合法）。文案由调用方按 i18n 映射。 */
export function validateCustomRange(from: string, to: string): 'invalid' | 'reversed' | null {
  if (!isValidIsoDate(from) || !isValidIsoDate(to)) {
    return 'invalid';
  }
  if (from > to) {
    return 'reversed';
  }
  return null;
}

function trimTrailingZero(text: string): string {
  return text.includes('.') ? text.replace(/\.?0+$/, '') : text;
}

/** 千分位整数（**精确值**，用于悬浮提示与「调用条数」列）。 */
export function formatExactCount(value: number, locale = 'zh-CN'): string {
  const safe = Number.isFinite(value) ? Math.round(value) : 0;
  return safe.toLocaleString(locale === 'zh-CN' ? 'zh-CN' : 'en-US', {
    maximumFractionDigits: 0,
  });
}

/**
 * Token 数量的展示值：小数位内做「万 / 亿」（英文 K / M / B）缩写，够读又不破版。
 *
 * **只影响展示**：精确值一律通过 `formatExactCount` 放进 `title`。
 * 阈值取 10000（万）/ 1e8（亿）而不是 1000，是因为 token 量级天然在万级，
 * 用 K 缩写会让「1.2万」变成「12K」，中文语境下反而更难读。
 */
/**
 * 缩写档位。三件事必须分开写，否则进位系数会错：
 * - `threshold`：进入这一档的下限（中文 1 万起用「万」，英文 1 万起才用 K）
 * - `divisor`：换算除数（英文 K 的阈值是 1e4，但除数是 1e3）
 * - `digits`：该档保留几位小数
 */
interface CompactUnit {
  threshold: number;
  divisor: number;
  suffix: string;
  digits: number;
}

const COMPACT_UNITS: Record<'zh-CN' | 'en', CompactUnit[]> = {
  'zh-CN': [
    { threshold: 1e8, divisor: 1e8, suffix: '亿', digits: 2 },
    { threshold: 1e4, divisor: 1e4, suffix: '万', digits: 1 },
  ],
  en: [
    { threshold: 1e9, divisor: 1e9, suffix: 'B', digits: 2 },
    { threshold: 1e6, divisor: 1e6, suffix: 'M', digits: 1 },
    // K 的**进入阈值**是 1 万（与中文「万」同档起步），但**除数**是 1e3：12,345 → 12.3K
    { threshold: 1e4, divisor: 1e3, suffix: 'K', digits: 1 },
  ],
};

/**
 * 选档并处理**进位越界**：低档保留的小数位会把值四舍五入回上一档的阈值，
 * 例如 99,999,999 在「万」档（1 位小数）算出来是 `10000.0万` —— 必须升成 `1亿`。
 * 这不是极端个例：它落在「万→亿」的交界带（约 0.005% 的量级），一旦命中，
 * 展示的是「比上一档还大却仍用下一档单位」的自相矛盾数字。
 */
function pickCompactUnitIndex(abs: number, units: CompactUnit[]): number {
  let index = units.findIndex((unit) => abs >= unit.threshold);
  if (index === -1) {
    return -1;
  }
  while (index > 0) {
    const unit = units[index];
    const scaled = Number((abs / unit.divisor).toFixed(unit.digits));
    if (scaled * unit.divisor >= units[index - 1].threshold) {
      index -= 1;
      continue;
    }
    break;
  }
  return index;
}

export function formatTokenCount(value: number, locale = 'zh-CN'): string {
  const safe = Number.isFinite(value) ? Math.round(value) : 0;
  const abs = Math.abs(safe);
  const sign = safe < 0 ? '-' : '';
  const isZh = locale === 'zh-CN';
  const units = COMPACT_UNITS[isZh ? 'zh-CN' : 'en'];

  const index = pickCompactUnitIndex(abs, units);
  if (index === -1) {
    return `${sign}${abs.toLocaleString(isZh ? 'zh-CN' : 'en-US')}`;
  }

  const unit = units[index];
  return `${sign}${trimTrailingZero((abs / unit.divisor).toFixed(unit.digits))}${unit.suffix}`;
}

const BUCKET_FIELDS = ['prompt_tokens', 'completion_tokens', 'total_tokens', 'count', 'legacy_count'] as const;

/** 逐字段求和（`items` 可能是空数组 ⇒ 全 0，这是合法结果，不是错误）。 */
export function sumItems(items: readonly TokenUsageBucket[]): TokenUsageBucketSums {
  const sums: TokenUsageBucketSums = {
    prompt_tokens: 0,
    completion_tokens: 0,
    total_tokens: 0,
    count: 0,
    legacy_count: 0,
  };
  for (const item of items) {
    for (const field of BUCKET_FIELDS) {
      sums[field] += Number(item[field] ?? 0) || 0;
    }
  }
  return sums;
}

export interface TotalsConsistency {
  ok: boolean;
  sums: TokenUsageBucketSums;
  /** 字段 → `总计 − 分项之和`（只包含**不为 0** 的字段，便于直接展示/断言）。 */
  diffs: Partial<Record<keyof TokenUsageBucketSums, number>>;
}

/**
 * 「顶部总计 == 分项之和」对账。
 *
 * 这条不变式是后端 #480 的设计承诺（同批行、同一套加法），前端再算一遍是为了
 * **在自己这一侧也留一条可断言的判据**：一旦哪天聚合改成两次查询或加了过滤，
 * 页面会直接亮红，而不是安静地显示一个对不上的总计。
 */
export function checkTotalsConsistency(
  total: TokenUsageBucket,
  items: readonly TokenUsageBucket[],
): TotalsConsistency {
  const sums = sumItems(items);
  const diffs: Partial<Record<keyof TokenUsageBucketSums, number>> = {};
  for (const field of BUCKET_FIELDS) {
    const diff = Number(total[field] ?? 0) - sums[field];
    if (diff !== 0) {
      diffs[field] = diff;
    }
  }
  return { ok: Object.keys(diffs).length === 0, sums, diffs };
}

/** 补零上限：自定义范围可以拉得很宽，超过这个天数就不再补齐（否则图表会被几千根柱子挤成一条线）。 */
const MAX_FILLED_DAYS = 400;

function parseIsoDate(value: string): Date | null {
  if (!isValidIsoDate(value)) {
    return null;
  }
  const [year, month, day] = value.split('-').map(Number);
  return new Date(year, month - 1, day);
}

/**
 * 把「按天」结果补成**连续日历轴**：后端只返回有行的日期，缺的那天根本不在 `items` 里。
 *
 * 不补的后果是趋势图会骗人：`11-30, 12-02, 12-03` 三根柱子等距排开，视觉上像连续三天，
 * 而实际上 12-01 是「零调用」。峰谷读数也会因此失真（谷值可能落在「其实不是最小」的那天）。
 * 补出来的天一律是 0 桶，`label` 就是日期本身。
 *
 * 边界：`from`/`to` 非法、倒置、或跨度超过 `MAX_FILLED_DAYS` 时**原样返回**——此时宁可轴不连续，
 * 也不要把页面的数据结构放大成几万项。
 */
export function fillMissingDays(
  items: readonly TokenUsageItem[],
  from: string,
  to: string,
): TokenUsageItem[] {
  const start = parseIsoDate(from);
  const end = parseIsoDate(to);
  if (!start || !end || start.getTime() > end.getTime()) {
    return [...items];
  }

  const spanDays = Math.round((end.getTime() - start.getTime()) / 86400000) + 1;
  if (spanDays > MAX_FILLED_DAYS) {
    return [...items];
  }

  const byKey = new Map<string, TokenUsageItem>();
  for (const item of items) {
    const key = String(item.key ?? '').slice(0, 10);
    if (key) {
      byKey.set(key, item);
    }
  }

  const filled: TokenUsageItem[] = [];
  for (let offset = 0; offset < spanDays; offset += 1) {
    const day = toLocalIsoDate(addLocalDays(start, offset));
    const existing = byKey.get(day);
    if (existing) {
      filled.push(existing);
      continue;
    }
    filled.push({
      key: day,
      label: day,
      prompt_tokens: 0,
      completion_tokens: 0,
      total_tokens: 0,
      count: 0,
      legacy_count: 0,
    });
  }
  return filled;
}

/** 排行里有意义的行：全 0 的桶不参与「峰谷」与下钻，但仍然会出现在列表里。 */
export function pickExtremeDay(items: readonly TokenUsageItem[]): { peak: TokenUsageItem | null; valley: TokenUsageItem | null } {
  if (!items.length) {
    return { peak: null, valley: null };
  }
  let peak = items[0];
  // 谷值只在「有调用的天」里挑：区间里大部分天是 0，直接取最小值永远得到 0，没有信息量。
  let valley: TokenUsageItem | null = null;
  for (const item of items) {
    if (item.total_tokens > peak.total_tokens) {
      peak = item;
    }
    if (item.total_tokens > 0 && (valley === null || item.total_tokens < valley.total_tokens)) {
      valley = item;
    }
  }
  return { peak, valley };
}

/** `2026-03-01` → `03-01`（横轴要短标签，年份已经在区间文案里了）。 */
export function shortDayLabel(day: string): string {
  return day.length >= 10 ? day.slice(5) : day;
}

/** 基准线刻度：把最大桶切成 4 段，返回自下而上的刻度值（含 0）。 */
export function buildScaleTicks(maxValue: number, segments = 4): number[] {
  const safeMax = Number.isFinite(maxValue) && maxValue > 0 ? maxValue : 0;
  const ticks: number[] = [];
  for (let i = 0; i <= segments; i += 1) {
    ticks.push(Math.round((safeMax / segments) * i));
  }
  return ticks;
}
