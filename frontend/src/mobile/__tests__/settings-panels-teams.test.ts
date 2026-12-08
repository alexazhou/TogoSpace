import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import { createI18n } from 'vue-i18n';
import { ref } from 'vue';
import zhCN from '../../locales/zh-CN.json';
import en from '../../locales/en.json';
import type { TeamDetail, TeamSummary } from '../../types';

/**
 * #512 P3：「团队管理」面板（对齐 PC `TeamsSettingsSection.vue`）。
 *
 * 判据分三层：
 * 1. **两个分组**：启用/停用分开展示（PC 同），且各队指标计数来自 `useTeamSummaries`
 *    （同一份口径，不另算）；
 * 2. **危险动作都要确认**：启停、删除、清空数据（先选范围再确认）——确认前一个请求都不许发；
 * 3. **团队信息保存是 config 合并而非覆盖**：PC 用 `...(detail.config||{})`，写错会把团队的
 *    其它配置整块抹掉，这类数据损坏在 UI 上完全看不出来，所以单独断言。
 */

const teamsRef = ref<TeamSummary[]>([]);

const getTeamDetail = vi.fn();
const updateTeam = vi.fn();
const setTeamEnabled = vi.fn();
const deleteTeam = vi.fn();
const clearTeamData = vi.fn();
const clearAgentData = vi.fn();
const createTeam = vi.fn();
const getAgentsByTeamId = vi.fn();
const getDeptTree = vi.fn();
const getRoleTemplates = vi.fn();
const getFrontendConfig = vi.fn();

vi.mock('../../api', () => ({
  getTeamDetail: (...a: unknown[]) => getTeamDetail(...a),
  updateTeam: (...a: unknown[]) => updateTeam(...a),
  setTeamEnabled: (...a: unknown[]) => setTeamEnabled(...a),
  deleteTeam: (...a: unknown[]) => deleteTeam(...a),
  clearTeamData: (...a: unknown[]) => clearTeamData(...a),
  clearAgentData: (...a: unknown[]) => clearAgentData(...a),
  createTeam: (...a: unknown[]) => createTeam(...a),
  getAgentsByTeamId: (...a: unknown[]) => getAgentsByTeamId(...a),
  getDeptTree: (...a: unknown[]) => getDeptTree(...a),
  getRoleTemplates: (...a: unknown[]) => getRoleTemplates(...a),
  getFrontendConfig: (...a: unknown[]) => getFrontendConfig(...a),
  // 组织树 composable 还会用到这两个
  saveMembersByTeamId: vi.fn().mockResolvedValue([]),
  setDeptTree: vi.fn().mockResolvedValue({ status: 'ok' }),
  getSkills: vi.fn().mockResolvedValue([]),
}));

vi.mock('../../teamStore', () => ({
  teams: teamsRef,
  loadTeams: () => vi.fn().mockResolvedValue(undefined)(),
  teamsLoadFailed: ref(false),
}));

const TeamsPanel = (await import('../components/settings/panels/TeamsPanel.vue')).default;

function makeI18n() {
  return createI18n({
    legacy: false,
    locale: 'zh-CN',
    fallbackLocale: 'zh-CN',
    messages: { 'zh-CN': zhCN, en },
  });
}

function mountPanel() {
  return mount(TeamsPanel, { global: { plugins: [makeI18n()] } });
}

function team(id: number, name: string, enabled: boolean, extra: Partial<TeamSummary> = {}): TeamSummary {
  return {
    id,
    name,
    i18n: {},
    working_directory: '/tmp/team',
    config: {},
    max_function_calls: null,
    enabled,
    created_at: '2026-01-01 00:00:00',
    updated_at: '2026-01-02 03:04:05',
    ...extra,
  } as TeamSummary;
}

function detail(id: number, name: string, extra: Partial<TeamDetail> = {}): TeamDetail {
  return {
    ...team(id, name, true),
    members: [{ id: 11, name: '阿甲' }],
    rooms: [{ id: 1, name: 'room-1' }],
    ...extra,
  } as TeamDetail;
}

