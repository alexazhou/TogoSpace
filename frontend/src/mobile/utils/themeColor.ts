/**
 * 系统栏 / 浏览器顶栏取色（#494）。
 *
 * 为什么需要：PWA standalone 下，手机上那条系统栏区域的颜色来自
 * `<meta name="theme-color">`；manifest 里的 `theme_color` 只在**启动期**读一次，
 * 切主题时改不动它。所以运行期必须有一个地方把「当前主题 → 页面底色」写回这条 meta。
 *
 * 刻意做成独立模块、只观察 `data-theme`，不去改任何主题开关的实现：
 * 谁改 `data-theme`（现在只有 `main.ts` 启动时设一次，日后顶栏的日/夜按钮也是）都自动生效，
 * 不会出现「加了新入口但忘了同步 theme-color」。
 *
 * 取值优先级：CSS 变量（页面真实底色）> 常量兜底。这样 theme-color 永远等于页面底色，
 * 而不是抄死一个和样式脱钩的十六进制值 —— 底色改版/换主题时不需要再动这份代码。
 */

export type MobileThemeMode = 'light' | 'dark';

/**
 * 页面底色的候选变量：`--mx-page-bg` 是移动端专用页面底色，
 * `--surface-page` 是更早的通用页面底色（PC 也在用）。前者不存在时读后者。
 */
const PAGE_BG_TOKENS = ['--mx-page-bg', '--surface-page'] as const;

/** CSS 变量取不到时（如首帧样式未就绪、单测 jsdom）用的兜底色，暗色对齐 tokens.css 的 :root。 */
export const THEME_COLOR: Record<MobileThemeMode, string> = {
  light: '#ffffff',
  dark: '#070e18',
};

export function normalizeThemeMode(value: string | null): MobileThemeMode {
  return value === 'light' ? 'light' : 'dark';
}

function themeColorMeta(): Element | null {
  return document.querySelector('meta[name="theme-color"]');
}

function readCssVar(name: string): string {
  if (typeof window === 'undefined' || typeof window.getComputedStyle !== 'function') {
    return '';
  }
  const raw = window.getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  // 只接受 #rrggbb：变量可能被写成 rgba()/空值，那种情况宁可回退常量也不写脏值给 meta。
  return /^#[0-9a-fA-F]{6}$/.test(raw) ? raw.toLowerCase() : '';
}

/** 解析「当前 `data-theme` 对应的 theme-color」：先问样式，样式没答案才用常量。 */
export function resolveThemeColor(): string {
  for (const token of PAGE_BG_TOKENS) {
    const value = readCssVar(token);
    if (value) {
      return value;
    }
  }
  const mode = normalizeThemeMode(document.documentElement.dataset.theme ?? null);
  return THEME_COLOR[mode];
}

/** 按当前 `data-theme` 把 `theme-color` 写一次；没有该 meta 时安静跳过。 */
export function applyThemeColor(): void {
  const meta = themeColorMeta();
  if (!meta) {
    return;
  }
  meta.setAttribute('content', resolveThemeColor());
}

/**
 * 装一次：先按当前主题写一次，再盯住 `data-theme` 的后续变化持续同步。
 * 返回卸载函数（便于测试与将来热更新清理）。
 */
export function installThemeColorSync(): () => void {
  if (typeof document === 'undefined' || typeof MutationObserver === 'undefined') {
    return () => {};
  }
  applyThemeColor();
  const observer = new MutationObserver(() => applyThemeColor());
  observer.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
  return () => observer.disconnect();
}
