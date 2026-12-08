import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import { createI18n } from 'vue-i18n';
import zhCN from '../../locales/zh-CN.json';
import en from '../../locales/en.json';
import type { RoleTemplateDetail, RoleTemplateSummary } from '../../types';

/**
 * #512 P3：「角色管理」面板（对齐 PC `RolesSettingsSection` + `RoleTemplateEditorDialog`）。
 *
 * 这一屏最容易错的不是渲染，而是**系统模板的只读边界**：
 * - `type === 'system'` 时名称与 Soul 都不可编辑，且不出现删除按钮；
 * - `type === 'user'`（以及大小写变体，PC 用 `equalsIgnoreCase`）才可改可删。
 * 所以判据里「系统模板」和「用户模板」必须各走一遍，只测一边会漏掉整类缺陷。
 *
 * 另外钉住：
 * - 创建只要名称非空即可保存；编辑必须「非系统模板 + 有改动」才可保存；
 * - 保存与删除都要二次确认（确认前不发请求）；
 * - 有未保存改动时返回要先确认（不静默丢）。
 */

const getRoleTemplates = vi.fn();
const getRoleTemplateDetail = vi.fn();
const createRoleTemplate = vi.fn();
const updateRoleTemplate = vi.fn();
const deleteRoleTemplate = vi.fn();

vi.mock('../../api', () => ({
  getRoleTemplates: (...args: unknown[]) => getRoleTemplates(...args),
  getRoleTemplateDetail: (...args: unknown[]) => getRoleTemplateDetail(...args),
  createRoleTemplate: (...args: unknown[]) => createRoleTemplate(...args),
  updateRoleTemplate: (...args: unknown[]) => updateRoleTemplate(...args),
  deleteRoleTemplate: (...args: unknown[]) => deleteRoleTemplate(...args),
}));

const RolesPanel = (await import('../components/settings/panels/RolesPanel.vue')).default;

function makeI18n() {
  return createI18n({
    legacy: false,
    locale: 'zh-CN',
    fallbackLocale: 'zh-CN',
    messages: { 'zh-CN': zhCN, en },
  });
}

function mountPanel() {
  return mount(RolesPanel, { global: { plugins: [makeI18n()] } });
}

/** `i18n` 是 `RoleTemplateSummary` 的必填字段（后端总会返回），漏掉会让渲染函数直接抛错。 */
function summary(id: number, name: string, type: string): RoleTemplateSummary {
  return { id, name, type, i18n: {} } as RoleTemplateSummary;
}

function detail(id: number, name: string, type: string, soul: string): RoleTemplateDetail {
  return { id, name, type, soul, i18n: {} } as RoleTemplateDetail;
}

beforeEach(() => {
  vi.clearAllMocks();
  getRoleTemplates.mockResolvedValue([summary(1, '通用助手', 'system'), summary(2, '我的角色', 'user')]);
  getRoleTemplateDetail.mockResolvedValue(detail(2, '我的角色', 'user', '你是一个助手'));
  createRoleTemplate.mockResolvedValue({ id: 3, name: '新角色', soul: '', i18n: {} });
  updateRoleTemplate.mockResolvedValue(detail(2, '我的角色', 'user', '改过的 soul'));
  deleteRoleTemplate.mockResolvedValue(undefined);
});

describe('#512 设置面板 · 角色管理（列表）', () => {
  it('列表渲染名称、ID 与系统/用户标签', async () => {
    const wrapper = mountPanel();
    await flushPromises();

    const text = wrapper.text();
    expect(text).toContain('通用助手');
    expect(text).toContain('我的角色');
    expect(text).toContain('#1');
    expect(text).toContain(zhCN.settings.roles.systemTemplate);
    expect(text).toContain(zhCN.settings.roles.userTemplate);
    // 反向断言（防「假绿」）：只断言「有内容」是不够的 —— 渲染函数抛错时 DOM 会停在
    // 上一帧，此时列表内容可能恰好还是旧值。这里同时钉住「加载中骨架必须已经消失」。
    expect(text).not.toContain(zhCN.settings.roles.loading);
  });

  it('空列表显示空态', async () => {
    getRoleTemplates.mockResolvedValue([]);
    const wrapper = mountPanel();
    await flushPromises();
    expect(wrapper.text()).toContain(zhCN.settings.roles.empty);
  });

  it('加载失败给重试入口', async () => {
    getRoleTemplates.mockRejectedValue(new Error('boom'));
    const wrapper = mountPanel();
    await flushPromises();
    expect(wrapper.text()).toContain(zhCN.settings.roles.loadFailed);

    getRoleTemplates.mockResolvedValue([summary(1, '通用助手', 'system')]);
    const retry = wrapper.findAll('button').find((b) => b.text() === zhCN.settings.feedback.retry);
    await retry!.trigger('click');
    await flushPromises();
    expect(wrapper.text()).toContain('通用助手');
  });
});

