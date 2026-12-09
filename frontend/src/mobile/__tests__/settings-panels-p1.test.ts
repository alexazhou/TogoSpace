import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import { createI18n } from 'vue-i18n';
import { ref } from 'vue';
import zhCN from '../../locales/zh-CN.json';
import en from '../../locales/en.json';
import type { TeamSummary } from '../../types';

/**
 * #512 P1：两个新设置面板（「高级」「数据维护」）的判据。
 *
 * 每条都对准「PC 上真能改/真能触发的那件事」，而不是只测渲染：
 * - 高级：开关必须落到 `updateSystemConfig({auto_check_update})`，**失败时本地值不回滚**
 *   （否则是「界面成功、刷新回退」的假成功）；检查更新要能出「有新版本 + 下载入口」。
 * - 维护：备份必须走二次确认（不点确认不调 API）；导出必须同时调 `getTeamPresetExport`
 *   与 `saveTextFile`（只调前者等于「下载了个寂寞」，只调后者等于导出空文件）。
 */

const updateSystemConfig = vi.fn();
const checkUpdate = vi.fn();
const backupDatabase = vi.fn();
const getTeamPresetExport = vi.fn();
const saveTextFile = vi.fn();

const appVersion = ref('0.6.14');
const autoCheckUpdate = ref(true);
const hasUpdate = ref(false);
const latestVersion = ref('');
const releaseUrl = ref('');

const teams = ref<TeamSummary[]>([]);

vi.mock('../../api', () => ({
  updateSystemConfig: (...args: unknown[]) => updateSystemConfig(...args),
  checkUpdate: (...args: unknown[]) => checkUpdate(...args),
  backupDatabase: (...args: unknown[]) => backupDatabase(...args),
  getTeamPresetExport: (...args: unknown[]) => getTeamPresetExport(...args),
}));

vi.mock('../../appUiState', () => ({
  appVersion,
  autoCheckUpdate,
  hasUpdate,
  latestVersion,
  releaseUrl,
}));

vi.mock('../../teamStore', () => ({
  teams,
}));

vi.mock('../../utils/platform', () => ({
  saveTextFile: (...args: unknown[]) => saveTextFile(...args),
}));

const AdvancedPanel = (await import('../components/settings/panels/AdvancedPanel.vue')).default;
const MaintenancePanel = (await import('../components/settings/panels/MaintenancePanel.vue')).default;

function makeI18n() {
  return createI18n({
    legacy: false,
    locale: 'zh-CN',
    fallbackLocale: 'zh-CN',
    messages: { 'zh-CN': zhCN, en },
  });
}

function mountPanel(component: unknown) {
  return mount(component as never, { global: { plugins: [makeI18n()] } });
}

function team(id: number, name: string): TeamSummary {
  return {
    id,
    name,
    i18n: {},
    working_directory: `/tmp/team-${id}`,
    config: {},
    max_function_calls: null,
    enabled: true,
    created_at: '2026-12-09T00:00:00Z',
    updated_at: '2026-12-09T00:00:00Z',
  };
}

/** 取组件最后一次 `notify` 事件的 (message, tone)。 */
function lastNotify(wrapper: ReturnType<typeof mountPanel>): [string, string | undefined] {
  const events = wrapper.emitted('notify') as unknown[][] | undefined;
  expect(events?.length, '没有 emit notify').toBeTruthy();
  const last = events![events!.length - 1]!;
  return [String(last[0]), last[1] as string | undefined];
}

beforeEach(() => {
  vi.clearAllMocks();
  appVersion.value = '0.6.14';
  autoCheckUpdate.value = true;
  hasUpdate.value = false;
  latestVersion.value = '';
  releaseUrl.value = '';
  teams.value = [team(1, 'Alpha'), team(2, 'Beta')];
  updateSystemConfig.mockResolvedValue({ auto_check_update: false });
  checkUpdate.mockResolvedValue({ has_update: false, latest_version: '', release_url: '' });
  backupDatabase.mockResolvedValue({ backup_file_name: 'data-20261209.db' });
  getTeamPresetExport.mockResolvedValue({ name: 'Alpha', departments: [] });
  saveTextFile.mockResolvedValue('Alpha.json');
});

