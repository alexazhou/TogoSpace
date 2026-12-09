import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import MemberEditorDialog from '../MemberEditorDialog.vue';
import i18n from '../../../i18n';
import { __resetAgentAvatarOverrides } from '../../../avatar';

const { getAgentDetailMock, updateAgentPropertiesMock, successToastMock } = vi.hoisted(() => ({
  getAgentDetailMock: vi.fn(),
  updateAgentPropertiesMock: vi.fn(),
  successToastMock: vi.fn(),
}));

vi.mock('../../../api', () => ({
  getAgentDetail: getAgentDetailMock,
  updateAgentProperties: updateAgentPropertiesMock,
}));

vi.mock('../../../appUiState', () => ({
  showGlobalSuccessToast: successToastMock,
}));

function mountDialog(overrides: Record<string, unknown> = {}) {
  return mount(MemberEditorDialog, {
    props: {
      open: true,
      editable: true,
      agentId: 5,
      memberName: 'Alice',
      status: 'idle',
      employeeNumber: 'E-001',
      memberModel: '',
      keyword: '',
      selectedTemplateId: 3,
      selectedTemplateName: '架构师',
      currentTemplateModel: '',
      currentTemplateSoul: '',
      modelOptions: [],
      driver: 'tsp',
      driverOptions: [],
      templateOptions: [],
      ...overrides,
    },
    global: {
      plugins: [i18n],
      // ModalDialog 把内容 Teleport 到 body；测试里就地渲染，方便直接查询。
      stubs: { teleport: true },
    },
  });
}

function detail(avatar: string | null) {
  return {
    id: 5,
    name: 'Alice',
    i18n: {},
    avatar,
    model: '',
    status: 'idle',
    exec_env: 'host',
    current_container_id: null,
    role_template_id: null,
  };
}

describe('MemberEditorDialog 头像（#517 / #518 字符串引用，团队管理后台入口）', () => {
  beforeEach(() => {
    __resetAgentAvatarOverrides();
    getAgentDetailMock.mockReset();
    updateAgentPropertiesMock.mockReset();
    successToastMock.mockReset();
    getAgentDetailMock.mockResolvedValue(detail('builtin:057'));
    updateAgentPropertiesMock.mockImplementation(async (_id: number, payload: Record<string, unknown>) =>
      detail(payload.avatar as string | null),
    );
  });

  afterEach(() => {
    document.body.innerHTML = '';
  });

  async function openAvatarPopup(wrapper: ReturnType<typeof mountDialog>): Promise<void> {
    if (!wrapper.find('.avatar-picker__popup').exists()) {
      await wrapper.find('.avatar-picker__trigger').trigger('click');
    }
  }

  async function clickAvatarItem(wrapper: ReturnType<typeof mountDialog>, index: number): Promise<void> {
    await openAvatarPopup(wrapper);
    await wrapper.find(`.avatar-picker__popup [data-avatar-index="${index}"]`).trigger('click');
    await flushPromises();
  }

  it('打开时读该 Agent 的详情，选择器落在已存引用上', async () => {
    const wrapper = mountDialog();
    await flushPromises();

    expect(getAgentDetailMock).toHaveBeenCalledWith(5);
    expect(wrapper.find('.avatar-picker').exists()).toBe(true);
    await openAvatarPopup(wrapper);
    expect(wrapper.find('.avatar-picker__current-text').text()).toContain('57');
    expect(wrapper.find('.avatar-picker__item.is-selected').attributes('data-avatar-index')).toBe('57');
  });

  it('未存值（null）时显示「未设置」', async () => {
    getAgentDetailMock.mockResolvedValue(detail(null));
    const wrapper = mountDialog();
    await flushPromises();
    await openAvatarPopup(wrapper);
    expect(wrapper.find('.avatar-picker__current-text').text()).toContain('未设置');
  });

  it('选头像即保存（这条入口是即时保存，不随「保存成员」一起提交）', async () => {
    const wrapper = mountDialog();
    await flushPromises();

    await clickAvatarItem(wrapper, 3);

    expect(updateAgentPropertiesMock).toHaveBeenCalledTimes(1);
    expect(updateAgentPropertiesMock.mock.calls[0]).toEqual([5, { avatar: 'builtin:003' }]);
    expect(successToastMock).toHaveBeenCalled();
    // 关键：不 emit save —— 不是走草稿树那条路
    expect(wrapper.emitted('save')).toBeUndefined();
    await openAvatarPopup(wrapper);
    expect(wrapper.find('.avatar-picker__current-text').text()).toContain('3');
  });

  it('点「恢复默认」⇒ 提交 avatar: null 清除设置', async () => {
    const wrapper = mountDialog();
    await flushPromises();

    await openAvatarPopup(wrapper);
    await wrapper.find('.avatar-picker__default-btn').trigger('click');
    await flushPromises();

    expect(updateAgentPropertiesMock.mock.calls[0]).toEqual([5, { avatar: null }]);
    await openAvatarPopup(wrapper);
    expect(wrapper.find('.avatar-picker__current-text').text()).toContain('未设置');
  });

  it('保存失败时回滚到原值（不能让界面显示一个没写进库的头像）', async () => {
    updateAgentPropertiesMock.mockRejectedValue(new Error('boom'));
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {});
    const wrapper = mountDialog();
    await flushPromises();

    await clickAvatarItem(wrapper, 3);

    await openAvatarPopup(wrapper);
    expect(wrapper.find('.avatar-picker__current-text').text()).toContain('57');
    expect(successToastMock).not.toHaveBeenCalled();
    expect(consoleError).toHaveBeenCalled();
    consoleError.mockRestore();
  });

  it('新建成员（尚无 agentId）时选择器禁用，并提示先保存成员', async () => {
    const wrapper = mountDialog({ agentId: null, memberName: 'Newbie' });
    await flushPromises();

    expect(getAgentDetailMock).not.toHaveBeenCalled();
    expect(wrapper.find('.avatar-picker').classes()).toContain('is-disabled');
    expect(wrapper.text()).toContain('先保存成员');

    await wrapper.find('.avatar-picker__trigger').trigger('click');
    await flushPromises();
    expect(wrapper.find('.avatar-picker__popup').exists()).toBe(false);
    expect(updateAgentPropertiesMock).not.toHaveBeenCalled();
  });

  it('只读（editable=false）时不能在别的成员身上改头像', async () => {
    const wrapper = mountDialog({ editable: false });
    await flushPromises();

    await wrapper.find('.avatar-picker__trigger').trigger('click');
    await flushPromises();
    expect(wrapper.find('.avatar-picker__popup').exists()).toBe(false);
    expect(updateAgentPropertiesMock).not.toHaveBeenCalled();
  });
});
