import { showGlobalRequestError, showTokenDialog } from '../appUiState';
import { getToken } from '../authStore';
import { t } from '../i18n';

// 运行时可写：桌面模式挂载前由 Tauri 注入后端地址，浏览器模式沿用编译期配置
let runtimeBaseUrl = (import.meta.env.VITE_API_BASE_URL || '').replace(/\/$/, '');

export function setApiBaseUrl(url: string): void {
  runtimeBaseUrl = (url || '').replace(/\/$/, '');
}

export function getApiBaseUrl(): string {
  return runtimeBaseUrl;
}

function makeUrl(path: string): string {
  return runtimeBaseUrl ? `${runtimeBaseUrl}${path}` : path;
}

function makeDisplayUrl(path: string): string {
  const target = makeUrl(path);
  try {
    return new URL(target, window.location.origin).toString();
  } catch {
    return target;
  }
}

export function withSearch(path: string, params: Record<string, string | number | undefined | null>): string {
  const search = new URLSearchParams();

  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== '') {
      search.set(key, String(value));
    }
  }

  const query = search.toString();
  return query ? `${path}?${query}` : path;
}

export function makeWsUrl(path: string): string {
  if (runtimeBaseUrl) {
    const url = new URL(runtimeBaseUrl);
    url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
    url.pathname = path;
    return url.toString();
  }

  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${protocol}//${window.location.host}${path}`;
}

type HeaderInit = RequestInit['headers'];

function mergeIntoLooseHeaders(target: Record<string, string>, extra: HeaderInit): void {
  if (!extra) {
    return;
  }
  if (extra instanceof Headers) {
    extra.forEach((value, key) => {
      target[key] = value;
    });
    return;
  }
  if (Array.isArray(extra)) {
    for (const [key, value] of extra) {
      target[key] = value;
    }
    return;
  }
  Object.assign(target, extra);
}

/**
 * 统一构造请求头，自动携带 token（豁免路径除外）。
 *
 * `jsonContentType=false` 时**不写** Content-Type：`multipart/form-data` 的 boundary 必须由
 * 浏览器自己生成（手写会导致后端解析失败），二进制下载也不需要。
 */
function buildHeaders(path: string, extra: HeaderInit, jsonContentType: boolean): Record<string, string> {
  const headers: Record<string, string> = {};
  if (jsonContentType) {
    headers['Content-Type'] = 'application/json';
  }
  mergeIntoLooseHeaders(headers, extra);

  const token = getToken();
  if (token && !isAuthExemptPath(path)) {
    headers['Authorization'] = `Bearer ${token}`;
  }
  return headers;
}

/**
 * 非 2xx 统一处理：解析错误体 → 401 触发 token 弹窗 → 代理不可用 → 全局错误提示。
 *
 * `suppressGlobalError`（#448）：调用方自己会给出**场景化**提示时置 true，本层不再弹
 * 全局错误提示，避免同一次失败弹两条（一条"请求失败"、一条"资源预览失败"）。
 * 只影响提示，不影响错误解析、401 触发 token 弹窗与抛出的错误对象。
 */
async function raiseForResponse(
  response: Response,
  displayUrl: string,
  suppressGlobalError = false,
): Promise<never> {
  const responseContentType = response.headers.get('content-type') || '';
  let errorDetail = '';
  let errorCode = '';

  try {
    if (responseContentType.includes('application/json')) {
      const errorBody = await response.json() as {
        error_desc?: unknown;
        error_code?: unknown;
        message?: unknown;
      };
      if (typeof errorBody.error_desc === 'string' && errorBody.error_desc.trim()) {
        errorDetail = errorBody.error_desc.trim();
      } else if (typeof errorBody.message === 'string' && errorBody.message.trim()) {
        errorDetail = errorBody.message.trim();
      } else if (typeof errorBody.error_code === 'string' && errorBody.error_code.trim()) {
        errorDetail = errorBody.error_code.trim();
      }
      if (typeof errorBody.error_code === 'string' && errorBody.error_code.trim()) {
        errorCode = errorBody.error_code.trim();
      }
    } else {
      const errorText = (await response.text()).trim();
      if (errorText) {
        errorDetail = errorText;
      }
    }
  } catch {
    errorDetail = '';
  }

  // 鉴权失败：触发 token 输入
  if (response.status === 401 && (errorCode === 'auth_required' || errorCode === 'auth_invalid')) {
    showTokenDialog.value = true;
    throw new Error('Auth required');
  }

  const isProxyConnectionFailure = errorCode === 'BACKEND_UNAVAILABLE'
    || response.headers.get('x-proxy-error') === 'backend-unavailable';

  if (isProxyConnectionFailure) {
    if (!suppressGlobalError) {
      showGlobalRequestError({
        title: t('error.cannotConnectTitle'),
        path: displayUrl,
        statusCode: response.status,
        detail: t('error.cannotConnectDetail'),
      });
    }
    throw new Error('Backend unavailable');
  }

  if (!suppressGlobalError) {
    showGlobalRequestError({
      title: t('error.requestFailedTitle'),
      path: displayUrl,
      statusCode: response.status,
      detail: errorDetail,
    });
  }
  throw new Error(
    errorDetail
      ? `Request failed: ${response.status} ${errorDetail}`
      : `Request failed: ${response.status}`,
  );
}

/**
 * 已经弹过全局提示的业务错误，不再被 catch 分支二次误报成「连不上后端」。
 *
 * 只列 `performFetch` 自己能抛出的错误：`Request failed:` 来自 `raiseForResponse`。
 * （`Invalid JSON response:` 由 `readJsonResponse` 在 fetch 成功之后抛，根本不经过这里的
 * catch；早先把它列进来是死条目，会让人误判「哪些错误会原样透传」。）
 */
