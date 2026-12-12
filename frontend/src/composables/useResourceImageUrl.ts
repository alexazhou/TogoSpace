import { reactive } from 'vue';
import { fetchResourceContent } from '../api/resources';

/**
 * 消息流图片的 Blob URL 缓存（#527，设计 §3.1.3）。
 *
 * 为什么不能直接 `<img src="/teams/1/resources/42/content">`：桌面端/开启鉴权时该请求
 * 需要 `Authorization` 头，`<img>` 带不上。所以统一走 `fetchResourceContent`
 * （内部就是 `requestBlob`）拉成 Blob，再 `URL.createObjectURL` 给 `<img>`。
 *
 * 缓存与生命周期：
 * - 以 `teamId:resourceId` 为键，**同一资源只拉一次**（列表重渲染不重复请求）；
 * - 并发去重：同一键的多次 `ensure` 共用同一个 in-flight Promise；
 * - `dispose()` 释放本实例创建的全部对象 URL（组件卸载时调用）。
 *   **不做跨组件全局共享**：全局缓存没有引用计数就无法安全 revoke，
 *   而消息流的生命周期与组件一致，按实例持有更简单、也不会泄漏。
 */

export type ResourceImageStatus = 'loading' | 'ready' | 'error';

export interface ResourceImageEntry {
  status: ResourceImageStatus;
  /** `status === 'ready'` 时是可用的 `blob:` 地址。 */
  url: string | null;
}

export interface UseResourceImageUrlOptions {
  /** 内容拉取实现，默认 `fetchResourceContent`；单测注入。 */
  fetchContent?: (teamId: number, resourceId: number) => Promise<Blob>;
  createObjectUrl?: (blob: Blob) => string;
  revokeObjectUrl?: (url: string) => void;
}

export interface UseResourceImageUrlResult {
  /** 读当前状态（未加载过返回 `null`，调用方据此渲染占位）。 */
  resolve: (resourceId: number) => ResourceImageEntry | null;
  /** 触发加载（幂等：已就绪/加载中/已失败都不重复发起）。 */
  ensure: (resourceId: number) => void;
  /** 失败后手动重试（消息流「加载失败」占位上的重试入口）。 */
  retry: (resourceId: number) => void;
  dispose: () => void;
}

export function useResourceImageUrl(
  teamId: () => number | null,
  options: UseResourceImageUrlOptions = {},
): UseResourceImageUrlResult {
  const fetchContent = options.fetchContent
    ?? ((id: number, resourceId: number) => fetchResourceContent(id, resourceId).then((response) => response.blob));
  const createObjectUrl = options.createObjectUrl ?? ((blob: Blob) => URL.createObjectURL(blob));
  const revokeObjectUrl = options.revokeObjectUrl ?? ((url: string) => URL.revokeObjectURL(url));

  const entries = reactive(new Map<number, ResourceImageEntry>());
  const inflight = new Map<number, Promise<void>>();
  const ownedUrls = new Set<string>();

  function setEntry(resourceId: number, entry: ResourceImageEntry): void {
    entries.set(resourceId, entry);
  }

  function load(resourceId: number): void {
    const id = teamId();
    if (id === null) {
      return;
    }

    const current = entries.get(resourceId);
    if (current && current.status !== 'error') {
      return;
    }
    if (inflight.has(resourceId)) {
      return;
    }

    setEntry(resourceId, { status: 'loading', url: null });

    const task = (async () => {
      try {
        const blob = await fetchContent(id, resourceId);
        const url = createObjectUrl(blob);
        ownedUrls.add(url);
        setEntry(resourceId, { status: 'ready', url });
      } catch {
        setEntry(resourceId, { status: 'error', url: null });
      } finally {
        inflight.delete(resourceId);
      }
    })();

    inflight.set(resourceId, task);
  }

  function resolve(resourceId: number): ResourceImageEntry | null {
    return entries.get(resourceId) ?? null;
  }

  function ensure(resourceId: number): void {
    load(resourceId);
  }

  function retry(resourceId: number): void {
    const current = entries.get(resourceId);
    if (current?.status !== 'error') {
      return;
    }
    entries.delete(resourceId);
    load(resourceId);
  }

  function dispose(): void {
    for (const url of ownedUrls) {
      revokeObjectUrl(url);
    }
    ownedUrls.clear();
    entries.clear();
    inflight.clear();
  }

  return { resolve, ensure, retry, dispose };
}
