import { ref } from 'vue';
import { showGlobalSuccessToast, totalMessageCount, updateScheduleState } from '../appUiState';
import { t } from '../i18n';
import type { RawMessageInfo } from '../api';
import { normalizeMessageAttachments } from '../api/normalizers/attachment';
import type {
  AgentActivity,
  AgentActivityType,
  AgentContextUsage,
  AgentExecEnv,
  AgentInfo,
  AgentStatus,
  AgentTask,
  AgentTaskEvent,
  DeptTreeNode,
  MessageInfo,
  RoleTemplateSummary,
  RoomState,
} from '../types';
import { displayName, formatPreview } from '../utils';
import type { FrontendRealtimeEvent } from './eventNormalizer';
import { resolveMessagePreviewText, resolveRoomLastMessageTime, resolveRoomPreview } from './roomPreview';
import { subscribeRealtimeEvents } from './wsClient';

type RoomMessagesEntry = {
  messages: MessageInfo[];
  hasMoreHistory: boolean;
  loadingHistory: boolean;
};

const teamAgentsState = ref<Record<number, AgentInfo[]>>({});
const teamRoomsState = ref<Record<number, RoomState[]>>({});
const roomMessagesState = ref<Record<number, RoomMessagesEntry>>({});
const agentActivitiesState = ref<Record<number, AgentActivity[]>>({});
const agentStatusState = ref<Record<number, AgentStatus>>({});
/**
 * 执行环境内存态（`agent_id -> {execEnv, currentContainerId}`）。
 *
 * 后端不落库（重启一律回宿主），前端同理：只由接口返回与 `agent_container` 事件推进，
 * 不做本地推测。宿主环境也存一条，用于「Agent 从容器退出」时把徽标正确清掉。
 */
const agentExecEnvState = ref<Record<number, { execEnv: AgentExecEnv; currentContainerId: string | null }>>({});
/**
 * 上下文用量内存态（`agent_id -> AgentContextUsage`）。
 *
 * 与 `agentStatusState` 同构：接口快照播种初值、`agent_context_usage` 事件增量推进。
 * **没有记录 = 不知道**，不是 0——组件据此整条不渲染，避免把「算不出来」画成 0%。
 */
const agentContextUsageState = ref<Record<number, AgentContextUsage>>({});
const teamDeptTreeState = ref<Record<number, DeptTreeNode | null>>({});
const teamTasksState = ref<Record<number, AgentTask[]>>({});
const roleTemplatesState = ref<RoleTemplateSummary[]>([]);
const MAX_AGENT_ACTIVITY_ITEMS = 100;
export const ROOM_MESSAGES_PAGE_SIZE = 20;

const activeTeamId = ref<number | null>(null);
const activeRoomId = ref<number | null>(null);

function syncTotalMessageCount(): void {
  if (activeRoomId.value === null) {
    totalMessageCount.value = 0;
    return;
  }

  totalMessageCount.value = getRoomEntry(activeRoomId.value).messages.length;
}

export function normalizeMessage(teamId: number, raw: RawMessageInfo): MessageInfo {
  return {
    db_id: raw.id,
    sender_id: raw.sender_id,
    sender_display_name: resolveMessageSenderDisplayName(teamId, raw.sender_id),
    content: raw.content,
    // #527：HTTP 历史与 WS 实时都经这里，`attachments` 口径必须一条路，缺省兜成 `[]`。
    attachments: normalizeMessageAttachments(raw.attachments),
    time: raw.send_time,
    // 类型上 seq 恒有值，运行时仍兜一层：旧库未跑迁移 0019 时后端可能给 null，
    // 兜成 0 让它们排在最前面，而不是让 NaN 污染整个排序。
    seq: Number.isFinite(raw.seq) ? raw.seq : 0,
    insert_immediately: raw.insert_immediately,
  };
}

function compareMessages(left: MessageInfo, right: MessageInfo): number {
  if (left.seq !== right.seq) {
    return left.seq - right.seq;
  }
  // seq 相同只可能来自旧数据兜底（都是 0），退化到 db_id / 时间保证稳定顺序。
  if (left.db_id !== null && right.db_id !== null) {
    return left.db_id - right.db_id;
  }
  if (left.db_id !== null) {
    return -1;
  }
  if (right.db_id !== null) {
    return 1;
  }

  return left.time.localeCompare(right.time);
}

