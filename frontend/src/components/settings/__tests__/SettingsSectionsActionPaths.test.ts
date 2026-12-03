// #399「SettingsPage 降为纯布局」的交互路径判据。
// 背景：弹窗与动作从页面下沉到各 Section 后，核心风险是「抽出去了但路径断了」。
// 本文件在 DOM 层面点通 5 条路径（建团队 / 启用停用 / 删除团队 / 备份数据库 / 导出团队预设），
// 判据只断言「用户可观察到的结果」：点了哪个按钮 → 是否弹出/切到预期界面 → 是否真的调了作业 API。
// 这 5 条路径此前无任何自动化覆盖（原页面也没有），本文件为新增，未删除或改动任何既有用例。
import { describe, expect, it, vi, afterEach, beforeEach } from 'vitest';
import { defineComponent, h, ref } from 'vue';
import { mount } from '@vue/test-utils';
import i18n from '../../../i18n';
import { teams as teamStoreTeams } from '../../../teamStore';
import type { TeamDetail, TeamSummary } from '../../../types';

const apiMocks = vi.hoisted(() => ({
  getAgentsByTeamId: vi.fn(),
  getDeptTree: vi.fn(),
  getFrontendConfig: vi.fn(),
  getRoleTemplates: vi.fn(),
  getTeamDetail: vi.fn(),
  getTeamPresetExport: vi.fn(),
  getTeams: vi.fn(),
  backupDatabase: vi.fn(),
  clearTeamData: vi.fn(),
  createTeam: vi.fn(),
  deleteTeam: vi.fn(),
  updateTeam: vi.fn(),
}));

vi.mock('../../../api', async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>();
  const merged: Record<string, unknown> = { ...actual };
  for (const key of Object.keys(apiMocks)) {
    merged[key] = (apiMocks as Record<string, unknown>)[key];
  }
  return merged;
});

vi.mock('vue-router', async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>();
  return {
    ...actual,
    useRoute: () => ({ params: { teamId: '2' }, query: {} }),
    useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  };
});

const SystemMaintenanceSection = (await import('../SystemMaintenanceSection.vue')).default;
const TeamsSettingsSection = (await import('../TeamsSettingsSection.vue')).default;

function overlay(): HTMLElement | null {
  return document.body.querySelector('.ui-modal__overlay');
}

/** 等到 watch/异步加载落地（多个微任务 + 一次宏任务）。 */
async function flush(times = 8): Promise<void> {
  for (let i = 0; i < times; i += 1) {
    await new Promise((resolve) => setTimeout(resolve, 0));
  }
}

function summary(id: number, name: string, enabled = true): TeamSummary {
  return { id, name, enabled, updated_at: '', i18n: {} } as unknown as TeamSummary;
}

function teamDetail(id: number, name: string): TeamDetail {
  return {
    id,
    name,
    enabled: true,
    config: {},
    working_directory: '',
    i18n: {},
    dept_tree: null,
    agents: [],
    rooms: [],
  } as unknown as TeamDetail;
}

beforeEach(() => {
  // 段内会拉团队概览/部门树/成员，给最小可用形状，避免无关的 undefined 报错刷屏
  apiMocks.getAgentsByTeamId.mockResolvedValue([]);
  apiMocks.getDeptTree.mockResolvedValue(null);
  apiMocks.getFrontendConfig.mockResolvedValue({});
  apiMocks.getRoleTemplates.mockResolvedValue([]);
  apiMocks.getTeamDetail.mockResolvedValue(teamDetail(1, 'Alpha'));
  apiMocks.getTeams.mockResolvedValue([]);
});

afterEach(() => {
  document.body.innerHTML = '';
  teamStoreTeams.value = [];
  vi.clearAllMocks();
});

describe('#399 路径「备份数据库」在 SystemMaintenanceSection 内闭合', () => {
  it('点备份 → 段内弹确认框 → 确认后直接调 backupDatabase', async () => {
    apiMocks.backupDatabase.mockResolvedValue({ backup_file_name: 'demo.db' });
    const wrapper = mount(SystemMaintenanceSection, {
      props: { breadcrumbItems: [] },
      global: { plugins: [i18n] },
      attachTo: document.body,
    });

    expect(overlay()).toBeNull();
    await wrapper.findAll('button.secondary-button')[0].trigger('click');
    await flush();
    expect(overlay()).not.toBeNull();
    expect(document.body.querySelector('.confirm-dialog')).not.toBeNull();

    (document.body.querySelector('.confirm-actions .secondary-button') as HTMLElement).click();
    await flush();
    expect(apiMocks.backupDatabase).toHaveBeenCalledTimes(1);
  });
});

describe('#399 路径「导出团队预设」在 SystemMaintenanceSection 内闭合', () => {
  it('点导出 → 段内弹 TeamPresetExportDialog', async () => {
    teamStoreTeams.value = [summary(1, 'Alpha')];
    const wrapper = mount(SystemMaintenanceSection, {
      props: { breadcrumbItems: [] },
      global: { plugins: [i18n] },
      attachTo: document.body,
    });
    await flush();

    const buttons = wrapper.findAll('button.secondary-button');
    await buttons[buttons.length - 1].trigger('click');
    await flush();
    expect(overlay()).not.toBeNull();
    expect(document.body.querySelector('.team-export-dialog')).not.toBeNull();
  });
});

