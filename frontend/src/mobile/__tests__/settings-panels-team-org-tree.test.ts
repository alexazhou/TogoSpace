import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import { createI18n } from 'vue-i18n';
import zhCN from '../../locales/zh-CN.json';
import en from '../../locales/en.json';
import type { AgentInfo, DeptTreeNode } from '../../types';

/**
 * #512 P3：「组织架构」编辑器（对齐 PC `TeamTreeEditor.vue`，状态/动作复用 `useTeamOrgTree`）。
 *
 * 这一屏的风险集中在两条「看起来没事、其实很坏」的路径上，所以判据压在它们身上：
 *
 * 1. **停用后必须自动进入编辑态**：PC 靠 composable 的 `pendingEditAfterDisable` ——
 *    用户确认停用后，`teamEnabled` 变 false 时自动 `enterEditMode()`。如果实现直接调接口、
 *    绕过 `confirmDangerAction()`，就会变成「停用了但仍在只读态，得再点一次编辑」。
 * 2. **保存失败不能装作保存成功**：失败后必须仍停在编辑态、脏标记仍在（保存按钮可用）、
 *    状态提示失败。否则用户以为落库了，实际没写——这是最难在 UI 上发现的一类缺陷。
 */

const setTeamEnabled = vi.fn();
const getDeptTree = vi.fn();
const getAgentsByTeamId = vi.fn();
const getRoleTemplates = vi.fn();
const getFrontendConfig = vi.fn();
const saveMembersByTeamId = vi.fn();
const setDeptTree = vi.fn();

vi.mock('../../api', () => ({
  setTeamEnabled: (...a: unknown[]) => setTeamEnabled(...a),
  getDeptTree: (...a: unknown[]) => getDeptTree(...a),
  getAgentsByTeamId: (...a: unknown[]) => getAgentsByTeamId(...a),
  getRoleTemplates: (...a: unknown[]) => getRoleTemplates(...a),
  getFrontendConfig: (...a: unknown[]) => getFrontendConfig(...a),
  saveMembersByTeamId: (...a: unknown[]) => saveMembersByTeamId(...a),
  setDeptTree: (...a: unknown[]) => setDeptTree(...a),
}));

const TeamOrgTree = (await import('../components/settings/panels/teams/TeamOrgTree.vue')).default;

function makeI18n() {
  return createI18n({
    legacy: false,
    locale: 'zh-CN',
    fallbackLocale: 'zh-CN',
    messages: { 'zh-CN': zhCN, en },
  });
}

function mountTree(props: { teamId?: number; teamName?: string; teamEnabled?: boolean } = {}) {
  return mount(TeamOrgTree, {
    props: {
      teamId: 1,
      teamName: 'Alpha',
      teamEnabled: true,
      ...props,
    },
    global: { plugins: [makeI18n()] },
  });
}

function deptTree(): DeptTreeNode {
  return {
    name: '总部',
    i18n: {},
    responsibility: '',
    manager_id: 11,
    agent_ids: [11],
    children: [],
  };
}

function agent(id: number, name: string): AgentInfo {
  return {
    id,
    name,
    i18n: {},
    employ_status: 'ON_BOARD',
    role_template_id: 1,
    model: '',
    driver: '',
    employee_number: 'E001',
  } as unknown as AgentInfo;
}

beforeEach(() => {
  vi.clearAllMocks();
  getDeptTree.mockResolvedValue(deptTree());
  getAgentsByTeamId.mockResolvedValue([agent(11, '阿甲')]);
  getRoleTemplates.mockResolvedValue([{ id: 1, name: '默认角色', i18n: {}, soul: '' }]);
  getFrontendConfig.mockResolvedValue({ models: {}, drivers: [] });
  setTeamEnabled.mockResolvedValue({ status: 'ok', enabled: false });
  saveMembersByTeamId.mockResolvedValue([agent(11, '阿甲')]);
  setDeptTree.mockResolvedValue({ status: 'ok' });
});

