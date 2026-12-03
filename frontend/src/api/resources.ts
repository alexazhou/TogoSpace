import { requestBlob, requestFormData, requestJson, withSearch, type BinaryRequestOptions, type BinaryResponse } from './client';

/** `team_resources` 表的一行（见 `GtResource`，`storage_rel_path` 不对外序列化）。 */
export interface ResourceItem {
  id: number;
  team_id: number;
  /** `-1` = Operator，`> 0` = Agent ID。 */
  creator_id: number;
  /** 恒以 `/` 开头的完整逻辑路径，如 `/reports/q4/sales.csv`。 */
  resource_path: string;
  mime_type: string;
  size_bytes: number;
  sha256: string;
  description: string;
  created_at: string;
  updated_at: string;
}

export interface ResourceListQuery {
  prefix?: string;
  mimeType?: string;
  creatorId?: number | null;
  keyword?: string;
  limit?: number;
  offset?: number;
}

export interface ResourceListResult {
  items: ResourceItem[];
  /**
   * 服务端给出的总条数。**契约未定义**该字段（step2 §4.2 只写了 `limit`/`offset`），
   * 因此允许为 `null`：调用方用 `hasMore` 判断是否还能翻页，不拿 `total` 猜。
   */
  total: number | null;
  hasMore: boolean;
}

export interface ResourceUploadPayload {
  file: File;
  /** 省略或以 `/` 结尾时后端自动拼源文件名。 */
  resourcePath?: string;
  description?: string;
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null;
}

/**
 * 从响应里取数组。**找不到数组字段时返回空数组**——这是有意的宽容，但有个已知缺口：
 * 若后端出现「HTTP 200 + 错误体」（非 2xx 已被 `raiseForResponse` 拦住，所以今天不会发生），
 * 界面会显示「0 条」而不是报错。等 #434 定稿把形状收窄成唯一 `{resources, total}` 时，
 * 这里应改成「形状不匹配即抛错」。
 */
function pickArray(payload: unknown): unknown[] {
  if (Array.isArray(payload)) {
    return payload;
  }
  const record = asRecord(payload);
  if (!record) {
    return [];
  }
  for (const key of ['resources', 'items', 'list', 'data']) {
    const candidate = record[key];
    if (Array.isArray(candidate)) {
      return candidate;
    }
  }
  return [];
}

function pickNumber(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

/**
 * 列表响应解析：**对返回形状宽容，对数据缺失严格**。
 *
 * 接口契约只定了 `limit` / `offset`，没定外层是数组还是 `{ resources, total }`，
 * 也没定是否有总数。这里同时接受「裸数组」与「带数组字段的对象」，总数缺失时置 `null`，
 * 由 `pagination.has_more` 或「本页是否满页」推导 `hasMore`。等 #434 落地后按实际形状收窄。
 */
export function parseResourceList(payload: unknown, requestLimit: number, requestOffset: number): ResourceListResult {
  const items = pickArray(payload).filter((entry): entry is ResourceItem => {
    const record = asRecord(entry);
    return record !== null && typeof record.id === 'number' && typeof record.resource_path === 'string';
  });

  const record = asRecord(payload) ?? {};
  const total = pickNumber(record.total) ?? pickNumber(record.total_count);
  const pagination = asRecord(record.pagination) ?? {};
  const serverHasMore = typeof pagination.has_more === 'boolean' ? pagination.has_more : null;

  let hasMore: boolean;
  if (serverHasMore !== null) {
    hasMore = serverHasMore;
  } else if (total !== null) {
    hasMore = requestOffset + items.length < total;
  } else {
    // 既无总数也无 has_more：只能按「本页是否满页」保守判断，避免丢数据。
    hasMore = requestLimit > 0 && items.length === requestLimit;
  }

  return { items, total, hasMore };
}

export async function listResources(teamId: number, query: ResourceListQuery = {}): Promise<ResourceListResult> {
  const limit = query.limit ?? 50;
  const offset = query.offset ?? 0;
  const path = withSearch(`/teams/${teamId}/resources/list.json`, {
    // 纯空白等同于没填：避免把 `prefix=%20%20` 当成"前缀是空格"发给后端。
    prefix: query.prefix?.trim(),
    mime_type: query.mimeType,
    creator_id: query.creatorId ?? undefined,
    keyword: query.keyword?.trim(),
    limit,
    offset,
  });

  const payload = await requestJson<unknown>(path);
  return parseResourceList(payload, limit, offset);
}

export async function uploadResource(teamId: number, payload: ResourceUploadPayload): Promise<ResourceItem> {
  const form = new FormData();
  form.append('file', payload.file, payload.file.name);
  const resourcePath = payload.resourcePath?.trim();
  if (resourcePath) {
    form.append('resource_path', resourcePath);
  }
  const description = payload.description?.trim();
  if (description) {
    form.append('description', description);
  }

  return requestFormData<ResourceItem>(`/teams/${teamId}/resources/upload.json`, form);
}

export async function getResource(teamId: number, resourceId: number): Promise<ResourceItem> {
  return requestJson<ResourceItem>(`/teams/${teamId}/resources/${resourceId}.json`);
}

/**
 * 内容流：带 `Authorization` 拉 Blob（桌面端跨源 + 强鉴权下唯一可行路径）。
 *
 * `options.suppressGlobalError`（#448）：预览/下载弹窗自己会给出场景化提示
 * （"资源预览失败 / 下载失败" + 资源路径），传 true 避免同一次失败弹两条。
 */
export async function fetchResourceContent(
  teamId: number,
  resourceId: number,
  options?: BinaryRequestOptions,
): Promise<BinaryResponse> {
  return requestBlob(`/teams/${teamId}/resources/${resourceId}/content`, undefined, options);
}

export async function deleteResource(teamId: number, resourceId: number): Promise<void> {
  await requestJson<unknown>(`/teams/${teamId}/resources/${resourceId}/delete.json`, { method: 'POST' });
}
