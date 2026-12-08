import { describe, expect, it } from 'vitest';
import { normalizeRoom } from '../normalizers/room';

/**
 * #516：`operator_unread` 是服务端算出的 Operator 未读数，作为房间列表里
 * `unread` 的初值。它是外部输入，必须归一化：非整数 / 负数 / 缺省一律 0，
 * 否则脏数据会点亮一个不存在的未读角标。
 */
function rawRoom(overrides: Record<string, unknown> = {}) {
  return {
    gt_room: { id: 3, name: 'general', type: 'group', tags: [] },
    state: 'idle',
    need_scheduling: false,
    current_turn_agent_id: null,
    agents: [],
    agent_read_index: {},
    ...overrides,
  } as never;
}

describe('normalizeRoom：operator_unread（#516）', () => {
  it('整数正数原样透出', () => {
    expect(normalizeRoom(rawRoom({ operator_unread: 5 })).operator_unread).toBe(5);
  });

  it('缺省 / 0 归一化为 0', () => {
    expect(normalizeRoom(rawRoom()).operator_unread).toBe(0);
    expect(normalizeRoom(rawRoom({ operator_unread: 0 })).operator_unread).toBe(0);
  });

  it('负数 / 非整数 / 字符串一律 0', () => {
    expect(normalizeRoom(rawRoom({ operator_unread: -3 })).operator_unread).toBe(0);
    expect(normalizeRoom(rawRoom({ operator_unread: 1.5 })).operator_unread).toBe(0);
    expect(normalizeRoom(rawRoom({ operator_unread: '7' })).operator_unread).toBe(0);
    expect(normalizeRoom(rawRoom({ operator_unread: null })).operator_unread).toBe(0);
  });
});