function sortMessages(messages: MessageInfo[]): MessageInfo[] {
  return [...messages].sort(compareMessages);
}

function messageIdentity(message: MessageInfo): string {
  if (message.db_id !== null) {
    return `db:${message.db_id}`;
  }
  // #527：纯图片消息 `content` 为空，只靠 sender+time 撞键（同一毫秒连发两张图）。
  // 把附件 `resource_id` 摘要纳入，保证每条临时消息身份唯一。
  const attachmentKey = (message.attachments ?? [])
    .map((attachment) => attachment.resource_id)
    .join(',');
  return `tmp:${message.sender_id}:${message.time}:${attachmentKey}:${message.content}`;
}

function mergeMessages(messages: MessageInfo[]): MessageInfo[] {
  const uniqueMessages = new Map<string, MessageInfo>();
  for (const message of messages) {
    uniqueMessages.set(messageIdentity(message), message);
  }
  return sortMessages([...uniqueMessages.values()]);
}

export function getRoomEntry(roomId: number): RoomMessagesEntry {
  return roomMessagesState.value[roomId] ?? { messages: [], hasMoreHistory: false, loadingHistory: false };
}

export function setRoomEntry(roomId: number, patch: Partial<RoomMessagesEntry>): void {
  roomMessagesState.value = {
    ...roomMessagesState.value,
    [roomId]: { ...getRoomEntry(roomId), ...patch },
  };
}

export function resolveOldestLoadedMessageId(messages: MessageInfo[]): number | null {
  for (const message of messages) {
    if (message.db_id !== null) {
      return message.db_id;
    }
  }
  return null;
}

export function resolveMessageSenderDisplayName(teamId: number, senderId: number): string {
  if (senderId === -1) {
    return 'OPERATOR';
  }
  if (senderId === -2) {
    return 'SYSTEM';
  }

  const matchedAgent = (teamAgentsState.value[teamId] ?? []).find((agent) => agent.id === senderId);
  if (matchedAgent) {
    return displayName(matchedAgent);
  }

  return String(senderId);
}

function updateTeamRooms(teamId: number, updater: (rooms: RoomState[]) => RoomState[]): void {
  const currentRooms = teamRoomsState.value[teamId] ?? [];
  teamRoomsState.value = {
    ...teamRoomsState.value,
    [teamId]: updater(currentRooms),
  };
}

function refreshTeamRoomPreviews(teamId: number): void {
  updateTeamRooms(teamId, (rooms) =>
    rooms.map((room) => ({
      ...room,
      preview: resolveRoomPreview({
        messages: getRoomEntry(room.room_id).messages,
        previousRoom: room,
        resolveSenderDisplayName: (senderId) => resolveMessageSenderDisplayName(teamId, senderId),
      }),
    })),
  );
}

export function syncRoomPreview(teamId: number, roomId: number, messages?: MessageInfo[]): void {
  updateTeamRooms(teamId, (rooms) =>
    rooms.map((room) =>
      room.room_id === roomId
        ? {
          ...room,
          preview: resolveRoomPreview({
            messages,
            previousRoom: room,
            resolveSenderDisplayName: (senderId) => resolveMessageSenderDisplayName(teamId, senderId),
          }),
          last_message_time: resolveRoomLastMessageTime({
            messages,
            previousRoom: room,
          }),
        }
        : room,
    ),
  );
}

function markRoomAsReadInternal(teamId: number, roomId: number): void {
  updateTeamRooms(teamId, (rooms) =>
    rooms.map((room) =>
      room.room_id === roomId
        ? { ...room, unread: 0 }
        : room,
    ),
  );
}

function trimAgentActivities(items: AgentActivity[]): void {
  if (items.length > MAX_AGENT_ACTIVITY_ITEMS) {
    items.splice(0, items.length - MAX_AGENT_ACTIVITY_ITEMS);
  }
}

