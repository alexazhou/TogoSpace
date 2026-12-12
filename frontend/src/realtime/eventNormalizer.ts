import type {
  AgentActivity,
  AgentActivityStatus,
  AgentActivityType,
  AgentContextUsage,
  AgentExecEnv,
  AgentStatus,
  AgentTask,
  AgentTaskEvent,
  MessageInfo,
  RoomState,
} from '../types';
import { normalizeAgentTaskEvent, normalizeContextUsage, normalizeTaskStages } from '../api';
import type { RawAgentTaskEvent } from '../api';
import { normalizeMessageAttachments } from '../api/normalizers/attachment';

/**
 * 读游标归一化：只保留 value 可转成有限数字的条目，key 统一转成字符串。
 * 后端下发的一定是 `{str(agent_id): next_seq}`，但 WS payload 不可信，
 * 非法条目静默丢弃而不是让它变成 NaN 污染比较。
 */
function normalizeAgentReadIndex(raw: unknown): Record<string, number> | undefined {
  if (!raw || typeof raw !== 'object') {
    return undefined;
  }
  const out: Record<string, number> = {};
  for (const [key, value] of Object.entries(raw as Record<string, unknown>)) {
    const seq = Number(value);
    if (Number.isFinite(seq)) {
      out[String(key)] = seq;
    }
  }
  return out;
}

export type FrontendRealtimeEvent =
  | {
    type: 'message';
    teamId: number;
    roomId: number;
    roomName: string;
    message: MessageInfo;
  }
  | {
    type: 'message_changed';
    teamId: number;
    roomId: number;
    roomName: string;
    message: MessageInfo;
  }
  | {
    type: 'agent_status';
    teamId: number;
    agentId: number;
    agentName: string;
    status: AgentStatus;
  }
  | {
    /**
     * 执行环境变化（进入 / 退出容器、改名回落）。
     *
     * payload 与 `agent_status` 同一套约定：`gt_agent` 是**完整对象**（不是 id），
     * 见 `constants.py` 的 `AGENT_STATUS_CHANGED` 注释与后端 `messageBus.publish`
     * 传的 `gt_agent=self.gt_agent`。
     */
    type: 'agent_container';
    teamId: number;
    agentId: number;
    agentName: string;
    execEnv: AgentExecEnv;
    currentContainerId: string | null;
    /** 当前容器名；宿主环境恒为 null（容器徽标 hover 展示）。 */
    containerName: string | null;
  }
  | {
    /**
     * 上下文用量变化（推理收尾 / compact 完成 / 轮次装载）。
     *
     * payload 是**扁平**的 `team_id` / `agent_id` / `context_usage`，不像
     * `agent_status` 那样带整个 `gt_agent` —— 后端 publish 时就是这三个键。
     * 守卫另写一份：没有 `gt_agent` 可读，只能校验 id 是正有限数。
     */
    type: 'agent_context_usage';
    teamId: number;
    agentId: number;
    contextUsage: AgentContextUsage;
  }
  | {
    type: 'agent_activity';
    agentId: number;
    activity: AgentActivity;
  }
  | {
    /**
     * Agent 长期记忆变更（新建 / 更新 / 归档）。
     *
     * 只是「某某的记忆变了」的通知，**不携带记忆内容**：前端收到后自行重拉列表，
     * 避免把整条记忆（正文可达 1000 字）塞进 WS 帧、也避免两处渲染口径分叉。
     */
    type: 'agent_memory_changed';
    teamId: number;
    agentId: number;
    memoryId: number;
    action: string;
  }
  | {
    type: 'room_status';
    teamId: number;
    roomId: number;
    state: string;
    needScheduler: boolean;
    currentTurnAgentId: number | null;
    /** 各 Agent 最新读游标；后端未下发时为 undefined，前端保留旧值。 */
    agentReadIndex?: Record<string, number>;
  }
  | {
    type: 'schedule_state';
    scheduleState: 'stopped' | 'blocked' | 'running';
    notRunningReason: string;
  }
  | {
    type: 'room_added';
    teamId: number;
    room: RoomState;
  }
  | {
    type: 'team_reloaded';
    teamId: number;
  }
  | {
    type: 'task_created';
    teamId: number;
    task: AgentTask;
  }
  | {
    type: 'task_changed';
    teamId: number;
    task: AgentTask;
    oldStatus?: string;
  }
  | {
    /** 方案 B：任务事件追加（创建 / 流转 / 评论 / 系统推进都会推）。 */
    type: 'task_event_appended';
    teamId: number;
    task: AgentTask;
    event: AgentTaskEvent;
  };

type RawRecord = Record<string, unknown>;

