import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ref } from 'vue';
import { readFileSync } from 'node:fs';
import { flushPromises, mount } from '@vue/test-utils';
import MobileAgentActivityPanel from '../components/agent/MobileAgentActivityPanel.vue';
import i18n from '../../i18n';
import type { AgentActivity } from '../../types';

const AGENT_ID = 7;

const getAgentActivitiesPageMock = vi.fn();
const superviseAgentMock = vi.fn();
const realtimeActivitiesRef = ref<AgentActivity[]>([]);

vi.mock('../../api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api')>()),
  getAgentActivitiesPage: (...args: unknown[]) => getAgentActivitiesPageMock(...args),
  superviseAgent: (...args: unknown[]) => superviseAgentMock(...args),
}));

vi.mock('../../realtime/selectors', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../realtime/selectors')>()),
  useAgentActivities: () => realtimeActivitiesRef,
}));

function activity(id: number): AgentActivity {
  return {
    id,
    agent_id: AGENT_ID,
    team_id: 1,
    activity_type: 'tool_call',
    status: 'succeeded',
    title: '',
    detail: 'read_file',
    started_at: '2026-12-09 01:00:00',
    duration_ms: 800,
    metadata: { tool_name: 'read_file' },
  };
}

beforeEach(() => {
  vi.clearAllMocks();
  realtimeActivitiesRef.value = [];
});

