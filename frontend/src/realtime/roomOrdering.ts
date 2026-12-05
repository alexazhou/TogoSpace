/**
 * 会话列表的三段排序（#465；段 1 口径 #472 改为手工序号）。
 *
 * Operator 2026-12-05 拍板的口径（不要自行改动）：
 *
 * ```
 * 段1  置顶房间（不分类型，pin_order ASC —— 就是用户手工排的顺序）
 * 段2  非置顶的控制房，且该 Agent 忙碌（last_message_time DESC）
 * 段3  其余全部：空闲控制房 + 群聊 + 部门房（last_message_time DESC）
 * 段内无消息的排段末，再按 id ASC 兜底
 * ```
 *
 * 段 1 的排序依据从「置顶时间倒序」改成「序号升序」是 #472 的核心：一旦允许手工上移/下移，
 * 置顶时间就不再等于用户想要的顺序（后置顶的默认插最前，但用户可能立刻把它拖到末尾）。
 * 段 2 / 段 3 的口径**一字未改**。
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
 * 段 1：`pin_order` 升序 → `room_id` 升序兜底。
 *
 * 为什么不再掺 `last_message_time`：段 1 的位置现在由用户手工决定（上移/下移会整段重编号），
 * 再拿「有消息的在前」去插队会把用户刚排好的顺序打乱 —— 那与 #472 的口径直接冲突。
 * 兜底只留 `room_id`，用于同序号脏数据（理论上不该出现），保证结果稳定、可复现。
 */
function compareByPinOrder<T extends RoomState>(a: T, b: T): number {
  const leftOrder = typeof a.pin_order === 'number' ? a.pin_order : Number.POSITIVE_INFINITY;
  const rightOrder = typeof b.pin_order === 'number' ? b.pin_order : Number.POSITIVE_INFINITY;
  return (leftOrder - rightOrder) || (a.room_id - b.room_id);
}

/** 是否已置顶：唯一判据是 `pin_order` 非 null（后端约定 NULL = 未置顶）。 */
export function isPinnedRoom(room: Pick<RoomState, 'pin_order'>): boolean {
  return typeof room.pin_order === 'number' && Number.isFinite(room.pin_order);
}

/**
 * 本地按**服务端同一条规则**重排置顶段（#472）：把 `roomId` 放到 `pinOrder` 位置，
 * 其余置顶项整段重编号为 0..n-1；`pinOrder === null` 表示取消置顶。
 *
 * 为什么前端也要算一遍：置顶/取消/移动的接口只回显**被操作那间房**的序号，而整段重编号
 * 会改动其余房间的值。重拉整张房间表会把 preview / 未读一起抖一次（#465 已定不这么做），
 * 所以这里按同一规则就地重算 —— 服务端返回的权威值直接喂进 `pinOrder`，其余项由规则确定。
 * 返回新数组，不修改入参。
 */
export function applyPinnedChange<T extends RoomState>(
  rooms: readonly T[],
  roomId: number,
  pinOrder: number | null,
): T[] {
  const pinned = rooms.filter(isPinnedRoom).sort(compareByPinOrder);
  const rest = pinned.filter((room) => room.room_id !== roomId);
  const target = rooms.find((room) => room.room_id === roomId);

  if (pinOrder === null || target === undefined) {
    // 取消置顶：目标回 NULL，其余项按原顺序重编号（与后端 `set_room_pinned(pinned=False)` 一致）。
    const nextOrder = new Map(rest.map((room, index) => [room.room_id, index]));
    return rooms.map((room) => {
      if (room.room_id === roomId) {
        return { ...room, pin_order: null };
      }
      return nextOrder.has(room.room_id) ? { ...room, pin_order: nextOrder.get(room.room_id)! } : room;
    });
  }

  const clamped = Math.max(0, Math.min(pinOrder, rest.length));
  rest.splice(clamped, 0, target);
  const nextOrder = new Map(rest.map((room, index) => [room.room_id, index]));
  return rooms.map((room) => (
    nextOrder.has(room.room_id) ? { ...room, pin_order: nextOrder.get(room.room_id)! } : room
  ));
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
    if (isPinnedRoom(room)) {
      pinnedRooms.push(room);
      continue;
    }
    if (isAgentBusy(controlRoomAgentId(room), activeAgentIds)) {
      busyControlRooms.push(room);
      continue;
    }
    otherRooms.push(room);
  }

  pinnedRooms.sort(compareByPinOrder);
  busyControlRooms.sort(compareByLastMessage);
  otherRooms.sort(compareByLastMessage);

  return [...pinnedRooms, ...busyControlRooms, ...otherRooms];
}
