import { beforeEach, describe, expect, it, vi } from 'vitest';

/**
 * #527：两条发送路径的**线上契约**（设计 §2.1）：`resource_ids` 只在有图时出现。
 *
 * 为什么要单独钉一层：`resource_ids: []` 与「不传该字段」在后端语义不同
 * （空数组是显式「本条没有附件」，缺字段是「未涉及」）。如果前端无脑带上 `[]`，
 * 一旦后端按「字段存在即覆盖」实现，历史行为会被悄悄改掉。所以约定：
 * **空数组不序列化该字段。**
 *
 * 这里断言的是 `fetch` 之外的第一层（`requestJson` 收到的 path 与 body 字符串），
 * 路径也一起钉住：聊天图片走 `/messages/send.json`（step2 文档写的 `/messages.json`，
 * 与代码实况不符 —— 已按实况接入并报备 Operator）。
 */
const { requestJsonMock } = vi.hoisted(() => ({ requestJsonMock: vi.fn() }));

// 用完整工厂（不 spread importOriginal）：带 importOriginal 时真实模块会被顺带加载，
// 后加载的模块可能拿到真身而不是 mock，测试就会静默变成「发真请求」。
vi.mock('../client', () => ({
  requestJson: requestJsonMock,
  requestFormData: vi.fn(),
  requestBlob: vi.fn(),
  withSearch: (path: string) => path,
  makeWsUrl: (path: string) => `ws://test${path}`,
  getApiBaseUrl: () => '',
  setApiBaseUrl: () => {},
  parseContentDispositionFileName: () => null,
}));

import { superviseAgent } from '../agents';
import { postRoomMessage } from '../rooms';

function lastBody(): Record<string, unknown> {
  const calls = requestJsonMock.mock.calls;
  const call = calls[calls.length - 1]!;
  const body = (call[1] as { body?: string } | undefined)?.body;
  return JSON.parse(String(body)) as Record<string, unknown>;
}

function lastPath(): string {
  const calls = requestJsonMock.mock.calls;
  return String(calls[calls.length - 1]![0]);
}

beforeEach(() => {
  requestJsonMock.mockReset();
  requestJsonMock.mockResolvedValue({});
});

describe('postRoomMessage', () => {
  it('有图：body 带 resource_ids，路径是 /rooms/{id}/messages/send.json', async () => {
    await postRoomMessage(9, '看这张', false, [11, 12]);

    expect(lastPath()).toBe('/rooms/9/messages/send.json');
    expect(lastBody()).toEqual({
      content: '看这张',
      insert_immediately: false,
      resource_ids: [11, 12],
    });
  });

  it('无图：body 不出现 resource_ids（空数组不序列化）', async () => {
    await postRoomMessage(9, '纯文本');

    expect(lastBody()).toEqual({ content: '纯文本', insert_immediately: false });
    expect('resource_ids' in lastBody()).toBe(false);
  });

  it('纯图片：content 允许空串，resource_ids 照常带', async () => {
    await postRoomMessage(9, '', false, [42]);

    expect(lastBody()).toEqual({ content: '', insert_immediately: false, resource_ids: [42] });
  });
});

describe('superviseAgent', () => {
  it('有图：body 带 resource_ids，路径是 /agents/{id}/supervise.json', async () => {
    await superviseAgent(37, '看图', true, [7]);

    expect(lastPath()).toBe('/agents/37/supervise.json');
    expect(lastBody()).toEqual({ content: '看图', insert_immediately: true, resource_ids: [7] });
  });

  it('无图：body 不出现 resource_ids（与存量调用完全一致）', async () => {
    await superviseAgent(37, '督导');

    expect(lastBody()).toEqual({ content: '督导', insert_immediately: true });
  });
});