function upsertAgentActivity(activity: AgentActivity): void {
  const currentItems = agentActivitiesState.value[activity.agent_id];
  if (!currentItems) {
    agentActivitiesState.value = {
      ...agentActivitiesState.value,
      [activity.agent_id]: [activity],
    };
    return;
  }

  const index = currentItems.findIndex((item) => item.id === activity.id);

  if (index >= 0) {
    Object.assign(currentItems[index], activity);
    return;
  }

  const lastItem = currentItems[currentItems.length - 1];
  if (!lastItem || lastItem.id < activity.id) {
    currentItems.push(activity);
    trimAgentActivities(currentItems);
    return;
  }

  const insertIndex = currentItems.findIndex((item) => item.id > activity.id);
  currentItems.splice(insertIndex < 0 ? currentItems.length : insertIndex, 0, activity);
  trimAgentActivities(currentItems);
}

export function seedTeamAgents(teamId: number, agents: AgentInfo[]): void {
  teamAgentsState.value = {
    ...teamAgentsState.value,
    [teamId]: agents,
  };

  const nextStatusState = { ...agentStatusState.value };
  for (const agent of agents) {
    if (typeof agent.id === 'number' && agent.id > 0) {
      nextStatusState[agent.id] = agent.status;
    }
  }
  agentStatusState.value = nextStatusState;

  // 接口返回的 exec_env 是权威初值；随后只由 `agent_container` 事件推进。
  const nextExecEnvState = { ...agentExecEnvState.value };
  for (const agent of agents) {
    if (typeof agent.id === 'number' && agent.id > 0) {
      nextExecEnvState[agent.id] = {
        execEnv: agent.exec_env === 'container' ? 'container' : 'host',
        currentContainerId: agent.current_container_id ?? null,
      };
    }
  }
  agentExecEnvState.value = nextExecEnvState;
  refreshTeamRoomPreviews(teamId);
}

export function seedTeamRooms(teamId: number, rooms: RoomState[]): void {
  const existingRooms = new Map((teamRoomsState.value[teamId] ?? []).map((room) => [room.room_id, room]));
  const mergedRooms = rooms.map((room) => {
    const previous = existingRooms.get(room.room_id);
    return {
      ...room,
      unread: previous?.unread ?? room.unread ?? 0,
      current_turn_agent_id: room.current_turn_agent_id ?? previous?.current_turn_agent_id ?? null,
    };
  });

  teamRoomsState.value = {
    ...teamRoomsState.value,
    [teamId]: mergedRooms,
  };
}

export function seedRoomMessages(
  roomId: number,
  messages: MessageInfo[],
  options?: {
    preserveExisting?: boolean;
    hasMoreHistory?: boolean;
  },
): void {
  const currentMessages = options?.preserveExisting ? getRoomEntry(roomId).messages : [];
  const nextMessages = mergeMessages([...currentMessages, ...messages]);
  setRoomEntry(roomId, {
    messages: nextMessages,
    hasMoreHistory: options?.hasMoreHistory ?? getRoomEntry(roomId).hasMoreHistory,
  });
  syncTotalMessageCount();
}

export function seedAgentActivities(agentId: number, activities: AgentActivity[]): void {
  agentActivitiesState.value[agentId] = [...activities]
    .sort((a, b) => a.id - b.id)
    .slice(-MAX_AGENT_ACTIVITY_ITEMS);
}

export function seedDeptTree(teamId: number, deptTree: DeptTreeNode | null): void {
  teamDeptTreeState.value = {
    ...teamDeptTreeState.value,
    [teamId]: deptTree,
  };
}

export function seedRoleTemplates(roleTemplates: RoleTemplateSummary[]): void {
  roleTemplatesState.value = [...roleTemplates];
}

export function setActiveRealtimeContext(teamId: number | null, roomId: number | null): void {
  activeTeamId.value = teamId;
  activeRoomId.value = roomId;

  if (teamId !== null && roomId !== null) {
    markRoomAsReadInternal(teamId, roomId);
    // 进入房间即视为「读到当前最新」（与既有交互一致），把游标持久化到服务端：
    // 刷新页面/换端之后，未读数仍能按服务端游标算出来（#516）。
    roomReadHandler?.(roomId, resolveLastKnownSeq(roomId));
  }

  syncTotalMessageCount();
}

export function getTeamAgents(teamId: number | null): AgentInfo[] {
  if (teamId === null) {
    return [];
  }
  return teamAgentsState.value[teamId] ?? [];
}

