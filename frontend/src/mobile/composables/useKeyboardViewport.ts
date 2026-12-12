import { onBeforeUnmount, onMounted, watch, type Ref } from 'vue';

export interface KeyboardViewportOptions {
  /** 键盘首次弹起或高度变化时的回调（例如聊天页列表贴回底部）。 */
  onResize?: () => void;
}

/**
 * 取不随 iOS 软键盘缩小的布局基准高度。
 *
 * iOS WebKit 真机（尤其 PWA standalone）弹起键盘时，`window.innerHeight` 会随
 * `visualViewport.height` 一同缩小（如整屏 896 → 两者都变为 480），单靠
 * `window.innerHeight - viewport.height` 恒得 0，会导致键盘态漏判；
 * 而 `documentElement.clientHeight`（848）与 `documentElement.offsetHeight`（100lvh = 896）
 * 仍保留布局高度。取最大值同时兼容 iOS 真机、普通浏览器与单测环境。
 */
function getLayoutBaselineHeight(): number {
  const docEl = document.documentElement;
  return Math.max(
    window.innerHeight,
    docEl?.clientHeight ?? 0,
    docEl?.offsetHeight ?? 0,
  );
}

/**
 * 复位被 iOS WebKit 聚焦输入框时推偏的外层文档滚动（如 scrollY=416 / offsetTop=368）。
 * 页面高度收缩到 `visualViewport.height` 后，顶栏与输入区已在 0..height 可见区内，
 * 外层一旦滚偏就会把顶栏顶出屏幕外并在底部留白。
 */
function resetWindowScroll(viewport?: VisualViewport | null): void {
  const hasWindowScroll = window.scrollY !== 0 || window.scrollX !== 0;
  const hasViewportOffset = Boolean(
    viewport && ((viewport.offsetTop ?? 0) > 0 || (viewport.pageTop ?? 0) > 0),
  );
  if (hasWindowScroll || hasViewportOffset) {
    window.scrollTo(0, 0);
  }
}

/**
 * 手机端软键盘 / 可见区域同步（#533）：
 * 只在键盘真的挡住内容时（可见高度比布局高度小 80px 以上）给页面写入 `--mx-vv-height`
 * 与 `--mx-composer-inset-bottom: 0px`，其余情况移除变量交回默认布局。
 *
 * `scroll` 事件在键盘动画期间会连续触发（每帧一次），因此记住上一次的键盘态与高度，
 * **值没变就不重设变量、也不触发 `onResize`**，避免 iOS 在键盘动画中重排抖动。
 */
export function useKeyboardViewport(
  targetRef: Ref<HTMLElement | null>,
  options: KeyboardViewportOptions = {},
): void {
  let lastKeyboardOpen = false;
  let lastViewportHeight = 0;

  function handleWindowScroll(): void {
    if (lastKeyboardOpen) {
      resetWindowScroll();
    }
  }

  function syncViewportHeight(): void {
    const element = targetRef.value;
    const viewport = window.visualViewport;
    if (!element || !viewport) {
      return;
    }
    const height = Math.round(viewport.height);
    const scale = viewport.scale ?? 1;
    const keyboardOpen = scale <= 1.01 && getLayoutBaselineHeight() - height > 80;
    if (!keyboardOpen) {
      if (!lastKeyboardOpen) {
        return;
      }
      lastKeyboardOpen = false;
      lastViewportHeight = 0;
      element.style.removeProperty('--mx-vv-height');
      // 键盘收起后 home indicator 重新露出来，底部安全区要还回去。
      element.style.removeProperty('--mx-composer-inset-bottom');
      resetWindowScroll(viewport);
      return;
    }
    if (lastKeyboardOpen && height === lastViewportHeight) {
      // 同高度动画帧不重写 CSS 变量、不抢滚动，但若外层文档被 iOS 推偏仍需拉回 (0, 0)。
      resetWindowScroll(viewport);
      return;
    }
    lastKeyboardOpen = true;
    lastViewportHeight = height;
    element.style.setProperty('--mx-vv-height', `${height}px`);
    // 键盘已盖住 home indicator：PWA standalone 下 env(safe-area-inset-bottom) 仍是 34px，
    // 输入条再垫这段安全区就多出 34pt 空隙，所以展开期间把它压成 0（收起时移除该变量复原）。
    element.style.setProperty('--mx-composer-inset-bottom', '0px');
    resetWindowScroll(viewport);
    options.onResize?.();
  }

  watch(targetRef, (element, prev) => {
    if (element && element !== prev) {
      lastKeyboardOpen = false;
      lastViewportHeight = 0;
      syncViewportHeight();
    }
  });

  onMounted(() => {
    window.visualViewport?.addEventListener('resize', syncViewportHeight);
    window.visualViewport?.addEventListener('scroll', syncViewportHeight);
    window.addEventListener('scroll', handleWindowScroll, { passive: true });
    syncViewportHeight();
  });

  onBeforeUnmount(() => {
    window.visualViewport?.removeEventListener('resize', syncViewportHeight);
    window.visualViewport?.removeEventListener('scroll', syncViewportHeight);
    window.removeEventListener('scroll', handleWindowScroll);
  });
}
