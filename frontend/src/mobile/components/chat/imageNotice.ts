import type { RejectedImage } from '../../../composables/useChatImageAttachments';

/**
 * 把「图片被拒原因」翻成一句可读提示（#528 T6）。
 *
 * 文案 key 与 PC 端（`ConsoleChatPanel.vue` / `AgentActivityDialog.vue`）完全一致，
 * 只是把这几个 switch 抽出来给手机端两个入口（房间对话页 / Agent 督导面板）共用，
 * 免得两处各写一遍后提示口径漂移。
 */
export type TranslateFn = (key: string, params?: Record<string, unknown>) => string;

export function describeRejectedImages(
  rejected: RejectedImage[],
  t: TranslateFn,
  maxSizeMb: number,
): string {
  if (rejected.length === 0) {
    return '';
  }
  const first = rejected[0];
  const more = rejected.length > 1 ? `（+${rejected.length - 1}）` : '';
  switch (first.reason) {
    case 'unsupported-type':
      return `${t('chat.imageRejectedUnsupported', { name: first.fileName })}${more}`;
    case 'empty':
      return `${t('chat.imageRejectedEmpty', { name: first.fileName })}${more}`;
    case 'too-large':
      return `${t('chat.imageRejectedTooLarge', {
        name: first.fileName,
        limit: `${maxSizeMb} MB`,
        detail: first.detail,
      })}${more}`;
    case 'too-many':
      return t('chat.imageRejectedTooMany', { count: Number(first.detail) || 4 });
    default:
      return '';
  }
}