export function getTeamRooms(teamId: number | null): RoomState[] {
  if (teamId === null) {
    return [];
  }
  return teamRoomsState.value[teamId] ?? [];
}

export function getRoomMessages(roomId: number | null): MessageInfo[] {
  if (roomId === null) {
    return [];
  }
  return getRoomEntry(roomId).messages;
}

export function getRoomMessageHistoryState(roomId: number | null): {
  hasMoreHistory: boolean;
  loadingHistory: boolean;
} {
  if (roomId === null) {
    return {
      hasMoreHistory: false,
      loadingHistory: false,
    };
  }
  const entry = getRoomEntry(roomId);
  return { hasMoreHistory: entry.hasMoreHistory, loadingHistory: entry.loadingHistory };
}

export function getAgentActivities(agentId: number | null): AgentActivity[] {
  if (agentId === null) {
    return [];
  }
  return agentActivitiesState.value[agentId] ?? [];
}

export function getAgentStatus(agentId: number | null): AgentStatus | null {
  if (agentId === null) {
    return null;
  }
  return agentStatusState.value[agentId] ?? null;
}

/** 取某 Agent 的执行环境；无记录时按宿主处理（与后端「未加载恒为 host」一致）。 */
export function getAgentExecEnv(agentId: number | null): { execEnv: AgentExecEnv; currentContainerId: string | null } {
  if (agentId === null) {
    return { execEnv: 'host', currentContainerId: null };
  }
  return agentExecEnvState.value[agentId] ?? { execEnv: 'host', currentContainerId: null };
}

/**
 * 取某 Agent 的上下文用量；**无记录返回 null**（不是全 0 对象）。
 *
 * 返回 null 的语义是「不知道」：组件必须据此整条不渲染。用全 0 对象会让
 * 进度条显示 0%，那是在断言「上下文是空的」——而它其实只是没算出来。
 */
export function getAgentContextUsage(agentId: number | null): AgentContextUsage | null {
  if (agentId === null) {
    return null;
  }
  return agentContextUsageState.value[agentId] ?? null;
}

/** 用接口快照播种上下文用量：`null` 要删、`undefined` 要保留，两者必须分开。
 * `null` 表示后端明确说「算不出来」（未装载、模型配置解析失败、手动 compact 后为 None）；把它当成「沿用上次」，后端明明已经算不出数，用户仍会看到一条 78% 的进度条。`undefined` 表示响应里根本没有这个字段（老后端），不代表先前推送的值失效，删掉它刚由推送显示出来的进度条会突然消失。
 * 所以 `AgentContextUsage` 写入、`null` 删除、`undefined` 不动；契约说明见 `frontend/src/types.ts` 里 `AgentDetail.context_usage` 的注释。
 */
export function seedAgentContextUsage(agentId: number | null, usage: AgentContextUsage | null | undefined): void {
  if (agentId === null || agentId <= 0) {
    return;
  }
  if (usage === undefined) {
    return;
  }
  if (usage === null) {
    // 原本没有该 key 时这里是 no-op，不会把「从来没有过数据」误变成别的语义。
    const { [agentId]: _dropped, ...rest } = agentContextUsageState.value;
    agentContextUsageState.value = rest;
    return;
  }
  agentContextUsageState.value = {
    ...agentContextUsageState.value,
    [agentId]: usage,
  };
}

export function getDeptTreeState(teamId: number | null): DeptTreeNode | null {
  if (teamId === null) {
    return null;
  }
  return teamDeptTreeState.value[teamId] ?? null;
}

export function getRoleTemplatesState(): RoleTemplateSummary[] {
  return roleTemplatesState.value;
}

function updateTeamTasks(teamId: number, updater: (tasks: AgentTask[]) => AgentTask[]): void {
  teamTasksState.value = {
    ...teamTasksState.value,
    [teamId]: updater(teamTasksState.value[teamId] ?? []),
  };
}

function upsertAgentTask(teamId: number, task: AgentTask): void {
  updateTeamTasks(teamId, (currentTasks) => {
    const idx = currentTasks.findIndex((t) => t.id === task.id);
    if (idx >= 0) {
      const updated = [...currentTasks];
      updated[idx] = task;
      return updated;
    }
    return [...currentTasks, task];
  });
}