describe('运行活动面板', () => {
  it('按 id 升序排列；向上滚动到顶部时自动带上最旧 id 翻页并去重', async () => {
    const first = Array.from({ length: 20 }, (_, index) => activity(100 + index));
    // 第二页故意把第一页最旧一条（100）再发一次，模拟翻页边界重发
    const second = [activity(100), activity(80), activity(79)];
    getAgentActivitiesPageMock
      .mockResolvedValueOnce({ activities: first, hasMore: true })
      .mockResolvedValueOnce({ activities: second, hasMore: false });

    const wrapper = mount(MobileAgentActivityPanel, {
      props: { agentId: AGENT_ID, teamId: 1 },
      global: { plugins: [i18n] },
    });
    await flushPromises();

    expect(getAgentActivitiesPageMock).toHaveBeenNthCalledWith(1, AGENT_ID, { limit: 20 });
    expect(wrapper.findAll('.mx-activity')).toHaveLength(20);

    // 模拟从下方向上滚动到顶部（先 scrollTop=200，再 scrollTop=0）
    const scrollEl = wrapper.find('.mx-activity-scroll').element as HTMLElement;
    Object.defineProperty(scrollEl, 'scrollTop', { writable: true, value: 200 });
    await wrapper.find('.mx-activity-scroll').trigger('scroll');
    scrollEl.scrollTop = 0;
    await wrapper.find('.mx-activity-scroll').trigger('scroll');
    await flushPromises();

    expect(getAgentActivitiesPageMock).toHaveBeenNthCalledWith(2, AGENT_ID, { limit: 20, beforeId: 100 });
    expect(wrapper.findAll('.mx-activity')).toHaveLength(22);
  });

  it('加载失败显示可读错误与重试按钮，重试会重新请求', async () => {
    getAgentActivitiesPageMock
      .mockRejectedValueOnce(new Error('boom'))
      .mockResolvedValueOnce({ activities: [activity(1)], hasMore: false });

    const wrapper = mount(MobileAgentActivityPanel, {
      props: { agentId: AGENT_ID },
      global: { plugins: [i18n] },
    });
    await flushPromises();

    expect(wrapper.text()).toContain('Agent 活动加载失败。');
    await wrapper.find('.mx-agent-panel__retry').trigger('click');
    await flushPromises();

    expect(getAgentActivitiesPageMock).toHaveBeenCalledTimes(2);
    expect(wrapper.findAll('.mx-activity')).toHaveLength(1);
  });

  it('真空结果给的是空态文案，不是错误也不是空白', async () => {
    getAgentActivitiesPageMock.mockResolvedValue({ activities: [], hasMore: false });

    const wrapper = mount(MobileAgentActivityPanel, {
      props: { agentId: AGENT_ID },
      global: { plugins: [i18n] },
    });
    await flushPromises();

    expect(wrapper.text()).toContain('暂无活动记录。');
    expect(wrapper.find('.mx-agent-panel__retry').exists()).toBe(false);
  });

  it('实时推送的新活动与状态更新按升序合并到底部，且过滤 agent_state', async () => {
    getAgentActivitiesPageMock.mockResolvedValue({
      activities: [{ ...activity(10), status: 'started' }],
      hasMore: false,
    });

    const wrapper = mount(MobileAgentActivityPanel, {
      props: { agentId: AGENT_ID },
      global: { plugins: [i18n] },
    });
    await flushPromises();
    expect(wrapper.find('.mx-activity').attributes('data-status')).toBe('started');

    realtimeActivitiesRef.value = [
      { ...activity(10), status: 'succeeded' },
      { ...activity(11), activity_type: 'llm_infer', status: 'started' },
      { ...activity(12), activity_type: 'agent_state', status: 'succeeded' },
    ];
    await flushPromises();

    const rows = wrapper.findAll('.mx-activity');
    expect(rows).toHaveLength(2);
    expect(rows[0].attributes('data-status')).toBe('succeeded');
    expect(rows[1].attributes('data-type')).toBe('llm_infer');
  });

  it('底部输入框支持向 Agent 发送指令并在成功后清空草稿', async () => {
    getAgentActivitiesPageMock.mockResolvedValue({ activities: [], hasMore: false });
    superviseAgentMock.mockResolvedValue({ room_id: 99 });

    const wrapper = mount(MobileAgentActivityPanel, {
      props: { agentId: AGENT_ID, teamId: 1 },
      global: { plugins: [i18n] },
    });
    await flushPromises();

    const textarea = wrapper.find('.mx-composer__input');
    await textarea.setValue('请先跑一遍单测');
    await wrapper.find('.mx-composer__send').trigger('click');
    await flushPromises();

    expect(superviseAgentMock).toHaveBeenCalledWith(AGENT_ID, '请先跑一遍单测', true, []);
    expect((textarea.element as HTMLTextAreaElement).value).toBe('');
  });

  it('模型推理行保持单行并在空间不足时压缩中间模型徽标', () => {
    const source = readFileSync('src/mobile/components/agent/MobileAgentActivityPanel.vue', 'utf8');
    expect(source).toMatch(
      /\.mx-activity\[data-type='llm_infer'\]\s*:deep\(\.agent-activity-item__row\)\s*\{[^}]*flex-wrap:\s*nowrap/,
    );
    expect(source).toMatch(
      /\.mx-activity\[data-type='llm_infer'\]\s*:deep\(\.agent-activity-item__chip\)\s*\{[^}]*flex:\s*0 1 auto/,
    );
  });

  it('思考条目在手机端保持单行：按 data-type 定向覆盖 flex-wrap（#537）', () => {
    const source = readFileSync('src/mobile/components/agent/MobileAgentActivityPanel.vue', 'utf8');
    // 只对 reasoning 定向覆盖，不删掉其它类型共用的 wrap
    expect(source).toMatch(
      /\.mx-activity\[data-type='reasoning'\]\s*:deep\(\.agent-activity-item__row\)\s*\{[^}]*flex-wrap:\s*nowrap/,
    );
    // 共用 wrap 仍在（其它类型的长 chip / summary 依赖它）
    expect(source).toMatch(
      /\.mx-activity\s*:deep\(\.agent-activity-item__row\)\s*\{[^}]*flex-wrap:\s*wrap/,
    );
  });

  it('思考条目只保留首行 💭 标记，不对续行做悬挂缩进', () => {
    const panel = readFileSync('src/mobile/components/agent/MobileAgentActivityPanel.vue', 'utf8');
    expect(panel).not.toMatch(/--reasoning-mark-width/);
    expect(panel).not.toMatch(/text-indent/);
  });
});
