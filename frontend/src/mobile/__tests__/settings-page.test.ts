import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import { createI18n } from 'vue-i18n';
import { ref } from 'vue';
import zhCN from '../../locales/zh-CN.json';
import en from '../../locales/en.json';
import type { TeamSummary } from '../../types';

/**
 * #503 设置页判据（挂真页面，外部依赖全部打桩）。
 *
 * 每条标准一个断言，重点在「改了真的发生了」而不是「按钮画出来了」：
 * - 标准 1：语言 → 调后端 `setLanguage` 成功后才改本地 locale；失败时 locale 不动。
 * - 标准 2：主题 → 落到 `useMobileTheme().setMode`（第三态 'system' 也走同一条路）。
 * - 标准 3：团队 → 落到 `useMobileRuntime().switchTeam`。
 * - 标准 4：退出 → `signOut()` + 整页重载（清运行时单例，避免二次登录实时订阅起不来）。
 * - 标准 5：版本号来自 `getSystemStatus().version`，取不到时显示「未设置」而不是写死值。
 * - 标准 6：每次操作都有可见反馈，失败是可读提示。
 */

const setLanguage = vi.fn();
const getSystemStatus = vi.fn();
const switchTeam = vi.fn();
const signOut = vi.fn();
const setMode = vi.fn();
const getToken = vi.fn();

const teamId = ref<number | null>(1);
const themeMode = ref<'light' | 'dark' | 'system'>('dark');
const authRequired = ref(true);

const teams = ref<TeamSummary[]>([]);

vi.mock('../../api', () => ({
  setLanguage: (...args: unknown[]) => setLanguage(...args),
  getSystemStatus: (...args: unknown[]) => getSystemStatus(...args),
}));

vi.mock('../../authStore', () => ({
  getToken: () => getToken(),
}));

vi.mock('../../teamStore', () => ({
  teams,
}));

vi.mock('../composables/useMobileRuntime', () => ({
  useMobileRuntime: () => ({ teamId, switchTeam }),
}));

vi.mock('../composables/useMobileAuth', () => ({
  useMobileAuth: () => ({ authRequired, signOut }),
}));

vi.mock('../composables/useMobileTheme', () => ({
  useMobileTheme: () => ({ mode: themeMode, setMode }),
}));

const MobileSettingsPage = (await import('../pages/MobileSettingsPage.vue')).default;

function team(id: number, name: string, enabled = true): TeamSummary {
  return {
    id,
    name,
    i18n: {},
    working_directory: `/tmp/team-${id}`,
    config: {},
    max_function_calls: null,
    enabled,
    created_at: '2026-12-06T00:00:00Z',
    updated_at: '2026-12-06T00:00:00Z',
  };
}

/** 用真实 locale 文件挂载：既测页面行为，也顺带验证 `settings.*` 文案键真的落盘了
 *  （缺键时 vue-i18n 会回落成原始 key，断言会失败）。 */
function makeI18n() {
  return createI18n({
    legacy: false,
    locale: 'zh-CN',
    fallbackLocale: 'zh-CN',
    messages: { 'zh-CN': zhCN, en },
  });
}

function mountPage() {
  const i18n = makeI18n();
  const wrapper = mount(MobileSettingsPage, { global: { plugins: [i18n] } });
  return { wrapper, i18n };
}

beforeEach(() => {
  vi.clearAllMocks();
  teamId.value = 1;
  themeMode.value = 'dark';
  authRequired.value = true;
  getToken.mockReturnValue('abcd1234efgh');
  getSystemStatus.mockResolvedValue({ version: '0.6.14' });
  setLanguage.mockResolvedValue({ language: 'en' });
  switchTeam.mockResolvedValue(undefined);
  teams.value = [team(1, 'Alpha'), team(2, 'Beta')];
});

