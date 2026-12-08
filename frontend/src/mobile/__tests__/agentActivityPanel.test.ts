import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import MobileAgentActivityPanel from '../components/agent/MobileAgentActivityPanel.vue';
import i18n from '../../i18n';
import type { AgentActivity } from '../../types';

/**
 * 运行活动面板的分页（#514）。
 *
 * 两件必须证明的事：
 * 1. 翻页把 `beforeId` 传下去（否则后端永远回第一页，用户点了「加载更多」什么也没变）；
 * 2. 边界上后端重发同一条时**去重**——重复渲染比少一条更难解释（用户会以为发生了两次）。
 */
const AGENT_ID = 7;

const getAgentActivitiesPageMock = vi.fn();

vi.mock('../../api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api')>()),
  getAgentActivitiesPage: (...args: unknown[]) => getAgentActivitiesPageMock(...args),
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
});

describe('运行活动面板', () => {
  it('首屏取一页；has_more 为真时点「加载更多」带上 beforeId，并去重后追加', async () => {
    const first = Array.from({ length: 20 }, (_, index) => activity(100 + index));
    // 第二页故意把第一页最后一条（119）再发一次，模拟翻页边界重发
    const second = [activity(119), activity(80), activity(79)];
    getAgentActivitiesPageMock
      .mockResolvedValueOnce({ activities: first, hasMore: true })
      .mockResolvedValueOnce({ activities: second, hasMore: false });

    const wrapper = mount(MobileAgentActivityPanel, {
      props: { agentId: AGENT_ID },
      global: { plugins: [i18n] },
    });
    await flushPromises();

    expect(getAgentActivitiesPageMock).toHaveBeenNthCalledWith(1, AGENT_ID, { limit: 20 });
    expect(wrapper.findAll('.mx-activity')).toHaveLength(20);

    await wrapper.find('.mx-agent-panel__more').trigger('click');
    await flushPromises();

    // before_id 用的是「当前最后一条」的 id，不是第一页第一条
    expect(getAgentActivitiesPageMock).toHaveBeenNthCalledWith(2, AGENT_ID, { limit: 20, beforeId: 119 });
    // 20 + 2（去重掉重发的 119）
    expect(wrapper.findAll('.mx-activity')).toHaveLength(22);
    // 没有更多了 ⇒ 按钮消失
    expect(wrapper.find('.mx-agent-panel__more').exists()).toBe(false);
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
});
