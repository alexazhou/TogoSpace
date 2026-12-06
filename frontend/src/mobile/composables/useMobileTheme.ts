import { computed, ref } from 'vue';
import { readStorageItem, writeStorageItem } from '../../utils/storage';

/**
 * 手机端的日/夜/跟随系统主题（#492 标准 3，本单 #503 扩第三态并换独立存储键）。
 *
 * 存储键是**手机端自己的** `mobile-theme-mode`（值 `'light' | 'dark' | 'system'`）。
 * 为什么不继续用 PC 的 `theme-mode`：PC 的读取规则是「非 `'light'` 一律按 `dark`」
 * （`src/main.ts:32`、`src/App.vue:58`），手机一旦写进 `'system'`，PC 当天就被解释成暗色——
 * 那是手机改设置污染了 PC 的观感。#503 与 PM 商定的口径是「手机独立键 + 首次继承」：
 * - 本键存在 → 用本键（三态）；
 * - 本键不存在（升级后首次打开）→ 回退读 PC 的 `theme-mode`，只认 `'light' | 'dark'`，
 *   其它一律 `'dark'`（与手机端此前行为一致）⇒ 升级用户的观感不变，PC 也完全不受影响。
 *
 * 写进 `data-theme` 的**永远只有 `light` / `dark`**：`theme/tokens.css` 靠它选调色板，
 * `mobile/utils/themeColor.ts` 也只观察 `data-theme` 来同步状态栏颜色——所以「跟随系统」
 * 不需要动那两处，解析到哪一档就写哪一档。
 */

const THEME_STORAGE_KEY = 'mobile-theme-mode';
/** PC 与手机此前共用的键，现在只作为「首次继承」的只读来源。 */
const LEGACY_THEME_STORAGE_KEY = 'theme-mode';
const SYSTEM_QUERY = '(prefers-color-scheme: dark)';

export type MobileThemeMode = 'light' | 'dark' | 'system';
export type ResolvedThemeMode = 'light' | 'dark';

function asMode(value: string | null): MobileThemeMode | null {
  return value === 'light' || value === 'dark' || value === 'system' ? value : null;
}

/** 读本键；没有则继承 PC 的两态选择（其它值按 `dark`，与既有实现一致）。 */
function readStoredMode(): MobileThemeMode {
  const own = asMode(readStorageItem(THEME_STORAGE_KEY));
  if (own) {
    return own;
  }
  return readStorageItem(LEGACY_THEME_STORAGE_KEY) === 'light' ? 'light' : 'dark';
}

/** 系统当前是否偏好深色；无 `matchMedia` 的环境（SSR / 老浏览器）按浅色。 */
function systemPrefersDark(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
    return false;
  }
  return window.matchMedia(SYSTEM_QUERY).matches === true;
}

/** 三态 → 实际渲染的两态。`system` 现算，不缓存（缓存会在 OS 切换后过期）。 */
export function resolveMode(mode: MobileThemeMode): ResolvedThemeMode {
  if (mode === 'system') {
    return systemPrefersDark() ? 'dark' : 'light';
  }
  return mode;
}

/**
 * 启动期一次性解析（供 `mobile/main.ts` 首屏用，必须在挂载前拿到 `data-theme`，
 * 否则首帧会按默认色画一遍再纠正）。与 `useMobileTheme` 共用同一条读法，避免两处各写一份规则。
 */
export function resolveStoredTheme(): ResolvedThemeMode {
  return resolveMode(readStoredMode());
}

function apply(next: MobileThemeMode): void {
  if (typeof document !== 'undefined') {
    document.documentElement.dataset.theme = resolveMode(next);
  }
}

const mode = ref<MobileThemeMode>(readStoredMode());

// 模块级立即对齐一次：`main.ts` 已按同一规则设过，这里只是保证「先 import 再挂载」的路径也一致。
apply(mode.value);

// OS 主题变化时，只有当前处于 `system` 才跟着改；其它两态不受影响。
// 监听器常驻（一个 matchMedia + 一个回调，代价可忽略），避免在切模式时反复增删监听。
if (typeof window !== 'undefined' && typeof window.matchMedia === 'function') {
  const media = window.matchMedia(SYSTEM_QUERY);
  const onChange = (_event?: MediaQueryListEvent): void => {
    if (mode.value === 'system') {
      apply('system');
    }
  };
  if (typeof media.addEventListener === 'function') {
    media.addEventListener('change', onChange);
  } else if (typeof media.addListener === 'function') {
    // 老 Safari（< 14）只有 addListener；签名是 (callback)，不接受事件参数
    media.addListener(() => onChange());
  }
}

export function useMobileTheme() {
  const isDark = computed(() => resolveMode(mode.value) === 'dark');

  function setMode(next: MobileThemeMode): void {
    mode.value = next;
    apply(next);
    // 只写手机端自己的键：PC 的 `theme-mode` 保持用户原本的选择，不被手机端改写。
    writeStorageItem(THEME_STORAGE_KEY, next);
  }

  function toggle(): void {
    setMode(isDark.value ? 'light' : 'dark');
  }

  return { mode, isDark, setMode, toggle };
}
