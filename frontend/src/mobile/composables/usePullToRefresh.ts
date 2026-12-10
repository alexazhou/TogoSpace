import { computed, onBeforeUnmount, onMounted, ref, type Ref } from 'vue';

/**
 * 手机端列表「下拉刷新」（#523）。
 *
 * 为什么自己写而不是引库：只需「顶部下拉 → 触发一次既有 refresh 函数」这一件事，
 * 引库要多一份依赖与一套 CSS，收益不成比例；这版 ~90 行且可单测。
 *
 * 三个硬约束（对应单上的验收点）：
 * 1. **不误触内层滚动**：只有容器 `scrollTop <= 0` 且手指向下时才开始接管；
 *    接管后一旦发现容器被滚动（惯性回弹），立即放弃本次手势。
 * 2. **不吞正常滚动**：位移 ≤ 0 时完全不 `preventDefault`，列表照常往上滚。
 * 3. **刷新期间不重复触发**：`refreshing` 为真时忽略新的手势。
 *
 * 位移做 0.5 阻尼并封顶 `maxPull`，松手后未达阈值则回弹到 0。
 */

export interface PullToRefreshOptions {
  /** 达到阈值后松手要执行的刷新动作（通常是页面已有的 load/refresh）。 */
  onRefresh: () => Promise<void> | void;
  /** 触发阈值（px，指跟手位移而不是手指位移）。默认 64。 */
  threshold?: number;
  /** 跟手位移上限（px）。默认 96。 */
  maxPull?: number;
}

export function usePullToRefresh(options: PullToRefreshOptions) {
  const threshold = options.threshold ?? 64;
  const maxPull = options.maxPull ?? 96;

  /** 绑到**滚动容器**上（`.mx-page__body` 这类 overflow-y:auto 的元素）。 */
  const containerRef: Ref<HTMLElement | null> = ref(null);

  /** 当前跟手位移（px）。列表内容靠它被顶下去多少。 */
  const distance = ref(0);
  /** 松手后是否进入「刷新中」——此时指示器保持可见并转圈。 */
  const refreshing = ref(false);
  /** 是否已拉过阈值（松手就会刷）。 */
  const armed = computed(() => distance.value >= threshold);

  let startY = 0;
  let tracking = false;

  function reset(): void {
    distance.value = 0;
    tracking = false;
  }

  function onTouchStart(event: TouchEvent): void {
    const container = containerRef.value;
    if (!container || refreshing.value || event.touches.length !== 1) {
      return;
    }
    tracking = container.scrollTop <= 0;
    startY = event.touches[0].clientY;
  }

  function onTouchMove(event: TouchEvent): void {
    if (!tracking || event.touches.length !== 1) {
      return;
    }
    const container = containerRef.value;
    if (!container) {
      return;
    }
    if (container.scrollTop > 0) {
      reset();
      return;
    }
    const delta = event.touches[0].clientY - startY;
    if (delta <= 0) {
      // 手指往上：这是正常滚动，什么也别做（不做 preventDefault）。
      distance.value = 0;
      return;
    }
    // 接管后必须阻止默认，否则 iOS 会用页面回弹吃掉这段位移。
    event.preventDefault();
    distance.value = Math.min(delta * 0.5, maxPull);
  }

  async function onTouchEnd(): Promise<void> {
    if (!tracking) {
      return;
    }
    const shouldRefresh = armed.value;
    tracking = false;
    if (!shouldRefresh) {
      distance.value = 0;
      return;
    }
    refreshing.value = true;
    distance.value = threshold;
    try {
      await options.onRefresh();
    } finally {
      refreshing.value = false;
      distance.value = 0;
    }
  }

  onMounted(() => {
    const container = containerRef.value;
    if (!container) {
      return;
    }
    container.addEventListener('touchstart', onTouchStart, { passive: true });
    container.addEventListener('touchmove', onTouchMove, { passive: false });
    container.addEventListener('touchend', onTouchEnd);
    container.addEventListener('touchcancel', onTouchEnd);
  });

  onBeforeUnmount(() => {
    const container = containerRef.value;
    if (!container) {
      return;
    }
    container.removeEventListener('touchstart', onTouchStart);
    container.removeEventListener('touchmove', onTouchMove);
    container.removeEventListener('touchend', onTouchEnd);
    container.removeEventListener('touchcancel', onTouchEnd);
  });

  return { containerRef, distance, armed, refreshing, threshold };
}
