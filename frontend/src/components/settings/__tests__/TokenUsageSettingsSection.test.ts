import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import i18n from '../../../i18n';
import TokenUsageSettingsSection from '../tokenUsage/TokenUsageSettingsSection.vue';
import { getTokenUsage, type TokenUsageBucket, type TokenUsageItem, type TokenUsageResponse } from '../../../api/stats';
import { buildDateRange } from '../../../utils/tokenUsage/format';

vi.mock('../../../api/stats', () => ({
  getTokenUsage: vi.fn(),
}));

const getTokenUsageMock = vi.mocked(getTokenUsage);

/**
 * 夹具**按 #480 真实响应结构整份复制**（含 `filters` / `skipped` / `rows_scanned` / `elapsed_ms`），
 * 不手写「只够用」的子集：否则组件里 `?? []`、`?.` 之类的兜底会把「上游字段没接线」吞掉，
 * 测试仍然全绿（见记忆 #733）。
 */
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

function dayItem(day: string, prompt: number, completion: number, count: number, legacy = 0): TokenUsageItem {
  return {
    key: day,
    label: day,
    prompt_tokens: prompt,
    completion_tokens: completion,
    total_tokens: prompt + completion,
    count,
    legacy_count: legacy,
  };
}

function totalOf(items: TokenUsageItem[]): TokenUsageBucket {
  return items.reduce<TokenUsageBucket>((acc, item) => ({
    prompt_tokens: acc.prompt_tokens + item.prompt_tokens,
    completion_tokens: acc.completion_tokens + item.completion_tokens,
    total_tokens: acc.total_tokens + item.total_tokens,
    count: acc.count + item.count,
    legacy_count: acc.legacy_count + item.legacy_count,
  }), bucket());
}

function response(
  overrides: Partial<TokenUsageResponse> & Pick<TokenUsageResponse, 'group_by' | 'items'>,
): TokenUsageResponse {
  const items = overrides.items;
  return {
    success: true,
    // 夹具的窗口与夹具里的天严格对齐：趋势图会补零成连续日历轴，
    // 窗口写宽了柱子数就不等于「数据里的天数」，断言会变成噪音。
    from: '2026-03-01',
    to: '2026-03-03',
    filters: { team_id: null, agent_id: null },
    total: totalOf(items),
    skipped: { rows: 0, null_usage: 0, invalid_usage: 0, no_token_fields: 0 },
    rows_scanned: items.reduce((acc, item) => acc + item.count, 0),
    elapsed_ms: 12,
    ...overrides,
  };
}

const DAYS = [
  dayItem('2026-03-01', 7000, 3000, 4),
  dayItem('2026-03-02', 21000, 9000, 7),
  dayItem('2026-03-03', 0, 0, 0),
];

const TEAMS: TokenUsageItem[] = [
  {
    key: 2,
    label: '总部',
    prompt_tokens: 20000,
    completion_tokens: 8000,
    total_tokens: 28000,
    count: 9,
    legacy_count: 9,
  },
  {
    key: 5,
    label: '体验部',
    prompt_tokens: 8000,
    completion_tokens: 2000,
    total_tokens: 10000,
    count: 2,
    legacy_count: 2,
  },
];

const AGENTS: TokenUsageItem[] = [
  {
    key: 27,
    label: '小美',
    prompt_tokens: 20000,
    completion_tokens: 8000,
    total_tokens: 28000,
    count: 9,
    legacy_count: 9,
  },
];

const MODELS: TokenUsageItem[] = [
  {
    key: 'claude-sonnet-4@anthropic',
    label: 'claude-sonnet-4@anthropic',
    prompt_tokens: 20000,
    completion_tokens: 8000,
    total_tokens: 28000,
    count: 9,
    legacy_count: 9,
  },
  {
    key: '',
    label: '未设置',
    prompt_tokens: 800,
    completion_tokens: 200,
    total_tokens: 1000,
    count: 1,
    legacy_count: 1,
  },
];

const mountedWrappers: Array<{ unmount: () => void }> = [];

