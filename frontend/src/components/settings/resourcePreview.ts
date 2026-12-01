/**
 * 资源预览的纯函数层（无 Vue、无 DOM），便于单测覆盖分派矩阵。
 *
 * 安全基线：**任何文本类内容都只按源码展示**（`<pre>` + 文本插值，永不 `innerHTML`），
 * 因此 SVG / HTML / JS / Markdown 一律归 `text`，不存在「按 MIME 猜成可渲染」的分支。
 * 这比设计稿多走一步（Markdown 不做富文本渲染）：上传内容来自他人，渲染即执行面。
 */

export type ResourcePreviewKind = 'image' | 'pdf' | 'text' | 'download';

/** 按扩展名兜底的数据，用于后端给了 `application/octet-stream` 或 MIME 缺省的情况。 */
const IMAGE_EXTENSIONS = ['png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp', 'avif', 'ico'];
const TEXT_EXTENSIONS = [
  'txt', 'md', 'markdown', 'csv', 'tsv', 'json', 'yaml', 'yml', 'xml', 'log', 'ini', 'conf',
  'py', 'ts', 'js', 'mjs', 'vue', 'css', 'html', 'htm', 'sh', 'sql', 'toml', 'svg',
];
const TEXT_MIME_TYPES = [
  'application/json',
  'application/xml',
  'application/javascript',
  'application/x-javascript',
  'application/x-sh',
  'application/x-yaml',
  'application/yaml',
  'application/sql',
  'application/x-httpd-php',
];

export function resourceExtension(resourcePath: string): string {
  const fileName = resourcePath.split('/').pop() ?? '';
  const dot = fileName.lastIndexOf('.');
  if (dot <= 0 || dot === fileName.length - 1) {
    return '';
  }
  return fileName.slice(dot + 1).toLowerCase();
}

function normalizedMime(mimeType: string): string {
  return (mimeType || '').split(';')[0].trim().toLowerCase();
}

/**
 * 分派预览方式。判定顺序有意为之：**扩展名优先于 MIME 的反向特例（svg）先拦**，
 * 因为后端「HTML/SVG/脚本类强制降级」后可能给 `text/plain`，而我们不能反过来把
 * `image/svg+xml` 当图片渲染。
 */
export function resolvePreviewKind(mimeType: string, resourcePath: string): ResourcePreviewKind {
  const mime = normalizedMime(mimeType);
  const extension = resourceExtension(resourcePath);

  if (extension === 'svg' || mime === 'image/svg+xml') {
    return 'text';
  }

  if (mime === 'application/pdf' || extension === 'pdf') {
    return 'pdf';
  }

  if (mime.startsWith('image/') || IMAGE_EXTENSIONS.includes(extension)) {
    return 'image';
  }

  if (mime.startsWith('text/') || TEXT_MIME_TYPES.includes(mime) || mime.endsWith('+json') || mime.endsWith('+xml')) {
    return 'text';
  }

  if (TEXT_EXTENSIONS.includes(extension)) {
    return 'text';
  }

  return 'download';
}

/** 该资源是否必须按源码文本展示（用于给用户一句安全提示）。 */
export function isSourceOnlyKind(mimeType: string, resourcePath: string): boolean {
  const mime = normalizedMime(mimeType);
  const extension = resourceExtension(resourcePath);
  return extension === 'svg'
    || extension === 'html'
    || extension === 'htm'
    || mime === 'image/svg+xml'
    || mime.includes('javascript')
    || mime === 'text/html';
}

const BYTE_UNITS = ['B', 'KB', 'MB', 'GB', 'TB'];

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) {
    return '-';
  }
  if (bytes < 1024) {
    return `${Math.round(bytes)} B`;
  }
  let value = bytes;
  let unitIndex = 0;
  while (value >= 1024 && unitIndex < BYTE_UNITS.length - 1) {
    value /= 1024;
    unitIndex += 1;
  }
  return `${value.toFixed(1)} ${BYTE_UNITS[unitIndex]}`;
}
