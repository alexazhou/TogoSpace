import { describe, expect, it } from 'vitest';

import { normalizeMessageAttachments } from '../attachment';

/**
 * #527：消息附件归一化（raw → typed）。
 *
 * 服务端给的是 `[{ resource_id, filename, mime_type }]`，但历史消息（迁移前）、
 * 第三方 WS 消息可能缺字段甚至整个不是数组。这里的判据是**渲染前提**：
 * `resource_id` 是唯一能定位内容的依据，缺了它这条附件渲染不出来（会永远转圈），
 * 所以必须丢掉；`filename` / `mime_type` 只影响提示，缺了收敛成空串即可。
 */
describe('normalizeMessageAttachments', () => {
  it('合法项原样带出', () => {
    expect(normalizeMessageAttachments([
      { resource_id: 42, filename: 'a.png', mime_type: 'image/png' },
    ])).toEqual([{ resource_id: 42, filename: 'a.png', mime_type: 'image/png' }]);
  });

  it('缺省 / 非数组 / null 都收敛成空数组（不是 undefined，调用方无需兜底）', () => {
    expect(normalizeMessageAttachments(undefined)).toEqual([]);
    expect(normalizeMessageAttachments(null)).toEqual([]);
    expect(normalizeMessageAttachments('[]')).toEqual([]);
    expect(normalizeMessageAttachments({ resource_id: 1 })).toEqual([]);
  });

  it('resource_id 非法（缺失 / 0 / 负数 / 小数 / 非数字）的项被丢弃', () => {
    expect(normalizeMessageAttachments([
      { filename: 'no-id.png' },
      { resource_id: 0 },
      { resource_id: -3 },
      { resource_id: 1.5 },
      { resource_id: 'abc' },
      { resource_id: null },
      null,
      'x',
    ])).toEqual([]);
  });

  it('resource_id 是数字字符串时按数字收敛（后端偶有 string 化）', () => {
    expect(normalizeMessageAttachments([{ resource_id: '7' }])).toEqual([
      { resource_id: 7, filename: '', mime_type: '' },
    ]);
  });

  it('部分字段缺失只补空串，不整条丢弃', () => {
    expect(normalizeMessageAttachments([{ resource_id: 5 }])).toEqual([
      { resource_id: 5, filename: '', mime_type: '' },
    ]);
  });

  it('顺序保持不变（图片网格顺序 = 发送顺序）', () => {
    const ids = normalizeMessageAttachments([
      { resource_id: 3 }, { resource_id: 1 }, { resource_id: 2 },
    ]).map((item) => item.resource_id);
    expect(ids).toEqual([3, 1, 2]);
  });
});
