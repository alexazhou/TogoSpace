import { computed, ref, type Ref } from 'vue';
import { uploadResource, type ResourceItem } from '../api/resources';
import { MAX_RESOURCE_SIZE_MB } from '../components/settings/resourceUploadRules';

/**
 * 聊天图片附件的共享层（#527，设计 §3.1.2）。
 *
 * 两端（PC / 手机端）共用同一份「待发送图片」状态机，UI 只负责渲染：
 *
 * ```text
 * addFiles ──校验──► pending ──uploadAll──► uploading ──► uploaded(缓存 resource_id)
 *                                   └──────► failed（可 retryUpload / remove）
 * ```
 *
 * 关键约束（都有对应单测）：
 * 1. **输入阶段零网络请求**：只用 `URL.createObjectURL` 生成本地预览，不产生孤儿资源；
 * 2. **防重传**：`uploadAll` 只上传 `uploadedResource` 缺失的项，部分失败重试不会重传已成功项；
 * 3. **失败保留**：任何一步失败都不清空列表、不清空草稿（清理由调用方在成功后显式 `clear()`）；
 * 4. **对象 URL 必释放**：`remove` / `clear` / `dispose` 都会 `revokeObjectURL`。
 */

/** 设计 §3.1.2：只接受浏览器可直接渲染的格式，未转换的 HEIC/HEIF 不收。 */
export const CHAT_IMAGE_MIME_TYPES = ['image/png', 'image/jpeg', 'image/webp', 'image/gif'] as const;

/** 单条消息图片数量上限（设计 §2.3 / §3.1.2，与后端校验同值）。 */
export const MAX_CHAT_IMAGE_COUNT = 4;

/** 单张大小上限默认值：与资源上传弹窗同源（后端 `max_resource_size_mb` 的权威判定仍在服务端）。 */
export const MAX_CHAT_IMAGE_SIZE_MB = MAX_RESOURCE_SIZE_MB;

export type PendingImageStatus = 'pending' | 'uploading' | 'uploaded' | 'failed';

export interface PendingImageItem {
  /** 本地唯一 ID（同一张图被添加两次也各自独立）。 */
  localId: string;
  file: File;
  /** 本地预览地址（`blob:`），移除时必须 revoke。 */
  previewUrl: string;
  status: PendingImageStatus;
  /** 上传成功后缓存的资源；重试时据此跳过重复上传。 */
  uploadedResource?: ResourceItem;
  /** 上传失败原因（本地化前的 key，见 `PendingImageErrorReason`）。 */
  errorReason?: PendingImageErrorReason;
}

/** 被拒原因：既是即时提示的 key，也是单测的判据。 */
export type RejectedImageReason = 'unsupported-type' | 'empty' | 'too-large' | 'too-many';

/** 待发项自身的失败原因（与「输入校验被拒」区分：那是选择当下，这是上传阶段）。 */
export type PendingImageErrorReason = 'upload-failed';

export interface RejectedImage {
  fileName: string;
  reason: RejectedImageReason;
  /** 预格式化的展示细节（如 `12.3 MB` / `image/heic`）。 */
  detail: string;
}

export interface ClassifyOptions {
  /** 当前已选数量（用于「超上限」判定）。 */
  currentCount?: number;
  maxCount?: number;
  maxSizeMb?: number;
}

export interface ClassifyResult {
  accepted: File[];
  rejected: RejectedImage[];
}

