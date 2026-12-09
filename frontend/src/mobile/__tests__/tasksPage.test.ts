import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import { createI18n } from 'vue-i18n';
import { createMemoryHistory, createRouter } from 'vue-router';
import { ref } from 'vue';
import zhCN from '../../locales/zh-CN.json';
import type { AgentTask } from '../../types';
import { useMobileTheme } from '../composables/useMobileTheme';

/**
 * #502 标准 1–5 的页面级判据（挂真页面，只把网络/运行时依赖替换掉）：
 * 分组可区分、分批不丢不重、空态/失败态可读、详情经路由直达、详情失败回退列表快照。
 *
 * 判据刻意避开「实现细节」：断言用户看得见的东西（行数、文案、路由、调用参数），
 * 不断言内部 ref 名。
 */

const getTeamTasks = vi.fn();
const getTaskDetail = vi.fn();

vi.mock('../../api', () => ({
  getTeamTasks: (...args: unknown[]) => getTeamTasks(...args),
  getTaskDetail: (...args: unknown[]) => getTaskDetail(...args),
}));

/**
 * 运行时状态做成**同一份且可改**：`teamId` 是 ref，可以在用例里直接改它来模拟
 * 「团队在别处被切换」——只有这样才验得出「任务列表跟着新团队重拉」，
 * 若 mock 成固定 ref，这类判据就永远恒绿。每条用例前由 `beforeEach` 复位成团队 2。
 */
vi.mock('../composables/useMobileRuntime', async () => {
  const { ref } = await import('vue');
  const state = {
    teamId: ref<number | null>(2),
    switchTeam: vi.fn(async (next: number) => {
      state.teamId.value = next;
    }),
  };
  return {
    useMobileRuntime: () => ({
      teamId: state.teamId,
      ready: ref(true),
      error: ref(''),
      switchTeam: state.switchTeam,
    }),
  };
});

vi.mock('../../realtime/selectors', () => ({
  useTeamAgents: () => ref([
    { id: 7, name: 'alice', i18n: {}, model: 'test-model', status: 'idle' },
    { id: 8, name: 'bob', i18n: {}, model: 'test-model', status: 'idle' },
  ]),
}));

// eslint-disable-next-line import/first
import MobileTasksPage from '../pages/MobileTasksPage.vue';
// eslint-disable-next-line import/first
import { useMobileRuntime } from '../composables/useMobileRuntime';

/** 拿到被 mock 的同一份运行时状态（`useMobileRuntime()` 每次返回同一个 teamId ref）。 */
const runtime = useMobileRuntime() as unknown as {
  teamId: { value: number | null };
  switchTeam: ReturnType<typeof vi.fn>;
};

function makeTask(overrides: Partial<AgentTask> & Pick<AgentTask, 'id' | 'status' | 'title'>): AgentTask {
  return {
    team_id: 2,
    description: '',
    assignee_id: 7,
    creator_id: 7,
    reviewer_id: null,
    priority: 'NORMAL',
    parent_id: null,
    depends_on: [],
    room_id: null,
    created_at: '2026-12-06T10:00:00',
    updated_at: '2026-12-06T10:00:00',
    ...overrides,
  } as AgentTask;
}

function makeI18n() {
  return createI18n({ legacy: false, locale: 'zh-CN', messages: { 'zh-CN': zhCN } });
}

async function mountPage(initialLocation = '/tasks', props: { taskId?: number } = {}) {
  const i18n = makeI18n();
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/tasks', name: 'mobile-tasks', component: { template: '<div />' } },
      { path: '/tasks/:taskId(\\d+)', name: 'mobile-task-detail', component: { template: '<div />' } },
      { path: '/rooms', name: 'mobile-rooms', component: { template: '<div />' } },
    ],
  });
  await router.push(initialLocation);
  await router.isReady();

  const wrapper = mount(MobileTasksPage, {
    props,
    global: { plugins: [i18n, router] },
  });
  await flushPromises();
  return { wrapper, router, t: i18n.global.t };
}

