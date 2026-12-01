/**
 * 上传弹窗的纯规则层（无 Vue / 无 DOM），便于单测。
 *
 * 单文件上限的**权威判定在后端**（`max_resource_size_mb` 可配置）；这里只做默认值的前端
 * 预校验，让用户在选完文件时立刻看到「太大 / 空文件」，而不是等一次上传失败。后端若返回
 * 超限错误，仍以服务端错误为准。
 */

export const MAX_RESOURCE_SIZE_MB = 50;

export interface FileValidationIssue {
  fileName: string;
  code: 'empty' | 'too-large';
  /** 预格式化后的展示值（如 `12.3 MB`）。 */
  detail: string;
}

function formatMegabytes(bytes: number): string {
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function validateSelectedFiles(
  files: Array<{ name: string; size: number }>,
  maxSizeMb: number = MAX_RESOURCE_SIZE_MB,
): FileValidationIssue[] {
  const maxBytes = maxSizeMb * 1024 * 1024;
  const issues: FileValidationIssue[] = [];

  for (const file of files) {
    if (file.size <= 0) {
      issues.push({ fileName: file.name, code: 'empty', detail: file.name });
      continue;
    }
    if (file.size > maxBytes) {
      issues.push({ fileName: file.name, code: 'too-large', detail: formatMegabytes(file.size) });
    }
  }

  return issues;
}

/**
 * 由用户填写的「资源路径」与文件名推导最终 `resource_path`。
 *
 * 语义（与后端 `normalize_resource_path` 对齐）：
 * - 空 → 用源文件名（后端补 `/`）；
 * - 以 `/` 结尾 → 视为目录前缀，拼上源文件名；
 * - 多文件时无论是否以 `/` 结尾都按目录前缀处理（一个路径不可能同时是多个文件的完整路径）；
 * - 单文件且不以 `/` 结尾 → 视为完整路径（保持用户写的名字）。
 */
export function buildResourcePath(userInput: string, fileName: string, multiple: boolean): string {
  const trimmed = (userInput || '').trim();
  if (!trimmed) {
    return '';
  }

  const isDirectoryPrefix = trimmed.endsWith('/') || multiple;
  if (!isDirectoryPrefix) {
    return trimmed;
  }

  const normalizedPrefix = trimmed.endsWith('/') ? trimmed : `${trimmed}/`;
  return `${normalizedPrefix}${fileName}`;
}