export function getTeamTasks(teamId: number | null): AgentTask[] {
  if (teamId === null) {
    return [];
  }
  return teamTasksState.value[teamId] ?? [];
}

export function setTeamTasks(teamId: number, tasks: AgentTask[]): void {
  teamTasksState.value = {
    ...teamTasksState.value,
    [teamId]: tasks,
  };
}

// ─── 任务事件时间线缓存（方案 B） ───────────────────────────────
// 按 taskId 索引，同一任务可能在 Agent 侧栏与 Console 任务树同时打开，
// 共享一份数据可避免重复请求与两套合并逻辑。

const taskEventsState = ref<Record<number, AgentTaskEvent[]>>({});
const taskEventsTotalState = ref<Record<number, number>>({});
const MAX_TASK_EVENT_ITEMS = 100;

/**
 * 按 id 合并事件集合并返回升序结果。
 *
 * WS 推送与首屏 HTTP 请求存在竞态（推送可能先到），所以合并一律按 id 去重，
 * **禁止**直接 `events = incoming`。同 id 以新到的为准（事件内容不可变，等价）。
 */
export function mergeTaskEvents(
  existing: AgentTaskEvent[],
  incoming: AgentTaskEvent[],
): AgentTaskEvent[] {
  const byId = new Map<number, AgentTaskEvent>();
  for (const event of existing) {
    byId.set(event.id, event);
  }
  for (const event of incoming) {
    byId.set(event.id, event);
  }
  return [...byId.values()].sort((left, right) => left.id - right.id);
}

/** 读取某任务已缓存的**升序**事件列表。 */
export function getTaskEvents(taskId: number | null): AgentTaskEvent[] {
  if (taskId === null) {
    return [];
  }
  return taskEventsState.value[taskId] ?? [];
}

/** 读取某任务事件总数（跨页；未加载过则为 0）。 */
export function getTaskEventsTotal(taskId: number | null): number {
  if (taskId === null) {
    return 0;
  }
  return taskEventsTotalState.value[taskId] ?? 0;
}

/** 首屏 / 补拉：整份替换并记录总数（调用方已按接口拿到完整一页）。 */
export function setTaskEvents(taskId: number, events: AgentTaskEvent[], total?: number): void {
  const merged = mergeTaskEvents([], events).slice(-MAX_TASK_EVENT_ITEMS);
  taskEventsState.value = { ...taskEventsState.value, [taskId]: merged };
  if (typeof total === 'number') {
    taskEventsTotalState.value = { ...taskEventsTotalState.value, [taskId]: total };
  }
}

/** 向前翻页：把更早的一页合并进缓存。 */
export function prependTaskEvents(taskId: number, earlier: AgentTaskEvent[], total?: number): void {
  const merged = mergeTaskEvents(earlier, taskEventsState.value[taskId] ?? [])
    .slice(-MAX_TASK_EVENT_ITEMS);
  taskEventsState.value = { ...taskEventsState.value, [taskId]: merged };
  if (typeof total === 'number') {
    taskEventsTotalState.value = { ...taskEventsTotalState.value, [taskId]: total };
  }
}

/** 实时推送：追加一条事件（幂等，按 id 去重），并把总数 +1（同 id 重复投递不重复计数）。 */
export function appendTaskEvent(taskId: number, event: AgentTaskEvent): void {
  const current = taskEventsState.value[taskId] ?? [];
  const merged = mergeTaskEvents(current, [event]).slice(-MAX_TASK_EVENT_ITEMS);
  taskEventsState.value = { ...taskEventsState.value, [taskId]: merged };

  if (!current.some((item) => item.id === event.id)) {
    const total = (taskEventsTotalState.value[taskId] ?? current.length) + 1;
    taskEventsTotalState.value = { ...taskEventsTotalState.value, [taskId]: total };
  }
}

/** `team_reloaded` 的重拉处理器：由 action 层（runtimeActions.ts）注册，store 只负责调用。 */
type TeamReloadHandler = (teamId: number) => void;

let teamReloadHandler: TeamReloadHandler | null = null;

export function registerTeamReloadHandler(handler: TeamReloadHandler | null): void {
  teamReloadHandler = handler;
}

