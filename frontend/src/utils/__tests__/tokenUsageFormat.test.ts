import { describe, expect, it } from 'vitest';
import {
  addLocalDays,
  buildDateRange,
  buildScaleTicks,
  checkTotalsConsistency,
  fillMissingDays,
  formatExactCount,
  formatTokenCount,
  isValidIsoDate,
  pickExtremeDay,
  shortDayLabel,
  sumItems,
  toLocalIsoDate,
  validateCustomRange,
} from '../tokenUsage/format';
import type { TokenUsageBucket, TokenUsageItem } from '../../api/stats';

function bucket(overrides: Partial<TokenUsageBucket> = {}): TokenUsageBucket {
  return {
    prompt_tokens: 0,
    completion_tokens: 0,
    total_tokens: 0,
    count: 0,
    legacy_count: 0,
    ...overrides,
  };
}

function item(key: string, total: number, overrides: Partial<TokenUsageItem> = {}): TokenUsageItem {
  return {
    key,
    label: key,
    prompt_tokens: Math.round(total * 0.7),
    completion_tokens: total - Math.round(total * 0.7),
    total_tokens: total,
    count: 1,
    legacy_count: 0,
    ...overrides,
  };
}

describe('#481 日期窗口（本地日期，含端点）', () => {
  it('用本地年月日拼日期，不用 toISOString（东八区凌晨不会被减掉一天）', () => {
    // 本地 2026-03-01 00:30：若走 toISOString 会变成 2026-02-28T16:30Z 的 UTC 日期
    const local = new Date(2026, 2, 1, 0, 30, 0);
    expect(toLocalIsoDate(local)).toBe('2026-03-01');
  });

  it('近 7 天 = 今天 + 前 6 天（含今天，与后端缺省窗口同口径）', () => {
    const today = new Date(2026, 2, 3, 15, 0, 0);
    expect(buildDateRange('last7', today)).toEqual({ from: '2026-02-25', to: '2026-03-03' });
  });

  it('近 30 天 = 今天 + 前 29 天', () => {
    const today = new Date(2026, 2, 30, 9, 0, 0);
    expect(buildDateRange('last30', today)).toEqual({ from: '2026-03-01', to: '2026-03-30' });
  });

  it('今天：from 与 to 是同一天', () => {
    const today = new Date(2026, 11, 31, 23, 59, 59);
    expect(buildDateRange('today', today)).toEqual({ from: '2026-12-31', to: '2026-12-31' });
  });

  it('跨月/跨年加减按日历天走，不受时分秒影响', () => {
    expect(toLocalIsoDate(addLocalDays(new Date(2026, 0, 1, 23, 59, 0), -1))).toBe('2025-12-31');
    expect(toLocalIsoDate(addLocalDays(new Date(2024, 1, 28, 1, 0, 0), 1))).toBe('2024-02-29');
  });

  it('合法性校验：格式对但日历不存在也算非法', () => {
    expect(isValidIsoDate('2026-02-31')).toBe(false);
    expect(isValidIsoDate('2026-13-01')).toBe(false);
    expect(isValidIsoDate('2026-3-1')).toBe(false);
    expect(isValidIsoDate('2024-02-29')).toBe(true);
  });

  it('自定义窗口：非法日期 / 起止倒置都被拦住（否则后端回 400）', () => {
    expect(validateCustomRange('2026-02-31', '2026-03-01')).toBe('invalid');
    expect(validateCustomRange('2026-03-05', '2026-03-01')).toBe('reversed');
    expect(validateCustomRange('2026-03-01', '2026-03-01')).toBeNull();
  });
});

