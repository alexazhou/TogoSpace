import { describe, expect, it, vi } from 'vitest';

import {
  CHAT_IMAGE_MIME_TYPES,
  MAX_CHAT_IMAGE_COUNT,
  classifyImageFiles,
  useChatImageAttachments,
} from '../useChatImageAttachments';
import type { ResourceItem } from '../../api/resources';

/**
 * #527 共享附件状态机：两端（PC / 手机 T6）唯一的图片收发逻辑。
 *
 * 这层钉住的是**契约**而不是 UI：
 * - 判定顺序 类型 → 空 → 超限 → 超数量（顺序错了会给出误导性原因）；
 * - 上传落点必须带 `/.system/chat/`（设计 §2.2，避免剪贴板 `image.png` 撞名）；
 * - 已成功项**不重传**（失败重试只补失败的那几张）；
 * - `dispose` 必须 revoke 全部预览 URL（否则每次开关对话都漏内存）。
 */

function makeFile(name: string, type: string, sizeBytes?: number): File {
  const file = new File(['x'], name, { type });
  if (sizeBytes !== undefined) {
    Object.defineProperty(file, 'size', { value: sizeBytes, configurable: true });
  }
  return file;
}

function makeResource(id: number): ResourceItem {
  return {
    id,
    team_id: 3,
    creator_id: -1,
    name: `r${id}`,
    resource_path: '/.system/chat/20261212/',
    mime_type: 'image/png',
    size_bytes: 1,
    sha256: '',
    description: '',
    created_at: '2026-12-12 02:00:00',
    updated_at: '2026-12-12 02:00:00',
  } as ResourceItem;
}

describe('classifyImageFiles', () => {
  it('白名单内的四种格式都接受', () => {
    const files = [
      makeFile('a.png', 'image/png'),
      makeFile('b.jpg', 'image/jpeg'),
      makeFile('c.webp', 'image/webp'),
      makeFile('d.gif', 'image/gif'),
    ];
    const result = classifyImageFiles(files, { currentCount: 0 });
    expect(result.accepted).toHaveLength(4);
    expect(result.rejected).toHaveLength(0);
    expect(CHAT_IMAGE_MIME_TYPES).toEqual(['image/png', 'image/jpeg', 'image/webp', 'image/gif']);
  });

  it('非图片与 HEIC 走 unsupported-type（HEIC 不在白名单，不能放进 attachments）', () => {
    const result = classifyImageFiles(
      [makeFile('a.txt', 'text/plain'), makeFile('b.heic', 'image/heic')],
      { currentCount: 0 },
    );
    expect(result.accepted).toHaveLength(0);
    expect(result.rejected.map((item) => item.reason)).toEqual(['unsupported-type', 'unsupported-type']);
    expect(result.rejected.map((item) => item.fileName)).toEqual(['a.txt', 'b.heic']);
  });

  it('空文件失败在 empty，而不是超限（判定顺序：类型 → 空 → 超限）', () => {
    const result = classifyImageFiles([makeFile('empty.png', 'image/png', 0)], { currentCount: 0 });
    expect(result.rejected).toHaveLength(1);
    expect(result.rejected[0]!.reason).toBe('empty');
  });

  it('超过 maxSizeMb 走 too-large，并在 detail 里给出实际尺寸', () => {
    const result = classifyImageFiles(
      [makeFile('big.png', 'image/png', 51 * 1024 * 1024)],
      { currentCount: 0, maxSizeMb: 50 },
    );
    expect(result.rejected[0]!.reason).toBe('too-large');
    expect(result.rejected[0]!.detail).toContain('51');
  });

  it('已有 3 张时再传 2 张：只收 1 张，多的走 too-many（上限 4）', () => {
    const result = classifyImageFiles(
      [makeFile('a.png', 'image/png'), makeFile('b.png', 'image/png')],
      { currentCount: 3 },
    );
    expect(result.accepted).toHaveLength(1);
    expect(result.rejected).toHaveLength(1);
    expect(result.rejected[0]!.reason).toBe('too-many');
    expect(MAX_CHAT_IMAGE_COUNT).toBe(4);
  });

  it('已满 4 张时全部拒绝，一张都不收', () => {
    const result = classifyImageFiles([makeFile('a.png', 'image/png')], { currentCount: 4 });
    expect(result.accepted).toHaveLength(0);
    expect(result.rejected[0]!.reason).toBe('too-many');
  });
});

