import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import { createI18n } from 'vue-i18n';
import zhCN from '../../locales/zh-CN.json';
import en from '../../locales/en.json';
import type { ThirdPartyServicesConfigPayload } from '../../types';

/**
 * #512 P2-2：「三方服务」面板（对齐 PC `ThirdPartyServicesSection.vue`）。
 *
 * 这一屏有两套保存节奏，混了就是缺陷：
 * - **启用开关 = 二次确认后立即保存**（列表页与详情页都一样）；
 * - **API Key 与默认服务下拉 = 改本地，等「保存配置」**。
 * 所以判据里既断言「开关动完直接发请求」，也断言「改 Key 时**不发**请求、直到点保存」。
 *
 * 另外两条边界：
 * - 没有 API Key 就开服务 → 必须报错并把用户送到详情页（PC 行为），不能静默失败；
 * - 保存提交的是整份 `third_party_services`（默认服务 + 两个服务），不是只有当前这一个。
 */

const getThirdPartyServicesConfig = vi.fn();
const saveThirdPartyServicesConfig = vi.fn();
const testDeepSeekSearchService = vi.fn();
const testXiaomiMimoSearchService = vi.fn();

vi.mock('../../api', () => ({
  getThirdPartyServicesConfig: (...args: unknown[]) => getThirdPartyServicesConfig(...args),
  saveThirdPartyServicesConfig: (...args: unknown[]) => saveThirdPartyServicesConfig(...args),
  testDeepSeekSearchService: (...args: unknown[]) => testDeepSeekSearchService(...args),
  testXiaomiMimoSearchService: (...args: unknown[]) => testXiaomiMimoSearchService(...args),
}));

const ThirdPartyPanel = (await import('../components/settings/panels/ThirdPartyPanel.vue')).default;

function makeI18n() {
  return createI18n({
    legacy: false,
    locale: 'zh-CN',
    fallbackLocale: 'zh-CN',
    messages: { 'zh-CN': zhCN, en },
  });
}

function mountPanel() {
  return mount(ThirdPartyPanel, { global: { plugins: [makeI18n()] } });
}

function config(overrides: Partial<{ deepseek: { enabled: boolean; api_key: string }; mimo: { enabled: boolean; api_key: string }; search: 'deepseek' | 'xiaomi_mimo' }> = {}): ThirdPartyServicesConfigPayload {
  return {
    third_party_services: {
      default_service: { search: overrides.search ?? 'deepseek' },
      deepseek: overrides.deepseek ?? { enabled: false, api_key: '' },
      xiaomi_mimo: overrides.mimo ?? { enabled: false, api_key: '' },
    },
  };
}

function savedPayload(): ThirdPartyServicesConfigPayload {
  expect(saveThirdPartyServicesConfig).toHaveBeenCalledTimes(1);
  return saveThirdPartyServicesConfig.mock.calls[0][0] as ThirdPartyServicesConfigPayload;
}

beforeEach(() => {
  vi.clearAllMocks();
  getThirdPartyServicesConfig.mockResolvedValue(config());
  saveThirdPartyServicesConfig.mockResolvedValue(undefined);
  testDeepSeekSearchService.mockResolvedValue({ success: true, service: 'deepseek', content: '晴', duration_ms: 42 });
  testXiaomiMimoSearchService.mockResolvedValue({ success: true, service: 'xiaomi_mimo', content: '多云' });
});

