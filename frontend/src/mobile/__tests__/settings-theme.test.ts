import { beforeEach, describe, expect, it, vi } from 'vitest';

/**
 * #503 标准 2 的持久化判据（主题三态 + 独立存储键）。
 *
 * 这组用「重置模块 + 动态 import」来模拟真实启动：`useMobileTheme` 在模块加载时就会读存储、
 * 写 `data-theme`，所以每个用例必须从干净的模块状态开始，否则测的是上一个用例的残留。
 *
 * 关键契约（PM 决定 C）：
 * 1. 手机端写自己的 `mobile-theme-mode`，**不碰** PC 的 `theme-mode`；
 * 2. 首次（没有自己的键）继承 PC 的 `theme-mode`（只认 light/dark，其它按 dark）；
 * 3. 写进 `data-theme` 的永远只有 light/dark；`system` 现算，OS 切换要即时跟随。
 */

type Listener = () => void;

function stubMatchMedia(prefersDark: boolean): { listeners: Listener[]; setDark: (dark: boolean) => void } {
  const listeners: Listener[] = [];
  let dark = prefersDark;
  const media = {
    get matches() {
      return dark;
    },
    media: '(prefers-color-scheme: dark)',
    onchange: null,
    addEventListener: (_type: string, listener: Listener) => listeners.push(listener),
    removeEventListener: () => {},
    addListener: (listener: Listener) => listeners.push(listener),
    removeListener: () => {},
    dispatchEvent: () => false,
  };
  Object.defineProperty(window, 'matchMedia', {
    configurable: true,
    writable: true,
    value: vi.fn().mockImplementation(() => media),
  });
  return {
    listeners,
    setDark: (next: boolean) => {
      dark = next;
      for (const listener of listeners) {
        listener();
      }
    },
  };
}

async function loadModule(stored: Record<string, string>) {
  window.localStorage.clear();
  for (const [key, value] of Object.entries(stored)) {
    window.localStorage.setItem(key, value);
  }
  vi.resetModules();
  return (await import('../composables/useMobileTheme')) as typeof import('../composables/useMobileTheme');
}

beforeEach(() => {
  window.localStorage.clear();
  delete document.documentElement.dataset.theme;
});

describe('mobile/composables/useMobileTheme（#503 标准 2）', () => {
  it('首次打开没有任何键：按 dark 起（与升级前行为一致）', async () => {
    stubMatchMedia(false);
    const mod = await loadModule({});
    expect(mod.resolveStoredTheme()).toBe('dark');
    expect(document.documentElement.dataset.theme).toBe('dark');
  });

  it('首次打开继承 PC 的 theme-mode=light', async () => {
    stubMatchMedia(true);
    const mod = await loadModule({ 'theme-mode': 'light' });
    expect(mod.resolveStoredTheme()).toBe('light');
    expect(document.documentElement.dataset.theme).toBe('light');
  });

  it('首次打开时 PC 键是脏值/不存在 → dark（不把脏值带进来）', async () => {
    stubMatchMedia(true);
    const mod = await loadModule({ 'theme-mode': 'weird' });
    expect(mod.resolveStoredTheme()).toBe('dark');
  });

  it('自己的键优先于 PC 键（PC=light，手机=dark）', async () => {
    stubMatchMedia(false);
    const mod = await loadModule({ 'theme-mode': 'light', 'mobile-theme-mode': 'dark' });
    expect(mod.resolveStoredTheme()).toBe('dark');
    expect(document.documentElement.dataset.theme).toBe('dark');
  });

  it('system：写进 data-theme 的是解析后的两态，不是 system', async () => {
    stubMatchMedia(true);
    const mod = await loadModule({ 'mobile-theme-mode': 'system' });
    expect(mod.resolveStoredTheme()).toBe('dark');
    expect(document.documentElement.dataset.theme).toBe('dark');

    stubMatchMedia(false);
    const mod2 = await loadModule({ 'mobile-theme-mode': 'system' });
    expect(mod2.resolveStoredTheme()).toBe('light');
    expect(document.documentElement.dataset.theme).toBe('light');
  });

  it('setMode 只写手机端自己的键，PC 的 theme-mode 一个字都不动', async () => {
    stubMatchMedia(false);
    const mod = await loadModule({ 'theme-mode': 'light' });
    const theme = mod.useMobileTheme();

    theme.setMode('system');
    expect(window.localStorage.getItem('mobile-theme-mode')).toBe('system');
    expect(window.localStorage.getItem('theme-mode')).toBe('light');
    expect(theme.mode.value).toBe('system');

    theme.setMode('dark');
    expect(window.localStorage.getItem('mobile-theme-mode')).toBe('dark');
    expect(document.documentElement.dataset.theme).toBe('dark');
    expect(theme.isDark.value).toBe(true);
  });

  it('system 时 OS 切到深色要即时跟随；非 system 时不受 OS 影响', async () => {
    const media = stubMatchMedia(false);
    const mod = await loadModule({ 'mobile-theme-mode': 'system' });
    expect(document.documentElement.dataset.theme).toBe('light');

    media.setDark(true);
    expect(document.documentElement.dataset.theme).toBe('dark');

    const theme = mod.useMobileTheme();
    theme.setMode('light');
    media.setDark(true);
    expect(document.documentElement.dataset.theme).toBe('light');
  });
});