describe('#512 设置面板 · 高级', () => {
  it('自动检查更新：点开关 → 调 updateSystemConfig 且本地值随后端返回同步', async () => {
    const wrapper = mountPanel(AdvancedPanel);
    await flushPromises();

    const toggle = wrapper.find('[role="switch"]');
    expect(toggle.attributes('aria-checked')).toBe('true');

    await toggle.trigger('click');
    await flushPromises();

    expect(updateSystemConfig).toHaveBeenCalledTimes(1);
    expect(updateSystemConfig).toHaveBeenCalledWith({ auto_check_update: false });
    // 后端返回 auto_check_update:false → 共享状态被写回 false
    expect(autoCheckUpdate.value).toBe(false);
    expect(lastNotify(wrapper)[1]).toBeUndefined(); // 成功走默认 success 语义
  });

  it('自动检查更新：后端失败时**不改本地值**，并给出可读错误（不做假成功）', async () => {
    updateSystemConfig.mockRejectedValueOnce(new Error('boom'));
    const wrapper = mountPanel(AdvancedPanel);
    await flushPromises();

    await wrapper.find('[role="switch"]').trigger('click');
    await flushPromises();

    expect(autoCheckUpdate.value).toBe(true);
    const [message, tone] = lastNotify(wrapper);
    expect(tone).toBe('error');
    expect(message).toContain('boom');
  });

  it('立即检查：检出有新版本 → 显示版本号 + 出现下载按钮；下载走 window.open', async () => {
    const openSpy = vi.fn();
    const originalOpen = window.open;
    Object.defineProperty(window, 'open', { value: openSpy, writable: true });

    checkUpdate.mockResolvedValueOnce({
      has_update: true,
      latest_version: '0.7.1',
      release_url: 'https://example.com/release',
    });
    const wrapper = mountPanel(AdvancedPanel);
    await flushPromises();

    const checkBtn = wrapper.findAll('button').find((b) => b.text().includes('立即检查'));
    await checkBtn?.trigger('click');
    await flushPromises();

    expect(checkUpdate).toHaveBeenCalledWith(true);
    expect(wrapper.text()).toContain('发现新版本');
    expect(wrapper.text()).toContain('0.7.1');

    const download = wrapper.findAll('button').find((b) => b.text().includes('前往下载'));
    expect(download).toBeTruthy();
    await download?.trigger('click');
    expect(openSpy).toHaveBeenCalledWith('https://example.com/release', '_blank', 'noopener,noreferrer');

    Object.defineProperty(window, 'open', { value: originalOpen, writable: true });
  });

  it('立即检查失败：给可读错误，不把「已是最新」当成结果', async () => {
    checkUpdate.mockRejectedValueOnce(new Error('network down'));
    const wrapper = mountPanel(AdvancedPanel);
    await flushPromises();

    await wrapper.findAll('button').find((b) => b.text().includes('立即检查'))?.trigger('click');
    await flushPromises();

    const [message, tone] = lastNotify(wrapper);
    expect(tone).toBe('error');
    expect(message).toContain('network down');
    expect(wrapper.text()).not.toContain('已是最新版本');
  });

  it('版本行只读（无箭头、不是 button）', async () => {
    const wrapper = mountPanel(AdvancedPanel);
    await flushPromises();
    const row = wrapper.findAll('.mx-set-row').find((r) => r.text().includes('当前版本'));
    expect(row?.element.tagName).not.toBe('BUTTON');
    expect(row?.find('.mx-set-row__chevron').exists()).toBe(false);
    expect(wrapper.text()).toContain('v0.6.14');
  });
});