describe('#481 Token 数量格式化（千分位 / 万单位，精确值另给）', () => {
  it('万以下保留千分位，不缩写', () => {
    expect(formatTokenCount(0, 'zh-CN')).toBe('0');
    expect(formatTokenCount(999, 'zh-CN')).toBe('999');
    expect(formatTokenCount(1234, 'zh-CN')).toBe('1,234');
    expect(formatTokenCount(9999, 'zh-CN')).toBe('9,999');
  });

  it('万 / 亿 进位并去掉多余的 0', () => {
    expect(formatTokenCount(10000, 'zh-CN')).toBe('1万');
    expect(formatTokenCount(12345, 'zh-CN')).toBe('1.2万');
    expect(formatTokenCount(1234567, 'zh-CN')).toBe('123.5万');
    expect(formatTokenCount(100000000, 'zh-CN')).toBe('1亿');
    expect(formatTokenCount(250000000, 'zh-CN')).toBe('2.5亿');
  });

  it('#485 档位进位不得越界：四舍五入顶到上一档阈值时必须升档', () => {
    // 「万」档只留 1 位小数，99,999,500 → 10000.0 万；显示「10000万」等于说它比 1 亿还大却仍用万
    expect(formatTokenCount(99999500, 'zh-CN')).toBe('1亿');
    expect(formatTokenCount(99999999, 'zh-CN')).toBe('1亿');
    // 交界带下方仍留在万档，不能被误升
    expect(formatTokenCount(94999999, 'zh-CN')).toBe('9500万');
    expect(formatTokenCount(98000000, 'zh-CN')).toBe('9800万');
    // 英文侧的同一个坑：M 档 1 位小数 → 999,999,999 会算出 1000.0M
    expect(formatTokenCount(999999999, 'en')).toBe('1B');
    expect(formatTokenCount(999999, 'en')).toBe('1M');
    // 交界带下方不被误升
    expect(formatTokenCount(949999999, 'en')).toBe('950M');
  });

  it('英文用 K / M / B（同一份数据在本仓 en 界面下不能显示中文单位）', () => {
    expect(formatTokenCount(9999, 'en')).toBe('9,999');
    expect(formatTokenCount(12345, 'en')).toBe('12.3K');
    expect(formatTokenCount(2500000, 'en')).toBe('2.5M');
    expect(formatTokenCount(3200000000, 'en')).toBe('3.2B');
  });

  it('精确值永远是完整千分位整数（悬浮读数靠它）', () => {
    expect(formatExactCount(1234567, 'zh-CN')).toBe('1,234,567');
    expect(formatExactCount(1234567, 'en')).toBe('1,234,567');
    expect(formatExactCount(0)).toBe('0');
    // 脏数据兜底：非有限值不许渲染成 NaN
    expect(formatExactCount(Number.NaN)).toBe('0');
  });
});

describe('#481 合计与分项一致（total == Σitems）', () => {
  it('逐字段求和，空数组得全 0 而不是报错', () => {
    expect(sumItems([])).toEqual({
      prompt_tokens: 0,
      completion_tokens: 0,
      total_tokens: 0,
      count: 0,
      legacy_count: 0,
    });
  });

  it('五个字段逐一相加（漏掉任何一个都会让「总计=分项」静默失真）', () => {
    const items = [
      bucket({ prompt_tokens: 10, completion_tokens: 5, total_tokens: 15, count: 1, legacy_count: 1 }),
      bucket({ prompt_tokens: 20, completion_tokens: 7, total_tokens: 27, count: 2, legacy_count: 0 }),
    ];
    expect(sumItems(items)).toEqual({
      prompt_tokens: 30,
      completion_tokens: 12,
      total_tokens: 42,
      count: 3,
      legacy_count: 1,
    });
  });

  it('一致时 ok=true 且 diffs 为空', () => {
    const items = [
      item('2026-03-01', 100, { prompt_tokens: 70, completion_tokens: 30, count: 2, legacy_count: 2 }),
      item('2026-03-02', 50, { prompt_tokens: 45, completion_tokens: 5, count: 1, legacy_count: 0 }),
    ];
    const total = bucket({
      prompt_tokens: 115,
      completion_tokens: 35,
      total_tokens: 150,
      count: 3,
      legacy_count: 2,
    });
    const result = checkTotalsConsistency(total, items);
    expect(result.ok).toBe(true);
    expect(result.diffs).toEqual({});
    expect(result.sums.total_tokens).toBe(150);
  });

  it('任何一个字段对不上都要报出来（不只是 total_tokens）', () => {
    const items = [bucket({ prompt_tokens: 70, completion_tokens: 30, total_tokens: 100, count: 2, legacy_count: 1 })];
    const total = bucket({
      prompt_tokens: 71, // 差 1
      completion_tokens: 30,
      total_tokens: 101, // 差 1
      count: 2,
      legacy_count: 0, // legacy_count 也对不上
    });
    const result = checkTotalsConsistency(total, items);
    expect(result.ok).toBe(false);
    expect(result.diffs).toEqual({ prompt_tokens: 1, total_tokens: 1, legacy_count: -1 });
  });
});