beforeEach(() => {
  getTeamTasks.mockReset();
  getTaskDetail.mockReset();
  runtime.teamId.value = 2;
  runtime.switchTeam.mockClear();
  // 主题是模块级状态，别的用例可能留下暗色；顶栏主题按钮的文案随它变，
  // 逐条用例先钉回亮色，断言才不会看别人的脸色。
  useMobileTheme().setMode('light');
});

describe('mobile 任务页 · 列表', () => {
  it('拉的是「含已结束」的全量：includeClosed=true、limit=后端上限（否则已结束分组永远是空的）', async () => {
    getTeamTasks.mockResolvedValue([]);
    await mountPage();
    expect(getTeamTasks).toHaveBeenCalledWith(2, true, 1000);
  });

  it('进行中与已结束分成两组、各自带条数，两组任务都出现在页面上', async () => {
    getTeamTasks.mockResolvedValue([
      makeTask({ id: 1, status: 'IN_PROGRESS', title: '在做的事' }),
      makeTask({ id: 2, status: 'WAIT_REVIEW', title: '等验收的事' }),
      makeTask({ id: 3, status: 'DONE', title: '做完的事' }),
      makeTask({ id: 4, status: 'CANCELLED', title: '取消的事' }),
    ]);
    const { wrapper, t } = await mountPage();

    const text = wrapper.text();
    expect(text).toContain(t('agent.taskListOpenCount', { count: 2 }));
    expect(text).toContain(t('agent.taskListClosedCount', { count: 2 }));
    expect(text).toContain(t('console.taskSummary', { count: 4 }));
    expect(text).toContain('在做的事');
    expect(text).toContain('等验收的事');
    expect(text).toContain('做完的事');
    expect(text).toContain('取消的事');
  });

  it('条数多时能翻到底，且不丢项不重复（55 条：先 30，点一次「显示更多」后 55）', async () => {
    const list = Array.from({ length: 55 }, (_, index) => makeTask({
      id: index + 1,
      status: 'IN_PROGRESS',
      title: `任务-${index + 1}`,
    }));
    getTeamTasks.mockResolvedValue(list);
    const { wrapper } = await mountPage();

    expect(wrapper.findAll('.mx-task-row')).toHaveLength(30);

    const more = wrapper.find('.mx-tasks__more');
    expect(more.exists()).toBe(true);
    await more.trigger('click');
    await flushPromises();

    const rows = wrapper.findAll('.mx-task-row');
    expect(rows).toHaveLength(55);
    const titles = rows.map((row) => row.find('.mx-task-row__title').text());
    expect(new Set(titles).size).toBe(55);
    expect(wrapper.find('.mx-tasks__more').exists()).toBe(false);
  });

  it('空态：没有任务时给明确提示，不白屏', async () => {
    getTeamTasks.mockResolvedValue([]);
    const { wrapper, t } = await mountPage();
    expect(wrapper.text()).toContain(t('console.noTasks'));
    expect(wrapper.findAll('.mx-task-row')).toHaveLength(0);
  });

  it('失败态：接口失败有可读提示，并给出可点的重试（重试成功后正常渲染）', async () => {
    getTeamTasks.mockRejectedValueOnce(new Error('boom'));
    getTeamTasks.mockResolvedValueOnce([makeTask({ id: 1, status: 'IN_PROGRESS', title: '恢复后的任务' })]);

    const { wrapper, t } = await mountPage();
    expect(wrapper.text()).toContain(t('console.tasksLoadFailed'));

    const retry = wrapper.find('.mx-tasks__retry');
    expect(retry.exists()).toBe(true);
    await retry.trigger('click');
    await flushPromises();

    expect(wrapper.text()).toContain('恢复后的任务');
    expect(wrapper.text()).not.toContain(t('console.tasksLoadFailed'));
  });
});

