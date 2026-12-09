import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import { createI18n } from 'vue-i18n';
import zhCN from '../../locales/zh-CN.json';
import en from '../../locales/en.json';
import type { LlmConfigPayload, LlmModelConfig, LlmProviderConfig } from '../../types';

/**
 * #512 P2：「模型服务」面板（对齐 PC `ModelsSettingsSection.vue` + 三个对话框）。
 *
 * 这一屏的**核心风险不是「显示得对不对」，而是「提交得对不对」**：PC 用的是
 * 「整份 `saveLlmConfig(config)` 一次提交」，而不是按项 patch。任何把改动做成
 * 「只提交被改的那块」的实现都会静默丢掉其它块的编辑。所以本文件的判据都压在数据面上：
 *
 * 1. 三类编辑（默认模型槽位 / 上下文配置 / 服务商）**任意一处**改动后保存，payload 必须
 *    三块齐全 —— 只断言「被改的那个值进去了」抓不到「其它块被覆盖成空」的缺陷；
 * 2. 编辑器**不暴露**的字段（`enabled` / `temperature` / `thinking_default`）在保存后必须
 *    原样还在（正向 + 反向：断言它们没被 `undefined` 抹掉）；
 * 3. 增删服务商/模型**只改本地**，不落库；「放弃改动」要能退回加载时的状态；
 * 4. `context_config` 缺失时补默认值**且不算脏**（一进页面就「未保存」是典型缺陷）；
 * 5. 默认模型槽位指向的服务商被禁用/删除后，**不擅自清空**用户的选择，只标注。
 */

const getLlmConfig = vi.fn();
const saveLlmConfig = vi.fn();
const getFrontendConfig = vi.fn();
const getProviderPresets = vi.fn();
const testLlmProvider = vi.fn();

vi.mock('../../api', () => ({
  getLlmConfig: (...args: unknown[]) => getLlmConfig(...args),
  saveLlmConfig: (...args: unknown[]) => saveLlmConfig(...args),
  getFrontendConfig: (...args: unknown[]) => getFrontendConfig(...args),
  getProviderPresets: (...args: unknown[]) => getProviderPresets(...args),
  testLlmProvider: (...args: unknown[]) => testLlmProvider(...args),
}));

const ModelsPanel = (await import('../components/settings/panels/ModelsPanel.vue')).default;

const DEFAULTS = {
  context_window_tokens: 131072,
  reserve_output_tokens: 24576,
  compact_trigger_ratio: 0.85,
  compact_summary_max_tokens: 6144,
};

function makeI18n() {
  return createI18n({
    legacy: false,
    locale: 'zh-CN',
    fallbackLocale: 'zh-CN',
    messages: { 'zh-CN': zhCN, en },
  });
}

function mountPanel() {
  return mount(ModelsPanel, { global: { plugins: [makeI18n()] } });
}

function model(overrides: Partial<LlmModelConfig> = {}): LlmModelConfig {
  return {
    name: 'gpt-4o-mini',
    protocol: 'openai',
    input: ['text'],
    context_config: {
      context_window_tokens: null,
      reserve_output_tokens: null,
      compact_trigger_ratio: null,
      compact_summary_max_tokens: null,
    },
    extra_headers: {},
    extra_params: {},
    ...overrides,
  } as LlmModelConfig;
}

function provider(overrides: Partial<LlmProviderConfig> = {}): LlmProviderConfig {
  return {
    name: 'openai',
    enable: true,
    type: 'openai',
    api_key: 'sk-test',
    urls: {},
    models: [model()],
    ...overrides,
  } as LlmProviderConfig;
}

function payload(overrides: Partial<LlmConfigPayload> = {}): LlmConfigPayload {
  return {
    llm_providers: [provider()],
    default_models: { primary: 'gpt-4o-mini@openai', lite: '', vision: '', advanced: '' },
    context_config: { ...DEFAULTS },
    ...overrides,
  } as LlmConfigPayload;
}

