import { afterEach, describe, expect, it, vi } from 'vitest';
import { readStorageItem, removeStorageItem, writeStorageItem } from '../storage';

/**
 * `utils/storage.ts` 的价值全在「失败路径」：读不到 → null（调用方用默认值）、写不进 → 静默。
 * 这里逐条咬住那三个失败来源（被拦截 / 配额超限 / 键不存在），否则它只是 `localStorage` 的别名。
 */
afterEach(() => {
  vi.restoreAllMocks();
  localStorage.clear();
});

describe('utils/storage', () => {
  it('读回已写入的值；键不存在返回 null', () => {
    writeStorageItem('k', 'v');
    expect(readStorageItem('k')).toBe('v');
    expect(readStorageItem('missing')).toBeNull();
  });

  it('读取被拦截（抛 SecurityError）时返回 null，不向上抛', () => {
    vi.spyOn(window.localStorage, 'getItem').mockImplementation(() => {
      throw new Error('SecurityError');
    });
    expect(() => readStorageItem('k')).not.toThrow();
    expect(readStorageItem('k')).toBeNull();
  });

  it('写入超配额（QuotaExceededError）时静默忽略，不向上抛', () => {
    vi.spyOn(window.localStorage, 'setItem').mockImplementation(() => {
      throw new Error('QuotaExceededError');
    });
    expect(() => writeStorageItem('k', 'v')).not.toThrow();
    expect(readStorageItem('k')).toBeNull();
  });

  it('删除会真的清掉键；删除被拦截时静默忽略', () => {
    writeStorageItem('k', 'v');
    removeStorageItem('k');
    expect(readStorageItem('k')).toBeNull();

    writeStorageItem('k2', 'v2');
    vi.spyOn(window.localStorage, 'removeItem').mockImplementation(() => {
      throw new Error('SecurityError');
    });
    expect(() => removeStorageItem('k2')).not.toThrow();
  });
});