describe('mobile 任务页 · 详情（路由级）', () => {
  it('深链 `/tasks/:id` 直达详情：拉详情接口并渲染标题/状态/执行人（标准 2、3）', async () => {
    getTeamTasks.mockResolvedValue([makeTask({ id: 5, status: 'IN_PROGRESS', title: '被深链的任务' })]);
    getTaskDetail.mockResolvedValue(makeTask({
      id: 5,
      status: 'IN_PROGRESS',
      title: '被深链的任务',
      description: '## 说明标题\n详细说明正文',
      reviewer_id: 8,
      current_owner_name: '李哥',
    }));

    const { wrapper, t } = await mountPage('/tasks/5', { taskId: 5 });

    expect(getTaskDetail).toHaveBeenCalledWith(5);
    expect(wrapper.find('.mx-page--detail').exists()).toBe(true);
    const text = wrapper.text();
    expect(text).toContain('被深链的任务');
    expect(text).toContain(t('agent.taskStatus.IN_PROGRESS'));
    expect(text).toContain('alice'); // 执行人（assignee_id=7）
    expect(text).toContain('bob'); // 验收人（reviewer_id=8）
    expect(text).toContain('详细说明正文');
    expect(text).not.toContain('## 说明标题'); // Markdown 符号不透传
    expect(text).toContain(t('agent.taskCreatedAtLabel'));
  });

  it('点列表行会跳到详情路由并带上正确的 taskId', async () => {
    getTeamTasks.mockResolvedValue([makeTask({ id: 42, status: 'IN_PROGRESS', title: '点进来的任务' })]);

    const { wrapper, router } = await mountPage();
    await wrapper.find('.mx-task-row').trigger('click');
    await flushPromises();

    expect(router.currentRoute.value.name).toBe('mobile-task-detail');
    expect(router.currentRoute.value.params.taskId).toBe('42');
  });

  it('路由参数变化（列表 → 详情）时会重新拉详情，不留上一次的内容', async () => {
    getTeamTasks.mockResolvedValue([
      makeTask({ id: 6, status: 'WAIT_REVIEW', title: '任务六' }),
      makeTask({ id: 9, status: 'DONE', title: '任务九' }),
    ]);
    getTaskDetail.mockImplementation(async (id: number) => makeTask({
      id,
      status: id === 9 ? 'DONE' : 'WAIT_REVIEW',
      title: `任务 ${id} 的详情`,
    }));

    const { wrapper } = await mountPage();
    await wrapper.setProps({ taskId: 6 });
    await flushPromises();
    expect(getTaskDetail).toHaveBeenLastCalledWith(6);
    expect(wrapper.text()).toContain('任务 6 的详情');

    await wrapper.setProps({ taskId: 9 });
    await flushPromises();
    expect(getTaskDetail).toHaveBeenLastCalledWith(9);
    expect(wrapper.text()).toContain('任务 9 的详情');
    expect(wrapper.text()).not.toContain('任务 6 的详情');
  });

  it('详情接口失败时回退到列表快照并给提示，不出现空白页或永久 loading（标准 2、4）', async () => {
    getTeamTasks.mockResolvedValue([makeTask({ id: 6, status: 'WAIT_REVIEW', title: '详情会挂的任务' })]);
    getTaskDetail.mockRejectedValue(new Error('detail down'));

    const { wrapper, t } = await mountPage('/tasks/6', { taskId: 6 });

    expect(wrapper.find('.mx-page--detail').exists()).toBe(true);
    const text = wrapper.text();
    expect(text).toContain('详情会挂的任务'); // 列表快照垫屏
    expect(text).toContain(t('agent.taskDetailLoadFailed')); // 明确提示
    expect(text).not.toContain(t('common.loading')); // 不是一直 loading
  });
});