function savedPayload(): LlmConfigPayload {
  expect(saveLlmConfig).toHaveBeenCalledTimes(1);
  return saveLlmConfig.mock.calls[0][0] as LlmConfigPayload;
}

/** 点「保存」→ 内联二次确认 → 真保存。 */
async function saveWithConfirm(wrapper: ReturnType<typeof mountPanel>) {
  await wrapper.get('[data-test="save-button"]').trigger('click');
  await wrapper.get('[data-test="save-confirm"]').trigger('click');
  await flushPromises();
}

beforeEach(() => {
  vi.clearAllMocks();
  getLlmConfig.mockResolvedValue(payload());
  getFrontendConfig.mockResolvedValue({ context_config_defaults: { ...DEFAULTS } });
  getProviderPresets.mockResolvedValue({
    openai: { label: 'OpenAI', openai: 'https://api.openai.com/v1' },
    other: { label: 'Other' },
  });
  saveLlmConfig.mockResolvedValue(undefined);
  testLlmProvider.mockResolvedValue({ status: 'ok', message: 'pong' });
});

describe('#512 设置面板 · 模型服务（提交语义）', () => {
  it('加载后不是脏的：context_config 有值时不出现保存条', async () => {
    const wrapper = mountPanel();
    await flushPromises();

    expect(wrapper.find('[data-test="save-button"]').exists()).toBe(false);
    // 反向断言（防假绿）：加载骨架必须已经消失，不能只靠「某段文字存在」
    expect(wrapper.text()).not.toContain(zhCN.settings.models.loading);
  });

  it('context_config 缺失时补后端默认值，且不因此变脏', async () => {
    getLlmConfig.mockResolvedValue({ ...payload(), context_config: null });
    const wrapper = mountPanel();
    await flushPromises();

    // 进入上下文二级菜单页，默认值落到输入框里（用户看得到真实数字）
    await wrapper.get('[data-test="open-context"]').trigger('click');
    await flushPromises();
    const input = wrapper.get('[data-test="context-compact_trigger_ratio"]').element as HTMLInputElement;
    expect(input.value).toBe('0.85');
    // 补默认值**不算**用户改动
    expect(wrapper.find('[data-test="save-button"]').exists()).toBe(false);
  });

  it('改默认模型槽位 → 保存 payload 三块齐全（不是只提交 default_models）', async () => {
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.get('[data-test="slot-lite"]').trigger('click');
    await flushPromises();
    await wrapper.get('[data-test="slot-option-gpt-4o-mini@openai"]').trigger('click');
    await flushPromises();
    await saveWithConfirm(wrapper);

    const sent = savedPayload();
    expect(sent.default_models.lite).toBe('gpt-4o-mini@openai');
    // 关键：另外两块必须原样存在，不能被「只提交改动块」丢掉
    expect(sent.llm_providers).toHaveLength(1);
    expect(sent.llm_providers[0].name).toBe('openai');
    expect(sent.llm_providers[0].api_key).toBe('sk-test');
    expect(sent.context_config.compact_trigger_ratio).toBe(0.85);
  });

  it('改上下文配置 → 保存 payload 里的数字是 number，且 provider 未被清空', async () => {
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.get('[data-test="open-context"]').trigger('click');
    await flushPromises();
    await wrapper.get('[data-test="context-reserve_output_tokens"]').setValue('32000');
    await saveWithConfirm(wrapper);

    const sent = savedPayload();
    expect(sent.context_config.reserve_output_tokens).toBe(32000);
    expect(typeof sent.context_config.reserve_output_tokens).toBe('number');
    // 其它三项不受影响
    expect(sent.context_config.context_window_tokens).toBe(131072);
    expect(sent.llm_providers).toHaveLength(1);
  });

  it('保存成功后归零脏标记（保存条消失）', async () => {
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.get('[data-test="slot-primary"]').trigger('click');
    await flushPromises();
    await wrapper.get('[data-test="slot-option-gpt-4o-mini@openai"]').trigger('click');
    await flushPromises();
    await saveWithConfirm(wrapper);

    expect(wrapper.find('[data-test="save-button"]').exists()).toBe(false);
  });
});

