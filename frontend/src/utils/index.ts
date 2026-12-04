import type { EntityI18n, DeptTreeNode } from '../types';
import i18n, { t } from '../i18n';

export type ConnectionState =
  | 'connecting'
  | 'connected'
  | 'waiting_reconnect'
  | 'reconnecting'
  | 'disconnected';
export type BubbleSide = 'left' | 'right' | 'center';

export function i18nText(i18nData: EntityI18n, field: string, fallback: string): string {
  const locale = i18n.global.locale.value;
  const textMap = i18nData[field];
  return textMap?.[locale]?.trim()
    || textMap?.['zh-CN']?.trim()
    || fallback;
}

export function displayName(entity: { name: string; i18n: EntityI18n }): string {
  return i18nText(entity.i18n, 'display_name', entity.name);
}

function collectDepartmentPath(
  tree: DeptTreeNode | null,
  predicate: (node: DeptTreeNode) => boolean,
): string[] | null {
  if (!tree) {
    return null;
  }

  const name = i18nText(tree.i18n ?? {}, 'dept_name', tree.name);

  for (const child of tree.children) {
    const childPath = collectDepartmentPath(child, predicate);
    if (childPath) {
      return [name, ...childPath];
    }
  }

  return predicate(tree) ? [name] : null;
}

export function findDepartmentPath(tree: DeptTreeNode | null, agentId: number): string[] | null {
  return collectDepartmentPath(
    tree,
    (node) => node.manager_id === agentId || Boolean(node.agent_ids?.includes(agentId)),
  );
}

export function findDepartmentPathByDept(
  tree: DeptTreeNode | null,
  deptId: number | null,
  deptName?: string | null,
): string[] | null {
  if (deptId === null && !deptName) {
    return null;
  }
  return collectDepartmentPath(
    tree,
    (node) => (deptId !== null ? node.id === deptId : node.name === deptName),
  );
}

export function isDepartmentLeader(tree: DeptTreeNode | null, agentId: number): boolean {
  if (!tree) {
    return false;
  }
  if (tree.manager_id === agentId) {
    return true;
  }
  return tree.children?.some((child) => isDepartmentLeader(child, agentId)) ?? false;
}

export function formatPreview(senderDisplayName: string, content: string): string {
  return `${senderDisplayName}: ${content.replace(/\n/g, ' ')}`;
}

/**
 * 解析后端 datetime 字符串。
 *
 * 后端 `jsonUtil` 的格式是 `%Y-%m-%d %H:%M:%S.%f`（空格分隔、6 位微秒、本地时区），
 * 直接交给 `new Date()` 时 Safari / 部分 WebView 会得到 Invalid Date。
 * 这里统一归一化为 ISO 形式并裁掉多余的微秒位。解析失败返回 null。
 */
export function parseBackendDateTime(value: string | null | undefined): Date | null {
  if (!value) {
    return null;
  }
  const normalized = value.trim().replace(' ', 'T').replace(/(\.\d{3})\d+$/, '$1');
  const date = new Date(normalized);
  return Number.isNaN(date.getTime()) ? null : date;
}

/**
 * 后端 datetime → 「YYYY/M/D HH:mm:ss」本地时间（**24 小时制**）；解析失败返回空串。
 *
 * 不用 `toLocaleTimeString()` 的默认值：它会跟随 locale 输出 AM/PM，
 * 而这里的时间线 / 任务详情一律用 24 小时制。
 */
export function formatBackendDateTime(value: string | null | undefined): string {
  const date = parseBackendDateTime(value);
  if (!date) {
    return '';
  }
  const pad = (n: number) => String(n).padStart(2, '0');
  const day = `${date.getFullYear()}/${date.getMonth() + 1}/${date.getDate()}`;
  const time = `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
  return `${day} ${time}`;
}

/**
 * 对话窗口消息时间 → 「YYYY/M/D HH:mm:ss」（**24 小时制**）；解析失败返回空串。
 *
 * 带年月日是为了让跨天消息 / 翻历史时不必靠上下文猜是哪一天。
 * 解析与格式化和 `formatBackendDateTime` 完全相同，直接复用同一实现，
 * 避免两处各写一份 `pad()` 后各自漂移。
 */
export function formatTime(time: string): string {
  return formatBackendDateTime(time);
}

/**
 * 房间列表右上角短时间（24 小时制）：
 * 今天 -> HH:mm；昨天 -> 昨天 HH:mm；今年 -> M/D；跨年 -> YYYY/M/D。
 */
export function formatRoomListTime(
  value: string | null | undefined,
  now: Date = new Date(),
): string {
  const date = parseBackendDateTime(value);
  if (!date) {
    return '';
  }
  const pad = (n: number) => String(n).padStart(2, '0');
  const hhmm = `${pad(date.getHours())}:${pad(date.getMinutes())}`;

  const startOfDay = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const diffDays = Math.round((startOfDay(now) - startOfDay(date)) / 86_400_000);

  if (diffDays === 0) {
    return hhmm;
  }
  if (diffDays === 1) {
    return `${t('common.yesterday')} ${hhmm}`;
  }
  if (date.getFullYear() === now.getFullYear()) {
    return `${date.getMonth() + 1}/${date.getDate()}`;
  }
  return `${date.getFullYear()}/${date.getMonth() + 1}/${date.getDate()}`;
}

export function bubbleSide(senderId: number): BubbleSide {
  if (senderId === -2) {
    return 'center';
  }
  if (senderId === -1) {
    return 'right';
  }
  return 'left';
}

export function formatConnectionState(state: ConnectionState): string {
  if (state === 'connected') {
    return t('connection.connected');
  }
  if (state === 'waiting_reconnect') {
    return t('connection.waitReconnect');
  }
  if (state === 'reconnecting') {
    return t('connection.reconnecting');
  }
  if (state === 'disconnected') {
    return t('connection.disconnected');
  }
  return t('connection.connecting');
}

export function stripAnsi(text: string): string {
  if (typeof text !== 'string') return text;
  // eslint-disable-next-line no-control-regex
  return text.replace(/\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])/g, '');
}