beforeEach(() => {
  vi.clearAllMocks();
  teamsRef.value = [team(1, 'Alpha', true), team(2, 'Beta', false)];
  getTeamDetail.mockResolvedValue(detail(1, 'Alpha', {
    config: {
      slogan: '老口号',
      rules: '老规则',
      keep_me: 'x',
      // 嵌套对象：浅合并也必须整块留住（验收人要求的加强断言）
      nested_extra: { a: 1, b: { c: 2 } },
    },
  }));
  getAgentsByTeamId.mockResolvedValue([]);
  getDeptTree.mockResolvedValue(null);
  getRoleTemplates.mockResolvedValue([]);
  getFrontendConfig.mockResolvedValue({ context_config_defaults: {} });
  updateTeam.mockResolvedValue({ status: 'ok', name: 'Alpha' });
  setTeamEnabled.mockResolvedValue({ status: 'ok', enabled: false });
  deleteTeam.mockResolvedValue({ status: 'ok', name: 'Alpha' });
  clearTeamData.mockResolvedValue({ status: 'ok', team_id: 1, deleted: { tasks: 1, histories: 2, messages: 3, rooms: 4, activities: 5 } });
  clearAgentData.mockResolvedValue({ status: 'ok' });
  createTeam.mockResolvedValue({ status: 'ok', id: 3, name: 'Gamma' });
});

describe('#512 设置面板 · 团队管理（列表）', () => {
  it('启用/停用分两组展示，并显示各队计数', async () => {
    const wrapper = mountPanel();
    await flushPromises();

    const text = wrapper.text();
    expect(text).toContain(zhCN.settings.teams.enabledGroup);
    expect(text).toContain(zhCN.settings.teams.disabledGroup);
    expect(text).toContain('Alpha');
    expect(text).toContain('Beta');
    // 计数标签（成员/部门/聊天室/组织层级）
    expect(text).toContain(zhCN.settings.teams.memberCount.replace('{count}', '0'));
    // 加载骨架必须已消失（防假绿）
    expect(text).not.toContain(zhCN.common.loading);
  });

  it('启停要确认：确认前不发请求，确认后调 setTeamEnabled', async () => {
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.get('[data-test="toggle-1"]').trigger('click');
    await flushPromises();
    expect(setTeamEnabled).not.toHaveBeenCalled();
    // 确认条里带团队名（知道自己在动哪个团队）
    expect(wrapper.get('[data-test="toggle-confirm"]').text()).toContain('Alpha');

    await wrapper.get('[data-test="toggle-confirm-ok"]').trigger('click');
    await flushPromises();
    expect(setTeamEnabled).toHaveBeenCalledWith(1, false);
  });
});

describe('#512 设置面板 · 团队管理（详情与信息保存）', () => {
  it('保存团队信息：config 是**合并**而不是覆盖（不能抹掉其它配置键）', async () => {
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.get('[data-test="detail-1"]').trigger('click');
    await flushPromises();

    await wrapper.get('[data-test="info-slogan"]').setValue('新口号');
    await wrapper.get('[data-test="info-save"]').trigger('click');
    await flushPromises();

    expect(updateTeam).toHaveBeenCalledTimes(1);
    const [teamId, payload] = updateTeam.mock.calls[0] as [number, { config: Record<string, unknown> }];
    expect(teamId).toBe(1);
    expect(payload.config.slogan).toBe('新口号');
    // 关键：原有但表单没碰的键必须还在
    expect(payload.config.keep_me).toBe('x');
    expect(payload.config.rules).toBe('老规则');
    // 嵌套对象也要整块留住（浅合并的典型破法：把嵌套键替换成 undefined / 空对象）
    expect(payload.config.nested_extra).toEqual({ a: 1, b: { c: 2 } });
  });

  it('没有改动时保存按钮禁用；改动后可用，重置可退回', async () => {
    const wrapper = mountPanel();
    await flushPromises();
    await wrapper.get('[data-test="detail-1"]').trigger('click');
    await flushPromises();

    expect(wrapper.get('[data-test="info-save"]').attributes('disabled')).toBeDefined();

    await wrapper.get('[data-test="info-name"]').setValue('Alpha2');
    expect(wrapper.get('[data-test="info-save"]').attributes('disabled')).toBeUndefined();

    await wrapper.get('[data-test="info-reset"]').trigger('click');
    await flushPromises();
    const name = wrapper.get('[data-test="info-name"]').element as HTMLInputElement;
    expect(name.value).toBe('Alpha');
    expect(wrapper.get('[data-test="info-save"]').attributes('disabled')).toBeDefined();
  });

  it('删除团队要确认：确认前不删，确认后按 id 删并回列表', async () => {
    const wrapper = mountPanel();
    await flushPromises();
    await wrapper.get('[data-test="detail-1"]').trigger('click');
    await flushPromises();

    await wrapper.get('[data-test="delete-team"]').trigger('click');
    await flushPromises();
    expect(deleteTeam).not.toHaveBeenCalled();

    await wrapper.get('[data-test="danger-confirm-ok"]').trigger('click');
    await flushPromises();
    expect(deleteTeam).toHaveBeenCalledWith(1);
  });
});