function formatMegabytes(bytes: number): string {
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

/**
 * 纯校验（无 Vue / 无 DOM / 无网络），便于单测与两端复用。
 *
 * 判定顺序有意固定：**先看类型，再看空文件，最后看大小与数量**——
 * 这样「选了一个 PDF」提示的是「不支持的类型」，而不是含糊的「太大 / 空文件」。
 * 超过数量上限的项单独给 `too-many`，让用户知道是「选多了」而不是「图坏了」。
 */
export function classifyImageFiles(
  files: readonly File[],
  options: ClassifyOptions = {},
): ClassifyResult {
  const maxCount = options.maxCount ?? MAX_CHAT_IMAGE_COUNT;
  const maxSizeMb = options.maxSizeMb ?? MAX_CHAT_IMAGE_SIZE_MB;
  const maxBytes = maxSizeMb * 1024 * 1024;
  let count = options.currentCount ?? 0;

  const accepted: File[] = [];
  const rejected: RejectedImage[] = [];

  for (const file of files) {
    const mimeType = (file.type || '').toLowerCase();
    if (!(CHAT_IMAGE_MIME_TYPES as readonly string[]).includes(mimeType)) {
      rejected.push({
        fileName: file.name,
        reason: 'unsupported-type',
        detail: mimeType || file.name,
      });
      continue;
    }
    if (file.size <= 0) {
      rejected.push({ fileName: file.name, reason: 'empty', detail: file.name });
      continue;
    }
    if (file.size > maxBytes) {
      rejected.push({ fileName: file.name, reason: 'too-large', detail: formatMegabytes(file.size) });
      continue;
    }
    if (count >= maxCount) {
      rejected.push({ fileName: file.name, reason: 'too-many', detail: String(maxCount) });
      continue;
    }

    accepted.push(file);
    count += 1;
  }

  return { accepted, rejected };
}

let localIdSeed = 0;

function nextLocalId(): string {
  localIdSeed += 1;
  return `img-${Date.now().toString(36)}-${localIdSeed}`;
}

export interface UseChatImageAttachmentsOptions {
  maxCount?: number;
  maxSizeMb?: number;
  /** 上传实现，默认走 `uploadResource`；单测注入假实现。 */
  upload?: (teamId: number, payload: { file: File; resourcePath?: string }) => Promise<ResourceItem>;
  /** 预览地址生成/释放，单测可注入（happy-dom 下 `URL.createObjectURL` 不一定可用）。 */
  createPreviewUrl?: (file: File) => string;
  revokePreviewUrl?: (url: string) => void;
}

export interface UseChatImageAttachmentsResult {
  items: Ref<PendingImageItem[]>;
  /** 最近一次 `addFiles` 被拒的项，供 UI 即时提示；下次 `addFiles` 覆盖。 */
  rejected: Ref<RejectedImage[]>;
  hasItems: Ref<boolean>;
  uploading: Ref<boolean>;
  addFiles: (files: readonly File[]) => ClassifyResult;
  remove: (localId: string) => void;
  retryUpload: (teamId: number, localId: string) => Promise<void>;
  /** 上传所有未成功项，返回可用的 `resource_ids`；有失败时 `failed` 非空且不抛错。 */
  uploadAll: (teamId: number) => Promise<{ resourceIds: number[]; failed: string[] }>;
  /** 发送成功后清空（释放预览 URL）。 */
  clear: () => void;
  /** 组件卸载时调用：释放全部预览 URL。 */
  dispose: () => void;
  /** 是否可发送：非上传中，且「有草稿文字」或「有待发图片」。 */
  canSend: (draft: string) => boolean;
}

export function useChatImageAttachments(
  options: UseChatImageAttachmentsOptions = {},
): UseChatImageAttachmentsResult {
  const maxCount = options.maxCount ?? MAX_CHAT_IMAGE_COUNT;
  const maxSizeMb = options.maxSizeMb ?? MAX_CHAT_IMAGE_SIZE_MB;
  const upload = options.upload ?? ((teamId, payload) => uploadResource(teamId, payload));
  const createPreviewUrl = options.createPreviewUrl ?? ((file: File) => URL.createObjectURL(file));
  const revokePreviewUrl = options.revokePreviewUrl ?? ((url: string) => URL.revokeObjectURL(url));

  const items = ref<PendingImageItem[]>([]);
  const rejected = ref<RejectedImage[]>([]);
  const uploading = ref(false);

  const hasItems = computed(() => items.value.length > 0);

  function addFiles(files: readonly File[]): ClassifyResult {
    const result = classifyImageFiles(files, {
      currentCount: items.value.length,
      maxCount,
      maxSizeMb,
    });
    rejected.value = result.rejected;

    for (const file of result.accepted) {
      items.value = [
        ...items.value,
        {
          localId: nextLocalId(),
          file,
          previewUrl: createPreviewUrl(file),
          status: 'pending',
        },
      ];
    }

    return result;
  }

  function remove(localId: string): void {
    const target = items.value.find((item) => item.localId === localId);
    if (!target) {
      return;
    }
    revokePreviewUrl(target.previewUrl);
    items.value = items.value.filter((item) => item.localId !== localId);
  }

  async function uploadOne(teamId: number, item: PendingImageItem): Promise<void> {
    if (item.uploadedResource) {
      return;
    }
    item.status = 'uploading';
    item.errorReason = undefined;
    try {
      const resource = await upload(teamId, {
        file: item.file,
        // 设计 §2.2：聊天图片统一落在系统保留前缀下，避免剪贴板同名（image.png）冲突。
        resourcePath: `/.system/chat/${new Date().toISOString().slice(0, 10).replace(/-/g, '')}/`,
      });
      item.uploadedResource = resource;
      item.status = 'uploaded';
    } catch {
      item.status = 'failed';
      item.errorReason = 'upload-failed';
      throw new Error(`upload failed: ${item.file.name}`);
    }
  }

  async function retryUpload(teamId: number, localId: string): Promise<void> {
    const item = items.value.find((entry) => entry.localId === localId);
    if (!item) {
      return;
    }
    item.status = 'pending';
    try {
      await uploadOne(teamId, item);
    } catch {
      // 状态已在 uploadOne 里置 failed，这里吞掉异常让 UI 保持可重试。
    }
  }

  async function uploadAll(teamId: number): Promise<{ resourceIds: number[]; failed: string[] }> {
    uploading.value = true;
    const failed: string[] = [];
    try {
      const targets = items.value.filter((item) => !item.uploadedResource);
      // 并发上传（设计 §1：点击发送时统一上传）；单项失败不影响其它项继续。
      await Promise.all(targets.map(async (item) => {
        try {
          await uploadOne(teamId, item);
        } catch {
          failed.push(item.localId);
        }
      }));

      const resourceIds = items.value
        .map((item) => item.uploadedResource?.id)
        .filter((id): id is number => typeof id === 'number');
      return { resourceIds, failed };
    } finally {
      uploading.value = false;
    }
  }

  function clear(): void {
    for (const item of items.value) {
      revokePreviewUrl(item.previewUrl);
    }
    items.value = [];
    rejected.value = [];
  }

  function dispose(): void {
    clear();
  }

  function canSend(draft: string): boolean {
    return !uploading.value && (draft.trim().length > 0 || items.value.length > 0);
  }

  return {
    items,
    rejected,
    hasItems,
    uploading,
    addFiles,
    remove,
    retryUpload,
    uploadAll,
    clear,
    dispose,
    canSend,
  };
}