function mountSection() {
  const wrapper = mount(TokenUsageSettingsSection, {
    props: { breadcrumbItems: [] },
    global: { plugins: [i18n] },
  });
  mountedWrappers.push(wrapper);
  return wrapper;
}

/** 默认按维度分派；返回 undefined 时回落到「按天」。 */
function dispatchByGroupBy(overrides: Partial<Record<string, TokenUsageResponse>> = {}) {
  getTokenUsageMock.mockImplementation(async (query) => {
    const key = query.groupBy;
    if (overrides[key]) {
      return overrides[key] as TokenUsageResponse;
    }
    switch (key) {
      case 'team':
        return response({ group_by: 'team', items: TEAMS });
      case 'agent':
        return response({ group_by: 'agent', items: AGENTS });
      case 'model':
        return response({ group_by: 'model', items: MODELS });
      default:
        return response({ group_by: 'day', items: DAYS });
    }
  });
}

function callsFor(groupBy: string) {
  return getTokenUsageMock.mock.calls.filter(([query]) => query.groupBy === groupBy);
}

function text(wrapper: ReturnType<typeof mountSection>): string {
  return wrapper.text();
}

beforeEach(() => {
  vi.clearAllMocks();
  dispatchByGroupBy();
});

afterEach(() => {
  mountedWrappers.splice(0).forEach((wrapper) => wrapper.unmount());
  document.body.innerHTML = '';
});

describe('#481 默认视图（近 7 天 · 按天）', () => {
  it('首次加载就按「两个日期都传」的契约取数，并渲染合计与趋势图', async () => {
    const wrapper = mountSection();
    await flushPromises();

    expect(getTokenUsageMock).toHaveBeenCalledTimes(1);
    const [query] = getTokenUsageMock.mock.calls[0];
    expect(query.groupBy).toBe('day');
    // 只传 to 会让后端 from 落到缺省窗口上，所以两个日期必须都来自同一个窗口
    expect(query.from).toBe(buildDateRange('last7').from);
    expect(query.to).toBe(buildDateRange('last7').to);
    expect(query.teamId).toBeNull();
    expect(query.agentId).toBeNull();

    // 合计：10,000 + 30,000 + 0 token；调用 4 + 7 + 0 条
    expect(wrapper.find('.tu-card--primary .tu-card__value').text()).toBe('4万');
    expect(text(wrapper)).toContain('40,000');
    expect(text(wrapper)).toContain('11');
    // 趋势图渲染出 3 根柱子
    expect(wrapper.findAll('.token-chart__col')).toHaveLength(3);
    // 一致 ⇒ 不出现对账告警
    expect(wrapper.find('.tu-mismatch').exists()).toBe(false);
  });

  it('加载中给出骨架占位（不是空白页）', () => {
    const wrapper = mountSection();
    expect(wrapper.find('.tu-loading').exists()).toBe(true);
    expect(wrapper.findAll('.tu-skeleton--card').length).toBeGreaterThan(0);
  });

  it('中间缺的那天补成 0 柱（横轴连续，否则相邻两根柱子会骗人）', async () => {
    dispatchByGroupBy({
      day: response({
        group_by: 'day',
        from: '2026-03-01',
        to: '2026-03-03',
        items: [dayItem('2026-03-01', 1000, 500, 1), dayItem('2026-03-03', 2000, 800, 2)],
      }),
    });

    const wrapper = mountSection();
    await flushPromises();

    const cols = wrapper.findAll('.token-chart__col');
    expect(cols).toHaveLength(3);
    // 中间那天是补出来的 0 桶：提示框给 0，而不是被跳过
    expect(wrapper.findAll('.token-chart__tip')[1].text()).toContain('2026-03-02');
    // 合计仍然只按真实分项算（补零不改变对账口径）
    expect(wrapper.find('.tu-card--primary .tu-card__hint').text()).toBe('4,300');
    expect(wrapper.find('.tu-mismatch').exists()).toBe(false);
  });

  it('悬浮读数带精确值（缩写旁边必须有完整数字）', async () => {
    const wrapper = mountSection();
    await flushPromises();

    const tips = wrapper.findAll('.token-chart__tip');
    expect(tips).toHaveLength(3);
    // 第一天 total = 10000 → 提示里给精确值 10,000
    expect(tips[0].text()).toContain('10,000');
    expect(tips[0].text()).toContain('7,000');
    expect(tips[0].text()).toContain('3,000');
  });
});

