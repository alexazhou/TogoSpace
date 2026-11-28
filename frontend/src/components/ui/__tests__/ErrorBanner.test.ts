import { describe, it, expect } from 'vitest';
import { mount } from '@vue/test-utils';
import ErrorBanner from '../ErrorBanner.vue';

// `ErrorBanner` 承接 6 处手写 `.error-banner`。这里只咬住「迁移后调用方与既有单测仍然成立的
// 三件事」：根元素 class 不变（AgentMemoryPanel.test.ts 按 `.error-banner` 取文案）、
// message prop 与默认插槽两种写法都能出文案、compact 变体只改视觉不改结构。
describe('ErrorBanner', () => {
  it('根元素保留 .error-banner class（既有单测按此 class 取文案）', () => {
    const wrapper = mount(ErrorBanner, { props: { message: '加载失败' } });
    expect(wrapper.find('.error-banner').exists()).toBe(true);
    expect(wrapper.find('.error-banner').text()).toBe('加载失败');
  });

  it('默认 slot 优先于 message prop', () => {
    const wrapper = mount(ErrorBanner, {
      props: { message: 'prop 文案' },
      slots: { default: 'slot 文案' },
    });
    expect(wrapper.find('.error-banner').text()).toBe('slot 文案');
  });

  it('只传 slot 不传 message 也能渲染', () => {
    const wrapper = mount(ErrorBanner, { slots: { default: '仅插槽' } });
    expect(wrapper.find('.error-banner').text()).toBe('仅插槽');
  });

  it('默认变体不加 compact class', () => {
    const wrapper = mount(ErrorBanner, { props: { message: 'x' } });
    expect(wrapper.find('.error-banner').classes()).not.toContain('error-banner--compact');
  });

  it('compact 变体只多一个 class，不改变根元素与 class 基数', () => {
    const wrapper = mount(ErrorBanner, { props: { message: 'x', compact: true } });
    const root = wrapper.find('.error-banner');
    expect(root.exists()).toBe(true);
    expect(root.classes()).toContain('error-banner--compact');
    expect(wrapper.element.tagName).toBe('DIV');
  });
});