interface RawGtAgentIdentity {
  teamId: number;
  agentId: number;
  agentName: string;
}

/**
 * 从事件 payload 的 `gt_agent`（**完整对象**，不是 id）里取身份三元组。
 *
 * 与 `agent_status` 共用同一份护栏：`gt_agent` 缺失 / id 非数 / id<=0 一律判脏返回 null，
 * 调用方直接 `return null` 丢弃该事件。抽出来是为了新事件 `agent_container` 复用而不是
 * 复制一遍——两处各抄一份，将来只改一处就会分叉。
 */
function readGtAgentIdentity(raw: RawRecord): RawGtAgentIdentity | null {
  const gtAgent = raw.gt_agent as RawRecord | undefined;
  const teamId = Number(gtAgent?.team_id ?? 0);
  const agentId = Number(gtAgent?.id ?? 0);
  if (!Number.isFinite(teamId) || !Number.isFinite(agentId) || teamId <= 0 || agentId <= 0) {
    return null;
  }
  return { teamId, agentId, agentName: String(gtAgent?.name ?? '') };
}

/** 执行环境取值收敛：只有显式 `container` 才认容器，其余（含脏值 / 缺失）一律回 `host`。 */
function normalizeExecEnv(value: unknown): AgentExecEnv {
  return String(value ?? '').trim().toLowerCase() === 'container' ? 'container' : 'host';
}

function normalizeAgentStatus(value: unknown): AgentStatus {
  const normalized = String(value ?? '').trim().toLowerCase();
  if (normalized === 'active' || normalized === 'failed') {
    return normalized;
  }
  return 'idle';
}

function normalizeActivityType(value: unknown): AgentActivityType {
  return (String(value ?? '').trim().toLowerCase() || 'unknown') as AgentActivityType;
}

function normalizeActivityStatus(value: unknown): AgentActivityStatus {
  const normalized = String(value ?? '').trim().toLowerCase();
  if (normalized === 'started' || normalized === 'succeeded' || normalized === 'failed') {
    return normalized;
  }
  return 'cancelled';
}

function normalizeAgentActivity(value: unknown): AgentActivity | null {
  if (!value || typeof value !== 'object') {
    return null;
  }

  const raw = value as RawRecord;
  const agentId = Number(raw.agent_id ?? 0);
  if (!Number.isFinite(agentId) || agentId <= 0) {
    return null;
  }

  return {
    id: Number(raw.id ?? 0),
    agent_id: agentId,
    team_id: Number(raw.team_id ?? 0),
    activity_type: normalizeActivityType(raw.activity_type),
    status: normalizeActivityStatus(raw.status),
    title: String(raw.title ?? ''),
    detail: typeof raw.detail === 'string' ? raw.detail : '',
    error_message: typeof raw.error_message === 'string' ? raw.error_message : null,
    started_at: typeof raw.started_at === 'string' ? raw.started_at : null,
    finished_at: typeof raw.finished_at === 'string' ? raw.finished_at : null,
    duration_ms: typeof raw.duration_ms === 'number' ? raw.duration_ms : null,
    metadata: typeof raw.metadata === 'object' && raw.metadata !== null
      ? raw.metadata as Record<string, unknown>
      : {},
    created_at: typeof raw.created_at === 'string' ? raw.created_at : null,
    updated_at: typeof raw.updated_at === 'string' ? raw.updated_at : null,
  };
}

function normalizeAgentTask(value: unknown): AgentTask | null {
  if (!value || typeof value !== 'object') {
    return null;
  }

  const raw = value as RawRecord;
  const normalized: AgentTask = {
    id: Number(raw.id ?? 0),
    team_id: Number(raw.team_id ?? 0),
    title: String(raw.title ?? ''),
    description: typeof raw.description === 'string' ? raw.description : '',
    assignee_id: Number(raw.assignee_id ?? 0),
    creator_id: Number(raw.creator_id ?? 0),
    reviewer_id: typeof raw.reviewer_id === 'number' ? raw.reviewer_id : null,
    status: (String(raw.status ?? '').trim().toUpperCase() || 'TODO') as AgentTask['status'],
    priority: (String(raw.priority ?? '').trim().toUpperCase() || 'NORMAL') as AgentTask['priority'],
    parent_id: typeof raw.parent_id === 'number' ? raw.parent_id : null,
    depends_on: Array.isArray(raw.depends_on)
      ? raw.depends_on
        .map((item) => Number(item))
        .filter((item) => Number.isFinite(item) && item > 0)
      : [],
    room_id: typeof raw.room_id === 'number' ? raw.room_id : null,
    created_at: typeof raw.created_at === 'string' ? raw.created_at : null,
    updated_at: typeof raw.updated_at === 'string' ? raw.updated_at : null,
  };
  if (typeof raw.current_stage === 'number' && Number.isFinite(raw.current_stage)) {
    normalized.current_stage = raw.current_stage;
  }
  if (typeof raw.current_owner_id === 'number' || raw.current_owner_id === null) {
    normalized.current_owner_id =
      typeof raw.current_owner_id === 'number' && Number.isFinite(raw.current_owner_id)
        ? raw.current_owner_id
        : null;
  }
  if (typeof raw.current_owner_name === 'string' || raw.current_owner_name === null) {
    normalized.current_owner_name =
      typeof raw.current_owner_name === 'string' ? raw.current_owner_name : null;
  }
  if (Array.isArray(raw.stages)) {
    normalized.stages = normalizeTaskStages(raw.stages);
  }
  return normalized;
}

