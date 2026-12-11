import { beforeEach, describe, expect, it } from 'vitest';

import type { RawMessageInfo } from '../../api';
import { resolveMessagePreviewText } from '../roomPreview';
import {
  applyRealtimeEvent,
  clearRuntimeStore,
  getRoomMessages,
  getTeamRooms,
  normalizeMessage,
  seedRoomMessages,
  seedTeamRooms,
} from '../runtimeStore';
import type { MessageInfo, RoomState } from '../../types';

/**
 * #527：图片消息在 runtimeStore 里的三条口径。
 *
 * 1. **归一化只有一条路**：HTTP 历史与 WS 实时都必须经过 `normalizeMessage`，
 *    否则「刷新后有图、实时推来的没图」这种只在某个时刻复现的缺陷会出现。
 * 2. **临时消息身份不能撞键**：纯图片消息 `content` 为空，同一发送者在同一毫秒
 *    连发两张图时，只靠 `sender + time + content` 会把第二条当重复丢掉。
 * 3. **会话列表预览不能变空白**：正文为空但有附件 → `[图片]`。
 */

function rawMessage(overrides: Partial<RawMessageInfo> = {}): RawMessageInfo {
  return {
    id: null,
    sender_id: 1,
    content: '',
    send_time: '2026-12-12 02:00:00',
    seq: 1,
    insert_immediately: false,
    ...overrides,
  } as RawMessageInfo;
}

function message(overrides: Partial<MessageInfo> = {}): MessageInfo {
  return {
    db_id: null,
    sender_id: 1,
    sender_display_name: 'Alpha',
    content: '',
    time: '2026-12-12 02:00:00',
    seq: 1,
    insert_immediately: false,
    ...overrides,
  };
}

function room(overrides: Partial<RoomState> = {}): RoomState {
  return {
    room_id: 10,
    name: 'dev',
    kind: 'group',
    unread: 0,
    preview: '',
    last_message_time: null,
    ...overrides,
  } as RoomState;
}

beforeEach(() => {
  clearRuntimeStore();
});

describe('normalizeMessage: attachments', () => {
  it('缺省字段收敛成 [] （不是 undefined）', () => {
    expect(normalizeMessage(1, rawMessage()).attachments).toEqual([]);
  });

  it('raw 里的 attachments 原样归一（HTTP 历史路径）', () => {
    const normalized = normalizeMessage(1, rawMessage({
      content: '看图',
      attachments: [{ resource_id: 11, filename: 'a.png', mime_type: 'image/png' }],
    }));
    expect(normalized.attachments).toEqual([
      { resource_id: 11, filename: 'a.png', mime_type: 'image/png' },
    ]);
  });

  it('同一条 raw 无论从哪条路径进来都得到同一份附件（口径唯一）', () => {
    const raw = rawMessage({
      content: '',
      attachments: [{ resource_id: 9, filename: 'x.webp', mime_type: 'image/webp' }],
    });
    // 历史路径：先 normalize 再 seedRoomMessages
    seedRoomMessages(10, [normalizeMessage(1, raw)]);
    const fromHistory = getRoomMessages(10)[0]!.attachments;

    // 实时路径：WS 事件里带的同样是 normalize 后的消息
    applyRealtimeEvent({
      type: 'message',
      teamId: 1,
      roomId: 10,
      roomName: 'dev',
      message: normalizeMessage(1, raw),
    });

    expect(fromHistory).toEqual([{ resource_id: 9, filename: 'x.webp', mime_type: 'image/webp' }]);
    // 两条路径送入同一条消息，去重后仍只有一条（身份口径一致）
    expect(getRoomMessages(10)).toHaveLength(1);
  });
});

describe('临时消息身份（纯图片不撞键）', () => {
  it('同一发送者同一毫秒的两条纯图片消息不会被互相吞掉', () => {
    applyRealtimeEvent({
      type: 'message',
      teamId: 1,
      roomId: 10,
      roomName: 'dev',
      message: message({ seq: 1, attachments: [{ resource_id: 100, filename: 'a.png', mime_type: 'image/png' }] }),
    });
    applyRealtimeEvent({
      type: 'message',
      teamId: 1,
      roomId: 10,
      roomName: 'dev',
      message: message({ seq: 2, attachments: [{ resource_id: 101, filename: 'b.png', mime_type: 'image/png' }] }),
    });

    const stored = getRoomMessages(10);
    expect(stored).toHaveLength(2);
    expect(stored.map((item) => item.attachments?.[0]?.resource_id)).toEqual([100, 101]);
  });

  it('同一条临时消息重复推送仍然只留一条（去重没被放宽）', () => {
    const event = {
      type: 'message' as const,
      teamId: 1,
      roomId: 10,
      roomName: 'dev',
      message: message({ seq: 1, attachments: [{ resource_id: 100, filename: 'a.png', mime_type: 'image/png' }] }),
    };
    applyRealtimeEvent(event);
    applyRealtimeEvent(event);
    expect(getRoomMessages(10)).toHaveLength(1);
  });

  it('无附件的两条纯文本临时消息依旧按 sender+time+content 去重（存量行为不变）', () => {
    applyRealtimeEvent({
      type: 'message',
      teamId: 1,
      roomId: 10,
      roomName: 'dev',
      message: message({ content: 'hi' }),
    });
    applyRealtimeEvent({
      type: 'message',
      teamId: 1,
      roomId: 10,
      roomName: 'dev',
      message: message({ content: 'hi', seq: 2 }),
    });
    expect(getRoomMessages(10)).toHaveLength(1);
  });
});

describe('会话列表预览', () => {
  it('纯图片消息（content 为空）预览为 [图片]，不是空白', () => {
    seedTeamRooms(1, [room()]);
    applyRealtimeEvent({
      type: 'message',
      teamId: 1,
      roomId: 10,
      roomName: 'dev',
      message: message({
        sender_display_name: 'Alpha',
        attachments: [{ resource_id: 100, filename: 'a.png', mime_type: 'image/png' }],
      }),
    });

    const preview = getTeamRooms(1)[0]!.preview;
    expect(preview).toContain('[图片]');
    expect(preview).toContain('Alpha');
  });

  it('图文混排预览同时带 [图片] 与正文', () => {
    seedTeamRooms(1, [room()]);
    applyRealtimeEvent({
      type: 'message',
      teamId: 1,
      roomId: 10,
      roomName: 'dev',
      message: message({
        sender_display_name: 'Alpha',
        content: '看这张',
        attachments: [{ resource_id: 100, filename: 'a.png', mime_type: 'image/png' }],
      }),
    });

    const preview = getTeamRooms(1)[0]!.preview;
    expect(preview).toContain('[图片]');
    expect(preview).toContain('看这张');
  });
});

describe('resolveMessagePreviewText', () => {
  it('无附件时原样返回正文', () => {
    expect(resolveMessagePreviewText({ content: 'hello', attachments: [] })).toBe('hello');
    expect(resolveMessagePreviewText({ content: 'hello' })).toBe('hello');
  });

  it('有附件且正文为空或纯空白 → [图片]，不留空白', () => {
    const attachments = [{ resource_id: 1, filename: '', mime_type: '' }];
    expect(resolveMessagePreviewText({ content: '', attachments })).toBe('[图片]');
    expect(resolveMessagePreviewText({ content: '   ', attachments })).toBe('[图片]');
  });

  it('有附件且有正文 → [图片] + 正文', () => {
    expect(resolveMessagePreviewText({
      content: '看图',
      attachments: [{ resource_id: 1, filename: '', mime_type: '' }],
    })).toBe('[图片] + 看图');
  });
});
