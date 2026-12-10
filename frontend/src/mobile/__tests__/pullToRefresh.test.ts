import { describe, expect, it, vi } from 'vitest';
import { defineComponent } from 'vue';
import { flushPromises, mount } from '@vue/test-utils';
import { usePullToRefresh } from '../composables/usePullToRefresh';
import MobilePullRefresh from '../components/MobilePullRefresh.vue';
import i18n from '../../i18n';

/**
 * #523：下拉刷新。
 *
 * 判据都指向「会不会误伤」而不只是「能不能刷」：
 * 上滑不能吃 preventDefault（否则列表滚不动）、内层已滚动时不接管、
 * 刷新未结束时不重复触发、没拉够不刷。
 */
const Harness = defineComponent({
  props: { onRefresh: { type: Function, required: true } },
  setup(props) {
    const { containerRef, distance, armed, refreshing, threshold } = usePullToRefresh({
      onRefresh: () => (props.onRefresh as () => Promise<void> | void)(),
      threshold: 64,
      maxPull: 96,
    });
    return { containerRef, distance, armed, refreshing, threshold };
  },
  template: `
    <div ref="containerRef" class="scroll">
      <div class="spacer" :style="{ height: distance + 'px' }"></div>
      <button type="button" class="row">行</button>
    </div>
  `,
});

function mountHarness(onRefresh: () => Promise<void> | void = vi.fn()) {
  const wrapper = mount(Harness, { props: { onRefresh }, attachTo: document.body });
  const container = wrapper.find('.scroll').element as HTMLElement;
  return { wrapper, container };
}

function touch(element: Element, type: string, clientY: number): Event {
  const event = new Event(type, { bubbles: true, cancelable: true });
  Object.defineProperty(event, 'touches', {
    value: type === 'touchend' || type === 'touchcancel' ? [] : [{ clientY }],
  });
  element.dispatchEvent(event);
  return event;
}

describe('usePullToRefresh（#523）', () => {
  it('拉过阈值松手触发一次刷新，刷新结束后位移归零', async () => {
    const onRefresh = vi.fn().mockResolvedValue(undefined);
    const { wrapper, container } = mountHarness(onRefresh);

    touch(container, 'touchstart', 100);
    touch(container, 'touchmove', 260); // 手指 160px ⇒ 位移 80px（0.5 阻尼）> 64
    await flushPromises();
    expect(wrapper.vm.distance).toBe(80);
    expect(wrapper.vm.armed).toBe(true);

    touch(container, 'touchend', 260);
    await flushPromises();
    expect(onRefresh).toHaveBeenCalledTimes(1);
    expect(wrapper.vm.refreshing).toBe(false);
    expect(wrapper.vm.distance).toBe(0);

    wrapper.unmount();
  });

  it('没拉够阈值：松手不刷新且回弹', async () => {
    const onRefresh = vi.fn();
    const { wrapper, container } = mountHarness(onRefresh);

    touch(container, 'touchstart', 100);
    touch(container, 'touchmove', 180); // 80px 手指 ⇒ 40px 位移 < 64
    touch(container, 'touchend', 180);

    expect(wrapper.vm.distance).toBe(0);
    expect(onRefresh).not.toHaveBeenCalled();

    wrapper.unmount();
  });

  it('手指向上（正常滚动）时完全不接管：不 preventDefault、位移保持 0', async () => {
    const { wrapper, container } = mountHarness();
    touch(container, 'touchstart', 200);
    const move = touch(container, 'touchmove', 120);
    await flushPromises();

    expect(wrapper.vm.distance).toBe(0);
    expect(move.defaultPrevented).toBe(false);

    wrapper.unmount();
  });

  it('列表已滚动时不接管（避免把内层滚动当成下拉）', async () => {
    const { wrapper, container } = mountHarness();
    Object.defineProperty(container, 'scrollTop', { value: 240, configurable: true, writable: true });

    touch(container, 'touchstart', 100);
    const move = touch(container, 'touchmove', 300);
    await flushPromises();

    expect(wrapper.vm.distance).toBe(0);
    expect(move.defaultPrevented).toBe(false);

    wrapper.unmount();
  });

  it('刷新未结束时第二次下拉被忽略（不并发刷两次）', async () => {
    let resolveRefresh: () => void = () => {};
    const onRefresh = vi.fn(
      () => new Promise<void>((resolve) => {
        resolveRefresh = () => resolve();
      }),
    );
    const { wrapper, container } = mountHarness(onRefresh);

    touch(container, 'touchstart', 100);
    touch(container, 'touchmove', 300);
    touch(container, 'touchend', 300);
    await flushPromises();
    expect(onRefresh).toHaveBeenCalledTimes(1);
    expect(wrapper.vm.refreshing).toBe(true);
    // 刷新中指示器保持在阈值高度，不会缩回去
    expect(wrapper.vm.distance).toBe(64);

    touch(container, 'touchstart', 100);
    touch(container, 'touchmove', 300);
    touch(container, 'touchend', 300);
    await flushPromises();
    expect(onRefresh).toHaveBeenCalledTimes(1);

    resolveRefresh();
    await flushPromises();
    expect(wrapper.vm.refreshing).toBe(false);
    expect(wrapper.vm.distance).toBe(0);

    wrapper.unmount();
  });
});

describe('MobilePullRefresh 指示器（#523）', () => {
  function mountIndicator(props: Record<string, unknown>) {
    return mount(MobilePullRefresh, {
      props: { distance: 0, armed: false, refreshing: false, threshold: 64, ...props },
      global: { plugins: [i18n] },
    });
  }

  it('没下拉时不显示图标；拉起来后按阈值进度旋转，超过阈值换成「可松手」态', async () => {
    const idle = mountIndicator({});
    expect(idle.find('.mx-ptr__icon').exists()).toBe(false);
    idle.unmount();

    const half = mountIndicator({ distance: 32 });
    const halfIcon = half.find('.mx-ptr__icon');
    expect(halfIcon.exists()).toBe(true);
    expect(halfIcon.attributes('style')).toContain('rotate(90deg)');
    expect(half.find('.mx-ptr__icon--armed').exists()).toBe(false);
    half.unmount();

    const armed = mountIndicator({ distance: 80, armed: true });
    expect(armed.find('.mx-ptr__icon--armed').exists()).toBe(true);
    armed.unmount();
  });

  it('刷新中转圈，且高度固定在阈值（列表不抖）', () => {
    const wrapper = mountIndicator({ distance: 64, refreshing: true, armed: true });
    expect(wrapper.find('.mx-ptr__icon--spin').exists()).toBe(true);
    expect(wrapper.attributes('style')).toContain('height: 64px');
    wrapper.unmount();
  });
});
