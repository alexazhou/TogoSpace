import { describe, expect, it } from 'vitest';
import { normalizeAgent } from '../agent';

/**
 * `avatar` 的映射层（raw → typed）。
 *
 * 这一层如果悄悄丢字段，界面表现是「所有人都回到哈希默认」，功能看起来「没生效」，
 * 很难从 UI 反推原因 —— 所以单独钉住它。
 *
 * 注意它复用 `src/avatarRef.ts` 的规范化（与展示侧同一份 kind 白名单/编号范围），
 * 因此这里的期望值就是**入库形态**：补零 3 位、未实现形态归 `null`。
 */
function rawAgent(overrides: Record<string, unknown> = {}) {
  return {
    id: 5,
    name: 'Alice',
    i18n: {},
    ...overrides,
  } as never;
}

describe('normalizeAgent: avatar', () => {
  it('内置素材引用原样带出（已是规范写法）', () => {
    expect(normalizeAgent(rawAgent({ avatar: 'builtin:057' })).avatar).toBe('builtin:057');
    expect(normalizeAgent(rawAgent({ avatar: 'builtin:001' })).avatar).toBe('builtin:001');
    expect(normalizeAgent(rawAgent({ avatar: 'builtin:116' })).avatar).toBe('builtin:116');
  });

  it('非规范写法被规范成补零 3 位', () => {
    expect(normalizeAgent(rawAgent({ avatar: 'builtin:57' })).avatar).toBe('builtin:057');
    expect(normalizeAgent(rawAgent({ avatar: 'builtin:1' })).avatar).toBe('builtin:001');
  });

  it('null / 字段缺席都收敛成 null（= 未设置，沿用哈希）', () => {
    expect(normalizeAgent(rawAgent({ avatar: null })).avatar).toBeNull();
    expect(normalizeAgent(rawAgent()).avatar).toBeNull();
  });

  it('本版未实现的形态收敛成 null，不会把渲染不出来的值带进界面', () => {
    expect(normalizeAgent(rawAgent({ avatar: 'user:123' })).avatar).toBeNull();
    expect(normalizeAgent(rawAgent({ avatar: 'url:https://example.com/a.png' })).avatar).toBeNull();
  });

  it('越界 / 非法值收敛成 null', () => {
    for (const bad of ['builtin:0', 'builtin:117', 'builtin:abc', 'builtin:', 'builtin:044x', 'BUILTIN:044', '', 57, true]) {
      expect(normalizeAgent(rawAgent({ avatar: bad })).avatar, String(bad)).toBeNull();
    }
  });
});
