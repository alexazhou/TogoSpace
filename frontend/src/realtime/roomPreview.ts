import { t } from '../i18n';
import type { MessageInfo, RoomState } from '../types';
import { formatPreview } from '../utils';

export type ResolveRoomPreviewOptions = {
  messages?: MessageInfo[];
  previousRoom?: Pick<RoomState, 'preview'> | null;
  preview?: string | null;
  resolveSenderDisplayName: (senderId: number) => string;
};

/**
 * #527：图片消息在会话列表里的正文占位。
 * 纯图片 → `[图片]`；图文混排 → `[图片] + 正文`（正文照常折行）。不留空白。
 */
export function resolveMessagePreviewText(message: Pick<MessageInfo, 'content' | 'attachments'>): string {
  const hasAttachments = (message.attachments?.length ?? 0) > 0;
  if (!hasAttachments) {
    return message.content;
  }
  const text = message.content.trim();
  return text ? `[图片] + ${text}` : '[图片]';
}

export function resolveRoomPreview(options: ResolveRoomPreviewOptions): string {
  const lastMessage = options.messages?.[options.messages.length - 1];
  if (lastMessage) {
    return formatPreview(
      options.resolveSenderDisplayName(lastMessage.sender_id),
      resolveMessagePreviewText(lastMessage),
    );
  }

  const fallbackPreview = options.preview ?? options.previousRoom?.preview ?? '';
  return fallbackPreview || t('message.noMessage');
}

export type ResolveRoomLastMessageTimeOptions = {
  messages?: MessageInfo[];
  previousRoom?: Pick<RoomState, 'last_message_time'> | null;
  lastMessageTime?: string | null;
};

export function resolveRoomLastMessageTime(options: ResolveRoomLastMessageTimeOptions): string {
  const lastMessage = options.messages?.[options.messages.length - 1];
  if (lastMessage?.time) {
    return lastMessage.time;
  }
  return options.lastMessageTime ?? options.previousRoom?.last_message_time ?? '';
}
