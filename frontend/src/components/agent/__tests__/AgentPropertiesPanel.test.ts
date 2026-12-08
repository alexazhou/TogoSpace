import { describe, expect, it, vi, beforeEach } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import AgentPropertiesPanel from '../AgentPropertiesPanel.vue';
import i18n from '../../../i18n';
import type { AgentDetail } from '../../../types';

const { getRoleTemplateDetailMock } = vi.hoisted(() => ({
  getRoleTemplateDetailMock: vi.fn(),
}));

vi.mock('../../../api', () => ({
  getAvailableTools: vi.fn().mockResolvedValue([]),
  getAvailableSkills: vi.fn().mockResolvedValue([]),
  getFrontendConfig: vi.fn().mockResolvedValue({ model_slots: [] }),
  updateAgentProperties: vi.fn(),
  getRoleTemplateDetail: getRoleTemplateDetailMock,
}));

function createAgent(overrides: Partial<AgentDetail> = {}): AgentDetail {
  return {
    id: 5,
    name: 'Alice',
    i18n: {},
    model: '',
    status: 'idle',
    exec_env: 'host',
    current_container_id: null,
    role_template_id: 3,
    ...overrides,
  };
}

function mountPanel(agent: AgentDetail | null, roleTemplateName: string | null = null) {
  return mount(AgentPropertiesPanel, {
    props: { agentId: agent?.id ?? null, initialAgent: agent, roleTemplateName },
    global: { plugins: [i18n] },
  });
}

describe('AgentPropertiesPanel 角色模板', () => {
  beforeEach(() => {
    getRoleTemplateDetailMock.mockReset();
    getRoleTemplateDetailMock.mockResolvedValue({
      id: 3,
      name: 'architect',
      i18n: { display_name: '架构师' },
      soul: '# 架构师 Soul',
      type: 'system',
    });
  });

  it('渲染「角色模板」段，显示传入的模板展示名与「查看」按钮', async () => {
    const wrapper = mountPanel(createAgent(), '架构师');
    await flushPromises();

    // 按标题定位而不是按下标：`#517` 在最前面插入了「头像」段，下标会漂；
    // 这段用例要验的是「角色模板段的内容」，与它排第几无关。
    const templateSection = wrapper
      .findAll('.form-section')
      .find((section) => section.find('.section-title').text() === '角色模板');
    expect(templateSection).toBeDefined();
    expect(templateSection!.find('.template-name').text()).toBe('架构师');
    expect(templateSection!.find('.template-view-button').text()).toBe('查看');
  });

  it('未传展示名时退回「模板 #id」', async () => {
    const wrapper = mountPanel(createAgent(), null);
    await flushPromises();
    expect(wrapper.find('.template-name').text()).toBe('模板 #3');
  });

  it('无 role_template_id 时显示「未配置模板」且不显示「查看」按钮', async () => {
    const wrapper = mountPanel(createAgent({ role_template_id: null }), null);
    await flushPromises();
    expect(wrapper.find('.template-name').text()).toBe('未配置模板');
    expect(wrapper.find('.template-view-button').exists()).toBe(false);
  });

  it('点击「查看」按模板 ID 拉详情并展示类型标签与 Soul', async () => {
    const wrapper = mountPanel(createAgent(), '架构师');
    await flushPromises();

    await wrapper.find('.template-view-button').trigger('click');
    await flushPromises();

    expect(getRoleTemplateDetailMock).toHaveBeenCalledWith(3);
    const dialog = document.body.querySelector('.ui-modal__dialog');
    expect(dialog).not.toBeNull();
    expect(dialog?.textContent).toContain('系统模板');
    expect(dialog?.textContent).toContain('架构师 Soul');
    wrapper.unmount();
  });
});

