import { beforeEach, describe, expect, it } from 'vitest';
import { mount } from '@vue/test-utils';
import MobileChatComposer from '../components/chat/MobileChatComposer.vue';
import i18n from '../../i18n';

function mountComposer(overrides: Record<string, unknown> = {}) {
  return mount(MobileChatComposer, {
    props: { modelValue: '', 'onUpdate:modelValue': () => {}, ...overrides },
    global: { plugins: [i18n] },
  });
}

describe('mobile/components/chat/MobileChatComposer', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
  });

  it('空草稿时发送按钮禁用', () => {
    const wrapper = mountComposer();
    expect(wrapper.find('.mx-composer__send').attributes('disabled')).toBeDefined();
  });

  it('只有空白字符也算空草稿（trim 后为空不发）', () => {
    const wrapper = mountComposer({ modelValue: '   ' });
    expect(wrapper.find('.mx-composer__send').attributes('disabled')).toBeDefined();
    void wrapper.find('.mx-composer__send').trigger('click');
    expect(wrapper.emitted('submit')).toBeUndefined();
  });

  it('点发送按钮发出 submit；发送中禁用且不再发', async () => {
    const wrapper = mountComposer({ modelValue: '你好' });
    await wrapper.find('.mx-composer__send').trigger('click');
    expect(wrapper.emitted('submit')).toHaveLength(1);

    await wrapper.setProps({ sending: true });
    expect(wrapper.find('.mx-composer__send').attributes('disabled')).toBeDefined();
    await wrapper.find('.mx-composer__send').trigger('click');
    expect(wrapper.emitted('submit')).toHaveLength(1);
  });

  it('回车发送、Shift+回车换行', async () => {
    const wrapper = mountComposer({ modelValue: '你好' });
    const input = wrapper.find('textarea');

    await input.trigger('keydown', { key: 'Enter', shiftKey: true });
    expect(wrapper.emitted('submit')).toBeUndefined();

    await input.trigger('keydown', { key: 'Enter', shiftKey: false });
    expect(wrapper.emitted('submit')).toHaveLength(1);
  });

  it('拼音组词中的回车不算发送', async () => {
    const wrapper = mountComposer({ modelValue: 'nihao' });
    await wrapper.find('textarea').trigger('keydown', { key: 'Enter', isComposing: true });
    expect(wrapper.emitted('submit')).toBeUndefined();
  });

  it('发送失败时把错误显示出来（草稿由页面保留，按钮可再按一次重试）', async () => {
    const wrapper = mountComposer({ modelValue: '没发出去', sendError: '消息发送失败。' });
    expect(wrapper.find('.mx-composer__error').text()).toBe('消息发送失败。');
    // 有错误也不禁用按钮：再按一次就是重试。
    expect(wrapper.find('.mx-composer__send').attributes('disabled')).toBeUndefined();
    await wrapper.find('.mx-composer__send').trigger('click');
    expect(wrapper.emitted('submit')).toHaveLength(1);
  });

  it('notice 存在时整块输入区不渲染（观察模式 / 团队停用）', () => {
    const wrapper = mountComposer({ notice: '当前为观察模式' });
    expect(wrapper.find('textarea').exists()).toBe(false);
    expect(wrapper.find('.mx-composer__notice').text()).toBe('当前为观察模式');
  });
});
