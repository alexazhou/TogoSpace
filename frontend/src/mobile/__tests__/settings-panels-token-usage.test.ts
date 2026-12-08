import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import { createI18n } from 'vue-i18n';
import zhCN from '../../locales/zh-CN.json';
import en from '../../locales/en.json';
import type { TokenUsageItem, TokenUsageQuery, TokenUsageResponse } from '../../api/stats';

/**
 * #512 P1：「用量统计」面板（只读仪表盘）。
 *
 * 这一屏最容易错的地方不是渲染，而是**口径**，所以判据都钉在口径上：
 * - 排行维度下必须**再取一次 `day`**（否则趋势图不跟过滤条件走）；
 * - 趋势必须补零成连续日历轴（`fillMissingDays`），否则「中间没调用的一天」被画成相邻柱；
 * - 自定义区间非法时**不发请求**，且清掉上一次结果（不让旧数据冒充当前条件）；
 * - 换维度要清掉下钻条件（否则模型排行被上一个 teamId 悄悄限制）；
 * - 合计与分项对不上时要亮红（不安静地显示错数）。
 */

const getTokenUsage = vi.fn();

vi.mock('../../api/stats', () => ({
  getTokenUsage: (...args: unknown[]) => getTokenUsage(...args),
}));

const TokenUsagePanel = (await import('../components/settings/panels/TokenUsagePanel.vue')).default;

function makeI18n() {
  return createI18n({
    legacy: false,
    locale: 'zh-CN',
    fallbackLocale: 'zh-CN',
    messages: { 'zh-CN': zhCN, en },
  });
}

function mountPanel() {
  return mount(TokenUsagePanel, { global: { plugins: [makeI18n()] } });
}

function bucket(prompt: number, completion: number, count: number) {
  return {
    prompt_tokens: prompt,
    completion_tokens: completion,
    total_tokens: prompt + completion,
    count,
    legacy_count: 0,
  };
}

function item(key: string | number | null, prompt: number, completion: number, count = 1): TokenUsageItem {
  const b = bucket(prompt, completion, count);
  return { key, label: String(key), ...b };
}

function response(
  groupBy: 'day' | 'team' | 'agent' | 'model',
  items: TokenUsageItem[],
  from = '2026-12-03',
  to = '2026-12-09',
): TokenUsageResponse {
  const total = items.reduce(
    (acc, it) => ({
      prompt_tokens: acc.prompt_tokens + it.prompt_tokens,
      completion_tokens: acc.completion_tokens + it.completion_tokens,
      total_tokens: acc.total_tokens + it.total_tokens,
      count: acc.count + it.count,
      legacy_count: 0,
    }),
    bucket(0, 0, 0),
  );
  return {
    success: true,
    group_by: groupBy,
    from,
    to,
    filters: { team_id: null, agent_id: null },
    total,
    items,
    skipped: { rows: 0, null_usage: 0, invalid_usage: 0, no_token_fields: 0 },
    rows_scanned: total.count,
    elapsed_ms: 1,
  };
}

beforeEach(() => {
  vi.clearAllMocks();
  getTokenUsage.mockImplementation((q: TokenUsageQuery) => {
    if (q.groupBy === 'day') {
      return Promise.resolve(response('day', [
        item('2026-12-08', 100, 50, 2),
        item('2026-12-09', 200, 100, 3),
      ]));
    }
    if (q.groupBy === 'team') {
      return Promise.resolve(response('team', [item(1, 300, 150, 5), item(2, 70, 30, 1)]));
    }
    return Promise.resolve(response(q.groupBy, [item('gpt-4o', 10, 5, 1)]));
  });
});

