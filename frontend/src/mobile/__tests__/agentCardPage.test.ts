import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import MobileAgentCardPage from '../pages/MobileAgentCardPage.vue';
import i18n from '../../i18n';
import { applyRealtimeEvent } from '../../realtime/runtimeStore';
import type { AgentActivity, AgentDetail, AgentMemory, AgentTask } from '../../types';

/**
 * Agent 活动卡片页面（#514）。
 *
 * 只 mock 外部世界：后端接口与路由。面板组件、i18n、视图映射全用真的——
 * 这样断言的是「页面真的按 tab 接线」，而不是「我给每个面板都写了 v-if」。
 *
 * 三条关键行为：
 * 1. 默认落在「运行活动」，且五个 tab 都在（需求 1/2）；
 * 2. 未点开的面板不发请求，点过一次之后再切回来不重复请求（懒挂载 + 保活）；
 * 3. 详情失败只显示一行错误，不渲染空面板（避免「空白卡片」被读成「没有数据」）。
 */
const AGENT_ID = 7;

const getAgentDetailMock = vi.fn();
const getAgentActivitiesPageMock = vi.fn();
const getAgentTasksMock = vi.fn();
const getAgentMemoriesMock = vi.fn();
const getAvailableToolsMock = vi.fn();
const getAvailableSkillsMock = vi.fn();
const getFrontendConfigMock = vi.fn();
const updateAgentPropertiesMock = vi.fn();

vi.mock('../../api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api')>()),
  getAgentDetail: (...args: unknown[]) => getAgentDetailMock(...args),
  getAgentActivitiesPage: (...args: unknown[]) => getAgentActivitiesPageMock(...args),
  getAgentTasks: (...args: unknown[]) => getAgentTasksMock(...args),
  getAgentMemories: (...args: unknown[]) => getAgentMemoriesMock(...args),
  getAvailableTools: (...args: unknown[]) => getAvailableToolsMock(...args),
  getAvailableSkills: (...args: unknown[]) => getAvailableSkillsMock(...args),
  getFrontendConfig: (...args: unknown[]) => getFrontendConfigMock(...args),
  updateAgentProperties: (...args: unknown[]) => updateAgentPropertiesMock(...args),
}));

const pushMock = vi.fn();
const backMock = vi.fn();
const replaceMock = vi.fn();

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: pushMock, back: backMock, replace: replaceMock }),
}));

function detail(overrides: Partial<AgentDetail> = {}): AgentDetail {
  return {
    id: AGENT_ID,
    name: 'mock_dev',
    i18n: {},
    employee_number: 3,
    role_template_id: 12,
    model: 'gpt-5-codex@openai',
    team_id: 1,
    status: 'active',
    allow_tools: null,
    allow_skills: ['skill-creator'],
    exec_env: 'container',
    current_container_id: 'a1b2c3d4e5f6',
    container_count: 1,
    containers: [
      {
        record_id: 11,
        agent_id: AGENT_ID,
        container_name: 'ta514',
        container_id: 'a1b2c3d4e5f6',
        image: 'ubuntu:24.04',
        state: 'running',
        is_entered: true,
        created_at: '2026-12-09T01:00:00',
      },
    ],
    ...overrides,
  };
}

function activity(overrides: Partial<AgentActivity> = {}): AgentActivity {
  return {
    id: 101,
    agent_id: AGENT_ID,
    team_id: 1,
    activity_type: 'llm_infer',
    status: 'succeeded',
    title: '',
    detail: '',
    started_at: '2026-12-09 01:00:00',
    duration_ms: 1200,
    metadata: {},
    ...overrides,
  };
}

function task(overrides: Partial<AgentTask> = {}): AgentTask {
  return {
    id: 900,
    team_id: 1,
    title: '手机端 Agent 活动卡片',
    description: '',
    assignee_id: AGENT_ID,
    creator_id: 6,
    reviewer_id: 8,
    status: 'IN_PROGRESS',
    priority: 'HIGH',
    parent_id: null,
    depends_on: [],
    room_id: null,
    created_at: '2026-12-09 01:00:00',
    updated_at: '2026-12-09 02:00:00',
    ...overrides,
  };
}