describe('mobile 任务页 · 筛选 chips（#508）', () => {
  const mixed = [
    makeTask({ id: 1, status: 'IN_PROGRESS', title: '在做一' }),
    makeTask({ id: 2, status: 'IN_PROGRESS', title: '在做二' }),
    makeTask({ id: 3, status: 'WAIT_REVIEW', title: '等验收' }),
    makeTask({ id: 4, status: 'DONE', title: '做完了' }),
    makeTask({ id: 5, status: 'ON_HOLD', title: '暂停中' }),
  ];

  it('三档 chip 都渲染，括号里是该档真实条数（不是写死的数字）', async () => {
    getTeamTasks.mockResolvedValue(mixed);
    const { wrapper, t } = await mountPage();

    const chips = wrapper.findAll('.mx-filters__chip');
    // mixed 里未结束 4 条（2 进行中 + 1 待验收 + 1 暂停），验收 1 条，全部 5 条
    expect(chips.map((chip) => chip.text().replace(/\s+/g, ''))).toEqual([
      `${t('agent.taskFilterAll')}(5)`,
      `${t('agent.taskFilterOpen')}(4)`,
      `${t('agent.taskChipReview')}(1)`,
    ]);
    // 默认落在 all
    expect(chips[0].attributes('aria-pressed')).toBe('true');
  });

  it('点「在办」：只剩未结束的行（含暂停），条数与 chip 上的数字一致', async () => {
    getTeamTasks.mockResolvedValue(mixed);
    const { wrapper, router } = await mountPage();

    await wrapper.findAll('.mx-filters__chip')[1].trigger('click');
    await flushPromises();

    const rows = wrapper.findAll('.mx-task-row');
    expect(rows).toHaveLength(4);
    expect(rows.map((row) => row.find('.mx-task-row__title').text()))
      .toEqual(['在做一', '在做二', '等验收', '暂停中']);
    expect(router.currentRoute.value.query.filter).toBe('open');
  });

  it('点 Review：命中待验收/验收中两态（含 REVIEWING），不含其他状态', async () => {
    getTeamTasks.mockResolvedValue([...mixed, makeTask({ id: 6, status: 'REVIEWING', title: '验收中' })]);
    const { wrapper } = await mountPage();

    await wrapper.findAll('.mx-filters__chip')[2].trigger('click');
    await flushPromises();

    const titles = wrapper.findAll('.mx-task-row').map((row) => row.find('.mx-task-row__title').text());
    expect(titles).toEqual(['等验收', '验收中']);
  });

  it('带 ?filter=review 直达：进页面就是筛好的（深链/返回都能恢复）', async () => {
    getTeamTasks.mockResolvedValue(mixed);
    const { wrapper } = await mountPage('/tasks?filter=review');

    expect(wrapper.findAll('.mx-task-row')).toHaveLength(1);
    expect(wrapper.findAll('.mx-filters__chip')[2].attributes('aria-pressed')).toBe('true');
  });

  it('脏 query（?filter=done）不会把列表清空，按 all 处理', async () => {
    getTeamTasks.mockResolvedValue(mixed);
    const { wrapper } = await mountPage('/tasks?filter=done');
    expect(wrapper.findAll('.mx-task-row')).toHaveLength(5);
    expect(wrapper.findAll('.mx-filters__chip')[0].attributes('aria-pressed')).toBe('true');
  });

  it('筛选后为空要给「该筛选下暂无任务」，不能复用「暂无任务」（那是真没数据）', async () => {
    getTeamTasks.mockResolvedValue([makeTask({ id: 1, status: 'DONE', title: '只有已完成' })]);
    const { wrapper, t } = await mountPage('/tasks?filter=open');

    expect(wrapper.findAll('.mx-task-row')).toHaveLength(0);
    expect(wrapper.text()).toContain(t('agent.taskFilterEmpty'));
    expect(wrapper.text()).not.toContain(t('console.noTasks'));
    // chip 仍然在（用户能切回去），且数字是真实 0
    expect(wrapper.findAll('.mx-filters__chip')[1].text()).toContain('(0)');
  });

  /**
   * #515 的真实缺陷（参考图形态）：只有一条 `ON_HOLD` 任务时，
   * 旧口径 chips 显示「进行中 (0) / 验收 (0)」而分组写「在办 1 个」——互相矛盾。
   * 修后：第二档叫「在办」、数字 1，且点开后列表真有 1 行。
   */
  it('只有 ON_HOLD 时：第二档 chip 显示「在办 (1)」且点开有 1 行（不再出现 0 与「在办 1 个」并存）', async () => {
    getTeamTasks.mockResolvedValue([
      makeTask({ id: 446, status: 'ON_HOLD', title: '挂起的任务' }),
      makeTask({ id: 447, status: 'DONE', title: '已完成的任务' }),
    ]);
    const { wrapper, t } = await mountPage();

    const chips = wrapper.findAll('.mx-filters__chip');
    expect(chips[1].text()).toBe(`${t('agent.taskFilterOpen')} (1)`);
    expect(wrapper.text()).toContain(t('agent.taskListOpenCount', { count: 1 }));

    await chips[1].trigger('click');
    await flushPromises();
    expect(wrapper.findAll('.mx-task-row')).toHaveLength(1);
    expect(wrapper.find('.mx-task-row__title').text()).toBe('挂起的任务');
  });

  it('#508 的旧链接 `?filter=in_progress` 仍然可用（别名映射到「在办」）', async () => {
    getTeamTasks.mockResolvedValue([
      makeTask({ id: 1, status: 'IN_PROGRESS', title: '在做的事' }),
      makeTask({ id: 2, status: 'DONE', title: '做完的事' }),
    ]);
    const { wrapper } = await mountPage('/tasks?filter=in_progress');

    expect(wrapper.findAll('.mx-task-row')).toHaveLength(1);
    expect(wrapper.findAll('.mx-filters__chip')[1].attributes('aria-pressed')).toBe('true');
  });

  it('真的没有任务时：不给筛选 chip（一排 0 会让人误以为筛掉了数据），照旧给「暂无任务」', async () => {
    getTeamTasks.mockResolvedValue([]);
    const { wrapper, t } = await mountPage();
    expect(wrapper.find('.mx-filters').exists()).toBe(false);
    expect(wrapper.text()).toContain(t('console.noTasks'));
  });

  it('加载中/失败时不渲染 chip（失败时一排 0 会掩盖真实错误）', async () => {
    getTeamTasks.mockRejectedValueOnce(new Error('boom'));
    const { wrapper, t } = await mountPage();
    expect(wrapper.text()).toContain(t('console.tasksLoadFailed'));
    expect(wrapper.find('.mx-filters').exists()).toBe(false);
  });

  it('进详情再返回，筛选条件不丢（返回后仍是 Review 档，行数仍是 1）', async () => {
    getTeamTasks.mockResolvedValue(mixed);
    getTaskDetail.mockImplementation(async (id: number) => makeTask({
      id,
      status: 'WAIT_REVIEW',
      title: '等验收',
    }));

    const { wrapper, router } = await mountPage('/tasks?filter=review');
    expect(wrapper.findAll('.mx-task-row')).toHaveLength(1);

    await wrapper.find('.mx-task-row').trigger('click');
    await flushPromises();
    expect(router.currentRoute.value.name).toBe('mobile-task-detail');

    router.back();
    await flushPromises();
    await flushPromises();

    expect(router.currentRoute.value.name).toBe('mobile-tasks');
    expect(router.currentRoute.value.query.filter).toBe('review');
    expect(wrapper.findAll('.mx-task-row')).toHaveLength(1);
    expect(wrapper.findAll('.mx-filters__chip')[2].attributes('aria-pressed')).toBe('true');
  });

  it('切档会把分批游标归零（否则新档超过一屏时会沿用上一档的「显示更多」进度）', async () => {
    // 40 条里 35 条未结束、5 条已结束：两个集合都超过一屏（PAGE_STEP=30），
    // 只有真的把游标归零，「在办」档才会回到 30 行而不是沿用上一档已展开的 40 行。
    const many = Array.from({ length: 40 }, (_, index) => makeTask({
      id: index + 1,
      status: index < 35 ? 'IN_PROGRESS' : 'DONE',
      title: `任务-${index + 1}`,
    }));
    getTeamTasks.mockResolvedValue(many);
    const { wrapper } = await mountPage();

    // all 档首屏 = 在办组 30 行 + 已结束组 5 行
    expect(wrapper.findAll('.mx-task-row')).toHaveLength(35);
    // 点一次「显示更多」把在办组的游标推到 35（两组合计 40 行）
    await wrapper.find('.mx-tasks__more').trigger('click');
    await flushPromises();
    expect(wrapper.findAll('.mx-task-row')).toHaveLength(40);

    await wrapper.findAll('.mx-filters__chip')[1].trigger('click');
    await flushPromises();
    await flushPromises();
    expect(wrapper.findAll('.mx-task-row')).toHaveLength(30);
    expect(wrapper.find('.mx-tasks__more').text()).toContain('5');
  });
});