describe('#481 时间范围切换', () => {
  it('切到近 30 天：窗口整体前移，仍然两个日期都传', async () => {
    const wrapper = mountSection();
    await flushPromises();
    getTokenUsageMock.mockClear();

    const last30 = wrapper.findAll('.tu-segmented__item').find((button) => button.text() === '近 30 天');
    expect(last30).toBeTruthy();
    await last30!.trigger('click');
    await flushPromises();

    expect(getTokenUsageMock).toHaveBeenCalledTimes(1);
    const [query] = getTokenUsageMock.mock.calls[0];
    expect(query.from).toBe(buildDateRange('last30').from);
    expect(query.to).toBe(buildDateRange('last30').to);
  });

  it('自定义范围非法时不发请求，并给出可读提示', async () => {
    const wrapper = mountSection();
    await flushPromises();
    getTokenUsageMock.mockClear();

    const custom = wrapper.findAll('.tu-segmented__item').find((button) => button.text() === '自定义');
    await custom!.trigger('click');
    await flushPromises();

    const [fromInput, toInput] = wrapper.findAll('input[type="date"]');
    await fromInput.setValue('2026-03-05');
    await toInput.setValue('2026-03-01');
    await flushPromises();

    expect(wrapper.find('.tu-range-error').exists()).toBe(true);
    expect(text(wrapper)).toContain('开始日期不能晚于结束日期');

    // 已处于非法状态：再改动输入（仍然非法）不能发出新请求，也不许留着上一次的结果冒充
    getTokenUsageMock.mockClear();
    await fromInput.setValue('2026-03-02');
    await flushPromises();
    expect(getTokenUsageMock).not.toHaveBeenCalled();
    expect(wrapper.find('.tu-card--primary').exists()).toBe(false);
  });
});