// `#482`：模型下拉要能直接选供应商的具体模型（后端 `resolve_model` 已支持 `模型名@供应商`）。
// 数据来自 `GET /config/frontend.json` 的 `available_models`（只含启用中的 provider 与模型），
// 前端不得硬编码任何供应商清单。
describe('AgentPropertiesPanel 模型下拉（#482）', () => {
  function mountWithModels(model: string) {
    return mountPanel(createAgent({ model }));
  }

  function menuOptions(): string[] {
    return Array.from(document.body.querySelectorAll('.custom-select__option')).map(
      (node) => node.textContent?.replace('✓', '').trim() ?? '',
    );
  }

  function menuGroupTitles(): string[] {
    return Array.from(document.body.querySelectorAll('.custom-select__group-title')).map(
      (node) => node.textContent?.trim() ?? '',
    );
  }

  async function openModelMenu(model: string) {
    const wrapper = mountWithModels(model);
    await flushPromises();
    const select = wrapper.findAllComponents({ name: 'CustomSelect' })[0];
    await select.find('.custom-select__button').trigger('click');
    await flushPromises();
    return { wrapper, select };
  }

  beforeEach(async () => {
    const api = await import('../../../api');
    (api.getFrontendConfig as unknown as ReturnType<typeof vi.fn>).mockResolvedValue({
      model_slots: [
        { key: 'primary', value: 'gpt-4o@openai' },
        { key: 'lite', value: '' },
        { key: 'advanced', value: '' },
        { key: 'vision', value: '' },
      ],
      available_models: [
        { provider: 'openai', model: 'gpt-4o' },
        { provider: 'openai', model: 'gpt-4o-mini' },
        { provider: 'deepseek', model: 'deepseek-chat' },
      ],
    });
  });

  it('下拉里同时有「自动」、4 个槽位与供应商的具体模型，且分组可分辨', async () => {
    const { wrapper } = await openModelMenu('');
    const options = menuOptions();

    expect(options).toContain('自动');
    expect(options).toContain('主模型');
    expect(options).toContain('轻量模型');
    expect(options).toContain('gpt-4o');
    expect(options).toContain('gpt-4o-mini');
    expect(options).toContain('deepseek-chat');

    const groups = menuGroupTitles();
    expect(groups).toContain('跟随系统');
    expect(groups).toContain('系统槽位');
    expect(groups).toContain('供应商 · openai');
    expect(groups).toContain('供应商 · deepseek');

    wrapper.unmount();
  });

  it('只渲染配置里给出的模型（没有硬编码条目）', async () => {
    const { wrapper } = await openModelMenu('');
    const options = menuOptions();

    // 配置里没有 anthropic 的模型，下拉里就不该出现它
    expect(options.some((label) => /claude|anthropic/i.test(label))).toBe(false);
    // 选项数量 = 自动 1 + 槽位 4 + 具体模型 3
    expect(options).toHaveLength(8);

    wrapper.unmount();
  });

  it('回显：空串显示「自动」', async () => {
    const wrapper = mountPanel(createAgent({ model: '' }));
    await flushPromises();

    expect(wrapper.find('.custom-select__button').text()).toBe('自动');
    wrapper.unmount();
  });

  it('回显：`primary@system` 显示「主模型」，不是空白也不是「自动」', async () => {
    const wrapper = mountPanel(createAgent({ model: 'primary@system' }));
    await flushPromises();

    expect(wrapper.find('.custom-select__button').text()).toBe('主模型');
    wrapper.unmount();
  });

  it('回显：`gpt-4o@openai` 显示「gpt-4o」', async () => {
    const wrapper = mountPanel(createAgent({ model: 'gpt-4o@openai' }));
    await flushPromises();

    expect(wrapper.find('.custom-select__button').text()).toBe('gpt-4o');
    wrapper.unmount();
  });

  it('回显：失效值原样显示并标「已不可用」，不静默变空', async () => {
    const wrapper = mountPanel(createAgent({ model: 'gpt-5@removed' }));
    await flushPromises();

    expect(wrapper.find('.custom-select__button').text()).toBe('gpt-5@removed（已不可用）');
    wrapper.unmount();
  });
});
