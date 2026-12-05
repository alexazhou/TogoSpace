/**
 * 会话列表的三段排序（#465）。
 *
 * Operator 2026-12-05 拍板的口径（不要自行改动）：
 *
 * ```
 * 段1  置顶房间（不分类型，pinned_at DESC）
 * 段2  非置顶的控制房，且该 Agent 忙碌（last_message_time DESC）
 * 段3  其余全部：空闲控制房 + 群聊 + 部门房（last_message_time DESC）
 * 段内无消息的排段末，再按 id ASC 兜底
 * ```
 *
 * 为什么排序在前端而不是后端：段 2 的「忙碌」要跟着 Agent 实时状态走
 * （任务开始时上浮、结束时回落段 3）。后端只在请求那一刻算一次，前端已经能收到
 * `agent_status` 事件，排序放这里才能让 D（忙碌真实上浮）成为**实时**行为。
 *
 * 输入约定：
 * - `rooms`：任意顺序（后端按 id 升序返回），本函数**不修改原数组**；
 * - `agents`：只用来读 `status`，缺失的 Agent 视为「不忙碌」（宁可不上浮，也不要乱浮）。
 */
import type { AgentInfo, RoomState } from '../types';

/** Operator 的成员 id。控制房的判定条件之一就是「成员里含它」。 */
export const OPERATOR_AGENT_ID = -1;

/** 控制房 = 私聊房（2 人）且成员含 Operator。与 `gtRoomManager.get_operator_control_room()` 一致。 */
export function controlRoomAgentId(room: Pick<RoomState, 'room_type' | 'agents'>): number | null {
  if (room.room_type !== 'private') {
    return null;
  }
  const agentIds = Array.isArray(room.agents) ? room.agents : [];
  if (!agentIds.includes(OPERATOR_AGENT_ID)) {
    return null;
  }
  // 控制房里除 Operator 之外的那个 agent 就是「这个房间属于谁」。
  // 异常行（只有 Operator / 有多个真实 agent）取第一个，不因此把房间排除出控制房集合。
  const realAgentId = agentIds.find((id) => id >= 0);
  return typeof realAgentId === 'number' ? realAgentId : null;
}

function isAgentBusy(agentId: number | null, activeAgentIds: ReadonlySet<number>): boolean {
  return agentId !== null && activeAgentIds.has(agentId);
}

/** 时间序：有值的按倒序在前，无值（null / undefined / 解析不出来）一律排在**有值之后**。 */
function parseTime(value: string | null | undefined): number | null {
  if (typeof value !== 'string' || !value.trim()) {
    return null;
  }
  const parsed = Date.parse(value);
  return Number.isNaN(parsed) ? null : parsed;
}

/** 时间字段倒序：有值在前、无值（null / undefined / 解析不出来）排末；两者同等时返回 0，交给上层兜底。 */
function compareTimeDesc(
  left: string | null | undefined,
  right: string | null | undefined,
): number {
  const leftTime = parseTime(left);
  const rightTime = parseTime(right);
  if (leftTime === rightTime) {
    return 0;
  }
  if (leftTime === null) {
    return 1;
  }
  if (rightTime === null) {
    return -1;
  }
  return rightTime - leftTime;
}

/**
 * 段 2 / 段 3：`last_message_time` 倒序 → `room_id` 升序兜底。
 */
function compareByLastMessage<T extends RoomState>(a: T, b: T): number {
  return compareTimeDesc(a.last_message_time, b.last_message_time) || (a.room_id - b.room_id);
}

/**
 * 段 1：`pinned_at` 倒序 → 段内「有消息的在前、无消息的排末」→ `room_id` 升序兜底。
 *
 * 中间那层不是多余的：口径里「段内无消息的排段末」没有把段 1 排除在外。
 * 同一秒内置顶两间房时（或迁移/批量操作把 `pinned_at` 写成同一时刻），
 * 只按 `room_id` 排会让「有消息的」被「无消息的」压住 —— 那与口径不符。
 * 三层收出的才是**全序**，也避免 `Array.sort` 对相等元素依赖引擎实现。
 */
function compareByPinnedAt<T extends RoomState>(a: T, b: T): number {
  return (
    compareTimeDesc(a.pinned_at, b.pinned_at)
    || compareTimeDesc(a.last_message_time, b.last_message_time)
    || (a.room_id - b.room_id)
  );
}

/**
 * 三段排序。返回新数组，不修改入参。
 */
export function sortRoomsForSidebar<T extends RoomState>(
  rooms: readonly T[],
  agents: readonly Pick<AgentInfo, 'id' | 'status'>[],
): T[] {
  const activeAgentIds = new Set<number>();
  for (const agent of agents) {
    const agentId = typeof agent.id === 'number' ? agent.id : null;
    if (agentId !== null && String(agent.status ?? '').toLowerCase() === 'active') {
      activeAgentIds.add(agentId);
    }
  }

  const pinnedRooms: T[] = [];
  const busyControlRooms: T[] = [];
  const otherRooms: T[] = [];

  for (const room of rooms) {
    if (room.pinned_at) {
      pinnedRooms.push(room);
      continue;
    }
    if (isAgentBusy(controlRoomAgentId(room), activeAgentIds)) {
      busyControlRooms.push(room);
      continue;
    }
    otherRooms.push(room);
  }

  pinnedRooms.sort(compareByPinnedAt);
  busyControlRooms.sort(compareByLastMessage);
  otherRooms.sort(compareByLastMessage);

  return [...pinnedRooms, ...busyControlRooms, ...otherRooms];
}