describe('mobile 任务页 · 分组空态（#509：修 #502 遗留的文案自相矛盾）', () => {
  it('只剩已完成/已取消时：不再出现「暂无已完成任务。」（旧文案会与下面的行数直接矛盾）', async () => {
    getTeamTasks.mockResolvedValue([
      makeTask({ id: 1, status: 'DONE', title: '做完的事' }),
      makeTask({ id: 2, status: 'CANCELLED', title: '取消的事' }),
    ]);
    const { wrapper, t } = await mountPage();
    const text = wrapper.text();

    // 旧文案必须消失，且这份数据里它本来就不该出现（文案说"暂无已完成"，可下面就有两条）
    expect(text).not.toContain(t('agent.taskFilterNoTasksDone'));
    // 在办组为空 ⇒ 只在该组内说「暂无在办任务。」
    expect(text).toContain(t('agent.taskListActiveEmpty'));
    // 已结束组有行 ⇒ 不但不能出现「暂无已结束」，还要真的渲染出两行
    expect(text).not.toContain(t('agent.taskListClosedEmpty'));
    expect(wrapper.findAll('.mx-task-row')).toHaveLength(2);
    expect(text).toContain('做完的事');
    expect(text).toContain('取消的事');
  });

  it('组内空态只出现在「确实为空」的那一组内（有行的组不出现）', async () => {
    getTeamTasks.mockResolvedValue([
      makeTask({ id: 1, status: 'IN_PROGRESS', title: '在做的事' }),
      makeTask({ id: 2, status: 'DONE', title: '做完的事' }),
    ]);
    const { wrapper, t } = await mountPage('/tasks?filter=open');

    // 「在办」档：在办组有 1 行、已结束组为空
    const groups = wrapper.findAll('.mx-tasks__group');
    expect(groups).toHaveLength(2);
    expect(groups[0].find('.mx-tasks__group-empty').exists()).toBe(false);
    expect(groups[0].findAll('.mx-task-row')).toHaveLength(1);
    expect(groups[1].find('.mx-tasks__group-empty').text()).toBe(t('agent.taskListClosedEmpty'));
  });

  it('整页有数据但当前档一条都没有：仍是「该筛选下暂无任务」，不进分组（不出现任何组内空态）', async () => {
    getTeamTasks.mockResolvedValue([makeTask({ id: 1, status: 'DONE', title: '做完的事' })]);
    const { wrapper, t } = await mountPage('/tasks?filter=review');

    expect(wrapper.text()).toContain(t('agent.taskFilterEmpty'));
    expect(wrapper.find('.mx-tasks__group').exists()).toBe(false);
    expect(wrapper.text()).not.toContain(t('agent.taskListActiveEmpty'));
    expect(wrapper.text()).not.toContain(t('agent.taskListClosedEmpty'));
  });

  it('i18n 收敛：#509 之后不再存在 taskListActiveCount 这个键（两侧语言包同源）', async () => {
    const zh = (await import('../../locales/zh-CN.json')).default as Record<string, Record<string, unknown>>;
    const en = (await import('../../locales/en.json')).default as Record<string, Record<string, unknown>>;
    expect(zh.agent.taskListActiveCount).toBeUndefined();
    expect(en.agent.taskListActiveCount).toBeUndefined();
    expect(typeof zh.agent.taskListOpenCount).toBe('string');
    expect(typeof en.agent.taskListOpenCount).toBe('string');
    // 组内空态两个键两份语言都在
    for (const key of ['taskListActiveEmpty', 'taskListClosedEmpty']) {
      expect(typeof zh.agent[key], key).toBe('string');
      expect(typeof en.agent[key], key).toBe('string');
    }
    // #515 新增的 chip 文案键：两侧都必须有，否则英文界面会掉回 key 名
    expect(typeof zh.agent.taskFilterOpen).toBe('string');
    expect(typeof en.agent.taskFilterOpen).toBe('string');
  });
});

