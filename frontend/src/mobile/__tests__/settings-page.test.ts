import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import { createI18n } from 'vue-i18n';
import { ref } from 'vue';
import zhCN from '../../locales/zh-CN.json';
import en from '../../locales/en.json';
import type { TeamSummary } from '../../types';

/**
 * #507 设置页判据（挂真页面，外部依赖全部打桩）。
 *
 * 与 #503 的差别：#507 只改「承载形态」，所以断言也换了着力点——
 * 不只看「按钮点得出结果」，还要看**结构**（团队卡片 / 3 个分组标头 / 行式入口 / 二级层）
 * 和**当前值是否同步回行上**，因为那正是这次要对齐参考图的东西。
 *
 * 每条都对应交付标准：
 * - 标准 1：首页结构 = 团队卡片 + 3 分组 + 行式入口（当前值 + 箭头）；版本/模型这类不可点的行**没有箭头**。
 * - 标准 2：主题/语言点行进二级层，选完立即生效、回首页该行当前值同步更新。
 * - 标准 3：团队卡片显示当前团队 + 真实主机 + 真实连接状态；点卡片进团队选择，切换落到 `switchTeam`。
 * - 标准 4：版本行名称 + 真实值、无箭头。
 * - 标准 5：主题快捷按钮按「明→暗→跟随系统→明」循环，图标（aria-label）随当前态变化。
 * - 标准 6：失败有可读提示、不静默；无鉴权实例不列退出入口。
 */

const setLanguage = vi.fn();
const getSystemStatus = vi.fn();
const switchTeam = vi.fn();
const signOut = vi.fn();
const setMode = vi.fn();
const getToken = vi.fn();
const isRealtimeConnected = vi.fn();

const teamId = ref<number | null>(1);
const themeMode = ref<'light' | 'dark' | 'system'>('dark');
const isDark = ref(true);
const authRequired = ref(true);
const connectionState = ref<'connected' | 'connecting' | 'reconnecting' | 'waiting_reconnect' | 'disconnected'>('connected');

const teams = ref<TeamSummary[]>([]);

const updateSystemConfig = vi.fn();
// #512 P2：models 面板用到的四个接口（页面级导航测试要能把面板挂起来）
const getLlmConfig = vi.fn();
const getFrontendConfig = vi.fn();
const getProviderPresets = vi.fn();
const saveLlmConfig = vi.fn();
// #512 P2-2：三方服务与 MCP 面板用到的接口
const getThirdPartyServicesConfig = vi.fn();
const saveThirdPartyServicesConfig = vi.fn();
const listMcpServers = vi.fn();
// #512 P3：角色面板
const getRoleTemplates = vi.fn();
const checkUpdate = vi.fn();
const backupDatabase = vi.fn();
const getTeamPresetExport = vi.fn();

vi.mock('../../api', () => ({
  setLanguage: (...args: unknown[]) => setLanguage(...args),
  getSystemStatus: (...args: unknown[]) => getSystemStatus(...args),
  updateSystemConfig: (...args: unknown[]) => updateSystemConfig(...args),
  checkUpdate: (...args: unknown[]) => checkUpdate(...args),
  backupDatabase: (...args: unknown[]) => backupDatabase(...args),
  getTeamPresetExport: (...args: unknown[]) => getTeamPresetExport(...args),
  getLlmConfig: (...args: unknown[]) => getLlmConfig(...args),
  getFrontendConfig: (...args: unknown[]) => getFrontendConfig(...args),
  getProviderPresets: (...args: unknown[]) => getProviderPresets(...args),
  saveLlmConfig: (...args: unknown[]) => saveLlmConfig(...args),
  getThirdPartyServicesConfig: (...args: unknown[]) => getThirdPartyServicesConfig(...args),
  saveThirdPartyServicesConfig: (...args: unknown[]) => saveThirdPartyServicesConfig(...args),
  listMcpServers: (...args: unknown[]) => listMcpServers(...args),
  getRoleTemplates: (...args: unknown[]) => getRoleTemplates(...args),
}));

vi.mock('../../authStore', () => ({
  getToken: () => getToken(),
}));

vi.mock('../../teamStore', () => ({
  teams,
}));

// #512：主题预设用到的两个后端配置项（PC 侧同样从 appUiState 读/写）
const lightTheme = ref<'light-white' | 'light-blue'>('light-white');
const darkTheme = ref<'dark-blue'>('dark-blue');

const appVersion = ref('0.6.14');
const autoCheckUpdate = ref(true);
const hasUpdate = ref(false);
const latestVersion = ref('');
const releaseUrl = ref('');

