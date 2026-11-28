/**
 * `localStorage` 的安全同步读写。
 *
 * 收口理由（此前 4 个非响应式/启动期模块直接裸调 `localStorage.getItem/setItem`）：
 * 1. **Safari 无痕 / 站点数据被禁用**：连访问 `localStorage` 本身都可能抛 `SecurityError`；
 * 2. **配额超限**：`setItem` 抛 `QuotaExceededError`；
 * 3. **SSR / 非浏览器环境**：`window` 不存在。
 *
 * 约定：读失败一律返回 `null`（= 没有可用的落盘值，调用方保持自己的默认值）；写/删失败静默忽略。
 * 因此这些都是「尽力持久化」，不保证成功，也不向上抛——调用方不得据此判断持久化是否生效。
 */
function storage(): Storage | null {
  try {
    if (typeof window === 'undefined') {
      return null;
    }
    return window.localStorage;
  } catch {
    // 访问 localStorage 本身被策略拦截（无痕 / 站点数据禁用）
    return null;
  }
}

/** 读字符串；拿不到 / 被拦截 → `null`。 */
export function readStorageItem(key: string): string | null {
  try {
    return storage()?.getItem(key) ?? null;
  } catch {
    return null;
  }
}

/** 写字符串；失败（配额 / 被拦截）静默忽略。 */
export function writeStorageItem(key: string, value: string): void {
  try {
    storage()?.setItem(key, value);
  } catch {
    // 配额超限 / 无痕模式：不影响交互，丢掉这次持久化即可
  }
}

/** 删键；失败静默忽略。 */
export function removeStorageItem(key: string): void {
  try {
    storage()?.removeItem(key);
  } catch {
    // 同上
  }
}