describe('useChatImageAttachments', () => {
  it('addFiles 只收合格项，预览 URL 由注入的工厂生成', () => {
    const createPreviewUrl = vi.fn((file: File) => `blob:${file.name}`);
    const api = useChatImageAttachments({ createPreviewUrl, revokePreviewUrl: vi.fn() });

    api.addFiles([makeFile('a.png', 'image/png'), makeFile('a.txt', 'text/plain')]);

    expect(api.items.value).toHaveLength(1);
    expect(api.items.value[0]!.previewUrl).toBe('blob:a.png');
    expect(api.items.value[0]!.status).toBe('pending');
    expect(api.rejected.value).toHaveLength(1);
    expect(createPreviewUrl).toHaveBeenCalledTimes(1);
  });

  it('uploadAll 的 resourcePath 落在 /.system/chat/<yyyyMMdd>/ 下，并返回顺序一致的 resource_ids', async () => {
    const upload = vi.fn(async (_teamId: number, payload: { resourcePath?: string }) => (
      makeResource(payload.resourcePath?.includes('/.system/chat/') ? 7 : -1)
    ));
    const api = useChatImageAttachments({ upload, createPreviewUrl: (f) => `blob:${f.name}`, revokePreviewUrl: vi.fn() });
    api.addFiles([makeFile('a.png', 'image/png'), makeFile('b.png', 'image/png')]);

    const result = await api.uploadAll(3);

    expect(result.failed).toEqual([]);
    expect(result.resourceIds).toEqual([7, 7]);
    expect(upload).toHaveBeenCalledTimes(2);
    const [, payload] = upload.mock.calls[0]!;
    expect(payload.resourcePath).toMatch(/^\/\.system\/chat\/\d{8}\/$/);
    expect(api.items.value.every((item) => item.status === 'uploaded')).toBe(true);
  });

  it('已上传成功的项不再重传：重试只补失败项，成功后 resourceIds 覆盖全部', async () => {
    let call = 0;
    const upload = vi.fn(async () => {
      call += 1;
      if (call === 1) {
        throw new Error('boom');
      }
      return makeResource(call);
    });
    const api = useChatImageAttachments({ upload, createPreviewUrl: (f) => `blob:${f.name}`, revokePreviewUrl: vi.fn() });
    api.addFiles([makeFile('a.png', 'image/png'), makeFile('b.png', 'image/png')]);

    // 两项并发，只有一个会拿到第一次调用（失败）。
    const first = await api.uploadAll(3);
    expect(first.failed).toHaveLength(1);
    const failedId = first.failed[0]!;
    const okId = api.items.value.find((item) => item.localId !== failedId)!.localId;
    const okResource = api.items.value.find((item) => item.localId === okId)!.uploadedResource;
    expect(okResource).toBeTruthy();

    const uploadCallsBefore = upload.mock.calls.length;
    await api.retryUpload(3, failedId);

    expect(upload.mock.calls.length).toBe(uploadCallsBefore + 1);
    // 已经成功那张的资源没有被换掉（说明没被重传覆盖）。
    expect(api.items.value.find((item) => item.localId === okId)!.uploadedResource).toBe(okResource);

    const second = await api.uploadAll(3);
    expect(second.failed).toEqual([]);
    expect(second.resourceIds).toHaveLength(2);
    expect(upload.mock.calls.length).toBe(uploadCallsBefore + 1);
  });

  it('上传失败不抛错，状态置 failed 且保留在列表里（草稿与图片都要留着重试）', async () => {
    const upload = vi.fn(async () => { throw new Error('boom'); });
    const api = useChatImageAttachments({ upload, createPreviewUrl: (f) => `blob:${f.name}`, revokePreviewUrl: vi.fn() });
    api.addFiles([makeFile('a.png', 'image/png')]);

    const result = await api.uploadAll(1);

    expect(result.failed).toHaveLength(1);
    expect(result.resourceIds).toEqual([]);
    expect(api.items.value).toHaveLength(1);
    expect(api.items.value[0]!.status).toBe('failed');
  });

  it('canSend：有文字或有图片才算可发送，上传中不可发送', () => {
    const api = useChatImageAttachments({ createPreviewUrl: (f) => `blob:${f.name}`, revokePreviewUrl: vi.fn() });
    expect(api.canSend('')).toBe(false);
    expect(api.canSend('  ')).toBe(false);
    expect(api.canSend('hi')).toBe(true);

    api.addFiles([makeFile('a.png', 'image/png')]);
    // 纯图片（空 content）也允许发送 —— 契约明确允许 content 为空。
    expect(api.canSend('')).toBe(true);

    api.uploading.value = true;
    expect(api.canSend('hi')).toBe(false);
  });

  it('remove 与 clear / dispose 都 revoke 预览 URL，不留悬挂对象 URL', () => {
    const revoked: string[] = [];
    const api = useChatImageAttachments({
      createPreviewUrl: (f) => `blob:${f.name}`,
      revokePreviewUrl: (url) => revoked.push(url),
    });

    api.addFiles([makeFile('a.png', 'image/png'), makeFile('b.png', 'image/png')]);
    const firstId = api.items.value[0]!.localId;
    api.remove(firstId);
    expect(revoked).toEqual(['blob:a.png']);
    expect(api.items.value).toHaveLength(1);

    api.clear();
    expect(revoked).toEqual(['blob:a.png', 'blob:b.png']);
    expect(api.items.value).toHaveLength(0);
    expect(api.rejected.value).toHaveLength(0);

    api.addFiles([makeFile('c.png', 'image/png')]);
    api.dispose();
    expect(revoked).toEqual(['blob:a.png', 'blob:b.png', 'blob:c.png']);
    expect(api.items.value).toHaveLength(0);
  });
});
