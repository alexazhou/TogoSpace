import { onBeforeUnmount, onMounted, ref, type Ref } from 'vue';

/**
 * 手机端底部弹层的 iOS sheet 范式（#523）。
 *
 * 补齐四件事，**不改任何业务逻辑**：
 * 1. **下滑关闭**：只在面板自身 `scrollTop === 0` 且手指向下时才接管手势，
 *    内层还在滚动时一律放行——否则「想往回翻列表」会被当成「要关弹层」。
 * 2. **Escape 关闭**：窗口级 keydown（输入框聚焦时也能关）。
 * 3. **焦点陷阱**：面板内首个可聚焦元素获得焦点，Tab / Shift+Tab 在面板内循环。
 * 4. **焦点归还**：卸载时把焦点还给打开弹层前的元素（触发按钮），不是 body。
 *
 * 判定距离默认 88px：小于它松手回弹，视觉上「拉了没够」；大于它才关。
 */

const FOCUSABLE_SELECTOR = [
  'a[href]',
  'button:not([disabled])',
  'input:not([disabled])',
  'select:not([disabled])',
  'textarea:not([disabled])',
  '[tabindex]:not([tabindex="-1"])',
].join(',');

export interface MobileSheetOptions {
  onClose: () => void;
  closeThreshold?: number;
  maxDrag?: number;
}

export function useMobileSheet(panelRef: Ref<HTMLElement | null>, options: MobileSheetOptions) {
  const closeThreshold = options.closeThreshold ?? 88;
  const maxDrag = options.maxDrag ?? 160;

  /** 当前跟手位移（px）。0 表示没在下拉。 */
  const dragOffset = ref(0);
  /** 手势进行中：此时面板不加过渡，否则会「粘手」。 */
  const dragging = ref(false);

  let startY = 0;
  let tracking = false;
  let previousFocus: HTMLElement | null = null;

  /**
   * 面板内按 DOM 顺序的可聚焦元素。
   *
   * **不要用 `offsetParent !== null` 判可见性**：happy-dom / jsdom 没有布局，
   * 该属性恒为 null，会把列表判空、让焦点陷阱静默失效（而测试还是绿的）。
   * 这里改用与布局无关的判据：显式 hidden / aria-hidden / disabled。
   */
  function focusables(): HTMLElement[] {
    const panel = panelRef.value;
    if (!panel) {
      return [];
    }
    return Array.from(panel.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)).filter(
      (element) =>
        !element.hasAttribute('disabled') &&
        !element.hidden &&
        element.closest('[aria-hidden="true"]') === null,
    );
  }

  function onKeydown(event: KeyboardEvent): void {
    if (event.key === 'Escape') {
      event.stopPropagation();
      options.onClose();
      return;
    }
    if (event.key !== 'Tab') {
      return;
    }
    const items = focusables();
    if (items.length === 0) {
      return;
    }
    const first = items[0];
    const last = items[items.length - 1];
    const active = document.activeElement as HTMLElement | null;
    // 焦点跑到面板外（或压根不在面板里）时，Tab 一律拉回首项，否则会逃到背后的页面。
    if (!active || !items.includes(active)) {
      event.preventDefault();
      first.focus();
      return;
    }
    if (event.shiftKey && active === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && active === last) {
      event.preventDefault();
      first.focus();
    }
  }

  function onTouchStart(event: TouchEvent): void {
    const panel = panelRef.value;
    if (!panel || event.touches.length !== 1) {
      return;
    }
    // 内层没滚到顶就不接管——否则「往上翻内容」会被误判成「要关弹层」。
    tracking = panel.scrollTop <= 0;
    startY = event.touches[0].clientY;
  }

  function onTouchMove(event: TouchEvent): void {
    if (!tracking || event.touches.length !== 1) {
      return;
    }
    const panel = panelRef.value;
    if (!panel) {
      return;
    }
    if (panel.scrollTop > 0) {
      // 下拉过程中内层又滚动了（惯性回弹），立刻放弃这次手势。
      tracking = false;
      dragging.value = false;
      dragOffset.value = 0;
      return;
    }
    const delta = event.touches[0].clientY - startY;
    if (delta <= 0) {
      dragging.value = false;
      dragOffset.value = 0;
      return;
    }
    // 接管后必须阻止默认行为，否则 iOS 会用页面回弹吃掉这段位移。
    event.preventDefault();
    dragging.value = true;
    dragOffset.value = Math.min(delta, maxDrag);
  }

  function onTouchEnd(): void {
    const shouldClose = tracking && dragOffset.value >= closeThreshold;
    tracking = false;
    dragging.value = false;
    dragOffset.value = 0;
    if (shouldClose) {
      options.onClose();
    }
  }

  onMounted(() => {
    previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    window.addEventListener('keydown', onKeydown, true);
    const panel = panelRef.value;
    if (panel) {
      panel.addEventListener('touchstart', onTouchStart, { passive: true });
      panel.addEventListener('touchmove', onTouchMove, { passive: false });
      panel.addEventListener('touchend', onTouchEnd);
      panel.addEventListener('touchcancel', onTouchEnd);
    }
    // 打开即把焦点「放进面板」：聚焦面板自身（模板上 tabindex="-1"），
    // 而不是首个输入框——iOS 上聚焦输入框会立刻弹键盘，而键盘遮挡不在本单范围。
    // preventScroll：避免聚焦瞬间把面板内部滚到中间。
    panel?.focus({ preventScroll: true });
  });

  onBeforeUnmount(() => {
    window.removeEventListener('keydown', onKeydown, true);
    const panel = panelRef.value;
    if (panel) {
      panel.removeEventListener('touchstart', onTouchStart);
      panel.removeEventListener('touchmove', onTouchMove);
      panel.removeEventListener('touchend', onTouchEnd);
      panel.removeEventListener('touchcancel', onTouchEnd);
    }
    previousFocus?.focus?.({ preventScroll: true });
    previousFocus = null;
  });

  return { dragOffset, dragging };
}