describe('#512 设置面板 · 用量统计（只读）', () => {
  it('首屏按「近 7 天 + 按天」请求，并渲染 4 个指标卡', async () => {
    const wrapper = mountPanel();
    await flushPromises();

    const firstQuery = getTokenUsage.mock.calls[0]![0] as TokenUsageQuery;
    expect(firstQuery.groupBy).toBe('day');
    expect(firstQuery.from).toMatch(/^\d{4}-\d{2}-\d{2}$/);
    expect(firstQuery.to).toMatch(/^\d{4}-\d{2}-\d{2}$/);

    const metrics = wrapper.findAll('.mx-metric__label').map((n) => n.text());
    expect(metrics).toEqual(['总 Token', '输入 Token', '输出 Token', '调用条数']);
  });

  it('趋势补零：只回两天的数据，但横轴条目数 = 整个区间天数', async () => {
    const wrapper = mountPanel();
    await flushPromises();

    // 近 7 天 ⇒ 7 根柱子（fillMissingDays 补齐中间的空天）
    const bars = wrapper.findAll('.token-chart__bar');
    expect(bars.length).toBe(7);
  });

  it('切到「按团队」⇒ 主查询 groupBy=team，并**额外再取一次 day** 给趋势图', async () => {
    const wrapper = mountPanel();
    await flushPromises();
    getTokenUsage.mockClear();

    const teamTab = wrapper.findAll('.mx-segmented__item').find((b) => b.text() === '按团队');
    await teamTab!.trigger('click');
    await flushPromises();

    const calls = getTokenUsage.mock.calls.map((c) => (c[0] as TokenUsageQuery).groupBy);
    expect(calls).toEqual(['team', 'day']);
  });

  it('排行下钻：点团队行 ⇒ 切到 agent 维度并带上 teamId', async () => {
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.findAll('.mx-segmented__item').find((b) => b.text() === '按团队')!.trigger('click');
    await flushPromises();
    getTokenUsage.mockClear();

    const rows = wrapper.findAll('.mx-rank__row');
    expect(rows.length).toBe(2);
    await rows[0]!.trigger('click');
    await flushPromises();

    const agentQuery = getTokenUsage.mock.calls[0]![0] as TokenUsageQuery;
    expect(agentQuery.groupBy).toBe('agent');
    expect(agentQuery.teamId).toBe(1);
    // 下钻后出现过滤 chip
    expect(wrapper.find('.mx-chip-row').exists()).toBe(true);
  });

  it('自定义区间起止颠倒时**不发请求**，并给出错误文案', async () => {
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.findAll('.mx-segmented__item').find((b) => b.text() === '自定义')!.trigger('click');
    await flushPromises();
    getTokenUsage.mockClear();

    const inputs = wrapper.findAll('input[type="date"]');
    expect(inputs.length).toBe(2);
    await inputs[0]!.setValue('2026-12-09');
    await inputs[1]!.setValue('2026-12-01');
    await flushPromises();

    // 逐字符录入期间可能有一两次「当时还合法」的请求，这不违规；
    // 判据是**没有任何一次请求带着 from > to 的窗口发出去**（非法区间不落请求）。
    const illegal = getTokenUsage.mock.calls
      .map((c) => c[0] as TokenUsageQuery)
      .filter((q) => q.from > q.to);
    expect(illegal).toEqual([]);
    expect(wrapper.find('.mx-inline-error').text()).toBe('开始日期不能晚于结束日期。');
  });

  it('换维度会清掉下钻条件（否则模型排行被上一个 teamId 悄悄限制）', async () => {
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.findAll('.mx-segmented__item').find((b) => b.text() === '按团队')!.trigger('click');
    await flushPromises();
    await wrapper.findAll('.mx-rank__row')[0]!.trigger('click');
    await flushPromises();
    expect(wrapper.find('.mx-chip-row').exists()).toBe(true);

    getTokenUsage.mockClear();
    await wrapper.findAll('.mx-segmented__item').find((b) => b.text() === '按模型')!.trigger('click');
    await flushPromises();

    const modelQuery = getTokenUsage.mock.calls[0]![0] as TokenUsageQuery;
    expect(modelQuery.groupBy).toBe('model');
    expect(modelQuery.teamId ?? null).toBeNull();
    expect(modelQuery.agentId ?? null).toBeNull();
    expect(wrapper.find('.mx-chip-row').exists()).toBe(false);
  });

  it('合计与分项对不上时亮红（不安静地显示错数）', async () => {
    getTokenUsage.mockImplementationOnce(() => {
      const res = response('day', [item('2026-12-09', 100, 50, 1)]);
      // 人为把合计改大，制造不一致
      res.total = bucket(999, 999, 9);
      return Promise.resolve(res);
    });
    const wrapper = mountPanel();
    await flushPromises();

    expect(wrapper.find('.mx-inline-error').text()).toContain('合计与分项之和对不上');
  });

  it('没有数据时给空态（含「只统计已落库记录」的说明），不白屏', async () => {
    getTokenUsage.mockResolvedValue(response('day', []));
    const wrapper = mountPanel();
    await flushPromises();

    expect(wrapper.text()).toContain('该时间范围内没有可统计的用量');
    expect(wrapper.text()).toContain('本页只统计已落库的历史记录');
  });

  it('浏览器层面的失败要给「可动手」的兜底文案（不把 Failed to fetch 直接甩给用户）', async () => {
    getTokenUsage.mockRejectedValue(new Error('Failed to fetch'));
    const wrapper = mountPanel();
    await flushPromises();

    expect(wrapper.find('.mx-inline-error').text()).toBe('用量数据加载失败，请重试。');
    expect(wrapper.findAll('button').some((b) => b.text().includes('重试'))).toBe(true);
  });

  it('后端业务错误原样展示（后端已经给了可读的 error_desc）', async () => {
    getTokenUsage.mockRejectedValue(new Error('group_by 不支持 day2'));
    const wrapper = mountPanel();
    await flushPromises();

    expect(wrapper.find('.mx-inline-error').text()).toBe('group_by 不支持 day2');
  });
});
