import type { AgentTask, AgentTaskStatus } from '../../../types';

/**
 * 手机端任务页的纯数据派生（#502）。
 *
 * 只放「与渲染无关」的判定，便于单测直接覆盖边界：分组、分批、名字解析。
 * 文案一律由组件层用既有 i18n key 渲染，这里不出现任何中文。
 */

/** 每次「显示更多」追加的条数。一屏约 8 行，30 行足够滑几屏再加载。 */
export const PAGE_STEP = 30;

/** 一次拉取的条数上限（后端 `limit` 夹在 [1, 1000]）。 */
export const FETCH_LIMIT = 1000;

/** `DONE` / `CANCELLED` 视为已结束；其余（含 `ON_HOLD`）都是在办。 */
export function isClosedStatus(status: AgentTaskStatus): boolean {
  return status === 'DONE' || status === 'CANCELLED';
}

/**
 * 拆成「进行中 / 已结束」两组。
 *
 * 保持入参顺序（后端已按更新时间倒序返回），不在这里重排——排序口径由后端一份，
 * 前端再排一次就会出现「列表顺序和 PC 不一致」这类难查的分歧。
 */
export function groupTasks(tasks: AgentTask[]): { open: AgentTask[]; closed: AgentTask[] } {
  const open: AgentTask[] = [];
  const closed: AgentTask[] = [];
  for (const task of tasks) {
    (isClosedStatus(task.status) ? closed : open).push(task);
  }
  return { open, closed };
}

/** 分批渲染：只取前 `count` 条，其余靠「显示更多」追加。 */
export function visibleSlice(list: AgentTask[], count: number): AgentTask[] {
  if (!Number.isFinite(count) || count <= 0) {
    return [];
  }
  return list.slice(0, count);
}

/** 追加一批，但不超过 total。 */
export function nextVisibleCount(current: number, total: number, step = PAGE_STEP): number {
  return Math.min(Math.max(current, 0) + Math.max(step, 1), Math.max(total, 0));
}

/** 分组内还没显示出来的条数，用于「显示更多（还有 N 条）」。 */
export function remainingCount(list: AgentTask[], count: number): number {
  return Math.max(list.length - Math.min(count, list.length), 0);
}

/** 把 agent_id 解析成展示名；查不到就回空串（调用方决定回退文案）。 */
export function resolveAgentName(id: number | null | undefined, nameById: Map<number, string>): string {
  if (typeof id !== 'number' || !Number.isFinite(id) || id <= 0) {
    return '';
  }
  return nameById.get(id) ?? '';
}

/**
 * 任务当前的「负责人」：优先后端给的 `current_owner_name`（持棒人），
 * 其次按 `current_owner_id`、`assignee_id` 查成员表。
 *
 * 列表接口不带 `current_owner_name`（只有详情带），所以列表上通常落到执行人。
 */
export function taskOwnerName(task: AgentTask, nameById: Map<number, string>): string {
  const explicit = (task.current_owner_name ?? '').trim();
  if (explicit) {
    return explicit;
  }
  return resolveAgentName(task.current_owner_id, nameById) || resolveAgentName(task.assignee_id, nameById);
}

/** 审核人展示名（可能为空：任务可以没有验收节点）。 */
export function taskReviewerName(task: AgentTask, nameById: Map<number, string>): string {
  return resolveAgentName(task.reviewer_id, nameById);
}

/** 列表接口是否疑似被截断：拿满 `FETCH_LIMIT` 就当作「可能还有更早的任务」。 */
export function maybeTruncated(fetched: number, limit = FETCH_LIMIT): boolean {
  return fetched >= limit;
}

/**
 * 任务说明在库里是 Markdown 源文（PC 用 `MarkdownContent` 富文本渲染）。
 *
 * 手机端详情页不引入富文本渲染器（避免把 PC 的主题样式搬进来），只做**符号清洗**：
 * 去掉标题井号、加粗/反引号标记，列表项统一成圆点，保留换行与段落。
 * 宁可显示朴素但可读的正文，也不把 `## 现状` 这种源码直接丢给用户。
 */
export function stripMarkdownSymbols(text: string): string {
  return text
    .replace(/\r\n/g, '\n')
    .replace(/^#{1,6}\s+/gm, '')
    .replace(/\*\*([^*]+)\*\*/g, '$1')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/^\s*[-*+]\s+/gm, '· ')
    .trim();
}
