import { describe, expect, it } from 'vitest';
import { mount } from '@vue/test-utils';
import ChatMessageItem from '../components/chat/ChatMessageItem.vue';
import i18n from '../../i18n';
import type { MessageInfo } from '../../types';

/**
 * 消息气泡上的「进入 Agent 卡片」入口（#514）。
 *
 * 入口规则：只有**靠左的 Agent 消息**可点（`sender_id > 0`）。
 * Operator（-1）与系统消息（-2）点不开卡片——它们不是 Agent，做了按钮就是死链。
 */
const stubs = {
  MarkdownContent: { props: ['content'], template: '<div class="md">{{ content }}</div>' },
};

function message(overrides: Partial<MessageInfo> = {}): MessageInfo {
  return {
    db_id: 1,
    sender_id: 3,
    sender_display_name: 'mock_dev',
    content: 'hello',
    time: '2026-12-09 01:00:00',
    seq: 1,
    insert_immediately: false,
    ...overrides,
  };
}

function mountItem(overrides: Partial<MessageInfo> = {}) {
  return mount(ChatMessageItem, {
    props: { message: message(overrides) },
    global: { plugins: [i18n], stubs },
  });
}

describe('消息气泡 → Agent 卡片入口', () => {
  it('点 Agent 头像会发出 open-agent，带上发送者 id', async () => {
    const wrapper = mountItem({ sender_id: 42 });
    const avatarButton = wrapper.find('.mx-msg__avatar-btn');
    expect(avatarButton.exists()).toBe(true);
    expect(avatarButton.attributes('disabled')).toBeUndefined();

    await avatarButton.trigger('click');
    expect(wrapper.emitted('open-agent')).toEqual([[42]]);
  });

  it('点 Agent 名字同样能进卡片', async () => {
    const wrapper = mountItem({ sender_id: 42 });
    const nameButton = wrapper.find('.mx-msg__sender--link');
    expect(nameButton.exists()).toBe(true);

    await nameButton.trigger('click');
    expect(wrapper.emitted('open-agent')).toEqual([[42]]);
  });

  it('Operator（-1）与系统消息（-2）不提供入口', async () => {
    for (const senderId of [-1, -2]) {
      const wrapper = mountItem({ sender_id: senderId });
      expect(wrapper.find('.mx-msg__sender--link').exists()).toBe(false);
      expect(wrapper.find('.mx-msg__avatar-btn').exists()).toBe(false);
      expect(wrapper.emitted('open-agent')).toBeUndefined();
    }
  });

  it('头像与名字同行，且位于气泡上方（与 PC 消息流的行结构一致）', () => {
    const wrapper = mountItem({ sender_id: 42 });
    const meta = wrapper.find('.mx-msg__meta');
    expect(meta.exists()).toBe(true);
    expect(meta.find('.mx-msg__avatar-btn').exists()).toBe(true);

    // meta 在气泡之前：头像不该再被贴到气泡底边。
    const html = wrapper.html();
    expect(html.indexOf('mx-msg__meta')).toBeLessThan(html.indexOf('mx-msg__bubble'));
    expect(wrapper.find('.mx-msg__main').exists()).toBe(false);
  });

  it('Operator 消息靠右，也显示发送者头像（只是不可点）', () => {
    const wrapper = mountItem({ sender_id: -1, sender_display_name: 'OPERATOR' });
    expect(wrapper.classes()).toContain('mx-msg--right');

    const avatar = wrapper.find('.mx-msg__meta img.mx-msg__avatar');
    expect(avatar.exists()).toBe(true);
    expect(avatar.attributes('src')).toContain('/avatars/');
    expect(avatar.attributes('alt')).toBe('OPERATOR');
  });

  it('系统消息居中，不显示头像', () => {
    const wrapper = mountItem({ sender_id: -2, sender_display_name: 'SYSTEM' });
    expect(wrapper.classes()).toContain('mx-msg--center');
    expect(wrapper.find('.mx-msg__avatar').exists()).toBe(false);
  });

  it('名字文案保持原样（入口不改渲染内容，只加点击）', () => {
    const wrapper = mountItem({ sender_id: 42 });
    expect(wrapper.find('.mx-msg__sender').text()).toBe('mock_dev');
  });
});
