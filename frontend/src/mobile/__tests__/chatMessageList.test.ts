import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import MobileMessageList from '../components/chat/MobileMessageList.vue';
import i18n from '../../i18n';
import type { MessageInfo } from '../../types';

function message(overrides: Partial<MessageInfo> = {}): MessageInfo {
  return {
    db_id: 1,
    sender_id: 3,
    sender_display_name: '小马哥',
    content: 'hello',
    time: '2026-12-06 17:00:00',
    seq: 1,
    insert_immediately: false,
    ...overrides,
  };
}

const stubs = {
  // Markdown 渲染本身有独立测试（MarkdownContent.test.ts），这里只关心列表行为，
  // 桩掉它可以让断言看的是「哪些消息进了 DOM」，而不是它内部生成的一堆节点。
  MarkdownContent: { props: ['content'], template: '<div class="md">{{ content }}</div>' },
};

/**
 * 给容器装上可测的滚动尺寸：happy-dom 里 scrollHeight/clientHeight 恒为 0，
 * 而滚动逻辑全靠它们判断，所以必须自己喂。`scrollHeight` 传函数是为了模拟「插入消息后高度才变大」。
 */
function fakeScrollMetrics(
  element: HTMLElement,
  metrics: { scrollHeight: number | (() => number); clientHeight: number; scrollTop: number },
) {
  let scrollTop = metrics.scrollTop;
  Object.defineProperty(element, 'scrollHeight', {
    configurable: true,
    get: () => (typeof metrics.scrollHeight === 'function' ? metrics.scrollHeight() : metrics.scrollHeight),
  });
  Object.defineProperty(element, 'clientHeight', {
    configurable: true,
    get: () => metrics.clientHeight,
  });
  Object.defineProperty(element, 'scrollTop', {
    configurable: true,
    get: () => scrollTop,
    set: (value: number) => {
      scrollTop = value;
    },
  });
  const scrollTo = vi.fn((options: ScrollToOptions) => {
    if (typeof options.top === 'number') {
      scrollTop = options.top;
    }
  });
  element.scrollTo = scrollTo as unknown as typeof element.scrollTo;
  return {
    scrollTo,
    getScrollTop: () => scrollTop,
    setScrollTop: (value: number) => {
      scrollTop = value;
    },
  };
}

/** 挂载并等 onMounted 里的「贴底」跑完，再装尺寸桩（否则会被挂载时的滚动覆盖掉）。 */
async function mountList(nextProps: Record<string, unknown>) {
  const wrapper = mount(MobileMessageList, {
    props: nextProps as never,
    global: { plugins: [i18n], stubs },
  });
  await flushPromises();
  return wrapper;
}