describe('mobile/pages/MobileSettingsPage', () => {
  it('版本号来自后端真实值（标准 5）', async () => {
    const { wrapper } = mountPage();
    await flushPromises();
    expect(getSystemStatus).toHaveBeenCalledTimes(1);
    expect(wrapper.text()).toContain('0.6.14');
  });

  it('后端拿不到版本时显示「未设置」，不写死（标准 5）', async () => {
    getSystemStatus.mockRejectedValue(new Error('boom'));
    const { wrapper } = mountPage();
    await flushPromises();
    expect(wrapper.text()).toContain('未设置');
    expect(wrapper.text()).not.toContain('0.6.14');
  });

  it('语言：先成功后改 locale，并给可见反馈（标准 1 + 6）', async () => {
    const { wrapper, i18n } = mountPage();
    await flushPromises();
    const englishButton = wrapper.findAll('button').find((button) => button.text() === 'English');
    expect(englishButton).toBeTruthy();

    await englishButton?.trigger('click');
    await flushPromises();

    expect(setLanguage).toHaveBeenCalledWith('en');
    expect(i18n.global.locale.value).toBe('en');
    // 提示语在新语言下渲染（locale 已在提示之前切换）：这也是「立即生效」的一部分。
    expect(wrapper.text()).toContain('Language switched to');
  });

  it('语言切换失败时 locale 不变，并给出可读错误（标准 1 + 6）', async () => {
    setLanguage.mockRejectedValue(new Error('unsupported_language'));
    const { wrapper, i18n } = mountPage();
    await flushPromises();
    const englishButton = wrapper.findAll('button').find((button) => button.text() === 'English');

    await englishButton?.trigger('click');
    await flushPromises();

    expect(i18n.global.locale.value).toBe('zh-CN');
    expect(wrapper.text()).toContain('语言切换失败');
    expect(wrapper.text()).toContain('unsupported_language');
  });

  it('主题：三态都落到 setMode，并给反馈（标准 2）', async () => {
    const { wrapper } = mountPage();
    await flushPromises();
    const systemButton = wrapper.findAll('button').find((button) => button.text() === '跟随系统');
    expect(systemButton).toBeTruthy();

    await systemButton?.trigger('click');
    await flushPromises();

    expect(setMode).toHaveBeenCalledWith('system');
    expect(wrapper.text()).toContain('主题已切换');
  });

  it('团队：切换落到 switchTeam 并反馈（标准 3）', async () => {
    const { wrapper } = mountPage();
    await flushPromises();
    const betaRow = wrapper.findAll('button').find((button) => button.text().includes('Beta'));
    expect(betaRow).toBeTruthy();

    await betaRow?.trigger('click');
    await flushPromises();

    expect(switchTeam).toHaveBeenCalledWith(2);
    expect(wrapper.text()).toContain('已切换到团队');
  });

  it('团队切换失败时给可读错误，不静默（标准 6）', async () => {
    switchTeam.mockRejectedValue(new Error('network down'));
    const { wrapper } = mountPage();
    await flushPromises();
    const betaRow = wrapper.findAll('button').find((button) => button.text().includes('Beta'));

    await betaRow?.trigger('click');
    await flushPromises();

    expect(wrapper.text()).toContain('团队切换失败');
    expect(wrapper.text()).toContain('network down');
  });

  it('账号：显示身份与 token 掩码，不泄露完整 token（标准 4）', async () => {
    const { wrapper } = mountPage();
    await flushPromises();
    const text = wrapper.text();
    expect(text).toContain('Token 鉴权 · 已登录');
    expect(text).toContain('abcd');
    expect(text).not.toContain('abcd1234efgh');
  });

  it('退出登录：两步确认后清登录态并整页重载（标准 4）', async () => {
    const reload = vi.fn();
    Object.defineProperty(window, 'location', { value: { reload }, configurable: true });

    const { wrapper } = mountPage();
    await flushPromises();
    const logoutButton = wrapper.findAll('button').find((button) => button.text() === '退出登录');
    expect(logoutButton).toBeTruthy();

    await logoutButton?.trigger('click');
    expect(signOut).not.toHaveBeenCalled();

    const confirmButton = wrapper.findAll('button').find((button) => button.text() === '确认退出');
    await confirmButton?.trigger('click');
    await flushPromises();

    expect(signOut).toHaveBeenCalledTimes(1);
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it('无鉴权实例不列退出入口（不做无效控件）', async () => {
    authRequired.value = false;
    getToken.mockReturnValue(null);
    const { wrapper } = mountPage();
    await flushPromises();
    expect(wrapper.findAll('button').some((button) => button.text().includes('退出登录'))).toBe(false);
    expect(wrapper.text()).toContain('无需鉴权');
  });
});