describe('#512 设置面板 · 模型服务（增删改）', () => {
  it('删除服务商只改本地：不发请求，保存条出现，放弃改动后回来', async () => {
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.get('[data-test="provider-open-0"]').trigger('click');
    await flushPromises();
    await wrapper.get('[data-test="provider-del-0"]').trigger('click');
    await wrapper.get('[data-test="provider-del-confirm"]').trigger('click');
    await flushPromises();

    // 列表空了
    expect(wrapper.find('[data-test="provider-open-0"]').exists()).toBe(false);
    // **没有**落库
    expect(saveLlmConfig).not.toHaveBeenCalled();
    // 变成脏的
    expect(wrapper.find('[data-test="save-button"]').exists()).toBe(true);

    // 放弃改动 → provider 回来
    await wrapper.get('[data-test="discard-button"]').trigger('click');
    await flushPromises();
    expect(wrapper.find('[data-test="provider-open-0"]').exists()).toBe(true);
    expect(wrapper.find('[data-test="save-button"]').exists()).toBe(false);
  });

  it('编辑服务商名称/URL 后保存，模型列表原样保留', async () => {
    getLlmConfig.mockResolvedValue(
      payload({
        llm_providers: [
          provider({
            models: [model({ name: 'a' }), model({ name: 'b', protocol: 'anthropic' })],
          }),
        ],
      }),
    );
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.get('[data-test="provider-open-0"]').trigger('click');
    await flushPromises();
    await wrapper.get('[data-test="provider-edit-0"]').trigger('click');
    await flushPromises();
    // 编辑态名称只读
    const nameInput = wrapper.findAll('input')[0].element as HTMLInputElement;
    expect(nameInput.readOnly).toBe(true);
    // 编辑态初始没有 URL 行（该 provider.urls 为空）→ 先加一行再填
    await wrapper.get('[data-test="add-url"]').trigger('click');
    const urlInputs = wrapper.findAll('input[inputmode="url"]');
    expect(urlInputs).toHaveLength(1);
    await urlInputs[0].setValue('https://proxy.example.com/v1');
    // 表单里的「保存」是最后一个按钮
    const saveButtons = wrapper.findAll('button').filter((b) => b.text() === zhCN.common.save);
    await saveButtons[saveButtons.length - 1].trigger('click');
    await flushPromises();

    await saveWithConfirm(wrapper);

    const sent = savedPayload();
    expect(sent.llm_providers[0].urls).toEqual({ openai: 'https://proxy.example.com/v1' });
    // 模型没被表单覆盖掉
    expect(sent.llm_providers[0].models.map((m) => m.name)).toEqual(['a', 'b']);
    expect(sent.llm_providers[0].models[1].protocol).toBe('anthropic');
  });

  it('编辑模型时保留未暴露字段（enabled / temperature / thinking_default）', async () => {
    const untouched = model({
      name: 'deep',
      enabled: false,
      temperature: 0.3,
      thinking_default: true,
    } as Partial<LlmModelConfig>);
    getLlmConfig.mockResolvedValue(payload({ llm_providers: [provider({ models: [untouched] })] }));

    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.get('[data-test="provider-open-0"]').trigger('click');
    await flushPromises();
    await wrapper.get('[data-test="model-edit-0"]').trigger('click');
    await flushPromises();

    // 只改名字
    const nameField = wrapper.findAll('input').find((i) => (i.element as HTMLInputElement).value === 'deep');
    expect(nameField).toBeTruthy();
    await nameField!.setValue('deep-renamed');

    const saveButtons = wrapper.findAll('button').filter((b) => b.text() === zhCN.common.save);
    await saveButtons[saveButtons.length - 1].trigger('click');
    await flushPromises();

    await saveWithConfirm(wrapper);

    const saved = savedPayload().llm_providers[0].models[0] as LlmModelConfig & {
      enabled?: boolean;
      temperature?: number;
      thinking_default?: boolean;
    };
    expect(saved.name).toBe('deep-renamed');
    expect(saved.enabled).toBe(false);
    expect(saved.temperature).toBe(0.3);
    expect(saved.thinking_default).toBe(true);
  });

  it('模型 input 保存时强制带 text 且去重', async () => {
    getLlmConfig.mockResolvedValue(
      payload({ llm_providers: [provider({ models: [model({ name: 'm', input: ['image', 'image'] })] })] }),
    );
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.get('[data-test="provider-open-0"]').trigger('click');
    await flushPromises();
    await wrapper.get('[data-test="model-edit-0"]').trigger('click');
    await flushPromises();

    const saveButtons = wrapper.findAll('button').filter((b) => b.text() === zhCN.common.save);
    await saveButtons[saveButtons.length - 1].trigger('click');
    await flushPromises();

    await saveWithConfirm(wrapper);

    const savedInput = savedPayload().llm_providers[0].models[0].input ?? [];
    expect(savedInput).toContain('text');
    expect(new Set(savedInput).size).toBe(savedInput.length);
  });

  it('额外参数不是合法 JSON 时拦住保存并提示（不静默存空对象）', async () => {
    getLlmConfig.mockResolvedValue(
      payload({ llm_providers: [provider({ models: [model({ name: 'm', extra_params: { top_p: 0.9 } })] })] }),
    );
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.get('[data-test="provider-open-0"]').trigger('click');
    await flushPromises();
    await wrapper.get('[data-test="model-edit-0"]').trigger('click');
    await flushPromises();

    // 进入高级选项子菜单，改坏 JSON
    await wrapper.get('[data-test="open-advanced"]').trigger('click');
    await flushPromises();
    const textarea = wrapper.get('textarea');
    await textarea.setValue('{ not json');

    await wrapper.get('[data-test="advanced-done"]').trigger('click');
    await flushPromises();

    // 停在高级选项子菜单里，给错误提示，不落库
    expect(wrapper.text()).toContain(zhCN.settings.models.extraParamsInvalid);
    expect(wrapper.find('[data-test="save-button"]').exists()).toBe(false);
    expect(saveLlmConfig).not.toHaveBeenCalled();
  });
});