export function normalizeWsEventPayload(payload: unknown): FrontendRealtimeEvent | null {  if (!payload || typeof payload !== 'object') {
    return null;
  }

  const raw = payload as RawRecord;
  const eventType = String(raw.event ?? '').trim().toLowerCase();

  if (eventType === 'message' || eventType === 'message_changed') {
    const gtRoom = raw.gt_room as RawRecord | undefined;
    const teamId = Number(gtRoom?.team_id ?? 0);
    const roomId = Number(gtRoom?.id ?? 0);
    if (!Number.isFinite(teamId) || !Number.isFinite(roomId) || teamId <= 0 || roomId <= 0) {
      return null;
    }

    const gtMessage = raw.gt_message as RawRecord | undefined;
    if (!gtMessage) {
      return null;
    }

    const dbId = Number(gtMessage.db_id ?? gtMessage.id ?? NaN);

    const message: MessageInfo = {
      db_id: Number.isFinite(dbId) && dbId > 0 ? dbId : null,
      sender_id: Number(gtMessage.sender_id ?? 0),
      sender_display_name: String(gtMessage.sender_display_name ?? ''),
      content: String(gtMessage.content ?? ''),
      // WS 实时路径也走同一份附件归一：漏了这里，发图后要刷新（走 HTTP 历史）才看得到图。
      attachments: normalizeMessageAttachments(gtMessage.attachments),
      time: String(gtMessage.send_time ?? ''),
      seq: typeof gtMessage.seq === 'number' ? gtMessage.seq : 0,
      insert_immediately: Boolean(gtMessage.insert_immediately),
    };

    return {
      type: eventType === 'message' ? 'message' : 'message_changed',
      teamId,
      roomId,
      roomName: String(gtRoom?.name ?? ''),
      message,
    };
  }

  if (eventType === 'agent_status') {
    const identity = readGtAgentIdentity(raw);
    if (!identity) {
      return null;
    }

    return {
      type: 'agent_status',
      ...identity,
      status: normalizeAgentStatus(raw.status),
    };
  }

  if (eventType === 'agent_container') {
    const identity = readGtAgentIdentity(raw);
    if (!identity) {
      return null;
    }

    const execEnv = normalizeExecEnv(raw.exec_env);
    const rawContainerId = raw.current_container_id;
    // 宿主环境恒为 null：即便 payload 里带了脏值也不透出，避免前端拿宿主态去高亮容器行。
    const currentContainerId = execEnv === 'container' && rawContainerId != null
      ? String(rawContainerId)
      : null;
    const rawContainerName = typeof raw.container_name === 'string' ? raw.container_name.trim() : '';
    const containerName = execEnv === 'container' && rawContainerName ? rawContainerName : null;

    return {
      type: 'agent_container',
      ...identity,
      execEnv,
      currentContainerId,
      containerName,
    };
  }

  if (eventType === 'agent_context_usage') {
    // 扁平 payload：后端 publish 的是 team_id / agent_id / context_usage，
    // 没有 `gt_agent` 对象可用，所以不走 `readGtAgentIdentity`。
    const teamId = Number(raw.team_id ?? 0);
    const agentId = Number(raw.agent_id ?? 0);
    if (!Number.isFinite(teamId) || !Number.isFinite(agentId) || teamId <= 0 || agentId <= 0) {
      return null;
    }
    const contextUsage = normalizeContextUsage(raw.context_usage);
    if (!contextUsage) {
      return null;
    }

    return {
      type: 'agent_context_usage',
      teamId,
      agentId,
      contextUsage,
    };
  }

  if (eventType === 'agent_activity') {
    const activity = normalizeAgentActivity(raw.activity ?? raw.data);
    if (!activity) {
      return null;
    }

    return {
      type: 'agent_activity',
      agentId: activity.agent_id,
      activity,
    };
  }

  if (eventType === 'agent_memory_changed') {
    const teamId = Number(raw.team_id ?? 0);
    const agentId = Number(raw.agent_id ?? 0);
    if (!Number.isFinite(teamId) || !Number.isFinite(agentId) || teamId <= 0 || agentId <= 0) {
      return null;
    }

    const memoryId = Number(raw.memory_id ?? 0);
    return {
      type: 'agent_memory_changed',
      teamId,
      agentId,
      memoryId: Number.isFinite(memoryId) && memoryId > 0 ? memoryId : 0,
      action: String(raw.action ?? ''),
    };
  }

  if (eventType === 'room_status') {
    const gtRoom = raw.gt_room as RawRecord | undefined;
    const teamId = Number(gtRoom?.team_id ?? 0);
    const roomId = Number(gtRoom?.id ?? 0);
    const currentTurnAgentId = Number(raw.current_turn_agent_id ?? 0);
    if (!Number.isFinite(teamId) || !Number.isFinite(roomId) || teamId <= 0 || roomId <= 0) {
      return null;
    }

    return {
      type: 'room_status',
      teamId,
      roomId,
      state: String(raw.state ?? '').trim().toLowerCase(),
      needScheduler: Boolean(raw.need_scheduling),
      currentTurnAgentId: Number.isFinite(currentTurnAgentId) && currentTurnAgentId > 0
        ? currentTurnAgentId
        : null,
      agentReadIndex: normalizeAgentReadIndex(raw.agent_read_index),
    };
  }

  if (eventType === 'schedule_state') {
    const scheduleState = String(raw.schedule_state ?? '').trim().toLowerCase();
    if (scheduleState !== 'stopped' && scheduleState !== 'blocked' && scheduleState !== 'running') {
      return null;
    }
    return {
      type: 'schedule_state',
      scheduleState,
      notRunningReason: String(raw.not_running_reason ?? ''),
    };
  }

  if (eventType === 'room_added') {
    const gtRoom = raw.gt_room as RawRecord | undefined;
    const teamId = Number(raw.team_id ?? gtRoom?.team_id ?? 0);
    const roomId = Number(gtRoom?.id ?? 0);
    if (!Number.isFinite(teamId) || !Number.isFinite(roomId) || teamId <= 0 || roomId <= 0) {
      return null;
    }
    const roomType = String(gtRoom?.type ?? 'group').toLowerCase();
    const agentIds = Array.isArray(gtRoom?.agent_ids)
      ? (gtRoom.agent_ids as unknown[])
        .filter((id) => id !== null && id !== undefined)
        .map((id) => Number(id))
        .filter((id): id is number => Number.isFinite(id) && id !== -2)
      : [];
    const room: RoomState = {
      room_id: roomId,
      room_name: String(gtRoom?.name ?? ''),
      i18n: {},
      room_type: roomType === 'private' ? 'private' : 'group',
      state: 'idle',
      need_scheduling: false,
      agents: agentIds,
      tags: Array.isArray(gtRoom?.tags)
        ? (gtRoom.tags as unknown[]).filter((t): t is string => typeof t === 'string')
        : [],
      biz_id: typeof gtRoom?.biz_id === 'string' && (gtRoom.biz_id as string).trim()
        ? (gtRoom.biz_id as string)
        : null,
      current_turn_agent_id: null,
      agent_read_index: {},
      preview: '',
      unread: 0,
    };
    return { type: 'room_added', teamId, room };
  }

  if (eventType === 'team_reloaded') {
    const teamId = Number(raw.team_id ?? 0);
    if (!Number.isFinite(teamId) || teamId <= 0) {
      return null;
    }
    return { type: 'team_reloaded', teamId };
  }

  if (eventType === 'task_created' || eventType === 'task_changed') {
    const task = normalizeAgentTask(raw.task);
    if (!task) {
      return null;
    }

    return {
      type: eventType,
      teamId: task.team_id,
      task,
      oldStatus: typeof raw.old_status === 'string' ? raw.old_status : undefined,
    };
  }

  // 方案 B：事件级推送。业务事件在 wire 上叫 `task_event`——`event` 已被
  // wsController 占用为「消息类型」，两者必须错开（见设计文档 §2.3）。
  if (eventType === 'task_event_appended') {
    const task = normalizeAgentTask(raw.task);
    const event = normalizeAgentTaskEvent((raw.task_event ?? {}) as RawAgentTaskEvent);
    if (!task || !event) {
      return null;
    }

    return {
      type: 'task_event_appended',
      teamId: task.team_id,
      task,
      event,
    };
  }

  return null;
}