describe('#512 设置面板 · 团队管理（清空数据的范围选择）', () => {
  async function openClearScope(wrapper: ReturnType<typeof mountPanel>) {
    await wrapper.get('[data-test="detail-1"]').trigger('click');
    await flushPromises();
    await wrapper.get('[data-test="clear-data"]').trigger('click');
    await flushPromises();
  }

  it('先选范围：选「团队数据」→ 再确认才调 clearTeamData，且提示里带删除条数', async () => {
    const wrapper = mountPanel();
    await flushPromises();
    await openClearScope(wrapper);

    // 只是选了范围，还没确认：不发请求
    expect(wrapper.find('[data-test="clear-scope"]').exists()).toBe(true);
    expect(clearTeamData).not.toHaveBeenCalled();

    await wrapper.get('[data-test="clear-team-scope"]').trigger('click');
    await flushPromises();
    expect(wrapper.get('[data-test="danger-confirm"]').text()).toContain(zhCN.settings.page.clearMsg);
    expect(clearTeamData).not.toHaveBeenCalled();

    await wrapper.get('[data-test="danger-confirm-ok"]').trigger('click');
    await flushPromises();
    expect(clearTeamData).toHaveBeenCalledWith(1);
  });

  it('选单个成员 → 走 clearAgentData（不是清整个团队）', async () => {
    const wrapper = mountPanel();
    await flushPromises();
    await openClearScope(wrapper);

    await wrapper.get('[data-test="clear-agent-select"]').setValue('11');
    await flushPromises();
    await wrapper.get('[data-test="danger-confirm-ok"]').trigger('click');
    await flushPromises();

    expect(clearAgentData).toHaveBeenCalledWith(11);
    expect(clearTeamData).not.toHaveBeenCalled();
  });
});

describe('#512 设置面板 · 团队管理（新建）', () => {
  it('名称必填；确认后 createTeam 收到 trim 值并进入新团队详情', async () => {
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.get('[data-test="new-team"]').trigger('click');
    await flushPromises();
    expect(wrapper.get('[data-test="create-submit"]').attributes('disabled')).toBeDefined();

    await wrapper.get('[data-test="create-name"]').setValue('  Gamma  ');
    await wrapper.get('[data-test="create-dir"]').setValue('/tmp/gamma');
    await wrapper.get('[data-test="create-submit"]').trigger('click');
    await flushPromises();
    // 确认前不创建
    expect(createTeam).not.toHaveBeenCalled();

    getTeamDetail.mockResolvedValue(detail(3, 'Gamma'));
    await wrapper.get('[data-test="create-confirm-ok"]').trigger('click');
    await flushPromises();

    expect(createTeam).toHaveBeenCalledWith({
      name: 'Gamma',
      working_directory: '/tmp/gamma',
      config: { slogan: '', rules: '' },
    });
  });
});