describe('#512 设置面板 · 三方服务（列表与保存节奏）', () => {
  it('列表渲染两个服务与默认搜索服务下拉', async () => {
    const wrapper = mountPanel();
    await flushPromises();

    expect(wrapper.text()).toContain(zhCN.settings.thirdParty.deepseekTitle);
    expect(wrapper.text()).toContain(zhCN.settings.thirdParty.mimoTitle);
    expect(wrapper.get('[data-test="default-service"]').text()).toContain(zhCN.settings.thirdParty.deepseekTitle);
  });

  it('没有 API Key 就点开启 → 报错 + 进详情页，且不发保存请求', async () => {
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.get('[data-test="configure-deepseek"]').trigger('click');
    await flushPromises();
    await wrapper.get('[data-test="detail-enable-toggle"]').trigger('click');
    await flushPromises();

    expect(saveThirdPartyServicesConfig).not.toHaveBeenCalled();
    // 已经进到详情页（API Key 输入框出现）
    expect(wrapper.find('[data-test="api-key-input"]').exists()).toBe(true);
    // 错误提示往外抛（页面用 toast 显示）
    const events = wrapper.emitted('notify') ?? [];
    expect(events.some((args) => String(args[1] ?? '') === 'error')).toBe(true);
  });

  it('有 API Key 时开启：二次确认后**立即**保存，payload 是整份配置', async () => {
    getThirdPartyServicesConfig.mockResolvedValue(config({ deepseek: { enabled: false, api_key: 'sk-x' } }));
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.get('[data-test="configure-deepseek"]').trigger('click');
    await flushPromises();
    await wrapper.get('[data-test="detail-enable-toggle"]').trigger('click');
    // 还没确认：不发请求
    expect(saveThirdPartyServicesConfig).not.toHaveBeenCalled();
    await wrapper.get('[data-test="toggle-confirm"]').trigger('click');
    await flushPromises();

    const sent = savedPayload();
    expect(sent.third_party_services.deepseek.enabled).toBe(true);
    expect(sent.third_party_services.deepseek.api_key).toBe('sk-x');
    // 整份：另一个服务和默认服务也在
    expect(sent.third_party_services.xiaomi_mimo).toEqual({ enabled: false, api_key: '' });
    expect(sent.third_party_services.default_service).toEqual({ search: 'deepseek' });
  });

  it('改默认服务下拉 → 只脏不落库；点保存才提交，且新默认值进去了', async () => {
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.get('[data-test="default-service"]').trigger('click');
    await flushPromises();
    await wrapper.get('[data-test="default-service-option-xiaomi_mimo"]').trigger('click');
    await flushPromises();
    expect(saveThirdPartyServicesConfig).not.toHaveBeenCalled();

    await wrapper.get('[data-test="save-button"]').trigger('click');
    await wrapper.get('[data-test="save-confirm"]').trigger('click');
    await flushPromises();

    expect(savedPayload().third_party_services.default_service).toEqual({ search: 'xiaomi_mimo' });
  });

  it('详情页改 API Key → 脏；保存后提交带新 key；重置修改能退回', async () => {
    getThirdPartyServicesConfig.mockResolvedValue(config({ deepseek: { enabled: false, api_key: 'old-key' } }));
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.get('[data-test="configure-deepseek"]').trigger('click');
    await flushPromises();

    const input = wrapper.get('[data-test="api-key-input"]');
    await input.setValue('new-key');
    // 改 Key 不落库
    expect(saveThirdPartyServicesConfig).not.toHaveBeenCalled();

    await wrapper.get('[data-test="save-button"]').trigger('click');
    await wrapper.get('[data-test="save-confirm"]').trigger('click');
    await flushPromises();
    expect(savedPayload().third_party_services.deepseek.api_key).toBe('new-key');

    // 再改一次然后重置
    await input.setValue('another-key');
    await wrapper.get('[data-test="reset-changes"]').trigger('click');
    await flushPromises();
    const after = wrapper.get('[data-test="api-key-input"]').element as HTMLInputElement;
    expect(after.value).toBe('new-key');
  });

  it('详情页的启用开关同样立即保存（与 Key 的脏语义不同）', async () => {
    getThirdPartyServicesConfig.mockResolvedValue(config({ deepseek: { enabled: false, api_key: 'sk-x' } }));
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.get('[data-test="configure-deepseek"]').trigger('click');
    await flushPromises();

    await wrapper.get('[data-test="detail-enable-toggle"]').trigger('click');
    await wrapper.get('[data-test="toggle-confirm"]').trigger('click');
    await flushPromises();

    expect(savedPayload().third_party_services.deepseek.enabled).toBe(true);
  });
});

describe('#512 设置面板 · 三方服务（能力测试）', () => {
  async function openDetail(service: 'deepseek' | 'xiaomi_mimo', wrapper: ReturnType<typeof mountPanel>) {
    await wrapper.get(`[data-test="configure-${service}"]`).trigger('click');
    await flushPromises();
  }

  it('按服务分派到各自的测试接口，结果内联显示（成功带耗时与内容）', async () => {
    const wrapper = mountPanel();
    await flushPromises();
    await openDetail('deepseek', wrapper);

    // 默认 Query 已预填（PC 同：今天 YYYY-MM-DD 天气怎么样）
    const query = wrapper.get('[data-test="test-query"]').element as HTMLInputElement;
    expect(query.value).toContain('今天');

    await wrapper.get('[data-test="test-run"]').trigger('click');
    await flushPromises();

    expect(testDeepSeekSearchService).toHaveBeenCalledTimes(1);
    expect(testXiaomiMimoSearchService).not.toHaveBeenCalled();
    expect(wrapper.get('[data-test="test-result"]').text()).toContain(zhCN.settings.thirdParty.testSuccess);
    expect(wrapper.get('[data-test="test-result"]').text()).toContain('42 ms');
    expect(wrapper.get('[data-test="test-result"]').text()).toContain('晴');
  });

  it('另一个服务走另一个接口；失败时显示失败文案与后端错误原文', async () => {
    testXiaomiMimoSearchService.mockResolvedValue({
      success: false,
      service: 'xiaomi_mimo',
      error_message: '额度不足',
    });
    const wrapper = mountPanel();
    await flushPromises();
    await openDetail('xiaomi_mimo', wrapper);

    await wrapper.get('[data-test="test-run"]').trigger('click');
    await flushPromises();

    expect(testXiaomiMimoSearchService).toHaveBeenCalledTimes(1);
    expect(testDeepSeekSearchService).not.toHaveBeenCalled();
    const text = wrapper.get('[data-test="test-result"]').text();
    expect(text).toContain(zhCN.settings.thirdParty.testFailed);
    expect(text).toContain('额度不足');
  });

  it('Query 为空时不发请求（不做「点了没反应还静默成功」）', async () => {
    const wrapper = mountPanel();
    await flushPromises();
    await openDetail('deepseek', wrapper);

    await wrapper.get('[data-test="test-query"]').setValue('   ');
    await wrapper.get('[data-test="test-run"]').trigger('click');
    await flushPromises();

    expect(testDeepSeekSearchService).not.toHaveBeenCalled();
  });
});