function memory(overrides: Partial<AgentMemory> = {}): AgentMemory {
  return {
    id: 5,
    team_id: 1,
    agent_id: AGENT_ID,
    title: '变异的等价性',
    summary: '删守卫可能等价',
    content: '正文',
    star_level: 'summary',
    status: 'active',
    tags: ['变异'],
    created_at: '2026-12-09 01:00:00',
    updated_at: '2026-12-09 01:10:00',
    ...overrides,
  };
}

function mountPage() {
  return mount(MobileAgentCardPage, {
    props: { agentId: AGENT_ID },
    global: { plugins: [i18n] },
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  getAgentDetailMock.mockResolvedValue(detail());
  getAgentActivitiesPageMock.mockResolvedValue({ activities: [activity()], hasMore: false });
  getAgentTasksMock.mockResolvedValue([task()]);
  getAgentMemoriesMock.mockResolvedValue([memory()]);
  getAvailableToolsMock.mockResolvedValue([
    { name: 'read_file', category: 'fs', description: '' },
    { name: 'execute_bash', category: 'exec', description: '' },
  ]);
  getAvailableSkillsMock.mockResolvedValue([
    { name: 'skill-creator', is_builtin: true },
  ]);
  getFrontendConfigMock.mockResolvedValue({
    model_slots: [{ key: 'primary', label: 'Primary', model: 'gpt-5-codex@openai' }],
    available_models: [{ model: 'gpt-5-codex@openai', provider: 'openai', label: 'gpt-5-codex' }],
  });
  updateAgentPropertiesMock.mockImplementation(async (_id: number, payload: Record<string, unknown>) =>
    detail(payload as Partial<AgentDetail>),
  );
});

describe('Agent 活动卡片页', () => {
  it('五个维度都在，默认落在「运行活动」并渲染真实活动', async () => {
    const wrapper = mountPage();
    await flushPromises();

    const tabs = wrapper.findAll('.mx-agent-tabs__tab');
    expect(tabs.map((tab) => tab.text())).toEqual(['运行活动', '任务', '记忆', '属性', '容器']);
    expect(tabs[0].attributes('aria-selected')).toBe('true');

    expect(getAgentDetailMock).toHaveBeenCalledWith(AGENT_ID);
    expect(getAgentActivitiesPageMock).toHaveBeenCalledWith(AGENT_ID, { limit: 20 });
    expect(wrapper.find('.agent-activity-item__title').text()).toBe('模型推理');
    expect(wrapper.find('.agent-activity-item__state').attributes('data-status')).toBe('succeeded');
  });

  it('未点开的面板不发请求；点开后切回来不重复请求（懒挂载 + 保活）', async () => {
    const wrapper = mountPage();
    await flushPromises();

    expect(getAgentTasksMock).not.toHaveBeenCalled();
    expect(getAgentMemoriesMock).not.toHaveBeenCalled();

    await wrapper.findAll('.mx-agent-tabs__tab')[1].trigger('click');
    await flushPromises();
    expect(getAgentTasksMock).toHaveBeenCalledTimes(1);
    expect(wrapper.text()).toContain('手机端 Agent 活动卡片');

    await wrapper.findAll('.mx-agent-tabs__tab')[0].trigger('click');
    await flushPromises();
    await wrapper.findAll('.mx-agent-tabs__tab')[1].trigger('click');
    await flushPromises();
    // 切回来不再请求：面板是 v-show 保活的，重新挂载会把后端刷三遍
    expect(getAgentTasksMock).toHaveBeenCalledTimes(1);
    expect(getAgentActivitiesPageMock).toHaveBeenCalledTimes(1);
  });

  it('属性面板展示模型/模板，且「不限工具」与「手动空选」显示不同', async () => {
    const wrapper = mountPage();
    await flushPromises();
    await wrapper.findAll('.mx-agent-tabs__tab')[3].trigger('click');
    await flushPromises();

    const text = wrapper.text();
    expect(text).toContain('模板 #12');
    expect(text).toContain('gpt-5-codex@openai');
    // allow_tools = null ⇒ 自动；allow_skills = ['skill-creator'] ⇒ 手动 + 数量 1（不内联展开）
    expect(wrapper.findAll('.mx-props__mode').map((node) => node.text())).toEqual(['自动', '手动']);
    expect(wrapper.findAll('.mx-props__count').map((chip) => chip.text())).toEqual(['1']);
    expect(wrapper.find('[data-test="props-tools-edit-row"]').exists()).toBe(false);
    expect(wrapper.find('[data-test="props-skills-edit-row"]').exists()).toBe(true);
  });

  it('手动但是一条没选（空数组）时，计数显示真实的 0', async () => {
    getAgentDetailMock.mockResolvedValue(detail({ allow_tools: [], allow_skills: [] }));
    const wrapper = mountPage();
    await flushPromises();
    await wrapper.findAll('.mx-agent-tabs__tab')[3].trigger('click');
    await flushPromises();

    expect(wrapper.findAll('.mx-props__mode').map((node) => node.text())).toEqual(['手动', '手动']);
    expect(wrapper.findAll('.mx-props__count').map((chip) => chip.text())).toEqual(['0', '0']);
  });

  it('容器面板显示执行环境与容器行，不渲染 PC 的四列表格', async () => {
    const wrapper = mountPage();
    await flushPromises();
    await wrapper.findAll('.mx-agent-tabs__tab')[4].trigger('click');
    await flushPromises();

    expect(wrapper.text()).toContain('容器');
    expect(wrapper.find('.mx-env__value').text()).toBe('容器');
    const row = wrapper.find('.mx-container');
    expect(row.text()).toContain('ta514');
    expect(row.text()).toContain('a1b2c3d4e5f6');
    expect(row.text()).toContain('ubuntu:24.04');
    expect(wrapper.find('table').exists()).toBe(false);
  });

  it('记忆面板显示星标、归档态与更新时间的真实数据', async () => {
    getAgentMemoriesMock.mockResolvedValue([
      memory(),
      memory({ id: 6, title: '旧结论', status: 'archived', star_level: 'none', tags: [] }),
    ]);
    const wrapper = mountPage();
    await flushPromises();
    await wrapper.findAll('.mx-agent-tabs__tab')[2].trigger('click');
    await flushPromises();

    const rows = wrapper.findAll('.mx-memory');
    expect(rows).toHaveLength(2);
    expect(rows[0].find('.mx-memory__star').text()).toBe('★★');
    expect(rows[1].find('.mx-memory__star').exists()).toBe(false);
    expect(rows[1].find('.mx-memory__archived').text()).toBe('已归档');
    expect(rows[0].attributes('data-archived')).toBe('false');
  });

  it('详情失败只显示一行错误，不渲染任何面板', async () => {
    getAgentDetailMock.mockRejectedValue(new Error('boom'));
    const wrapper = mountPage();
    await flushPromises();

    expect(wrapper.text()).toContain('Agent 信息加载失败。');
    expect(wrapper.find('.mx-activity').exists()).toBe(false);
    expect(getAgentActivitiesPageMock).not.toHaveBeenCalled();
  });

  it('返回走浏览器历史；没有上一页时回列表页（深链不把人留在空屏）', async () => {
    const originalLength = window.history.length;
    const wrapper = mountPage();
    await flushPromises();

    // 有上一页（正常路径：从聊天页点进来）⇒ router.back()
    Object.defineProperty(window.history, 'length', { configurable: true, value: 2 });
    await wrapper.find('.mx-back').trigger('click');
    expect(backMock).toHaveBeenCalledTimes(1);
    expect(replaceMock).not.toHaveBeenCalled();

    // 没有上一页（深链直接打开）⇒ 回列表页，而不是退出应用
    Object.defineProperty(window.history, 'length', { configurable: true, value: 1 });
    await wrapper.find('.mx-back').trigger('click');
    expect(backMock).toHaveBeenCalledTimes(1);
    expect(replaceMock).toHaveBeenCalledWith({ name: 'mobile-rooms' });

    Object.defineProperty(window.history, 'length', { configurable: true, value: originalLength });
  });

  it('属性面板支持修改工具模式/工具列表并保存', async () => {
    const wrapper = mountPage();
    await flushPromises();
    await wrapper.findAll('.mx-agent-tabs__tab')[3].trigger('click');
    await flushPromises();

    // 切到工具模式二级页并选「手动」
    await wrapper.find('[data-test="props-tools-mode-row"]').trigger('click');
    const manualBtn = wrapper.findAll('.mx-pick-row').find((b) => b.text().includes('手动'));
    expect(manualBtn).toBeDefined();
    await manualBtn!.trigger('click');

    // 打开工具多选二级页并勾选 read_file
    await wrapper.find('[data-test="props-tools-edit-row"]').trigger('click');
    const readFileBtn = wrapper.findAll('.mx-pick-row').find((b) => b.text().includes('read_file'));
    expect(readFileBtn).toBeDefined();
    await readFileBtn!.trigger('click');
    await wrapper.find('.mx-cell-action--primary').trigger('click');

    // 保存
    await wrapper.find('[data-test="props-save-btn"]').trigger('click');
    await flushPromises();

    expect(updateAgentPropertiesMock).toHaveBeenCalledWith(AGENT_ID, {
      model: 'gpt-5-codex@openai',
      allow_tools: ['read_file'],
      allow_skills: ['skill-creator'],
      avatar: null,
    });
  });

  it('属性模型选择页按自动/系统槽位/供应商分组展示', async () => {
    const wrapper = mountPage();
    await flushPromises();
    await wrapper.findAll('.mx-agent-tabs__tab')[3].trigger('click');
    await flushPromises();

    await wrapper.find('[data-test="props-model-row"]').trigger('click');
    const titles = wrapper.findAll('.mx-set-section__title').map((node) => node.text());
    expect(titles).toContain('跟随系统');
    expect(titles).toContain('系统槽位');
    expect(titles).toContain('供应商 · openai');
  });

  it('头部展示活动绿点与只读上下文进度条，并随实时事件更新', async () => {
    getAgentDetailMock.mockResolvedValue(detail({
      status: 'active',
      context_usage: {
        used_tokens: 50000,
        limit_tokens: 100000,
        compact_trigger_tokens: 85000,
        context_window_tokens: 128000,
        ratio: 0.5,
      },
    }));

    const wrapper = mountPage();
    await flushPromises();

    // 活动绿点、上下文标签与进度条
    expect(wrapper.find('.mx-agent-card__dot--active').exists()).toBe(true);
    expect(wrapper.find('.mx-agent-card__context-label').exists()).toBe(true);
    expect(wrapper.find('.mx-agent-card__context-track').exists()).toBe(true);
    expect((wrapper.find('.mx-agent-card__context-fill').element as HTMLElement).style.width).toBe('50%');

    // WS 推送上下文更新与状态变为空闲
    applyRealtimeEvent({
      type: 'agent_context_usage',
      teamId: 1,
      agentId: AGENT_ID,
      contextUsage: {
        used_tokens: 90000,
        limit_tokens: 100000,
        compact_trigger_tokens: 85000,
        context_window_tokens: 128000,
        ratio: 0.9,
      },
    });
    applyRealtimeEvent({
      type: 'agent_status',
      teamId: 1,
      agentId: AGENT_ID,
      agentName: 'mock_dev',
      status: 'idle',
    });
    await flushPromises();

    expect((wrapper.find('.mx-agent-card__context-fill').element as HTMLElement).style.width).toBe('90%');
    expect(wrapper.find('.mx-agent-card__context-track').attributes('data-tier')).toBe('danger');
    expect(wrapper.find('.mx-agent-card__dot').exists()).toBe(false);
  });
});