describe('#512 设置面板 · 角色管理（系统模板只读）', () => {
  it('系统模板：名称与 Soul 只读，且没有删除按钮', async () => {
    getRoleTemplateDetail.mockResolvedValue(detail(1, '通用助手', 'system', '系统给的 soul'));
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.get('[data-test="role-edit-1"]').trigger('click');
    await flushPromises();

    const name = wrapper.get('[data-test="role-name"]').element as HTMLInputElement;
    const soul = wrapper.get('[data-test="role-soul"]').element as HTMLTextAreaElement;
    expect(name.readOnly).toBe(true);
    expect(soul.readOnly).toBe(true);
    expect(wrapper.find('[data-test="role-delete"]').exists()).toBe(false);
    // 系统模板没有改动 → 保存按钮禁用
    expect(wrapper.get('[data-test="role-save"]').attributes('disabled')).toBeDefined();
  });

  it('用户模板（大小写变体 USER）：可编辑、有删除按钮', async () => {
    getRoleTemplateDetail.mockResolvedValue(detail(2, '我的角色', 'USER', '你是一个助手'));
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.get('[data-test="role-edit-2"]').trigger('click');
    await flushPromises();

    const name = wrapper.get('[data-test="role-name"]').element as HTMLInputElement;
    expect(name.readOnly).toBe(false);
    expect(wrapper.find('[data-test="role-delete"]').exists()).toBe(true);
  });
});

describe('#512 设置面板 · 角色管理（保存与删除）', () => {
  it('编辑：改 Soul 后保存需二次确认，确认后提交 name+soul', async () => {
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.get('[data-test="role-edit-2"]').trigger('click');
    await flushPromises();

    // 未改动时保存禁用
    expect(wrapper.get('[data-test="role-save"]').attributes('disabled')).toBeDefined();

    await wrapper.get('[data-test="role-soul"]').setValue('新的 soul');
    expect(wrapper.get('[data-test="role-save"]').attributes('disabled')).toBeUndefined();

    await wrapper.get('[data-test="role-save"]').trigger('click');
    // 确认前不发请求
    expect(updateRoleTemplate).not.toHaveBeenCalled();
    await wrapper.get('[data-test="role-confirm-ok"]').trigger('click');
    await flushPromises();

    expect(updateRoleTemplate).toHaveBeenCalledWith(2, { name: '我的角色', soul: '新的 soul' });
    // 保存后回列表并重载
    expect(getRoleTemplates).toHaveBeenCalledTimes(2);
  });

  it('创建：名称必填；确认后 createRoleTemplate 收到 trim 过的名称', async () => {
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.get('[data-test="role-new"]').trigger('click');
    await flushPromises();
    expect(wrapper.get('[data-test="role-save"]').attributes('disabled')).toBeDefined();

    await wrapper.get('[data-test="role-name"]').setValue('  新角色  ');
    await wrapper.get('[data-test="role-soul"]').setValue('soul 内容');
    await wrapper.get('[data-test="role-save"]').trigger('click');
    await wrapper.get('[data-test="role-confirm-ok"]').trigger('click');
    await flushPromises();

    expect(createRoleTemplate).toHaveBeenCalledWith({ name: '新角色', soul: 'soul 内容' });
  });

  it('删除：确认前不发请求，确认后按 id 删除', async () => {
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.get('[data-test="role-edit-2"]').trigger('click');
    await flushPromises();

    await wrapper.get('[data-test="role-delete"]').trigger('click');
    await flushPromises();
    expect(deleteRoleTemplate).not.toHaveBeenCalled();
    // 确认条里带角色名（知道自己在删谁）
    expect(wrapper.get('[data-test="role-confirm"]').text()).toContain('我的角色');

    await wrapper.get('[data-test="role-confirm-ok"]').trigger('click');
    await flushPromises();
    expect(deleteRoleTemplate).toHaveBeenCalledWith(2);
  });

  it('有未保存改动时返回 → 先确认；确认后丢弃并回列表（不发保存请求）', async () => {
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.get('[data-test="role-edit-2"]').trigger('click');
    await flushPromises();
    await wrapper.get('[data-test="role-soul"]').setValue('改了但不保存');

    await wrapper.get('[data-test="role-back"]').trigger('click');
    await flushPromises();
    // 停在确认条，没直接回列表
    expect(wrapper.find('[data-test="role-confirm"]').exists()).toBe(true);
    expect(updateRoleTemplate).not.toHaveBeenCalled();

    await wrapper.get('[data-test="role-confirm-ok"]').trigger('click');
    await flushPromises();
    // 已回列表
    expect(wrapper.find('[data-test="role-edit-2"]').exists()).toBe(true);
    expect(updateRoleTemplate).not.toHaveBeenCalled();
  });

  it('保存失败不静默：错误往外抛，且留在编辑器里不丢输入', async () => {
    updateRoleTemplate.mockRejectedValue(new Error('boom'));
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.get('[data-test="role-edit-2"]').trigger('click');
    await flushPromises();
    await wrapper.get('[data-test="role-soul"]').setValue('新内容');
    await wrapper.get('[data-test="role-save"]').trigger('click');
    await wrapper.get('[data-test="role-confirm-ok"]').trigger('click');
    await flushPromises();

    const events = wrapper.emitted('notify') ?? [];
    expect(events.some((args) => String(args[1] ?? '') === 'error')).toBe(true);
    const soul = wrapper.get('[data-test="role-soul"]').element as HTMLTextAreaElement;
    expect(soul.value).toBe('新内容');
  });
});
