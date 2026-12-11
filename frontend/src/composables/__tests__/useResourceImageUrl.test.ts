import { describe, expect, it, vi } from 'vitest';

import { useResourceImageUrl } from '../useResourceImageUrl';

/**
 * #527：消息流图片的 Blob URL 缓存。
 *
 * 为什么不用 `<img src="/teams/1/resources/42/content">`：桌面端与开启鉴权时该请求需要
 * `Authorization` 头，`<img>` 带不上。所以统一 fetch 成 Blob 再 `createObjectURL`。
 *
 * 这层要钉住的是**生命周期**：消息流会反复重渲染（滚动、追底、切房间），
 * 若不缓存就会对同一张图反复发请求；若 `dispose` 漏 revoke，每次开关对话都漏一份
 * 图片内存（大图尤其明显）。
 */
describe('useResourceImageUrl', () => {
  it('同一 resourceId 只拉一次：重渲染与并发 ensure 都不重复请求', async () => {
    const fetchContent = vi.fn(async () => new Blob(['x'], { type: 'image/png' }));
    const api = useResourceImageUrl(() => 1, {
      fetchContent,
      createObjectUrl: () => 'blob:a',
      revokeObjectUrl: vi.fn(),
    });

    api.ensure(42);
    api.ensure(42);
    api.ensure(42);
    await Promise.resolve();
    await Promise.resolve();

    expect(fetchContent).toHaveBeenCalledTimes(1);
    expect(api.resolve(42)).toEqual({ status: 'ready', url: 'blob:a' });
  });

  it('teamId 尚未就绪时不发请求（不拿 null 拼 URL）', () => {
    const fetchContent = vi.fn(async () => new Blob(['x']));
    const api = useResourceImageUrl(() => null, { fetchContent });

    api.ensure(42);

    expect(fetchContent).not.toHaveBeenCalled();
    expect(api.resolve(42)).toBeNull();
  });

  it('失败置 error 并可 retry ；retry 会重新请求并成功', async () => {
    let call = 0;
    const fetchContent = vi.fn(async () => {
      call += 1;
      if (call === 1) {
        throw new Error('boom');
      }
      return new Blob(['x']);
    });
    const api = useResourceImageUrl(() => 1, {
      fetchContent,
      createObjectUrl: (_blob) => 'blob:ok',
      revokeObjectUrl: vi.fn(),
    });

    api.ensure(42);
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(api.resolve(42)).toEqual({ status: 'error', url: null });

    api.retry(42);
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(fetchContent).toHaveBeenCalledTimes(2);
    expect(api.resolve(42)).toEqual({ status: 'ready', url: 'blob:ok' });
  });

  it('对非 error 状态调 retry 不会重发请求（避免 hover 抖动触发重复拉取）', async () => {
    const fetchContent = vi.fn(async () => new Blob(['x']));
    const api = useResourceImageUrl(() => 1, {
      fetchContent,
      createObjectUrl: () => 'blob:a',
      revokeObjectUrl: vi.fn(),
    });

    api.ensure(42);
    await new Promise((resolve) => setTimeout(resolve, 0));
    api.retry(42);

    expect(fetchContent).toHaveBeenCalledTimes(1);
  });

  it('dispose 释放本实例创建的全部对象 URL，并清空状态', async () => {
    const revokeObjectUrl = vi.fn();
    let seq = 0;
    const fetchContent = vi.fn(async () => new Blob(['x']));
    const api = useResourceImageUrl(() => 1, {
      fetchContent,
      createObjectUrl: () => `blob:${seq += 1}`,
      revokeObjectUrl,
    });

    api.ensure(42);
    api.ensure(43);
    await new Promise((resolve) => setTimeout(resolve, 0));

    api.dispose();

    expect(revokeObjectUrl.mock.calls.map((call) => call[0]).sort()).toEqual(['blob:1', 'blob:2']);
    expect(api.resolve(42)).toBeNull();
    expect(api.resolve(43)).toBeNull();
  });

  it('teamId 变化后重新 ensure 仍按 resourceId 命中缓存（不因换团队而丢已有图）', async () => {
    const fetchContent = vi.fn(async () => new Blob(['x']));
    let currentTeam = 1;
    const api = useResourceImageUrl(() => currentTeam, {
      fetchContent,
      createObjectUrl: () => 'blob:a',
      revokeObjectUrl: vi.fn(),
    });

    api.ensure(42);
    await new Promise((resolve) => setTimeout(resolve, 0));
    currentTeam = 2;
    api.ensure(42);

    expect(fetchContent).toHaveBeenCalledTimes(1);
  });
});