describe('mobile 任务页 · 合并头部（#510）', () => {
  it('标题、条数、筛选 chips、主题按钮收在同一个 header 里；没有团队切换、搜索、新建', async () => {
    getTeamTasks.mockResolvedValue([makeTask({ id: 1, status: 'IN_PROGRESS', title: '在做的事' })]);
    const { wrapper, t } = await mountPage();

    // 不再有独立的顶栏：只剩一个头部。
    expect(wrapper.find('.mx-topbar').exists()).toBe(false);
    const header = wrapper.find('.mx-tasks__header');
    expect(header.exists()).toBe(true);

    // 合并后的头部：标题 + 条数 + 筛选 chips + 主题按钮都在这一个元素里。
    expect(header.find('.mx-page__title').text()).toBe(t('console.taskListTitle'));
    expect(header.find('.mx-page__subtitle').text()).toBe(t('console.taskSummary', { count: 1 }));
    expect(header.find('.mx-filters').exists()).toBe(true);
    expect(header.findAll('.mx-filters__chip')).toHaveLength(3);

    const labels = header.findAll('button').map((button) => button.attributes('aria-label'));
    expect(labels).toContain(t('topbar.switchToDark'));
    // 团队切换整个不渲染（不只是置灰/收起）；搜索与新建任务也不渲染。
    expect(labels).not.toContain(t('topbar.selectTeam'));
    expect(labels).not.toContain(t('console.searchRoomsPlaceholder'));
    expect(labels).not.toContain(t('room.newRoom'));
    expect(wrapper.find('.mx-topbar__team').exists()).toBe(false);
    expect(wrapper.find('.mx-topbar__menu').exists()).toBe(false);
  });

  it('头部只有一道下边框：标题条与筛选条之间不再各画一条分隔线', async () => {
    getTeamTasks.mockResolvedValue([makeTask({ id: 1, status: 'IN_PROGRESS', title: '在做的事' })]);
    const { wrapper } = await mountPage();

    // chips 在 header 内部，而不是 header 之后的兄弟节点。
    const header = wrapper.find('.mx-tasks__header');
    expect(header.find('.mx-filters').exists()).toBe(true);
    expect(wrapper.findAll('.mx-page__header')).toHaveLength(1);
  });

  it('团队在别处被切换后，任务列表仍跟着新团队 id 重拉（数据跟着团队走）', async () => {
    getTeamTasks.mockResolvedValue([makeTask({ id: 1, status: 'IN_PROGRESS', title: '在做的事' })]);
    await mountPage();
    expect(getTeamTasks).toHaveBeenLastCalledWith(2, true, 1000);

    // 模拟在会话列表页切了团队：运行时 teamId 变 3，任务页要跟着重拉。
    runtime.teamId.value = 3;
    await flushPromises();

    expect(getTeamTasks).toHaveBeenLastCalledWith(3, true, 1000);
  });
});