describe('#481 峰谷与刻度', () => {
  it('谷值只在「有调用的天」里挑（区间里大部分天是 0，取最小值永远是 0）', () => {
    const items = [item('2026-03-01', 0), item('2026-03-02', 0), item('2026-03-03', 300), item('2026-03-04', 120)];
    const { peak, valley } = pickExtremeDay(items);
    expect(peak?.label).toBe('2026-03-03');
    expect(valley?.label).toBe('2026-03-04');
  });

  it('全 0 区间：峰是任意一天，谷是 null（没有「最小的有用的一天」）', () => {
    const { peak, valley } = pickExtremeDay([item('2026-03-01', 0), item('2026-03-02', 0)]);
    expect(peak?.label).toBe('2026-03-01');
    expect(valley).toBeNull();
  });

  it('空列表返回双双 null', () => {
    expect(pickExtremeDay([])).toEqual({ peak: null, valley: null });
  });

  it('刻度含 0 与最大值，均分 4 段', () => {
    expect(buildScaleTicks(100)).toEqual([0, 25, 50, 75, 100]);
    // 最大值为 0（全空态）时全是 0，不产生 NaN
    expect(buildScaleTicks(0)).toEqual([0, 0, 0, 0, 0]);
    expect(buildScaleTicks(Number.NaN)).toEqual([0, 0, 0, 0, 0]);
  });

  it('横轴短标签只保留月-日', () => {
    expect(shortDayLabel('2026-03-01')).toBe('03-01');
    expect(shortDayLabel('')).toBe('');
  });
});

describe('#481 按天补零（趋势图的横轴必须是连续日历）', () => {
  it('中间缺的那天补成 0 桶，顺序与已有桶都保留', () => {
    const items = [item('2026-11-30', 100), item('2026-12-02', 300)];
    const filled = fillMissingDays(items, '2026-11-30', '2026-12-02');
    expect(filled.map((row) => row.key)).toEqual(['2026-11-30', '2026-12-01', '2026-12-02']);
    expect(filled[1].total_tokens).toBe(0);
    expect(filled[1].label).toBe('2026-12-01');
    // 已有桶原样保留（不是重建，引用相等）
    expect(filled[0]).toBe(items[0]);
    expect(filled[2]).toBe(items[1]);
  });

  it('头尾缺的天也补（从 from 到 to 全覆盖）', () => {
    const filled = fillMissingDays([item('2026-12-02', 5)], '2026-12-01', '2026-12-03');
    expect(filled.map((row) => row.key)).toEqual(['2026-12-01', '2026-12-02', '2026-12-03']);
  });

  it('跨月/跨年也连续（不是只按字符串补）', () => {
    const filled = fillMissingDays([], '2025-12-31', '2026-01-02');
    expect(filled.map((row) => row.key)).toEqual(['2025-12-31', '2026-01-01', '2026-01-02']);
  });

  it('日期非法或倒置时原样返回（不猜、不崩）', () => {
    const items = [item('2026-12-01', 1)];
    expect(fillMissingDays(items, '2026-02-31', '2026-12-01')).toEqual(items);
    expect(fillMissingDays(items, '2026-12-05', '2026-12-01')).toEqual(items);
  });

  it('跨度超过上限时不补（自定义范围可以拉到几年，不能把图表撑爆）', () => {
    const items = [item('2026-12-01', 1)];
    const filled = fillMissingDays(items, '2020-01-01', '2026-12-01');
    expect(filled).toEqual(items);
  });
});
