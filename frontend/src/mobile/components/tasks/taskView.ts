import type { AgentTask, AgentTaskStatus } from '../../../types';

/**
 * 手机端任务页的纯数据派生（#502）。
 *
 * 只放「与渲染无关」的判定，便于单测直接覆盖边界：分组、分批、名字解析。
 * 文案一律由组件层用既有 i18n key 渲染，这里不出现任何中文。
 */

/** 每次「显示更多」追加的条数。一屏约 8 行，30 行足够滑几屏再加载。 */
export const PAGE_STEP = 30;

/**
 * 列表筛选档（#508 定三档，#515 把第二档从「进行中」改成「在办」）。
 *
 * - `all`：全部（含已结束）
 * - `open`：**未结束**（`!isClosedStatus`，即除 `DONE`/`CANCELLED` 外的全部状态，含 `ON_HOLD`/`TODO`/`PENDING`）
 * - `review`：`WAIT_REVIEW` / `REVIEWING`（#466 拆出来的两个验收态，用户视角是同一件事）
 *
 * 为什么第二档是「在办」而不是「进行中」（#515 修的真实缺陷）：分组标题用的是
 * `isClosedStatus`（在办 = 未结束），而旧 chips 用的是 `status === 'IN_PROGRESS'`——
 * 于是一条 `ON_HOLD` 任务会让 chips 显示「进行中 (0) / 验收 (0)」、分组却写「在办 1 个」。
 * 两个数各自都真，但用户看到的是矛盾。修法是让 chips **复用分组同一处判定**，
 * 而不是再加一档（加档＝改需求）。
 *
 * 其余状态（`TODO` / `PENDING` / `ON_HOLD` / `DONE` / `CANCELLED`）不单独设档，只在 `all` / `open` 里出现——
 * 参考图只有三档，我不自己加档（加档＝改需求，要 PM 定）。
 */
export type TaskFilter = 'all' | 'open' | 'review';

export const TASK_FILTERS: TaskFilter[] = ['all', 'open', 'review'];

/**
 * 路由 query 的 `filter` 可能被手改成任意串，统一收敛到三档之一（兜底 `all`）。
 *
 * `in_progress` 是 #508 的旧值（当时第二档叫「进行中」），**保留为别名**映射到 `open`：
 * 老书签/老链接进来仍然可用，不会因为改名而掉回「全部任务」。
 */
export function normalizeTaskFilter(raw: unknown): TaskFilter {
  const value = Array.isArray(raw) ? raw[0] : raw;
  if (value === 'open' || value === 'in_progress') {
    return 'open';
  }
  if (value === 'review') {
    return 'review';
  }
  return 'all';
}

/** 某档是否命中该状态。三档共用这一处判定，避免「chip 数字」与「列表过滤」各写一套。 */
export function matchesTaskFilter(status: AgentTaskStatus, filter: TaskFilter): boolean {
  if (filter === 'open') {
    // 与分组标题同一个判定（`isClosedStatus`）：chip 的「在办 N」必须等于该组真实行数。
    return !isClosedStatus(status);
  }
  if (filter === 'review') {
    return status === 'WAIT_REVIEW' || status === 'REVIEWING';
  }
  return true;
}

/** 按档过滤；`all` 返回浅拷贝，调用方不会顺手改到入参数组。 */
export function filterTasks(tasks: AgentTask[], filter: TaskFilter): AgentTask[] {
  return filter === 'all'
    ? tasks.slice()
    : tasks.filter((task) => matchesTaskFilter(task.status, filter));
}

/**
 * 三档计数（#508 交付标准 1 的「真实条数」）。
 *
 * `all` 直接取长度，另两档复用 `matchesTaskFilter`——**同一份数据、同一处判定**，
 * 所以 chip 上的数字与切档后列表的条数天然一致（单测对这条做等值断言）。
 */
export function taskFilterCounts(tasks: AgentTask[]): Record<TaskFilter, number> {
  const counts: Record<TaskFilter, number> = { all: tasks.length, open: 0, review: 0 };
  for (const task of tasks) {
    if (matchesTaskFilter(task.status, 'open')) {
      counts.open += 1;
    }
    if (matchesTaskFilter(task.status, 'review')) {
      counts.review += 1;
    }
  }
  return counts;
}

/**
 * 行末状态指示的语义档（#508）。
 *
 * 图形与颜色**都由状态决定**，与 `agent.taskStatus.*` 一一对应，没有「装饰性颜色」。
 * 8 个状态 → 6 个 tone：`WAIT_REVIEW`/`REVIEWING` 共用「验收」图形、`TODO`/`PENDING` 共用
 * 「待开始」图形，但两者的读屏文案仍取各自真实状态（`aria-label` 不做合并），
 * 所以「同一图形」不等于「状态被抹平」。
 */
export type TaskStatusTone = 'running' | 'review' | 'todo' | 'paused' | 'done' | 'cancelled';

export function taskStatusTone(status: AgentTaskStatus): TaskStatusTone {
  switch (status) {
    case 'DONE':
      return 'done';
    case 'CANCELLED':
      return 'cancelled';
    case 'IN_PROGRESS':
      return 'running';
    case 'WAIT_REVIEW':
    case 'REVIEWING':
      return 'review';
    case 'ON_HOLD':
      return 'paused';
    default:
      // TODO / PENDING：都还没开始，共用「待开始」虚线圆（两者文案不同，见图示 aria-label）
      return 'todo';
  }
}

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