describe('#512 组织架构 · 只读 / 编辑切换', () => {
  it('默认只读：只有「编辑组织」动作，节点上没有编辑/移除按钮', async () => {
    const wrapper = mountTree();
    await flushPromises();

    expect(wrapper.text()).toContain('阿甲');
    expect(wrapper.find('[data-test="org-action-edit"]').exists()).toBe(true);
    expect(wrapper.find('[data-test="org-action-save"]').exists()).toBe(false);
    // 只读态下节点的编辑/移除按钮不渲染
    expect(wrapper.find('[data-test^="edit-agent-"]').exists()).toBe(false);
    expect(wrapper.find('[data-test^="remove-member-"]').exists()).toBe(false);
  });

  it('团队启用时点「编辑组织」→ 先确认停用；确认后调 setTeamEnabled，且 teamEnabled 变 false 时自动进入编辑态', async () => {
    const wrapper = mountTree({ teamEnabled: true });
    await flushPromises();

    await wrapper.get('[data-test="org-action-edit"]').trigger('click');
    await flushPromises();
    // 先弹确认（不直接进编辑）
    expect(wrapper.find('[data-test="org-confirm"]').exists()).toBe(true);
    expect(setTeamEnabled).not.toHaveBeenCalled();

    await wrapper.get('[data-test="org-confirm-ok"]').trigger('click');
    await flushPromises();
    expect(setTeamEnabled).toHaveBeenCalledWith(1, false);

    // 父组件把停用结果回灌后，composable 应自动进编辑态（pendingEditAfterDisable）
    await wrapper.setProps({ teamEnabled: false });
    await flushPromises();
    expect(wrapper.find('[data-test="org-action-save"]').exists()).toBe(true);
    // 编辑态下节点出现编辑按钮（此场景 deptTree 有部门信息，节点是部门节点 → edit-dept）
    expect(
      wrapper.find('[data-test^="edit-agent-"]').exists() || wrapper.find('[data-test^="edit-dept-"]').exists(),
    ).toBe(true);
  });

  it('团队已停用时点「编辑组织」→ 直接进编辑态（不弹停用确认）', async () => {
    const wrapper = mountTree({ teamEnabled: false });
    await flushPromises();

    await wrapper.get('[data-test="org-action-edit"]').trigger('click');
    await flushPromises();

    expect(setTeamEnabled).not.toHaveBeenCalled();
    expect(wrapper.find('[data-test="org-action-save"]').exists()).toBe(true);
  });
});

describe('#512 组织架构 · 成员编辑与保存失败', () => {
  async function enterEditingWithChange(wrapper: ReturnType<typeof mountTree>) {
    await wrapper.get('[data-test="org-action-edit"]').trigger('click');
    await flushPromises();

    // 打开成员编辑器并改名
    const editBtn = wrapper.find('[data-test^="edit-agent-"]');
    if (!editBtn.exists()) {
      // 诊断用：把当前渲染出的 data-test 列出来，失败时一眼能看出渲染成了什么
      throw new Error(`no edit-agent node; data-tests = ${wrapper.findAll('[data-test]').map((n) => n.attributes('data-test')).join(',')}`);
    }
    expect(editBtn.exists()).toBe(true);
    await editBtn.trigger('click');
    await flushPromises();
    expect(wrapper.find('[data-test="member-editor"]').exists()).toBe(true);

    await wrapper.get('[data-test="member-name"]').setValue('阿甲2');
    await wrapper.get('[data-test="member-save"]').trigger('click');
    await flushPromises();
  }

  it('改成员名字后保存按钮变可用，且保存会调 saveMembersByTeamId', async () => {
    // 无部门树 → composable 走 fallback 树，成员节点没有部门，出现 edit-agent（成员编辑入口）
    getDeptTree.mockResolvedValue(null);
    const wrapper = mountTree({ teamEnabled: false });
    await flushPromises();
    await enterEditingWithChange(wrapper);

    const saveBtn = wrapper.get('[data-test="org-action-save"]');
    expect(saveBtn.attributes('disabled')).toBeUndefined();

    await saveBtn.trigger('click');
    await flushPromises();

    expect(saveMembersByTeamId).toHaveBeenCalledTimes(1);
    const [teamId, payload] = saveMembersByTeamId.mock.calls[0] as [number, Array<{ name: string }>];
    expect(teamId).toBe(1);
    expect(payload.some((m) => m.name === '阿甲2')).toBe(true);
  });

  it('保存失败：仍停在编辑态、脏标记仍在（保存按钮可用）、状态提示失败', async () => {
    saveMembersByTeamId.mockRejectedValue(new Error('network down'));
    getDeptTree.mockResolvedValue(null);
    const wrapper = mountTree({ teamEnabled: false });
    await flushPromises();
    await enterEditingWithChange(wrapper);

    await wrapper.get('[data-test="org-action-save"]').trigger('click');
    await flushPromises();

    // 失败提示
    expect(wrapper.text()).toContain(zhCN.teamTree.saveFailed);
    // 没退出编辑态
    expect(wrapper.find('[data-test="org-action-save"]').exists()).toBe(true);
    // 脏标记仍在：保存按钮仍可用（能重试），而不是变成「看起来已保存」
    expect(wrapper.get('[data-test="org-action-save"]').attributes('disabled')).toBeUndefined();
    // 也没有误报成功
    expect(wrapper.text()).not.toContain(zhCN.teamTree.saveSuccess);
  });
});
