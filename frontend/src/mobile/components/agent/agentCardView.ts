import type { AgentActivity, AgentTask } from '../../../types';

/**
 * 手机端 Agent 活动卡片的纯视图逻辑（#514）。
 *
 * 为什么单独抽一个模块：卡片 5 个面板里的「标签取哪个 i18n 键」「自动/手动怎么判」
 * 「条数怎么数」都属于**纯映射**，放进组件就只能靠挂载组件去断言，容易漏掉分支。
 * 这里不 import Vue、不碰 store，单测可直接覆盖。
 *
 * 键全部复用 PC 已有的 `agent.*` / `common.*` 词条（`locales/*.json` 本轮零改动），
 * 避免与同批其它手机端单（如 #513 改 tab 文案）在语言包上抢同一片区域。
 */

export type AgentCardTab = 'activities' | 'tasks' | 'memories' | 'properties' | 'container';

/** 面板顺序与 PC `AgentActivityDialogShell` 的 tab 顺序一致（运行活动 → 任务 → 记忆 → 属性 → 容器）。 */
export const AGENT_CARD_TABS: readonly AgentCardTab[] = [
  'activities',
  'tasks',
  'memories',
  'properties',
  'container',
] as const;

const TAB_LABEL_KEYS: Record<AgentCardTab, string> = {
  activities: 'agent.activities',
  tasks: 'agent.tasks',
  memories: 'agent.memories',
  properties: 'agent.properties',
  container: 'agent.containerTab',
};

export function agentCardTabLabelKey(tab: AgentCardTab): string {
  return TAB_LABEL_KEYS[tab];
}

/**
 * 活动状态 → `agent.activityState.*`。
 *
 * 后端给的是 started/succeeded/failed/cancelled，语言包里只有
 * running/completed/failed/cancelled 四档，映射而不是新增词条。
 */
const ACTIVITY_STATE_KEYS: Record<AgentActivity['status'], string> = {
  started: 'agent.activityState.running',
  succeeded: 'agent.activityState.completed',
  failed: 'agent.activityState.failed',
  cancelled: 'agent.activityState.cancelled',
};

export function activityStateLabelKey(status: string): string {
  return ACTIVITY_STATE_KEYS[status as AgentActivity['status']] ?? 'agent.activityState.failed';
}

/** 失败的、且后端给了错误信息的活动才展示错误行（成功但带 error_message 的不展示，避免误读）。 */
export function activityErrorText(activity: AgentActivity): string {
  if (activity.status !== 'failed') {
    return '';
  }
  return (activity.error_message ?? '').trim();
}

/**
 * 工具/技能的「配置方式」：`allow_tools === null` 表示**不限**（后端按自动选），
 * 空数组表示「手动但一个都没选」。两者不能混——空数组画成「自动」会让用户以为全部开放。
 * 口径与 PC `AgentPropertiesPanel` 的 `configModeTools` 推导一致。
 */
export function configModeOf(allow: readonly string[] | null | undefined): 'auto' | 'manual' {
  return allow === null || allow === undefined ? 'auto' : 'manual';
}

export function configModeLabelKey(allow: readonly string[] | null | undefined): string {
  return configModeOf(allow) === 'auto' ? 'common.auto' : 'common.manual';
}

/** 手动模式下实际选中的条目（自动模式返回空数组，不把「不限」渲染成一长串）。 */
export function configEntries(allow: readonly string[] | null | undefined): string[] {
  return configModeOf(allow) === 'auto' ? [] : [...(allow ?? [])];
}

/** 任务分组口径：与 PC 面板一致，按「是否已结束」分两段（DONE / CANCELLED 算结束）。 */
export function isClosedTask(task: Pick<AgentTask, 'status'>): boolean {
  return task.status === 'DONE' || task.status === 'CANCELLED';
}

export function taskStatusLabelKey(status: string): string {
  return `agent.taskStatus.${status}`;
}

export function taskPriorityLabelKey(priority: string): string {
  return `agent.taskPriority.${priority}`;
}

/** 记忆星标用符号表达（标题级 ★ / 概要级 ★★），不新增语言包键。 */
export function memoryStarMark(starLevel: string): string {
  if (starLevel === 'summary') {
    return '★★';
  }
  if (starLevel === 'title') {
    return '★';
  }
  return '';
}

/** 面板里「加载更多」是否还有下一页：接口给了 has_more 才算有，不按条数猜。 */
export function hasMoreActivities(hasMore: boolean, loaded: number): boolean {
  return hasMore && loaded > 0;
}
