import { computed, ref } from 'vue';
import { readStorageItem, writeStorageItem } from '../../utils/storage';

/**
 * 手机端的日/夜主题切换（#492 标准 3）。
 *
 * 复用 PC 的存储键 `theme-mode`（值只有 `'light' | 'dark'`）：
 * - 读：与 `mobile/main.ts` 启动时同一套规则（非 `'light'` 一律按 `dark`）；
 * - 写：切换后落盘，PC 下次启动也跟着这个键走，两端不会各记一套。
 *
 * 只切 `data-theme`（`theme/tokens.css` 靠它选调色板）。
 * **不跟随** `theme-light-preset` / `theme-dark-preset`（PC 的预设色板）——手机端目前只支持
 * 两套基础调色板，跟随预设要先把 tokens.css 的预设维度搬进手机端，本轮不做（已报备）。
 */

const THEME_STORAGE_KEY = 'theme-mode';
export type MobileThemeMode = 'light' | 'dark';

function normalizeMode(value: string | null): MobileThemeMode {
  return value === 'light' ? 'light' : 'dark';
}

const mode = ref<MobileThemeMode>(normalizeMode(readStorageItem(THEME_STORAGE_KEY)));

function apply(next: MobileThemeMode): void {
  if (typeof document !== 'undefined') {
    document.documentElement.dataset.theme = next;
  }
}

// 模块级立即对齐一次：`main.ts` 已按同一规则设过，这里只是保证「先 import 再挂载」的路径也一致。
apply(mode.value);

export function useMobileTheme() {
  const isDark = computed(() => mode.value === 'dark');

  function setMode(next: MobileThemeMode): void {
    mode.value = next;
    apply(next);
    writeStorageItem(THEME_STORAGE_KEY, next);
  }

  function toggle(): void {
    setMode(isDark.value ? 'light' : 'dark');
  }

  return { mode, isDark, setMode, toggle };
}