/**
 * 「把这个房间标记为已读」的持久化处理器（#516），由 action 层注册。
 *
 * store 不 import 业务 fetch（P4 分层）：这里只负责在**该标记已读的时刻**把
 * 「本房间 + 本地已看到的最大 seq」交给 action 层，由它决定怎么发请求/合并节流。
 * `readSeq` 缺省表示本地还没有该房间的消息（刚进入、未加载），让服务端按当前最新推进。
 */
type RoomReadHandler = (roomId: number, readSeq?: number) => void;

let roomReadHandler: RoomReadHandler | null = null;

export function registerRoomReadHandler(handler: RoomReadHandler | null): void {
  roomReadHandler = handler;
}

/** 房间已缓存消息里的最大 seq（未加载过则 undefined）。 */
function resolveLastKnownSeq(roomId: number): number | undefined {
  const messages = getRoomEntry(roomId).messages;
  if (!messages.length) {
    return undefined;
  }
  return messages[messages.length - 1].seq;
}

export function applyRealtimeEvent(event: FrontendRealtimeEvent): void {
  if (event.type === 'message') {
    const nextMessage: MessageInfo = event.message;

    updateTeamRooms(event.teamId, (rooms) =>
      rooms.map((room) => {
        if (room.room_id !== event.roomId) {
          return room;
        }

        const shouldResetUnread =
          activeTeamId.value === event.teamId && activeRoomId.value === event.roomId;

        if (shouldResetUnread) {
          // 前台房间收到的消息即刻算已读：除了内存清零，还要把游标推到这条消息上，
          // 否则刷新后会把这些「已经看过的」消息重新算成未读（#516）。
          roomReadHandler?.(event.roomId, nextMessage.seq);
        }

        return {
          ...room,
          preview: formatPreview(
            nextMessage.sender_display_name || resolveMessageSenderDisplayName(event.teamId, nextMessage.sender_id),
            // #527：纯图片消息正文为空，直接取 content 会让会话列表预览变空白。
            resolveMessagePreviewText(nextMessage),
          ),
          last_message_time: nextMessage.time || room.last_message_time,
          unread: shouldResetUnread ? 0 : room.unread + 1,
        };
      }),
    );

    const currentMessages = getRoomEntry(event.roomId).messages;
    const alreadyExists = nextMessage.db_id !== null
      ? currentMessages.some((m) => m.db_id === nextMessage.db_id)
      // #527：临时消息（db_id 为 null）去重口径必须与 `messageIdentity` 一致，
      // 否则同一毫秒连发的两条纯图片消息（content 都为空）会被误判成同一条丢掉。
      : currentMessages.some((m) => messageIdentity(m) === messageIdentity(nextMessage));
    if (!alreadyExists) {
      setRoomEntry(event.roomId, {
        messages: sortMessages([...currentMessages, nextMessage]),
      });
    }

    if (activeTeamId.value === event.teamId && activeRoomId.value === event.roomId) {
      syncTotalMessageCount();
    }
    return;
  }

  if (event.type === 'message_changed') {
    const updatedMessage: MessageInfo = event.message;
    const currentMessages = getRoomEntry(event.roomId).messages;
    const existingIndex = updatedMessage.db_id !== null
      ? currentMessages.findIndex((m) => m.db_id === updatedMessage.db_id)
      : -1;

    if (existingIndex >= 0) {
      const updated = [...currentMessages];
      updated[existingIndex] = updatedMessage;
      setRoomEntry(event.roomId, { messages: sortMessages(updated) });
    }

    if (activeTeamId.value === event.teamId && activeRoomId.value === event.roomId) {
      syncTotalMessageCount();
    }
    return;
  }

  if (event.type === 'agent_status') {
    agentStatusState.value = {
      ...agentStatusState.value,
      [event.agentId]: event.status,
    };

    const currentAgents = teamAgentsState.value[event.teamId] ?? [];
    if (!currentAgents.length) {
      return;
    }

    teamAgentsState.value = {
      ...teamAgentsState.value,
      [event.teamId]: currentAgents.map((agent) =>
        agent.id === event.agentId
          ? { ...agent, status: event.status }
          : agent,
      ),
    };
    return;
  }

  if (event.type === 'agent_context_usage') {
    // 只写内存态，不回写到 teamAgentsState：用量不属于 AgentInfo，
    // 塞进列表项会让「列表接口不返回该字段」这条契约变得模糊。
    agentContextUsageState.value = {
      ...agentContextUsageState.value,
      [event.agentId]: event.contextUsage,
    };
    return;
  }

  if (event.type === 'agent_container') {
    // 先更新内存态：即便当前 team 尚未加载该 Agent 的列表，环境本身也要记下来，
    // 否则「先进容器、后加载列表」的顺序会让徽标停留旧值。
    agentExecEnvState.value = {
      ...agentExecEnvState.value,
      [event.agentId]: {
        execEnv: event.execEnv,
        currentContainerId: event.currentContainerId,
      },
    };

    const currentAgents = teamAgentsState.value[event.teamId] ?? [];
    if (!currentAgents.length) {
      return;
    }

    // 同步回列表项，让依赖 AgentInfo 的展示（卡片徽标）无需另接一份 store。
    teamAgentsState.value = {
      ...teamAgentsState.value,
      [event.teamId]: currentAgents.map((agent) =>
        agent.id === event.agentId
          ? {
            ...agent,
            exec_env: event.execEnv,
            current_container_id: event.currentContainerId,
            current_container_name: event.containerName,
          }
          : agent,
      ),
    };
    return;
  }

  if (event.type === 'room_status') {
    updateTeamRooms(event.teamId, (rooms) =>
      rooms.map((room) =>
        room.room_id === event.roomId
          ? {
            ...room,
            state: event.state,
            need_scheduling: event.needScheduler,
            current_turn_agent_id: event.currentTurnAgentId,
            // 每次状态广播都带最新读游标：Agent 一读，前端就能把消息从浮动待读区
            // 搬进主流。保留旧值兜「这一版后端还没带该字段」的过渡期。
            agent_read_index: event.agentReadIndex ?? room.agent_read_index,
          }
          : room,
      ),
    );
    return;
  }

  if (event.type === 'schedule_state') {
    updateScheduleState(event.scheduleState, event.notRunningReason);
    return;
  }

  if (event.type === 'team_reloaded') {
    // 三个重拉动作是业务请求，归 action 层（runtimeActions.ts）。store 不再 import 任何
    // 业务 fetch，所以这里只调用 action 层注册进来的处理器；未注册时（如纯 store 单元测试）
    // 退化为「只提示不重拉」，不会抛错。
    teamReloadHandler?.(event.teamId);
    showGlobalSuccessToast(t('topbar.teamReloaded'));
    return;
  }

  if (event.type === 'task_created' || event.type === 'task_changed') {
    upsertAgentTask(event.teamId, event.task);
    return;
  }

  if (event.type === 'task_event_appended') {
    upsertAgentTask(event.teamId, event.task);
    appendTaskEvent(event.task.id, event.event);
    return;
  }

  if (event.type === 'agent_memory_changed') {
    // 全局 store 不缓存记忆列表（记忆只在 Agent 卡片弹窗里按需拉取），
    // 这里显式吞掉，由 `AgentMemoryPanel` 自己订阅同一事件重拉。
    return;
  }

  if (event.type === 'room_added') {
    updateTeamRooms(event.teamId, (rooms) => {
      const idx = rooms.findIndex((r) => r.room_id === event.room.room_id);
      if (idx >= 0) {
        const updated = [...rooms];
        updated[idx] = event.room;
        return updated;
      }
      return [...rooms, event.room];
    });
    showGlobalSuccessToast(t('topbar.roomAdded'));
    return;
  }

  upsertAgentActivity(event.activity);
}

subscribeRealtimeEvents((event) => {
  applyRealtimeEvent(event);
});

export function clearRuntimeStore(): void {
  teamAgentsState.value = {};
  teamRoomsState.value = {};
  roomMessagesState.value = {};
  agentActivitiesState.value = {};
  agentStatusState.value = {};
  agentExecEnvState.value = {};
  agentContextUsageState.value = {};
  teamDeptTreeState.value = {};
  teamTasksState.value = {};
  taskEventsState.value = {};
  taskEventsTotalState.value = {};
  roleTemplatesState.value = [];
  activeTeamId.value = null;
  activeRoomId.value = null;
  totalMessageCount.value = 0;
}
