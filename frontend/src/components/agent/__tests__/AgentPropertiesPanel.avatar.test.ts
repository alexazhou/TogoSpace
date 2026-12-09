import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import AgentPropertiesPanel from '../AgentPropertiesPanel.vue';
import i18n from '../../../i18n';
import type { AgentDetail } from '../../../types';
import { __resetAgentAvatarOverrides } from '../../../avatar';

const { updateAgentPropertiesMock } = vi.hoisted(() => ({
  updateAgentPropertiesMock: vi.fn(),
}));

vi.mock('../../../api', () => ({
  getAvailableTools: vi.fn().mockResolvedValue([]),
  getAvailableSkills: vi.fn().mockResolvedValue([]),
  getFrontendConfig: vi.fn().mockResolvedValue({ model_slots: [] }),
  updateAgentProperties: updateAgentPropertiesMock,
  getRoleTemplateDetail: vi.fn().mockResolvedValue(null),
}));

vi.mock('../../../appUiState', () => ({
  showGlobalSuccessToast: vi.fn(),
  showGlobalErrorToast: vi.fn(),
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
    role_template_id: null,
    ...overrides,
  };
}

let lastWrapper: ReturnType<typeof mount> | null = null;

function mountPanel(agent: AgentDetail) {
  lastWrapper?.unmount();
  lastWrapper = mount(AgentPropertiesPanel, {
    props: { agentId: agent.id ?? null, initialAgent: agent, roleTemplateName: null },
    global: { plugins: [i18n] },
    attachTo: document.body,
  });
  return lastWrapper as ReturnType<typeof mount<typeof AgentPropertiesPanel>>;
}

const saveButton = (wrapper: ReturnType<typeof mountPanel>) => wrapper.find('.save-button');

async function openAvatarPopup(wrapper: ReturnType<typeof mountPanel>): Promise<void> {
  if (!document.body.querySelector('.avatar-picker__popup')) {
    await wrapper.find('.avatar-picker__trigger').trigger('click');
  }
}

async function clickAvatarItem(wrapper: ReturnType<typeof mountPanel>, index: number): Promise<void> {
  await openAvatarPopup(wrapper);
  const item = document.body.querySelector(`.avatar-picker__popup [data-avatar-index="${index}"]`) as HTMLElement | null;
  expect(item).not.toBeNull();
  item!.click();
  await flushPromises();
}

describe('AgentPropertiesPanel 头像（#517 / #518 字符串引用）', () => {
  beforeEach(() => {
    __resetAgentAvatarOverrides();
    updateAgentPropertiesMock.mockReset();
    updateAgentPropertiesMock.mockImplementation(async (_id: number, payload: Record<string, unknown>) =>
      createAgent({ avatar: payload.avatar as string | null }),
    );
  });

  afterEach(() => {
    lastWrapper?.unmount();
    lastWrapper = null;
    document.body.innerHTML = '';
  });

  it('已有头像段，且用的是统一的选择器控件', async () => {
    const wrapper = mountPanel(createAgent());
    await flushPromises();
    expect(wrapper.find('.avatar-picker').exists()).toBe(true);
    await openAvatarPopup(wrapper);
    expect(document.body.querySelectorAll('.avatar-picker__popup [data-avatar-index]')).toHaveLength(116);
  });

  it('avatar 为 null 时选择器显示「未设置」，无改动 ⇒ 保存按钮禁用', async () => {
    const wrapper = mountPanel(createAgent({ avatar: null }));
    await flushPromises();
    await openAvatarPopup(wrapper);
    expect(document.body.querySelector('.avatar-picker__current-text')?.textContent).toContain('未设置');
    expect(saveButton(wrapper).attributes('disabled')).toBeDefined();
  });

  it('挑一张头像即产生改动 ⇒ 保存时 payload 带上引用串', async () => {
    const wrapper = mountPanel(createAgent({ avatar: null }));
    await flushPromises();

    await clickAvatarItem(wrapper, 57);

    // 改动被识别出来（保存按钮解禁），说明头像进了 hasChanges，不是「只改 UI 不提交」
    expect(saveButton(wrapper).attributes('disabled')).toBeUndefined();

    await saveButton(wrapper).trigger('click');
    await flushPromises();

    expect(updateAgentPropertiesMock).toHaveBeenCalledTimes(1);
    const payload = updateAgentPropertiesMock.mock.calls[0][1] as Record<string, unknown>;
    expect(payload.avatar).toBe('builtin:057');
    expect(wrapper.emitted('saved')).toHaveLength(1);
  });

  it('已设置时点「恢复默认」⇒ 提交 avatar: null（清除，不是空串）', async () => {
    const wrapper = mountPanel(createAgent({ avatar: 'builtin:057' }));
    await flushPromises();

    await openAvatarPopup(wrapper);
    expect(document.body.querySelector('.avatar-picker__item.is-selected')?.getAttribute('data-avatar-index')).toBe('57');

    (document.body.querySelector('.avatar-picker__default-btn') as HTMLElement).click();
    await flushPromises();
    expect(saveButton(wrapper).attributes('disabled')).toBeUndefined();

    await saveButton(wrapper).trigger('click');
    await flushPromises();

    const payload = updateAgentPropertiesMock.mock.calls[0][1] as Record<string, unknown>;
    // 必须是显式的 null：后端靠 model_fields_set 区分「清空」与「不改」
    expect('avatar' in payload).toBe(true);
    expect(payload.avatar).toBeNull();
  });

  it('库里已有值时，光是打开属性页不产生改动（不会平白写库/误清空）', async () => {
    const wrapper = mountPanel(createAgent({ avatar: 'builtin:057' }));
    await flushPromises();

    expect(saveButton(wrapper).attributes('disabled')).toBeDefined();
    expect(updateAgentPropertiesMock).not.toHaveBeenCalled();
  });

  it('点「取消」回滚到头像原值', async () => {
    const wrapper = mountPanel(createAgent({ avatar: 'builtin:057' }));
    await flushPromises();

    await clickAvatarItem(wrapper, 3);
    await openAvatarPopup(wrapper);
    expect(document.body.querySelector('.avatar-picker__current-text')?.textContent).toContain('3');

    const cancel = wrapper.findAll('button').find((btn) => btn.text() === i18n.global.t('common.cancel'));
    expect(cancel).toBeDefined();
    await cancel!.trigger('click');
    await flushPromises();

    await openAvatarPopup(wrapper);
    expect(document.body.querySelector('.avatar-picker__current-text')?.textContent).toContain('57');
    expect(document.body.querySelector('.avatar-picker__item.is-selected')?.getAttribute('data-avatar-index')).toBe('57');
    expect(saveButton(wrapper).attributes('disabled')).toBeDefined();
  });

  it('切换到另一个 Agent 时选择器跟随新 Agent 的值', async () => {
    const wrapper = mountPanel(createAgent({ avatar: 'builtin:057' }));
    await flushPromises();
    await openAvatarPopup(wrapper);
    expect(document.body.querySelector('.avatar-picker__current-text')?.textContent).toContain('57');

    await wrapper.setProps({ agentId: 6, initialAgent: createAgent({ id: 6, name: 'Bob', avatar: null }) });
    await flushPromises();

    await openAvatarPopup(wrapper);
    expect(document.body.querySelector('.avatar-picker__current-text')?.textContent).toContain('未设置');
    expect(document.body.querySelectorAll('.avatar-picker__item.is-selected')).toHaveLength(0);
    expect(saveButton(wrapper).attributes('disabled')).toBeDefined();
  });

  it('库里是非规范写法（builtin:57）时按已设置处理，保存不会把它降级成未设置', async () => {
    const wrapper = mountPanel(createAgent({ avatar: 'builtin:57' }));
    await flushPromises();

    // 归一后与 ref 相等 ⇒ 无改动
    await openAvatarPopup(wrapper);
    expect(document.body.querySelector('.avatar-picker__item.is-selected')?.getAttribute('data-avatar-index')).toBe('57');
    expect(saveButton(wrapper).attributes('disabled')).toBeDefined();
  });
});