describe('#512 设置面板 · 数据维护', () => {
  it('备份：先二次确认，**没点确认不调接口**', async () => {
    const wrapper = mountPanel(MaintenancePanel);
    await flushPromises();

    await wrapper.findAll('button').find((b) => b.text().includes('备份数据库'))?.trigger('click');
    await flushPromises();

    expect(backupDatabase).not.toHaveBeenCalled();
    expect(wrapper.text()).toContain('确认立即备份当前运行中的数据库文件');
    expect(wrapper.findAll('button').some((b) => b.text().includes('开始备份'))).toBe(true);
  });

  it('备份：确认后调 backupDatabase，并回报备份文件名', async () => {
    const wrapper = mountPanel(MaintenancePanel);
    await flushPromises();

    await wrapper.findAll('button').find((b) => b.text().includes('备份数据库'))?.trigger('click');
    await flushPromises();
    await wrapper.findAll('button').find((b) => b.text().includes('开始备份'))?.trigger('click');
    await flushPromises();

    expect(backupDatabase).toHaveBeenCalledTimes(1);
    const [message] = lastNotify(wrapper);
    expect(message).toContain('data-20261209.db');
  });

  it('备份失败：给错误提示，不静默', async () => {
    backupDatabase.mockRejectedValueOnce(new Error('disk full'));
    const wrapper = mountPanel(MaintenancePanel);
    await flushPromises();

    await wrapper.findAll('button').find((b) => b.text().includes('备份数据库'))?.trigger('click');
    await flushPromises();
    await wrapper.findAll('button').find((b) => b.text().includes('开始备份'))?.trigger('click');
    await flushPromises();

    const [message, tone] = lastNotify(wrapper);
    expect(tone).toBe('error');
    expect(message).toContain('disk full');
  });

  it('导出团队结构：选中的团队传给 getTeamPresetExport，内容经 saveTextFile 落地', async () => {
    const wrapper = mountPanel(MaintenancePanel);
    await flushPromises();

    const pickerBtn = wrapper.find('.mx-kv-row--link');
    expect(pickerBtn.exists()).toBe(true);
    expect(pickerBtn.text()).toContain('Alpha');
    await pickerBtn.trigger('click');
    const options = wrapper.findAll('.mx-maint-pick-row');
    expect(options.map((o) => o.text().trim())).toEqual(['Alpha✓', 'Beta']);
    await options[1].trigger('click');

    await wrapper.findAll('button').find((b) => b.text().includes('导出 JSON'))?.trigger('click');
    await flushPromises();

    expect(getTeamPresetExport).toHaveBeenCalledWith(2);
    expect(saveTextFile).toHaveBeenCalledTimes(1);
    const [fileName, content] = saveTextFile.mock.calls[0] as [string, string];
    // 文件名来自 preset.name（不是下拉里手输的名字），且是合法 JSON
    expect(fileName).toBe('Alpha.json');
    expect(() => JSON.parse(content)).not.toThrow();
  });

  it('没有任何团队时：导出按钮禁用（不做点了没反应的按钮）', async () => {
    teams.value = [];
    const wrapper = mountPanel(MaintenancePanel);
    await flushPromises();

    const exportBtn = wrapper.findAll('button').find((b) => b.text().includes('导出 JSON'));
    expect(exportBtn?.attributes('disabled')).toBeDefined();
    expect(wrapper.find('.mx-kv-row--link').attributes('disabled')).toBeDefined();
  });

  it('导出失败：给可读错误，不静默', async () => {
    getTeamPresetExport.mockRejectedValueOnce(new Error('404'));
    const wrapper = mountPanel(MaintenancePanel);
    await flushPromises();

    await wrapper.findAll('button').find((b) => b.text().includes('导出 JSON'))?.trigger('click');
    await flushPromises();

    const [message, tone] = lastNotify(wrapper);
    expect(tone).toBe('error');
    expect(message).toContain('404');
  });
});
