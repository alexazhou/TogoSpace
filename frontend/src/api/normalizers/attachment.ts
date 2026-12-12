import type { MessageAttachment } from '../../types';
import type { RawMessageAttachment } from '../types/raw';

/**
 * 消息附件归一化（#527）。
 *
 * 服务端契约见设计 §2.1：`attachments` 是 `[{ resource_id, filename, mime_type }]`。
 * 这里做**防御性**收敛：只保留 `resource_id` 为正整数的项，字符串字段缺省成空串。
 * 理由：`resource_id` 是渲染与请求的唯一依据，缺了它这条附件无法定位；
 * 而 `filename` / `mime_type` 只影响展示与提示，缺了不该让整条消息变成脏数据。
 */
export function normalizeMessageAttachments(value: unknown): MessageAttachment[] {
  if (!Array.isArray(value)) {
    return [];
  }

  const result: MessageAttachment[] = [];
  for (const entry of value) {
    const record = entry as RawMessageAttachment | null;
    if (!record || typeof record !== 'object') {
      continue;
    }
    const resourceId = Number(record.resource_id);
    if (!Number.isFinite(resourceId) || !Number.isInteger(resourceId) || resourceId <= 0) {
      continue;
    }
    result.push({
      resource_id: resourceId,
      filename: typeof record.filename === 'string' ? record.filename : '',
      mime_type: typeof record.mime_type === 'string' ? record.mime_type : '',
    });
  }
  return result;
}
