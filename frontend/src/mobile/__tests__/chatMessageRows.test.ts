import { describe, expect, it } from 'vitest';
import { buildMessageRows, messageKey } from '../components/chat/messageRows';
import type { MessageInfo } from '../../types';

function message(overrides: Partial<MessageInfo> = {}): MessageInfo {
  return {
    db_id: 1,
    sender_id: 3,
    sender_display_name: '小马哥',
    content: 'hello',
    time: '2026-12-06 17:00:00',
    seq: 1,
    insert_immediately: false,
    ...overrides,
  };
}

describe('mobile/components/chat/messageRows', () => {
  it('同一发送者连续发言只在首条显示名字/头像', () => {
    const rows = buildMessageRows([
      message({ db_id: 1, time: '2026-12-06 17:00:00' }),
      message({ db_id: 2, time: '2026-12-06 17:01:00' }),
      message({ db_id: 3, time: '2026-12-06 17:02:00' }),
    ]);

    expect(rows.map((row) => row.showSender)).toEqual([true, false, false]);
    expect(rows.map((row) => row.showAvatar)).toEqual([true, false, false]);
  });

  it('换人后名字/头像重新出现', () => {
    const rows = buildMessageRows([
      message({ db_id: 1, sender_id: 3, time: '2026-12-06 17:00:00' }),
      message({ db_id: 2, sender_id: 4, sender_display_name: '李哥', time: '2026-12-06 17:00:30' }),
      message({ db_id: 3, sender_id: 3, time: '2026-12-06 17:00:40' }),
    ]);

    expect(rows.map((row) => row.showSender)).toEqual([true, true, true]);
  });

  it('同一人但间隔超过 5 分钟算另起一段', () => {
    const rows = buildMessageRows([
      message({ db_id: 1, time: '2026-12-06 17:00:00' }),
      message({ db_id: 2, time: '2026-12-06 17:06:01' }),
    ]);

    expect(rows.map((row) => row.showSender)).toEqual([true, true]);
  });

  it('系统消息（sender_id = -2）永不与前后合并', () => {
    const rows = buildMessageRows([
      message({ db_id: 1, sender_id: -2, sender_display_name: '系统', time: '2026-12-06 17:00:00' }),
      message({ db_id: 2, sender_id: -2, sender_display_name: '系统', time: '2026-12-06 17:00:01' }),
    ]);

    expect(rows.map((row) => row.showSender)).toEqual([true, true]);
  });

  it('时间不可解析时不额外拆组（宁可少分隔，不把同一段打散）', () => {
    const rows = buildMessageRows([
      message({ db_id: 1, time: '' }),
      message({ db_id: 2, time: '' }),
    ]);

    expect(rows.map((row) => row.showSender)).toEqual([true, false]);
  });

  it('key：有 db_id 用 db:；没有时用 seq+sender+time 且同一消息稳定', () => {
    const persisted = message({ db_id: 42 });
    expect(messageKey(persisted)).toBe('db:42');

    const transient = message({ db_id: null, seq: 7, sender_id: 3, time: '2026-12-06 17:00:00' });
    expect(messageKey(transient)).toBe(messageKey({ ...transient }));
    expect(messageKey(transient)).not.toBe(messageKey({ ...transient, seq: 8 }));
  });
});
