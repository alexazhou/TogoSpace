import { describe, expect, it } from 'vitest';
import { normalizeAgent } from '../agent';

/**
 * `avatar_index` 的映射层（raw → typed）。
 *
 * 这一层如果悄悄丢字段，界面表现是「所有人都回到哈希默认」，功能看起来「没生效」，
 * 很难从 UI 反推原因 —— 所以单独钉住它。
 */
function rawAgent(overrides: Record<string, unknown> = {}) {
  return {
    id: 5,
    name: 'Alice',
    i18n: {},
    ...overrides,
  } as never;
}

describe('normalizeAgent: avatar_index', () => {
  it('合法编号原样带出', () => {
    expect(normalizeAgent(rawAgent({ avatar_index: 57 })).avatar_index).toBe(57);
    expect(normalizeAgent(rawAgent({ avatar_index: 1 })).avatar_index).toBe(1);
    expect(normalizeAgent(rawAgent({ avatar_index: 116 })).avatar_index).toBe(116);
  });

  it('null / 字段缺席都收敛成 null（= 未设置，沿用哈希）', () => {
    expect(normalizeAgent(rawAgent({ avatar_index: null })).avatar_index).toBeNull();
    expect(normalizeAgent(rawAgent()).avatar_index).toBeNull();
  });

  it('越界与非整数收敛成 null，不会把 404 图带进界面', () => {
    for (const bad of [0, -1, 117, 999, 1.5, 'abc', NaN]) {
      expect(normalizeAgent(rawAgent({ avatar_index: bad })).avatar_index, String(bad)).toBeNull();
    }
  });

  it('数字字符串按数字处理', () => {
    expect(normalizeAgent(rawAgent({ avatar_index: '57' })).avatar_index).toBe(57);
  });
});