const PASS_THROUGH_ERROR_PREFIXES = ['Request failed:'];
const PASS_THROUGH_ERROR_MESSAGES = ['Auth required', 'Backend unavailable'];

/** 已经弹过全局提示的业务错误，不再被 catch 分支二次误报成「连不上后端」。 */
function isHandledError(error: unknown): boolean {
  if (!(error instanceof Error)) {
    return false;
  }
  if (PASS_THROUGH_ERROR_MESSAGES.includes(error.message)) {
    return true;
  }
  return PASS_THROUGH_ERROR_PREFIXES.some((prefix) => error.message.startsWith(prefix));
}

/**
 * 统一的 fetch 封装：只负责「发请求 + 非 2xx 报错 + 网络异常归因」，不解析成功响应体。
 * `requestJson` / `requestFormData` / `requestBlob` 三者的差异只在响应体如何消费。
 */
async function performFetch(
  path: string,
  init: RequestInit,
  jsonContentType: boolean,
  suppressGlobalError = false,
): Promise<{ response: Response; displayUrl: string }> {
  const requestUrl = makeUrl(path);
  const displayUrl = makeDisplayUrl(path);

  try {
    // headers 必须放在 ...init 之后：调用方传了 init.headers 时，若先放 headers
    // 会被整个覆盖，导致 Authorization 丢失（POST 携带 Content-Type 即触发 401）。
    const response = await fetch(requestUrl, {
      ...init,
      headers: buildHeaders(path, init.headers, jsonContentType),
    });

    if (!response.ok) {
      await raiseForResponse(response, displayUrl, suppressGlobalError);
    }

    return { response, displayUrl };
  } catch (error) {
    if (isHandledError(error)) {
      throw error;
    }

    if (!suppressGlobalError) {
      showGlobalRequestError({
        title: t('error.cannotConnectTitle'),
        path: displayUrl,
        detail: t('error.cannotConnectDetail'),
      });
    }
    throw error;
  }
}

async function readJsonResponse<T>(response: Response, displayUrl: string): Promise<T> {
  const responseContentType = response.headers.get('content-type') || '';

  if (!responseContentType.includes('application/json')) {
    const errorDetail = t('error.invalidJsonDetail');
    showGlobalRequestError({
      title: t('error.requestFailedTitle'),
      path: displayUrl,
      statusCode: response.status,
      detail: errorDetail,
    });
    throw new Error(`Invalid JSON response: ${response.status}`);
  }

  return response.json() as Promise<T>;
}

export async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const { response, displayUrl } = await performFetch(path, init ?? {}, true);
  return readJsonResponse<T>(response, displayUrl);
}

/**
 * `multipart/form-data` 上传。Content-Type 交给浏览器（boundary 自动生成），只补 Authorization。
 */
export async function requestFormData<T>(path: string, form: FormData, init?: RequestInit): Promise<T> {
  const { response, displayUrl } = await performFetch(
    path,
    { method: 'POST', ...init, body: form },
    false,
  );
  return readJsonResponse<T>(response, displayUrl);
}

export interface BinaryResponse {
  blob: Blob;
  /** 已去掉 `; charset=...` 的裸 MIME。 */
  contentType: string;
  /** 来自 `Content-Disposition`，取不到时为空串。 */
  fileName: string;
}

/**
 * RFC 5987 / RFC 6266 的 `Content-Disposition` 文件名解析。
 * 优先 `filename*=UTF-8''...`（后端对中文名走这条），退化为 `filename="..."`。
 */
export function parseContentDispositionFileName(header: string | null): string {
  if (!header) {
    return '';
  }

  const extended = /filename\*\s*=\s*UTF-8''([^;]+)/i.exec(header);
  if (extended) {
    const raw = extended[1].trim().replace(/^"|"$/g, '');
    try {
      return decodeURIComponent(raw);
    } catch {
      return raw;
    }
  }

  const quoted = /filename\s*=\s*"([^"]*)"/i.exec(header);
  if (quoted) {
    return quoted[1].trim();
  }

  const plain = /filename\s*=\s*([^;]+)/i.exec(header);
  return plain ? plain[1].trim() : '';
}

export interface BinaryRequestOptions {
  /**
   * 调用方自己会给**场景化**失败提示时置 true：本层不再弹全局错误提示。
   * 只影响提示，不影响请求、错误解析与抛出的错误对象（#448）。
   */
  suppressGlobalError?: boolean;
}

/**
 * 带鉴权头的二进制拉取（资源预览 / 下载专用）。
 *
 * 桌面端页面源是 `tauri://localhost`，原生 `<img src>` / `<a href>` 打后端是跨源且不带
 * Authorization（必然 401），所以内容流必须走这里拿 Blob，再 `ObjectURL` 消费。
 */
export async function requestBlob(
  path: string,
  init?: RequestInit,
  options?: BinaryRequestOptions,
): Promise<BinaryResponse> {
  const { response } = await performFetch(
    path,
    { method: 'GET', ...init },
    false,
    options?.suppressGlobalError,
  );
  const blob = await response.blob();
  const rawContentType = response.headers.get('content-type') || blob.type || 'application/octet-stream';

  return {
    blob,
    contentType: rawContentType.split(';')[0].trim(),
    fileName: parseContentDispositionFileName(response.headers.get('content-disposition')),
  };
}

function isAuthExemptPath(path: string): boolean {
  const exemptPaths = ['/system/status.json'];
  return exemptPaths.includes(path);
}