describe('#481 维度切换', () => {
  it('切到「按团队」：主请求改成 team，并按天再取一次趋势，两者共用同一窗口与过滤', async () => {
    const wrapper = mountSection();
    await flushPromises();
    getTokenUsageMock.mockClear();

    await wrapper.findAll('.tu-segmented__item').find((button) => button.text() === '按团队')!.trigger('click');
    await flushPromises();

    expect(callsFor('team')).toHaveLength(1);
    expect(callsFor('day')).toHaveLength(1);
    const teamQuery = callsFor('team')[0][0];
    const dayQuery = callsFor('day')[0][0];
    expect(teamQuery.from).toBe(dayQuery.from);
    expect(teamQuery.to).toBe(dayQuery.to);

    // 排行列表按后端给的 label 展示
    expect(wrapper.findAll('.tu-rank__name').map((node) => node.text())).toEqual(['总部', '体验部']);
    // 排行维度下趋势图仍然在（下钻后要跟着变）
    expect(wrapper.findAll('.token-chart__col')).toHaveLength(3);
    expect(wrapper.find('.tu-mismatch').exists()).toBe(false);
  });

  it('切到「按模型」：给出「只按 agent 当前模型归属」的用户可见说明，并标出回落行数', async () => {
    const wrapper = mountSection();
    await flushPromises();

    await wrapper.findAll('.tu-segmented__item').find((button) => button.text() === '按模型')!.trigger('click');
    await flushPromises();

    expect(callsFor('model')).toHaveLength(1);
    expect(text(wrapper)).toContain('「按模型」只按 Agent 当前配置的模型归属');
    // 每行标注「回落行数 / 该行总行数」：只给回落数看不出比例，也看不出这一行有没有精确行
    expect(wrapper.findAll('.tu-rank__badge').map((node) => node.text())).toEqual([
      '9/9 行按当前模型归属',
      '1/1 行按当前模型归属',
    ]);
    // 整个范围的精确行 / 回落行分别可见（李哥 #480 验收结论：真实库 0 行带 usage.model）
    expect(wrapper.find('.tu-note__stat').text()).toBe('本范围计入 10 行：0 行带精确模型记录，10 行按 Agent 当前模型归属。');
  });

  it('某行同时含精确行与回落行时，比例能区分开（不是把两者混成一个数）', async () => {
    dispatchByGroupBy({
      model: response({
        group_by: 'model',
        items: [{
          key: 'claude-sonnet-4@anthropic',
          label: 'claude-sonnet-4@anthropic',
          // 10 行里 4 行带 usage.model（精确），6 行按 agent 当前模型回落
          prompt_tokens: 6000,
          completion_tokens: 2000,
          total_tokens: 8000,
          count: 10,
          legacy_count: 6,
        }],
      }),
    });

    const wrapper = mountSection();
    await flushPromises();
    await wrapper.findAll('.tu-segmented__item').find((button) => button.text() === '按模型')!.trigger('click');
    await flushPromises();

    expect(wrapper.find('.tu-rank__badge').text()).toBe('6/10 行按当前模型归属');
    expect(wrapper.find('.tu-note__stat').text()).toBe('本范围计入 10 行：4 行带精确模型记录，6 行按 Agent 当前模型归属。');
  });

  it('总计与分项对不上时亮红（对账不是只写在文档里）', async () => {
    dispatchByGroupBy({
      team: response({
        group_by: 'team',
        items: TEAMS,
        // 人为把 total 改坏 1 个 token
        total: { ...totalOf(TEAMS), total_tokens: totalOf(TEAMS).total_tokens + 1 },
      }),
    });

    const wrapper = mountSection();
    await flushPromises();
    await wrapper.findAll('.tu-segmented__item').find((button) => button.text() === '按团队')!.trigger('click');
    await flushPromises();

    const mismatch = wrapper.find('.tu-mismatch');
    expect(mismatch.exists()).toBe(true);
    expect(mismatch.text()).toContain('total_tokens');
  });
});

describe('#481 下钻', () => {
  it('点团队行 → 带上 team_id 下钻到该团队的 agent 排行，趋势图跟着变', async () => {
    const wrapper = mountSection();
    await flushPromises();
    await wrapper.findAll('.tu-segmented__item').find((button) => button.text() === '按团队')!.trigger('click');
    await flushPromises();
    getTokenUsageMock.mockClear();

    const rows = wrapper.findAll('.tu-rank__row');
    expect(rows[0].attributes('title')).toContain('Agent');
    await rows[0].trigger('click');
    await flushPromises();

    const agentQuery = callsFor('agent')[0][0];
    expect(agentQuery.teamId).toBe(2);
    const trendQuery = callsFor('day')[0][0];
    expect(trendQuery.teamId).toBe(2);
    // 过滤条件对用户可见
    expect(text(wrapper)).toContain('团队 #2');
  });

  it('「未知团队」行不可下钻（key 为 null，没有目标 id）', async () => {
    dispatchByGroupBy({
      team: response({
        group_by: 'team',
        items: [{
          key: null,
          label: '未知团队（成员已删除）',
          prompt_tokens: 10,
          completion_tokens: 5,
          total_tokens: 15,
          count: 1,
          legacy_count: 1,
        }],
      }),
    });

    const wrapper = mountSection();
    await flushPromises();
    await wrapper.findAll('.tu-segmented__item').find((button) => button.text() === '按团队')!.trigger('click');
    await flushPromises();

    expect(wrapper.find('.tu-rank__row').attributes('title')).toBeUndefined();
    await wrapper.find('.tu-rank__row').trigger('click');
    await flushPromises();
    expect(callsFor('agent')).toHaveLength(0);
  });

  it('清除过滤：两个过滤条件一起复位并重新取数', async () => {
    const wrapper = mountSection();
    await flushPromises();
    await wrapper.findAll('.tu-segmented__item').find((button) => button.text() === '按团队')!.trigger('click');
    await flushPromises();
    await wrapper.findAll('.tu-rank__row')[0].trigger('click');
    await flushPromises();
    getTokenUsageMock.mockClear();

    await wrapper.find('.tu-chips__clear').trigger('click');
    await flushPromises();

    const [query] = getTokenUsageMock.mock.calls[0];
    expect(query.teamId).toBeNull();
    expect(query.agentId).toBeNull();
    expect(wrapper.find('.tu-chips').exists()).toBe(false);
  });
});