describe('#399 路径「建团队」在 TeamsSettingsSection 内闭合', () => {
  it('点新建团队 → 段内切到 TeamCreateSection，不需要页面参与', async () => {
    const wrapper = mount(TeamsSettingsSection, {
      props: { breadcrumbItems: [], detailTeamId: null },
      global: { plugins: [i18n] },
      attachTo: document.body,
    });
    await flush();

    const createButton = wrapper.findAll('button').find((button) => button.text().includes('新建'));
    expect(createButton).toBeTruthy();
    await createButton!.trigger('click');
    await flush();

    expect(wrapper.find('#teams').exists()).toBe(false);
    expect(wrapper.find('#team-create').exists() || wrapper.text().includes('创建')).toBe(true);
  });
});

describe('#399 路径「删除团队 / 启用停用」在 TeamsSettingsSection 内闭合', () => {
  it('点删除 → 段内弹确认框', async () => {
    apiMocks.getTeamDetail.mockResolvedValue(teamDetail(2, 'Beta'));
    const wrapper = mount(TeamsSettingsSection, {
      props: { breadcrumbItems: [], detailTeamId: 2 },
      global: { plugins: [i18n] },
      attachTo: document.body,
    });
    await flush(12);

    const deleteButton = wrapper.find('.team-delete-button');
    expect(deleteButton.exists()).toBe(true);
    await deleteButton.trigger('click');
    await flush();
    expect(overlay()).not.toBeNull();
  });

  it('切 ToggleSwitch → 段内弹启用/停用确认框（不再经页面转发事件）', async () => {
    teamStoreTeams.value = [summary(2, 'Beta')];
    apiMocks.getTeamDetail.mockResolvedValue(teamDetail(2, 'Beta'));
    const wrapper = mount(TeamsSettingsSection, {
      props: { breadcrumbItems: [], detailTeamId: 2 },
      global: { plugins: [i18n] },
      attachTo: document.body,
    });
    await flush(12);

    const toggles = wrapper.findAllComponents({ name: 'ToggleSwitch' });
    expect(toggles.length).toBeGreaterThan(0);
    toggles[0].vm.$emit('toggle', false);
    await flush();
    expect(overlay()).not.toBeNull();
  });
});

describe('#399 行为不变③ 的差异点：离开 teams 段后页面 selectedTeamDetail 的残留', () => {
  it('重新以「无团队 id」进入 teams 段时会被立即清空（面包屑不会显示过期团队名）', async () => {
    const staleDetail = teamDetail(2, 'Beta');
    const wrapper = mount(TeamsSettingsSection, {
      props: {
        breadcrumbItems: [{ key: 'settings', label: '设置', current: false }, { key: 'teams', label: '团队', current: true }],
        detailTeamId: null,
        selectedTeamDetail: staleDetail,
      },
      global: { plugins: [i18n] },
    });
    await flush(12);

    // defineModel 写回页面 ref：显式 null
    const emitted = wrapper.emitted('update:selectedTeamDetail');
    // 注意：tsconfig target/lib 为 ES2020，不能用 Array.prototype.at（ES2022），否则 build 的 vue-tsc 报 TS2550
    expect(emitted?.[emitted.length - 1]?.[0]).toBeNull();
  });
});

// #454：详情视图打不开（`TypeError: Cannot read properties of null (reading 'name')`）。
// 真实父组件用 `v-model:selected-team-detail` 绑定 `TeamsSettingsSection`，此时 `selectedTeamDetail`
// 是 defineModel 引用：Vue 3.5 的 useModel 在「父组件传了 v-model」时 setter 只 emit、不更新本地值，
// 本地值要等父组件 props 回流才同步。上面已有用例都是「只传 props、不传 v-model 监听」，走的是
// useModel 的 `localValue = value` 分支，因此**写后立刻回读拿到的是新值**，把这条路径的缺陷全遮住了。
// 本用例按真实用法（v-model + 父组件持 ref）挂载，才能覆盖「详情写后立刻回读」的语义差异。
describe('#454 详情视图在真实 v-model 绑定下可打开', () => {
  const VModelHost = defineComponent({
    props: { detailTeamId: { type: Number, default: null } },
    setup(props) {
      const selected = ref<TeamDetail | null>(null);
      return () => h(TeamsSettingsSection, {
        breadcrumbItems: [],
        detailTeamId: props.detailTeamId,
        selectedTeamDetail: selected.value,
        'onUpdate:selectedTeamDetail': (value: TeamDetail | null) => {
          selected.value = value;
        },
      });
    },
  });

  it('父组件 v-model 绑定时，detailTeamId 有值即渲染详情（不再抛 TypeError 静默失败）', async () => {
    teamStoreTeams.value = [summary(2, 'Beta')];
    apiMocks.getTeamDetail.mockResolvedValue(teamDetail(2, 'Beta'));

    const wrapper = mount(VModelHost, {
      props: { detailTeamId: 2 },
      global: { plugins: [i18n] },
      attachTo: document.body,
    });
    await flush(12);

    // 用户可观察结果：详情区渲染出来（危险动作与详情栈只在详情视图出现，列表页没有）
    expect(apiMocks.getTeamDetail).toHaveBeenCalledWith(2);
    expect(wrapper.find('.team-detail-stack').exists()).toBe(true);
    expect(wrapper.find('.team-delete-button').exists()).toBe(true);
  });
});
