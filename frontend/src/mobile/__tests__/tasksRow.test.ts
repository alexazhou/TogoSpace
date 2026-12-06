import { describe, expect, it } from 'vitest';
import { mount } from '@vue/test-utils';
import { createI18n } from 'vue-i18n';
import zhCN from '../../locales/zh-CN.json';
import type { AgentTask } from '../../types';
import MobileTaskRow from '../components/tasks/MobileTaskRow.vue';

/**
 * #502 标准 1/5 的列表行判据：状态文案与 PC 同一套 i18n、进行中与已结束在视觉上可区分、
 * 整行是进入详情的入口（只读，不出现任何写操作）。
 */
function makeI18n() {
  return createI18n({ legacy: false, locale: 'zh-CN', messages: { 'zh-CN': zhCN } });
}

function task(overrides: Partial<AgentTask> & Pick<AgentTask, 'id' | 'status'>): AgentTask {
  return {
    team_id: 2,
    title: `任务 ${overrides.id}`,
    description: '',
    assignee_id: 7,
    creator_id: 0,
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

function mountRow(target: AgentTask, owner = 'alice') {
  return mount(MobileTaskRow, {
    props: { task: target, owner },
    global: { plugins: [makeI18n()] },
  });
}

describe('mobile 任务行', () => {
  it('状态文案复用 agent.taskStatus.*（进行中 / 待验收 / 已完成），不是自造中文', () => {
    expect(mountRow(task({ id: 1, status: 'IN_PROGRESS' })).text()).toContain('进行中');
    expect(mountRow(task({ id: 2, status: 'WAIT_REVIEW' })).text()).toContain('待验收');
    expect(mountRow(task({ id: 3, status: 'DONE' })).text()).toContain('已完成');
    expect(mountRow(task({ id: 4, status: 'CANCELLED' })).text()).toContain('已取消');
  });

  it('状态类名带上原始状态（小写），进行中与已结束在视觉上有区分的钩子', () => {
    expect(mountRow(task({ id: 1, status: 'IN_PROGRESS' })).find('.mx-task-row__status--in_progress').exists()).toBe(true);
    expect(mountRow(task({ id: 2, status: 'DONE' })).find('.mx-task-row__status--done').exists()).toBe(true);
  });

  it('标题与负责人都在行内可见（标准 1：谁负责看得清）', () => {
    const wrapper = mountRow(task({ id: 9, status: 'IN_PROGRESS', title: '手机端任务页' }), 'alice');
    expect(wrapper.text()).toContain('手机端任务页');
    expect(wrapper.text()).toContain('alice');
  });

  it('负责人为空时不渲染空壳节点（不留一段空白）', () => {
    const wrapper = mountRow(task({ id: 10, status: 'TODO' }), '');
    expect(wrapper.find('.mx-task-row__owner').exists()).toBe(false);
  });

  it('整行是进入详情的按钮，点击只发出 open（没有任何写操作按钮）', async () => {
    const wrapper = mountRow(task({ id: 11, status: 'IN_PROGRESS' }));
    expect(wrapper.element.tagName).toBe('BUTTON');
    await wrapper.trigger('click');
    expect(wrapper.emitted('open')).toHaveLength(1);
  });
});