describe('#512 设置面板 · 模型服务（默认模型槽位与测试）', () => {
  it('槽位指向的服务商被禁用时，不清空选择，只补标注', async () => {
    getLlmConfig.mockResolvedValue(
      payload({
        llm_providers: [provider({ enable: false })],
        default_models: { primary: 'gpt-4o-mini@openai', lite: '', vision: '', advanced: '' },
      }),
    );
    const wrapper = mountPanel();
    await flushPromises();

    const slotRow = wrapper.get('[data-test="slot-primary"]');
    // 值还在（没被实现擅自清空）
    expect(slotRow.text()).toContain('gpt-4o-mini@openai');
    // 且有一条标注（不是空显示）
    expect(slotRow.text()).toContain(zhCN.settings.models.disabled);
  });

  it('测试连通性：结果内联显示，成功与失败文案分开', async () => {
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.get('[data-test="provider-open-0"]').trigger('click');
    await flushPromises();
    await wrapper.get('[data-test="open-provider-test"]').trigger('click');
    await flushPromises();

    const testBtn = wrapper.get('[data-test="run-test-btn"]');
    await testBtn.trigger('click');
    await flushPromises();

    expect(testLlmProvider).toHaveBeenCalledTimes(1);
    expect(wrapper.text()).toContain(zhCN.settings.models.testOk);
    expect(wrapper.text()).toContain('pong');

    // 失败对照：同一次挂载换成 error 结果必须显示失败文案
    testLlmProvider.mockResolvedValue({ status: 'error', message: 'boom' });
    await testBtn.trigger('click');
    await flushPromises();
    expect(wrapper.text()).toContain(zhCN.settings.models.testFailed);
    expect(wrapper.text()).toContain('boom');
  });
});
