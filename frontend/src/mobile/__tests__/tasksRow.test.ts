import { describe, expect, it } from 'vitest';
import { mount } from '@vue/test-utils';
import { createI18n } from 'vue-i18n';
import zhCN from '../../locales/zh-CN.json';
import type { AgentTask } from '../../types';
import MobileTaskRow from '../components/tasks/MobileTaskRow.vue';

/**
 * 列表行判据（#502 建立，#508 按参考图补元素后重写）。
 *
 * 判据刻意只断言「用户/读屏能感知到的东西」：编号、标签、头像、状态指示的语义标签，
 * 不断言内部实现（不查 ref、不查组件名），这样改布局不会误伤判据。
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

function mountRow(target: AgentTask, owner = 'alice', avatarUrl = '/avatars/012.png') {
  return mount(MobileTaskRow, {
    props: { task: target, owner, avatarUrl },
    global: { plugins: [makeI18n()] },
  });
}

describe('mobile 任务行 · 编号与标签（#508）', () => {
  it('编号取任务真实 id，标签取真实优先级，两者都来自任务数据', () => {
    const wrapper = mountRow(task({ id: 492, status: 'IN_PROGRESS', priority: 'HIGH' }));
    expect(wrapper.find('.mx-task-row__id').text()).toBe('#492');
    expect(wrapper.find('.mx-task-row__tag').text()).toBe('高优先级');
  });

  it('优先级换值，标签跟着换（不是写死的高优先级）', () => {
    expect(mountRow(task({ id: 1, status: 'TODO', priority: 'LOW' })).find('.mx-task-row__tag').text()).toBe('低优先级');
    expect(mountRow(task({ id: 2, status: 'TODO', priority: 'NORMAL' })).find('.mx-task-row__tag').text()).toBe('普通');
  });
});

describe('mobile 任务行 · 执行人头像（#508）', () => {
  it('有头像地址就渲染头像，且名字放在 alt/title 里（只给头像不丢可访问信息）', () => {
    const wrapper = mountRow(task({ id: 1, status: 'IN_PROGRESS' }), 'alice', '/avatars/007.png');
    const img = wrapper.find('.mx-task-row__avatar');
    expect(img.exists()).toBe(true);
    expect(img.attributes('src')).toBe('/avatars/007.png');
    expect(img.attributes('alt')).toBe('alice');
    expect(img.attributes('title')).toBe('alice');
  });

  it('取不到负责人时不留空壳（不渲染半张破图）', () => {
    const wrapper = mountRow(task({ id: 2, status: 'TODO' }), '', '');
    expect(wrapper.find('.mx-task-row__avatar').exists()).toBe(false);
  });
});

describe('mobile 任务行 · 状态指示（#508）', () => {
  it('8 个状态各自映射到唯一视觉档，且读屏文案取真实状态', () => {
    const cases: Array<[AgentTask['status'], string, string]> = [
      ['IN_PROGRESS', 'running', '进行中'],
      ['WAIT_REVIEW', 'review', '待验收'],
      ['REVIEWING', 'review', '验收中'],
      ['TODO', 'todo', '待开始'],
      ['PENDING', 'todo', '等待依赖'],
      ['ON_HOLD', 'paused', '暂停'],
      ['DONE', 'done', '已完成'],
      ['CANCELLED', 'cancelled', '已取消'],
    ];
    for (const [status, tone, label] of cases) {
      const wrapper = mountRow(task({ id: 1, status }));
      const indicator = wrapper.find('.mx-task-row__indicator');
      expect(indicator.exists(), status).toBe(true);
      expect(indicator.classes(), status).toContain(`mx-task-row__indicator--${tone}`);
      // 共用图形不等于状态被抹平：读屏文案仍是该状态自己的文案
      expect(indicator.attributes('aria-label'), status).toBe(label);
    }
  });

  it('状态指示不是纯装饰：没有 title/aria 的空 span 不算过（这里两者都必须有）', () => {
    const indicator = mountRow(task({ id: 3, status: 'DONE' })).find('.mx-task-row__indicator');
    expect(indicator.attributes('role')).toBe('img');
    expect(indicator.attributes('aria-label')).toBeTruthy();
    expect(indicator.attributes('title')).toBeTruthy();
  });
});

describe('mobile 任务行 · 只读入口', () => {
  it('整行是进入详情的按钮，点击只发出 open（没有任何写操作按钮）', async () => {
    const wrapper = mountRow(task({ id: 11, status: 'IN_PROGRESS' }));
    expect(wrapper.element.tagName).toBe('BUTTON');
    await wrapper.trigger('click');
    expect(wrapper.emitted('open')).toHaveLength(1);
    // 只读：行内不应出现任何 form 元素
    expect(wrapper.findAll('input, select, textarea')).toHaveLength(0);
  });

  it('标题保留完整文本（两行截断是样式，不改文本内容）', () => {
    const title = '手机端任务页：列表可读可用 + 任务详情（只读，不做写操作）';
    expect(mountRow(task({ id: 12, status: 'IN_PROGRESS', title })).find('.mx-task-row__title').text()).toBe(title);
  });
});