describe('mobile/components/chat/MobileMessageList', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
  });

  it('有消息时逐条渲染，且不出现空态', async () => {
    const wrapper = await mountList({
      messages: [
        message({ db_id: 1, content: '第一条' }),
        message({ db_id: 2, content: '第二条', sender_id: 4, sender_display_name: '李哥' }),
      ],
    });

    expect(wrapper.findAll('.mx-msg')).toHaveLength(2);
    expect(wrapper.text()).toContain('第一条');
    expect(wrapper.text()).toContain('第二条');
    expect(wrapper.find('.mx-stream__empty').exists()).toBe(false);
  });

  it('空态只在「装载完成 + 无错误 + 0 条」时出现', async () => {
    const wrapper = await mountList({ messages: [], loadingInitial: true });
    expect(wrapper.find('.mx-stream__empty').exists()).toBe(false);

    await wrapper.setProps({ loadingInitial: false, loadError: '加载消息失败' });
    expect(wrapper.find('.mx-stream__empty').exists()).toBe(false);
    expect(wrapper.find('.mx-stream__hint.mx-hint--error').text()).toBe('加载消息失败');

    await wrapper.setProps({ loadError: '' });
    expect(wrapper.find('.mx-stream__empty').exists()).toBe(true);
  });

  it('有消息但加载失败时：不显示空态，显示错误与重试', async () => {
    const wrapper = await mountList({ messages: [message()], loadError: '加载消息失败' });

    expect(wrapper.findAll('.mx-msg')).toHaveLength(1);
    expect(wrapper.find('.mx-stream__empty').exists()).toBe(false);

    await wrapper.find('.mx-stream__retry').trigger('click');
    expect(wrapper.emitted('retryLoad')).toHaveLength(1);
  });

  it('滚到顶部且还有更早消息时向上要一页；条件不满足则不要', async () => {
    const wrapper = await mountList({ messages: [message()], hasMoreHistory: true });
    const viewport = wrapper.find('.mx-stream').element as HTMLElement;
    const metrics = fakeScrollMetrics(viewport, { scrollHeight: 800, clientHeight: 400, scrollTop: 0 });

    await wrapper.find('.mx-stream').trigger('scroll');
    expect(wrapper.emitted('loadOlder')).toHaveLength(1);

    // 已经离开顶部：不该再要（否则每滚一下都发一次请求）。
    metrics.setScrollTop(300);
    await wrapper.find('.mx-stream').trigger('scroll');
    expect(wrapper.emitted('loadOlder')).toHaveLength(1);

    // 没有更早消息 / 正在加载：都不该要。
    metrics.setScrollTop(0);
    await wrapper.setProps({ hasMoreHistory: false });
    await wrapper.find('.mx-stream').trigger('scroll');
    expect(wrapper.emitted('loadOlder')).toHaveLength(1);

    await wrapper.setProps({ hasMoreHistory: true, loadingHistory: true });
    await wrapper.find('.mx-stream').trigger('scroll');
    expect(wrapper.emitted('loadOlder')).toHaveLength(1);
  });

  it('新增消息时，本来就在底部附近才自动贴底', async () => {
    const wrapper = await mountList({ messages: [message({ db_id: 1 })] });
    const viewport = wrapper.find('.mx-stream').element as HTMLElement;
    // 高度按**已渲染**的消息数增长（这样 watch 的 pre-flush 阶段量到的还是旧高度，和真实 DOM 一致）。
    // 距底 20px（< 96px 阈值）：算「跟手」。
    const metrics = fakeScrollMetrics(viewport, {
      scrollHeight: () => 420 + 400 * viewport.querySelectorAll('.mx-msg').length,
      clientHeight: 400,
      scrollTop: 400,
    });

    await wrapper.setProps({ messages: [message({ db_id: 1 }), message({ db_id: 2, content: '新消息' })] });
    await flushPromises();

    expect(metrics.scrollTo).toHaveBeenCalled();
    // 贴到新的底部（两条消息 → 1220）。
    expect(metrics.getScrollTop()).toBe(1220);
  });

  it('用户在翻历史（远离底部）时，新消息不抢滚动位置', async () => {
    const wrapper = await mountList({ messages: [message({ db_id: 1 })] });
    const viewport = wrapper.find('.mx-stream').element as HTMLElement;
    // 距底 600px：用户在读历史，不能被拽走。高度随已渲染条数增长。
    const metrics = fakeScrollMetrics(viewport, {
      scrollHeight: () => 600 + 400 * viewport.querySelectorAll('.mx-msg').length,
      clientHeight: 400,
      scrollTop: 0,
    });

    await wrapper.setProps({ messages: [message({ db_id: 1 }), message({ db_id: 2, content: '新消息' })] });
    await flushPromises();

    expect(metrics.getScrollTop()).toBe(0);
  });

  it('上面插入更早一页时保住可视位置（按新增高度把 scrollTop 往下补）', async () => {
    const wrapper = await mountList({ messages: [message({ db_id: 5, content: '原来最旧' })] });
    const viewport = wrapper.find('.mx-stream').element as HTMLElement;
    // 高度按**已渲染**条数增长：插入 3 条更早消息后总高度 600 → 900。
    const metrics = fakeScrollMetrics(viewport, {
      scrollHeight: () => 600 + 100 * (viewport.querySelectorAll('.mx-msg').length - 1),
      clientHeight: 400,
      scrollTop: 0,
    });
    await wrapper.setProps({
      messages: [
        message({ db_id: 2, content: '更早 A' }),
        message({ db_id: 3, content: '更早 B' }),
        message({ db_id: 4, content: '更早 C' }),
        message({ db_id: 5, content: '原来最旧' }),
      ],
    });
    await flushPromises();

    // 900 - 600 + 0 = 300：视口仍停在「原来最旧」那条上，没有跳到中间。
    expect(metrics.getScrollTop()).toBe(300);
  });

  it('暴露 scrollToBottom 供页面在装载完成后调用', async () => {
    const wrapper = await mountList({ messages: [message()] });
    const viewport = wrapper.find('.mx-stream').element as HTMLElement;
    const metrics = fakeScrollMetrics(viewport, { scrollHeight: 1200, clientHeight: 400, scrollTop: 0 });

    await (wrapper.vm as unknown as { scrollToBottom: (smooth?: boolean) => Promise<void> }).scrollToBottom();
    expect(metrics.getScrollTop()).toBe(1200);
  });
});
