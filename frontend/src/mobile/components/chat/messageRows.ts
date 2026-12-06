import type { MessageInfo } from '../../../types';

/**
 * 消息列表行模型（#501）。
 *
 * 抽成纯函数的目的：`MobileMessageList.vue` 只负责画，连续同一人的合并、系统消息不成组、
 * 以及「临时消息没有 db_id」时的稳定 key 都在这里定，单测直接喂数组断言即可，不需要挂组件。
 */
export type MessageRow = {
  key: string;
  message: MessageInfo;
  /** 同一发送者连续发言时，只有首条显示名字/头像。 */
  showSender: boolean;
  showAvatar: boolean;
};

/** 连续发言合并的时间窗：超过这个间隔算「另起一段」，名字重新出现。 */
const GROUP_WINDOW_MS = 5 * 60 * 1000;

/**
 * 列表 key：优先 db_id（服务端唯一）；没有 db_id 的（本地乐观/推送早期）用
 * `seq + sender + time` 组合，保证同一份数据在重排后 key 仍然稳定，不会整列重建。
 */
export function messageKey(message: MessageInfo): string {
  if (message.db_id !== null) {
    return `db:${message.db_id}`;
  }
  return `tmp:${message.seq}:${message.sender_id}:${message.time}`;
}

function parseTime(value: string): number | null {
  const timestamp = Date.parse(value);
  return Number.isNaN(timestamp) ? null : timestamp;
}

function isSameGroup(previous: MessageInfo, current: MessageInfo): boolean {
  if (previous.sender_id !== current.sender_id) {
    return false;
  }
  const before = parseTime(previous.time);
  const after = parseTime(current.time);
  // 时间不可解析（老数据/空值）时不额外拆组：宁可少一条分隔，也不要因为格式差异把同一段打散。
  if (before === null || after === null) {
    return true;
  }
  return Math.abs(after - before) <= GROUP_WINDOW_MS;
}

export function buildMessageRows(messages: MessageInfo[]): MessageRow[] {
  return messages.map((message, index) => {
    const previous = index > 0 ? messages[index - 1] : null;
    // 系统消息（sender_id === -2）永远独立成形，不参与合并。
    const grouped = previous !== null
      && message.sender_id !== -2
      && isSameGroup(previous, message);

    return {
      key: messageKey(message),
      message,
      showSender: !grouped,
      showAvatar: !grouped,
    };
  });
}
