import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  THEME_COLOR,
  applyThemeColor,
  installThemeColorSync,
  normalizeThemeMode,
  resolveThemeColor,
} from '../utils/themeColor';

/** 造一条 `<meta name="theme-color">`，内容随用例指定。 */
function mountThemeColorMeta(initial = '#000000'): HTMLMetaElement {
  const meta = document.createElement('meta');
  meta.setAttribute('name', 'theme-color');
  meta.setAttribute('content', initial);
  document.head.appendChild(meta);
  return meta;
}

/**
 * 把 `getComputedStyle` 桩成「按当前 data-theme 返回页面底色变量」。
 *
 * 为什么必须桩：jsdom 不做属性选择器级的自定义属性级联
 * （`:root[data-theme='light']` 永远压过 `:root`），真实 Chrome 才按级联算。
 * 所以这里桩掉浏览器行为，只测我们自己的「选变量 → 写 meta」逻辑。
 */
function stubPageBgVars(vars: Record<'light' | 'dark', string>): void {
  vi.spyOn(window, 'getComputedStyle').mockImplementation(
    () =>
      ({
        getPropertyValue: (name: string) =>
          name === '--mx-page-bg'
            ? document.documentElement.dataset.theme === 'light'
              ? vars.light
              : vars.dark
            : '',
      }) as unknown as CSSStyleDeclaration,
  );
}

describe('mobile/utils/themeColor', () => {
  beforeEach(() => {
    document.head.innerHTML = '';
    document.documentElement.removeAttribute('data-theme');
  });

  afterEach(() => {
    vi.restoreAllMocks();
    document.head.innerHTML = '';
    document.documentElement.removeAttribute('data-theme');
  });

  it('normalizeThemeMode 只认 light，其余一律当 dark', () => {
    expect(normalizeThemeMode('light')).toBe('light');
    expect(normalizeThemeMode('dark')).toBe('dark');
    expect(normalizeThemeMode(null)).toBe('dark');
    expect(normalizeThemeMode('')).toBe('dark');
  });

  it('没有 meta 时不抛错、也不静默写坏值', () => {
    document.documentElement.dataset.theme = 'light';
    expect(() => applyThemeColor()).not.toThrow();
    // 装同步器同理：没有 meta 也应安静跳过，不能把页面搞崩。
    const uninstall = installThemeColorSync();
    expect(() => uninstall()).not.toThrow();
  });

  it('取不到 CSS 变量时回退到常量（字面值钉死），且跟随 data-theme', () => {
    const meta = mountThemeColorMeta();

    // 这里刻意写字面值而不是 THEME_COLOR.light/dark：否则「把常量改成任意值」用例自己就跟着变，
    // 等于没断言。兜底色是 mobile.html 里 `theme-color` 的静态值，必须与它一致才能防闪烁。
    document.documentElement.dataset.theme = 'light';
    applyThemeColor();
    expect(meta.getAttribute('content')).toBe('#ffffff');

    document.documentElement.dataset.theme = 'dark';
    applyThemeColor();
    expect(meta.getAttribute('content')).toBe('#070e18');
    expect(THEME_COLOR).toEqual({ light: '#ffffff', dark: '#070e18' });
  });

  it('CSS 里有页面底色变量时用它（不和样式脱钩抄死值）', () => {
    const meta = mountThemeColorMeta();
    stubPageBgVars({ light: '#FAFBFC', dark: '#0A1B2C' });

    document.documentElement.dataset.theme = 'light';
    applyThemeColor();
    expect(meta.getAttribute('content')).toBe('#fafbfc');

    document.documentElement.dataset.theme = 'dark';
    applyThemeColor();
    expect(meta.getAttribute('content')).toBe('#0a1b2c');
  });

  it('没有 --mx-page-bg 时退到 --surface-page', () => {
    const meta = mountThemeColorMeta();
    vi.spyOn(window, 'getComputedStyle').mockImplementation(
      () =>
        ({
          getPropertyValue: (name: string) => (name === '--surface-page' ? '#08121e' : ''),
        }) as unknown as CSSStyleDeclaration,
    );

    document.documentElement.dataset.theme = 'dark';
    applyThemeColor();
    expect(meta.getAttribute('content')).toBe('#08121e');
  });

  it('变量值不是 #rrggbb（如 rgba/空）时不写脏值，回退常量', () => {
    mountThemeColorMeta();
    vi.spyOn(window, 'getComputedStyle').mockImplementation(
      () =>
        ({
          getPropertyValue: (name: string) =>
            name === '--mx-page-bg' ? 'rgba(7, 14, 24, 0.8)' : '',
        }) as unknown as CSSStyleDeclaration,
    );

    document.documentElement.dataset.theme = 'dark';
    expect(resolveThemeColor()).toBe(THEME_COLOR.dark);
  });

  it('装好后改 data-theme，meta 自动跟着变（切主题无需手动调用）', async () => {
    const meta = mountThemeColorMeta();
    stubPageBgVars({ light: '#ffffff', dark: '#070e18' });
    document.documentElement.dataset.theme = 'dark';

    const uninstall = installThemeColorSync();
    expect(meta.getAttribute('content')).toBe('#070e18');

    document.documentElement.dataset.theme = 'light';
    // MutationObserver 回调不在同一 tick 内投递：等一个宏任务再断言。
    await new Promise((r) => setTimeout(r, 0));
    expect(meta.getAttribute('content')).toBe('#ffffff');

    uninstall();
    document.documentElement.dataset.theme = 'dark';
    await new Promise((r) => setTimeout(r, 0));
    // 卸载后不再写：仍是上一次的 light 值。
    expect(meta.getAttribute('content')).toBe('#ffffff');
  });
});