describe('#481 空态与失败态', () => {
  it('区间内没有任何记录：文案说清「没有可统计的用量」并给下一步', async () => {
    dispatchByGroupBy({
      day: response({ group_by: 'day', items: [], rows_scanned: 0 }),
    });

    const wrapper = mountSection();
    await flushPromises();

    expect(wrapper.find('.tu-empty').exists()).toBe(true);
    expect(text(wrapper)).toContain('该时间范围内没有可统计的用量');
    expect(text(wrapper)).toContain('没有找到任何调用记录');
    // 空态不是「全 0 的图」：不渲染柱子
    expect(wrapper.findAll('.token-chart__col')).toHaveLength(0);
  });

  it('有记录但全被跳过：空态给出扫描/跳过条数（不能显示成「没有调用」）', async () => {
    dispatchByGroupBy({
      day: response({
        group_by: 'day',
        items: [],
        skipped: { rows: 40, null_usage: 30, invalid_usage: 6, no_token_fields: 4 },
        rows_scanned: 40,
      }),
    });

    const wrapper = mountSection();
    await flushPromises();

    expect(text(wrapper)).toContain('该时间范围内没有可统计的用量');
    expect(text(wrapper)).toContain('40 条记录');
    expect(text(wrapper)).toContain('40 条没有可用的 Token 用量');
  });

  it('#485 footnote 的「扫描 N 条」必须是 rows_scanned，不是 skipped.rows', async () => {
    // #481 验收实测形态：125 行扫描、75 行计入、50 行跳过 → 旧实现显示「扫描 50 条」，
    // 与同句里的「其中 50 条跳过」+ 合计卡「75 次调用」自相矛盾（50 < 75）。
    const validDays = [dayItem('2026-03-01', 700, 300, 75)];
    dispatchByGroupBy({
      day: response({
        group_by: 'day',
        items: validDays,
        skipped: { rows: 50, null_usage: 20, invalid_usage: 20, no_token_fields: 10 },
        rows_scanned: 125,
      }),
    });

    const wrapper = mountSection();
    await flushPromises();

    const footnote = wrapper.find('.tu-footnote').text();
    expect(footnote).toContain('扫描 125 条记录');
    expect(footnote).not.toContain('扫描 50 条记录');
    expect(footnote).toContain('其中 20 条无用量数据、20 条格式非法、10 条缺少 token 字段');
  });

  it('加载失败给出错误与重试；重试成功后恢复图表', async () => {
    getTokenUsageMock.mockRejectedValueOnce(new Error('网络不通'));
    const wrapper = mountSection();
    await flushPromises();

    expect(wrapper.find('.tu-error').exists()).toBe(true);
    expect(text(wrapper)).toContain('网络不通');

    await wrapper.find('.tu-error__retry').trigger('click');
    await flushPromises();

    expect(wrapper.find('.tu-error').exists()).toBe(false);
    expect(wrapper.findAll('.token-chart__col')).toHaveLength(3);
  });

  it('浏览器层错误（断网抛 Failed to fetch）换成可读文案，不把英文原文丢给用户', async () => {
    getTokenUsageMock.mockRejectedValueOnce(new TypeError('Failed to fetch'));
    const wrapper = mountSection();
    await flushPromises();

    const error = wrapper.find('.tu-error');
    expect(error.exists()).toBe(true);
    expect(error.text()).not.toContain('Failed to fetch');
    expect(error.text()).toContain('用量数据加载失败，请重试。');
  });
});
