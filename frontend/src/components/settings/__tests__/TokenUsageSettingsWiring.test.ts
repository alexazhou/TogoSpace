// #481 接线判据：这几件事都「改起来很容易漏、漏了页面只是安静地少一块」，必须自动钉住。
//   ① 设置页真的挂上了 tokenUsage 段（不是只有组件文件躺在目录里）；
//   ② 左侧导航里有入口，且两个语种都有文案；
//   ③ 组件里引用到的每个 `settings.tokenUsage.*` key 在两个语种里都能解析成字符串
//      （vue-i18n 缺 key 时只会把 key 原样渲染出来，肉眼很容易当成「设计如此」）。
import { describe, expect, it, vi, afterEach, beforeEach } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import i18n from '../../../i18n';
import { SETTINGS_NAV_ITEMS, SETTINGS_ROUTE_SECTIONS, isSettingsRouteSection } from '../sections';
import zhCN from '../../../locales/zh-CN.json';
import en from '../../../locales/en.json';

const apiMocks = vi.hoisted(() => ({
  getAgents: vi.fn(),
  getTokenUsage: vi.fn(),
}));

vi.mock('../../../api', async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>();
  return { ...actual, getAgents: apiMocks.getAgents };
});

vi.mock('../../../api/stats', () => ({
  getTokenUsage: apiMocks.getTokenUsage,
}));

vi.mock('vue-router', async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>();
  return {
    ...actual,
    useRoute: () => ({ params: { teamId: '2', section: 'tokenUsage' }, query: {} }),
    useRouter: () => ({ push: vi.fn().mockResolvedValue(undefined), replace: vi.fn().mockResolvedValue(undefined) }),
  };
});

const SettingsPage = (await import('../../../pages/SettingsPage.vue')).default;
const { useSettingsNavItems } = await import('../settingsNavItems');

/** 与 #480 契约同形状的最小响应（字段齐全，不只写组件用到的子集）。 */
function oneDayResponse() {
  return {
    success: true,
    group_by: 'day' as const,
    from: '2026-03-01',
    to: '2026-03-07',
    filters: { team_id: null, agent_id: null },
    total: { prompt_tokens: 0, completion_tokens: 0, total_tokens: 0, count: 0, legacy_count: 0 },
    items: [{
      key: '2026-03-01',
      label: '2026-03-01',
      prompt_tokens: 700,
      completion_tokens: 300,
      total_tokens: 1000,
      count: 2,
      legacy_count: 0,
    }],
    skipped: { rows: 0, null_usage: 0, invalid_usage: 0, no_token_fields: 0 },
    rows_scanned: 2,
    elapsed_ms: 5,
  };
}

/**
 * 组件的**原始源码**（`?raw`）。用它而不是 `node:fs`：本仓 tsconfig 没有 `@types/node`，
 * `node:url` / `fileURLToPath` 过不了 `vue-tsc`；`import.meta.glob` 由 vite 提供类型。
 */
const componentSources = Object.values(
  import.meta.glob('../tokenUsage/*.vue', { eager: true, query: '?raw', import: 'default' }) as Record<string, string>,
);

const MESSAGES: Record<string, Record<string, unknown>> = { 'zh-CN': zhCN, en };

function resolveKey(locale: string, key: string): unknown {
  return key.split('.').reduce<unknown>((node, segment) => (
    node && typeof node === 'object' ? (node as Record<string, unknown>)[segment] : undefined
  ), MESSAGES[locale]);
}

beforeEach(() => {
  apiMocks.getAgents.mockResolvedValue([]);
  apiMocks.getTokenUsage.mockResolvedValue(oneDayResponse());
});

afterEach(() => {
  i18n.global.locale.value = 'zh-CN';
  vi.clearAllMocks();
});

describe('#481 设置页接线', () => {
  it('tokenUsage 是合法路由段，并出现在导航项里', () => {
    expect(SETTINGS_ROUTE_SECTIONS).toContain('tokenUsage');
    expect(isSettingsRouteSection('tokenUsage')).toBe(true);
    expect(SETTINGS_NAV_ITEMS).toContain('tokenUsage');
  });

  it('路由到 tokenUsage 时，设置页真的渲染出用量统计段', async () => {
    const wrapper = mount(SettingsPage, { global: { plugins: [i18n] } });
    await flushPromises();

    expect(wrapper.find('#tokenUsage').exists()).toBe(true);
    expect(wrapper.text()).toContain('用量统计');
    // 只在「按天」维度渲染的趋势图容器
    expect(wrapper.find('.token-chart').exists()).toBe(true);
    wrapper.unmount();
  });

  it('两个语种下导航入口都有文案，且侧边栏真的渲染出入口', async () => {
    const wrapper = mount(SettingsPage, { global: { plugins: [i18n] } });
    await flushPromises();

    for (const locale of ['zh-CN', 'en']) {
      i18n.global.locale.value = locale as 'zh-CN' | 'en';
      await flushPromises();

      const label = i18n.global.t('settings.nav.tokenUsage') as string;
      const note = i18n.global.t('settings.nav.tokenUsageNote') as string;
      expect(label).not.toContain('settings.');
      expect(note).not.toContain('settings.');
      expect(label.length).toBeGreaterThan(1);
      expect(note.length).toBeGreaterThan(1);

      const navLinks = wrapper.findAll('.nav-link').map((node) => node.text());
      expect(navLinks.some((text) => text.includes(label))).toBe(true);
    }
    wrapper.unmount();
  });
});

describe('#481 i18n key 完整性', () => {
  it('组件里静态引用的每个 settings.tokenUsage.* key 在两个语种里都存在', () => {
    const keys = new Set<string>();
    for (const source of componentSources) {
      for (const match of source.matchAll(/settings\.tokenUsage\.[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)*/g)) {
        keys.add(match[0]);
      }
    }
    // 防「glob/正则失效导致空转绿」：两个组件源码都在，且至少引用 20 个 key
    expect(componentSources.length).toBe(2);
    expect(keys.size).toBeGreaterThan(20);

    const missing: string[] = [];
    for (const locale of ['zh-CN', 'en']) {
      for (const key of keys) {
        const value = resolveKey(locale, key);
        // 正则扫到的是 `settings.tokenUsage.range`（源码里 `range.${item}` 的前缀），
        // 解析成对象即命名空间而非叶子文案 —— 这类拼出来的 key 由下一条用例覆盖。
        if (value !== null && typeof value === 'object') {
          continue;
        }
        if (typeof value !== 'string' || !value.trim()) {
          missing.push(`${locale}:${key}`);
        }
      }
    }
    expect(missing).toEqual([]);
  });

  it('模板里用模板字符串拼出来的 key（range.* / dimension.*）同样齐全', () => {
    const dynamic = [
      ...['today', 'last7', 'last30', 'custom'].map((name) => `settings.tokenUsage.range.${name}`),
      ...['day', 'team', 'agent', 'model'].map((name) => `settings.tokenUsage.dimension.${name}`),
    ];
    const missing: string[] = [];
    for (const locale of ['zh-CN', 'en']) {
      for (const key of dynamic) {
        const value = resolveKey(locale, key);
        if (typeof value !== 'string' || !value.trim()) {
          missing.push(`${locale}:${key}`);
        }
      }
    }
    expect(missing).toEqual([]);
  });
});
