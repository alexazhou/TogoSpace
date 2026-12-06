import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import { createI18n } from 'vue-i18n';
import { createMemoryHistory, createRouter } from 'vue-router';
import { ref } from 'vue';
import zhCN from '../../locales/zh-CN.json';
import type { AgentTask } from '../../types';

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

vi.mock('../composables/useMobileRuntime', () => ({
  useMobileRuntime: () => ({
    teamId: ref(2),
    ready: ref(true),
    error: ref(''),
    switchTeam: vi.fn(),
  }),
}));

vi.mock('../../realtime/selectors', () => ({
  useTeamAgents: () => ref([
    { id: 7, name: 'alice', i18n: {}, model: 'test-model', status: 'idle' },
    { id: 8, name: 'bob', i18n: {}, model: 'test-model', status: 'idle' },
  ]),
}));

// eslint-disable-next-line import/first
import MobileTasksPage from '../pages/MobileTasksPage.vue';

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