vi.mock('../../appUiState', () => ({
  connectionState,
  // #512：面板（advanced）用的这批共享状态
  appVersion,
  lightTheme,
  darkTheme,
  autoCheckUpdate,
  hasUpdate,
  latestVersion,
  releaseUrl,
}));

vi.mock('../../realtime/wsClient', () => ({
  isRealtimeConnected: () => isRealtimeConnected(),
}));

vi.mock('../composables/useMobileRuntime', () => ({
  useMobileRuntime: () => ({ teamId, switchTeam }),
}));

vi.mock('../composables/useMobileAuth', () => ({
  useMobileAuth: () => ({ authRequired, signOut }),
}));

vi.mock('../composables/useMobileTheme', () => ({
  useMobileTheme: () => ({ mode: themeMode, isDark, setMode }),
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

/** 按文字找按钮（行式入口本身就是 button）。 */
function buttonByText(wrapper: ReturnType<typeof mountPage>['wrapper'], text: string) {
  return wrapper.findAll('button').find((button) => button.text().includes(text));
}

beforeEach(() => {
  vi.clearAllMocks();
  teamId.value = 1;
  themeMode.value = 'dark';
  isDark.value = true;
  authRequired.value = true;
  connectionState.value = 'connected';
  // 主题预设是模块级共享状态：每个用例都从默认预设起跑，否则前一条用例的写入会漏到后一条
  lightTheme.value = 'light-white';
  darkTheme.value = 'dark-blue';
  getToken.mockReturnValue('abcd1234efgh');
  getSystemStatus.mockResolvedValue({ version: '0.6.14', initialized: true, default_llm_server: 'gpt-4o' });
  setLanguage.mockResolvedValue({ language: 'en' });
  // 真实 `useMobileTheme().setMode` 会更新 `mode` 这个 ref（从而驱动行上的当前值）。
  // 桩里也照着做，否则「选完回首页、当前值同步」这条测的就不是真链路。
  setMode.mockImplementation((next: 'light' | 'dark' | 'system') => {
    themeMode.value = next;
    isDark.value = next === 'dark';
  });
  switchTeam.mockResolvedValue(undefined);
  // 主题预设：后端把收到的 patch 原样回显（与真实接口同形）
  updateSystemConfig.mockImplementation((patch: Record<string, unknown>) => Promise.resolve(patch));
  isRealtimeConnected.mockReturnValue(true);
  getThirdPartyServicesConfig.mockResolvedValue({
    third_party_services: {
      default_service: { search: 'deepseek' },
      deepseek: { enabled: false, api_key: '' },
      xiaomi_mimo: { enabled: false, api_key: '' },
    },
  });
  listMcpServers.mockResolvedValue([]);
  getRoleTemplates.mockResolvedValue([]);
  teams.value = [team(1, 'Alpha'), team(2, 'Beta')];
});

describe('mobile/pages/MobileSettingsPage · 结构与行式入口（标准 1/4）', () => {
  it('首页 = 团队卡片 + 分组标头 + 行式入口（#512 起分组数随批次增长）', async () => {
    const { wrapper } = mountPage();
    await flushPromises();

    // 顶部团队卡片
    expect(wrapper.find('.mx-set-teamcard').exists()).toBe(true);

    // 分组标头顺序。`团队与协作` 是 #512 新增的第 4 组（PC 里 roles/skills/resources 三项归到这里）；
    // #507 的「3 组」是参考图的视觉归类，分组数会随 PC 分区落位增长，但**层级关系仍按 PC**。
    const titles = wrapper.findAll('.mx-set-section__title').map((node) => node.text());
    expect(titles).toEqual(['外观与通用', 'AI 与模型', '团队与协作', '系统']);

    // 行式入口。**#512 起这里会随批次增长**：每实现一个 PC 设置分区就在首页上一行，
    // 所以这条断言是有意的「全量快照」门禁 —— 多出一行（空壳入口）或少一行都会红。
    // 当前批次（P1 + P2 + P3 全 12 项）：主题 / 语言 / 大模型服务管理 / 三方服务集成 / MCP 服务 /
    //   模型服务（只读状态）/ 团队管理 / 角色管理 / 技能管理 / **资源管理** / 用量统计 /
    //   系统维护 / 高级设置 / 账号 / 软件版本
    const rowLabels = wrapper.findAll('.mx-set-row__label').map((node) => node.text());
    expect(rowLabels).toEqual([
      '主题',
      '语言',
      '大模型服务管理',
      '三方服务集成',
      'MCP 服务',
      '模型服务',
      '团队管理',
      '角色管理',
      '技能管理',
      '资源管理',
      '用量统计',
      '系统维护',
      '高级设置',
      '账号',
      '软件版本',
    ]);
  });

  it('可点的行有箭头，不可点的行（版本 / 模型服务状态）没有箭头', async () => {
    const { wrapper } = mountPage();
    await flushPromises();

    const rows = wrapper.findAll('.mx-set-row');
    const chevronCount = rows.filter((row) => row.find('.mx-set-row__chevron').exists()).length;
    // 可点：主题、语言、大模型服务管理、三方服务集成、MCP 服务、团队管理、角色管理、
    //   技能管理、资源管理、用量统计、系统维护、高级设置、账号；不可点：模型服务（只读状态行）、软件版本
    expect(chevronCount).toBe(13);

    // 反过来也钉一次：**每一行要么是 button + 箭头，要么是 div + 无箭头**，
    // 不存在「长得能点但点了没反应」的第三种形态（#507 口径）。
    for (const row of rows) {
      const hasChevron = row.find('.mx-set-row__chevron').exists();
      const isButton = row.element.tagName === 'BUTTON';
      expect(hasChevron).toBe(isButton);
    }

    const versionRow = rows.find((row) => row.text().includes('软件版本'));
    expect(versionRow?.element.tagName).not.toBe('BUTTON');
    expect(versionRow?.find('.mx-set-row__chevron').exists()).toBe(false);

    // 注意：标签要**精确**匹配。`大模型服务管理` 也含「模型服务」子串，
    // 用 includes 会命中那一行（它是可点的入口），把这条断言测成假绿。
    const modelRow = rows.find((row) => row.find('.mx-set-row__label').text() === '模型服务');
    expect(modelRow).toBeTruthy();
    expect(modelRow?.element.tagName).not.toBe('BUTTON');
    expect(modelRow?.find('.mx-set-row__chevron').exists()).toBe(false);

    // 正向对照：可点的「大模型服务管理」必须是 button 且有箭头
    const modelsEntry = rows.find((row) => row.find('.mx-set-row__label').text() === '大模型服务管理');
    expect(modelsEntry?.element.tagName).toBe('BUTTON');
    expect(modelsEntry?.find('.mx-set-row__chevron').exists()).toBe(true);
  });

  it('版本行的值来自后端真实版本（标准 4）', async () => {
    const { wrapper } = mountPage();
    await flushPromises();
    expect(getSystemStatus).toHaveBeenCalledTimes(1);
    expect(wrapper.text()).toContain('0.6.14');
  });

  it('后端拿不到版本时显示「未设置」，不写死（标准 4）', async () => {
    getSystemStatus.mockRejectedValue(new Error('boom'));
    const { wrapper } = mountPage();
    await flushPromises();
    expect(wrapper.text()).toContain('未设置');
    expect(wrapper.text()).not.toContain('0.6.14');
  });

  it('模型服务行只读且取真实状态：已配置显示后端给的真模型名', async () => {
    const configured = mountPage();
    await flushPromises();
    expect(configured.wrapper.text()).toContain('已配置（gpt-4o）');
  });

  it('未配置时显示后端 `message` 原话，而不是我们写死的「未配置」（PM 硬条件）', async () => {
    getSystemStatus.mockResolvedValue({
      version: '0.6.14',
      initialized: false,
      message: '当前未配置大模型服务',
    });
    const { wrapper } = mountPage();
    await flushPromises();
    // 后端原话出现
    expect(wrapper.text()).toContain('当前未配置大模型服务');
    // 而且不是靠本地 i18n 文案冒充的：把 message 换一句，行上跟着变
    getSystemStatus.mockResolvedValue({
      version: '0.6.14',
      initialized: false,
      message: '后端本次给的另一句话',
    });
    const second = mountPage();
    await flushPromises();
    expect(second.wrapper.text()).toContain('后端本次给的另一句话');
    expect(second.wrapper.text()).not.toContain('当前未配置大模型服务');
  });

  it('后端没给 message 时才回落到本地文案（老后端兜底，不是主路径）', async () => {
    getSystemStatus.mockResolvedValue({ version: '0.6.14', initialized: false });
    const { wrapper } = mountPage();
    await flushPromises();
    expect(wrapper.text()).toContain('未配置');
  });
});

describe('mobile/pages/MobileSettingsPage · 二级选择层（标准 2）', () => {
  it('主题：行上显示当前值 → 点行进二级层 → 选完生效、回首页且当前值同步', async () => {
    const { wrapper } = mountPage();
    await flushPromises();

    // 首页行上的当前值
    const themeRow = wrapper.findAll('.mx-set-row').find((row) => row.text().includes('主题'));
    expect(themeRow?.text()).toContain('深色');

    await themeRow?.trigger('click');
    await flushPromises();

    // 二级层：返回按钮 + 三个选项
    expect(wrapper.find('.mx-back').exists()).toBe(true);
    const optionTexts = wrapper.findAll('.mx-set-option, button').map((node) => node.text());
    expect(optionTexts.some((text) => text.includes('浅色'))).toBe(true);
    expect(optionTexts.some((text) => text.includes('跟随系统'))).toBe(true);

    const lightButton = buttonByText(wrapper, '浅色');
    await lightButton?.trigger('click');
    await flushPromises();

    expect(setMode).toHaveBeenCalledWith('light');
    expect(wrapper.text()).toContain('主题已切换');

    // 回到首页：返回按钮消失，行上当前值同步变成「浅色」（模式 ref 变了，行跟着变）
    expect(wrapper.find('.mx-back').exists()).toBe(false);
    const themeRowAfter = wrapper.findAll('.mx-set-row').find((row) => row.text().includes('主题'));
    expect(themeRowAfter?.text()).toContain('浅色');
  });

  it('语言：进二级层选 English → 调后端成功后才改 locale，并回到首页', async () => {
    const { wrapper, i18n } = mountPage();
    await flushPromises();

    const languageRow = wrapper.findAll('.mx-set-row').find((row) => row.text().includes('语言'));
    await languageRow?.trigger('click');
    await flushPromises();

    const englishButton = buttonByText(wrapper, 'English');
    expect(englishButton).toBeTruthy();
    await englishButton?.trigger('click');
    await flushPromises();

    expect(setLanguage).toHaveBeenCalledWith('en');
    expect(i18n.global.locale.value).toBe('en');
    expect(wrapper.text()).toContain('Language switched to');
    expect(wrapper.find('.mx-back').exists()).toBe(false);
  });

  it('语言切换失败时 locale 不变，并给出可读错误（标准 2 + 6）', async () => {
    setLanguage.mockRejectedValue(new Error('unsupported_language'));
    const { wrapper, i18n } = mountPage();
    await flushPromises();

    const languageRow = wrapper.findAll('.mx-set-row').find((row) => row.text().includes('语言'));
    await languageRow?.trigger('click');
    await flushPromises();

    await buttonByText(wrapper, 'English')?.trigger('click');
    await flushPromises();

    expect(i18n.global.locale.value).toBe('zh-CN');
    expect(wrapper.text()).toContain('语言切换失败');
    expect(wrapper.text()).toContain('unsupported_language');
  });

  it('二级层可以用返回按钮回到首页，且不改任何状态', async () => {
    const { wrapper } = mountPage();
    await flushPromises();

    await wrapper.findAll('.mx-set-row').find((row) => row.text().includes('主题'))?.trigger('click');
    await flushPromises();
    expect(wrapper.find('.mx-back').exists()).toBe(true);

    await wrapper.find('.mx-back').trigger('click');
    await flushPromises();

    expect(wrapper.find('.mx-back').exists()).toBe(false);
    expect(setMode).not.toHaveBeenCalled();
    expect(setLanguage).not.toHaveBeenCalled();
  });
});

describe('mobile/pages/MobileSettingsPage · 主题快捷按钮（标准 5）', () => {
  it('按「明 → 暗 → 跟随系统 → 明」循环，三态都能点到', async () => {
    themeMode.value = 'light';
    const { wrapper } = mountPage();
    await flushPromises();

    const shortcut = () => wrapper.find('.mx-theme-shortcut');
    expect(shortcut().exists()).toBe(true);

    // light → dark
    await shortcut().trigger('click');
    expect(setMode).toHaveBeenLastCalledWith('dark');

    themeMode.value = 'dark';
    await flushPromises();
    // dark → system
    await shortcut().trigger('click');
    expect(setMode).toHaveBeenLastCalledWith('system');

    themeMode.value = 'system';
    await flushPromises();
    // system → light
    await shortcut().trigger('click');
    expect(setMode).toHaveBeenLastCalledWith('light');

    expect(setMode.mock.calls.map((call) => call[0])).toEqual(['dark', 'system', 'light']);
  });

  it('快捷按钮的无障碍标签随当前态变化（图标/文案不写死）', async () => {
    const dark = mountPage();
    await flushPromises();
    expect(dark.wrapper.find('.mx-theme-shortcut').attributes('aria-label')).toContain('深色');

    themeMode.value = 'system';
    const system = mountPage();
    await flushPromises();
    expect(system.wrapper.find('.mx-theme-shortcut').attributes('aria-label')).toContain('跟随系统');
  });

  it('只在首页出现，二级层里不出现', async () => {
    const { wrapper } = mountPage();
    await flushPromises();
    expect(wrapper.find('.mx-theme-shortcut').exists()).toBe(true);

    await wrapper.findAll('.mx-set-row').find((row) => row.text().includes('主题'))?.trigger('click');
    await flushPromises();
    expect(wrapper.find('.mx-theme-shortcut').exists()).toBe(false);
  });
});

describe('mobile/pages/MobileSettingsPage · 团队卡片（标准 3）', () => {
  it('显示当前团队名 + 真实主机 + 已连接状态', async () => {
    const { wrapper } = mountPage();
    await flushPromises();

    const card = wrapper.find('.mx-set-teamcard');
    expect(card.text()).toContain('Alpha');
    // 主机取自 location.host（jsdom 默认 localhost）
    expect(card.text()).toContain(window.location.host);
    expect(card.find('.mx-set-teamcard__status').attributes('data-status')).toBe('connected');
    expect(card.text()).toContain('已连接');
  });

  it('连接状态来自真实信号：没连上就是「连接中」，断开就是「未连接」（不写死 Connected）', async () => {
    isRealtimeConnected.mockReturnValue(false);
    connectionState.value = 'connecting';
    const connecting = mountPage();
    await flushPromises();
    expect(connecting.wrapper.find('.mx-set-teamcard__status').attributes('data-status')).toBe('connecting');
    expect(connecting.wrapper.text()).toContain('连接中');

    connectionState.value = 'disconnected';
    const offline = mountPage();
    await flushPromises();
    expect(offline.wrapper.find('.mx-set-teamcard__status').attributes('data-status')).toBe('offline');
    expect(offline.wrapper.text()).toContain('未连接');
  });

  it('`connectionState` 初值就是 connected 时，也不能因为 socket 没开就报绿点', async () => {
    // appUiState 的默认值是 'connected'，未真正建立连接时 isRealtimeConnected() 为 false
    connectionState.value = 'connected';
    isRealtimeConnected.mockReturnValue(false);
    const { wrapper } = mountPage();
    await flushPromises();
    expect(wrapper.find('.mx-set-teamcard__status').attributes('data-status')).toBe('connecting');
  });

  it('没有团队时不编造团名与状态点', async () => {
    teams.value = [];
    teamId.value = null;
    const { wrapper } = mountPage();
    await flushPromises();
    const card = wrapper.find('.mx-set-teamcard');
    expect(card.text()).toContain('暂无团队');
    expect(card.find('.mx-set-teamcard__status').exists()).toBe(false);
  });

  it('点卡片进团队选择，切换落到 switchTeam 并反馈', async () => {
    const { wrapper } = mountPage();
    await flushPromises();
    await wrapper.find('.mx-set-teamcard').trigger('click');
    await flushPromises();

    const betaRow = buttonByText(wrapper, 'Beta');
    expect(betaRow).toBeTruthy();
    await betaRow?.trigger('click');
    await flushPromises();

    expect(switchTeam).toHaveBeenCalledWith(2);
    expect(wrapper.text()).toContain('已切换到团队');
    expect(wrapper.find('.mx-back').exists()).toBe(false);
  });

  it('团队切换失败时给可读错误，不静默（标准 6）', async () => {
    switchTeam.mockRejectedValue(new Error('network down'));
    const { wrapper } = mountPage();
    await flushPromises();
    await wrapper.find('.mx-set-teamcard').trigger('click');
    await flushPromises();

    await buttonByText(wrapper, 'Beta')?.trigger('click');
    await flushPromises();

    expect(wrapper.text()).toContain('团队切换失败');
    expect(wrapper.text()).toContain('network down');
  });
});

describe('mobile/pages/MobileSettingsPage · 账号（沿用 #503 标准 4）', () => {
  it('账号行显示登录态，二级层显示身份与 token 掩码，不泄露完整 token', async () => {
    const { wrapper } = mountPage();
    await flushPromises();

    const accountRow = wrapper.findAll('.mx-set-row').find((row) => row.text().includes('账号'));
    expect(accountRow?.text()).toContain('已登录');

    await accountRow?.trigger('click');
    await flushPromises();

    const text = wrapper.text();
    expect(text).toContain('Token 鉴权 · 已登录');
    expect(text).toContain('abcd');
    expect(text).not.toContain('abcd1234efgh');
  });

  it('退出登录：两步确认后清登录态并整页重载', async () => {
    const reload = vi.fn();
    Object.defineProperty(window, 'location', { value: { reload, host: 'localhost:8180' }, configurable: true });

    const { wrapper } = mountPage();
    await flushPromises();
    await wrapper.findAll('.mx-set-row').find((row) => row.text().includes('账号'))?.trigger('click');
    await flushPromises();

    const logoutButton = buttonByText(wrapper, '退出登录');
    expect(logoutButton).toBeTruthy();
    await logoutButton?.trigger('click');
    expect(signOut).not.toHaveBeenCalled();

    await buttonByText(wrapper, '确认退出')?.trigger('click');
    await flushPromises();

    expect(signOut).toHaveBeenCalledTimes(1);
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it('无鉴权实例不列退出入口（不做无效控件）', async () => {
    authRequired.value = false;
    getToken.mockReturnValue(null);
    const { wrapper } = mountPage();
    await flushPromises();

    expect(wrapper.text()).toContain('无需鉴权');
    await wrapper.findAll('.mx-set-row').find((row) => row.text().includes('账号'))?.trigger('click');
    await flushPromises();
    expect(wrapper.findAll('button').some((button) => button.text().includes('退出登录'))).toBe(false);
  });
});

describe('mobile/pages/MobileSettingsPage · #512 新增分区入口', () => {
  it('「系统维护」行可点，点进去是二级层且有返回按钮，返回后回到首页', async () => {
    const { wrapper } = mountPage();
    await flushPromises();

    const row = wrapper.findAll('.mx-set-row').find((node) => node.text().includes('系统维护'));
    expect(row).toBeTruthy();
    await row?.trigger('click');
    await flushPromises();

    // 二级层：标题取自 PC 侧 `settings.nav.maintenance`，且出现备份按钮
    expect(wrapper.find('.mx-page__title--detail').text()).toBe('系统维护');
    expect(wrapper.findAll('button').some((b) => b.text().includes('备份数据库'))).toBe(true);
    // 首页那 7 行在二级层里不该同时还在（否则是叠加渲染）
    expect(wrapper.findAll('.mx-set-row__label').length).toBe(0);

    await wrapper.find('.mx-back').trigger('click');
    await flushPromises();
    expect(wrapper.find('.mx-page__title').text()).toBe('系统设置');
  });

  it('「大模型服务管理」行可点，点进去是真实的 models 面板（不是空壳入口）', async () => {
    getLlmConfig.mockResolvedValue({
      llm_providers: [
        { name: 'openai', enable: true, type: 'openai', api_key: 'sk-x', urls: {}, models: [] },
      ],
      default_models: { primary: '', lite: '', vision: '', advanced: '' },
      context_config: {
        context_window_tokens: 131072,
        reserve_output_tokens: 24576,
        compact_trigger_ratio: 0.85,
        compact_summary_max_tokens: 6144,
      },
    });
    getFrontendConfig.mockResolvedValue({
      context_config_defaults: {
        context_window_tokens: 131072,
        reserve_output_tokens: 24576,
        compact_trigger_ratio: 0.85,
        compact_summary_max_tokens: 6144,
      },
    });
    getProviderPresets.mockResolvedValue({ openai: { label: 'OpenAI' } });

    const { wrapper } = mountPage();
    await flushPromises();

    const row = wrapper.findAll('.mx-set-row').find(
      (node) => node.find('.mx-set-row__label').text() === '大模型服务管理',
    );
    expect(row).toBeTruthy();
    await row?.trigger('click');
    await flushPromises();

    expect(wrapper.find('.mx-page__title--detail').text()).toBe('大模型服务管理');
    // 真的把配置拉起来渲染了：服务商名出现
    expect(wrapper.text()).toContain('openai');
    // 加载失败的兜底不该出现
    expect(wrapper.text()).not.toContain(zhCN.settings.models.loadFailed);
    // 没有改动时不该出现保存条「未保存的改动」
    expect(wrapper.text()).not.toContain(zhCN.settings.models.unsavedTitle);
  });

  it('「三方服务集成」与「MCP 服务」行可点，点进去各自面板真的加载起来', async () => {
    for (const [label, title] of [
      ['三方服务集成', '三方服务集成'],
      ['MCP 服务', 'MCP 服务'],
    ] as const) {
      const { wrapper } = mountPage();
      await flushPromises();

      const row = wrapper.findAll('.mx-set-row').find(
        (node) => node.find('.mx-set-row__label').text() === label,
      );
      expect(row).toBeTruthy();
      await row?.trigger('click');
      await flushPromises();

      expect(wrapper.find('.mx-page__title--detail').text()).toBe(title);
      // 首页的行在二级层里不该同时还在（否则是叠加渲染）
      expect(wrapper.findAll('.mx-set-row__label').length).toBe(0);
    }

    // 三方服务真拉到数据（两个服务名来自后端配置的渲染结果，不是写死）
    expect(getThirdPartyServicesConfig).toHaveBeenCalled();
    // MCP 空列表要显示空态而不是白屏
    expect(listMcpServers).toHaveBeenCalled();
  });

  it('quickInit：未初始化时出现「快速初始化」入口并落到模型服务面板；已初始化时不出现', async () => {
    getLlmConfig.mockResolvedValue({
      llm_providers: [],
      default_models: { primary: '', lite: '', vision: '', advanced: '' },
      context_config: {
        context_window_tokens: 131072,
        reserve_output_tokens: 24576,
        compact_trigger_ratio: 0.85,
        compact_summary_max_tokens: 6144,
      },
    });
    getFrontendConfig.mockResolvedValue({
      context_config_defaults: {
        context_window_tokens: 131072,
        reserve_output_tokens: 24576,
        compact_trigger_ratio: 0.85,
        compact_summary_max_tokens: 6144,
      },
    });
    getProviderPresets.mockResolvedValue({});

    // 已初始化（beforeEach 的默认桩）：入口不该出现
    const configured = mountPage();
    await flushPromises();
    expect(configured.wrapper.find('[data-test="quick-init-row"]').exists()).toBe(false);

    // 未初始化：入口出现，且点进去真的到模型服务面板
    getSystemStatus.mockResolvedValue({
      version: '0.6.14',
      initialized: false,
      message: '当前未配置大模型服务',
    });
    const fresh = mountPage();
    await flushPromises();

    const row = fresh.wrapper.find('[data-test="quick-init-row"]');
    expect(row.exists()).toBe(true);
    expect(row.text()).toContain('快速初始化');

    await row.trigger('click');
    await flushPromises();
    // 落到「大模型服务管理」（= PC quickInit 向导要完成的那件事的等价承载）
    expect(fresh.wrapper.find('.mx-page__title--detail').text()).toBe('大模型服务管理');
  });

  it('quickInit 能力等价：入口能走完「新增服务商 + Key + 新增模型 + 设默认模型 + 保存」全链路', async () => {
    // 未初始化 + 空配置起跑（向导要处理的正是这个状态）
    getSystemStatus.mockResolvedValue({
      version: '0.6.14',
      initialized: false,
      message: '当前未配置大模型服务',
    });
    getLlmConfig.mockResolvedValue({
      llm_providers: [],
      default_models: { primary: '', lite: '', vision: '', advanced: '' },
      context_config: {
        context_window_tokens: 131072,
        reserve_output_tokens: 24576,
        compact_trigger_ratio: 0.85,
        compact_summary_max_tokens: 6144,
      },
    });
    getFrontendConfig.mockResolvedValue({
      context_config_defaults: {
        context_window_tokens: 131072,
        reserve_output_tokens: 24576,
        compact_trigger_ratio: 0.85,
        compact_summary_max_tokens: 6144,
      },
    });
    getProviderPresets.mockResolvedValue({ openai: { label: 'OpenAI' } });
    saveLlmConfig.mockResolvedValue(undefined);

    const { wrapper } = mountPage();
    await flushPromises();

    // ① 入口 → 模型面板
    await wrapper.get('[data-test="quick-init-row"]').trigger('click');
    await flushPromises();

    // ② 新增服务商（名称 + API Key）
    await wrapper.get('[data-test="add-provider"]').trigger('click');
    await flushPromises();
    await wrapper.get('[data-test="provider-name"]').setValue('openai');
    await wrapper.get('[data-test="provider-key"]').setValue('sk-live');
    await wrapper.get('[data-test="provider-save"]').trigger('click');
    await flushPromises();

    // ③ 进服务商详情 → 新增模型
    await wrapper.get('[data-test="provider-open-0"]').trigger('click');
    await flushPromises();
    await wrapper.get('[data-test="add-model"]').trigger('click');
    await flushPromises();
    await wrapper.get('[data-test="model-name"]').setValue('gpt-4o-mini');
    await wrapper.get('[data-test="model-save"]').trigger('click');
    await flushPromises();

    // ④ 点顶部返回箭头回模型面板根视图，设默认模型槽位
    await wrapper.get('.mx-back').trigger('click');
    await flushPromises();
    await wrapper.get('[data-test="slot-primary"]').trigger('click');
    await flushPromises();
    await wrapper.get('[data-test="slot-option-gpt-4o-mini@openai"]').trigger('click');
    await flushPromises();

    // ⑤ 保存（走的是与设置面板同一份 saveLlmConfig）
    await wrapper.get('[data-test="save-button"]').trigger('click');
    await wrapper.get('[data-test="save-confirm"]').trigger('click');
    await flushPromises();

    expect(saveLlmConfig).toHaveBeenCalledTimes(1);
    const sent = saveLlmConfig.mock.calls[0][0] as {
      llm_providers: { name: string; api_key: string; models: { name: string }[] }[];
      default_models: { primary: string };
      context_config: Record<string, unknown>;
    };
    // 三样都进去了：服务商（含 Key）、模型、默认模型槽位
    expect(sent.llm_providers).toHaveLength(1);
    expect(sent.llm_providers[0].name).toBe('openai');
    expect(sent.llm_providers[0].api_key).toBe('sk-live');
    expect(sent.llm_providers[0].models.map((m) => m.name)).toEqual(['gpt-4o-mini']);
    expect(sent.default_models.primary).toBe('gpt-4o-mini@openai');
    // 上下文配置也在（整份提交语义）
    expect(sent.context_config.compact_trigger_ratio).toBe(0.85);
  });

  it('「高级设置」行可点，点进去能看到自动检查更新开关与版本行', async () => {
    const { wrapper } = mountPage();
    await flushPromises();

    const row = wrapper.findAll('.mx-set-row').find((node) => node.text().includes('高级设置'));
    await row?.trigger('click');
    await flushPromises();

    expect(wrapper.find('.mx-page__title--detail').text()).toBe('高级设置');
    expect(wrapper.find('[role="switch"]').exists()).toBe(true);
    expect(wrapper.text()).toContain('v0.6.14');
  });
});

describe('mobile/pages/MobileSettingsPage · #512 主题预设（对齐 PC appearance）', () => {
  async function openThemePanel() {
    const { wrapper } = mountPage();
    await flushPromises();
    const row = wrapper.findAll('.mx-set-row').find((node) => node.text().includes('主题'));
    await row?.trigger('click');
    await flushPromises();
    return wrapper;
  }

  it('主题面板里同时出现浅色与深色两组预设，且组内数量与 PC 一致（2 / 1）', async () => {
    const wrapper = await openThemePanel();
    const pickers = wrapper.findAll('.mx-preset-list');
    expect(pickers.length).toBe(2);
    expect(pickers[0]!.findAll('.mx-preset').length).toBe(2); // light-white / light-blue
    expect(pickers[1]!.findAll('.mx-preset').length).toBe(1); // dark-blue
  });

  it('点浅色预设 → 调 updateSystemConfig({light_theme})，并把后端返回值写回共享状态', async () => {
    const wrapper = await openThemePanel();

    const lightBlue = wrapper.findAll('.mx-preset').find((b) => b.text().includes('晴空淡蓝'));
    expect(lightBlue).toBeTruthy();
    await lightBlue!.trigger('click');
    await flushPromises();

    expect(updateSystemConfig).toHaveBeenCalledWith({ light_theme: 'light-blue' });
    expect(lightTheme.value).toBe('light-blue');
  });

  it('深色模式下点浅色预设 → 连模式一起切到浅色（与 PC 语义一致）', async () => {
    themeMode.value = 'dark';
    const wrapper = await openThemePanel();

    const lightBlue = wrapper.findAll('.mx-preset').find((b) => b.text().includes('晴空淡蓝'));
    await lightBlue!.trigger('click');
    await flushPromises();

    expect(setMode).toHaveBeenCalledWith('light');
  });

  it('跟随系统模式下点深色预设 → **只写预设、不切模式**（不违背用户选的「跟随系统」）', async () => {
    themeMode.value = 'system';
    const wrapper = await openThemePanel();

    const darkPreset = wrapper.findAll('.mx-preset').find((b) => b.text().includes('深海夜蓝'));
    await darkPreset!.trigger('click');
    await flushPromises();

    // dark-blue 已是当前深色预设 ⇒ 无需写后端；关键是模式没被动
    expect(setMode).not.toHaveBeenCalled();
    expect(themeMode.value).toBe('system');
  });

  it('写后端失败时：预设值不被改，给出可读错误（不做假成功）', async () => {
    updateSystemConfig.mockRejectedValueOnce(new Error('403'));
    const wrapper = await openThemePanel();

    const lightBlue = wrapper.findAll('.mx-preset').find((b) => b.text().includes('晴空淡蓝'));
    await lightBlue!.trigger('click');
    await flushPromises();

    expect(lightTheme.value).toBe('light-white');
    expect(wrapper.find('.mx-set-toast').text()).toContain('403');
  });
});
