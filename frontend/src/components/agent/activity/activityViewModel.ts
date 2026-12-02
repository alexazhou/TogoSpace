import type { AgentActivity, RoomState } from '../../../types';
import { displayName, stripAnsi } from '../../../utils';

/**
 * AgentActivityItem 的视图模型层（#213 抽出）。
 *
 * 这里只做「活动对象 → 展示字段」的纯映射：不依赖 Vue、不读组件 ref、不碰 DOM，
 * 因而可以脱离组件单独单测。所有 i18n 与房间名解析都由调用方注入：
 * - `t` 由组件传入（vue-i18n），本模块不 import i18n 实例，避免单测被 i18n 状态绑住；
 * - `resolveTaskRoomName` 由组件注入（组件才能读 runtimeStore），本模块不碰全局 store。
 */

export type Translate = (key: string, named?: Record<string, unknown>) => string;

export type ActivityViewInput = {
  activity: AgentActivity;
  t: Translate;
  /** 由 team_id + task_room_id 解析房间显示名，解析不到返回空串 */
  resolveTaskRoomName: (teamId: number, taskRoomId: number) => string;
};

export type ActivityView = {
  chatReplyContent: string;
  chatReplyIsLong: boolean;
  reasoningContent: string;
  durationText: string;
  executeBashDescription: string;
  displayToolName: string;
  executeBashCommand: string;
  executeBashResult: boolean;
  expandedContent: boolean;
  expandedMessage: boolean;
  expandedToolResult: boolean;
  execEnvBadge: string;
  execEnvBadgeTitle: string;
  taskRoomLabel: string;
  receivedMessages: Array<{ sender: string; content: string }>;
  /** 是否渲染「收到的消息」块：把父模板里最后一处视图分支判断收回视图模型 */
  showReceivedMessages: boolean;
  exitCode: string;
  inlineTitle: boolean;
  metadataToolName: string;
  model: string;
  /** 以下三个把模板里最后的「类型比较」收进视图模型（父组件视图分支比较归零） */
  showModelInLlmInfer: boolean;
  showModelOutsideLlmInfer: boolean;
  showMetadataToolName: boolean;
  taskTitle: string;
  /** read_image 成功结果的图片数据；非图片工具/无数据时为 null（模板据此渲染图片块） */
  image: ActivityImage | null;
  sendChatMsgContent: string;
  sendChatMsgError: string;
  sendChatMsgTruncated: boolean;
  sendMessagePrefix: string;
  retryHistoryText: string;
  retryErrorText: string;
  retryText: string;
  showRetryErrorMessage: boolean;
  startChatTarget: string;
  showErrorMessage: boolean;
  showSummary: boolean;
  showToolArguments: boolean;
  showToolName: boolean;
  startedAtText: string;
  stateSymbol: string;
  stderr: string;
  stdout: string;
  summary: string;
  summaryIsCode: boolean;
  summaryTitle: string;
  title: string;
  toolArguments: string;
  toolName: string;
  toolResult: string;
};

/**
 * read_image 活动的图片数据（#361）。
 *
 * 数据来源：后端 `AgentActivityMeta.to_dict()` 把整个工具结果原样写进活动
 * `metadata.tool_result`，`read_image` 的结果形如
 * `{mime_type, base64, format, width, height, size_bytes, file_path}`。
 * 实测（`dev_storage_root/data/data.db`，74 条 read_image 活动里 69 条带 base64）
 * base64 是**完整内联**数据，因此前端零后端改动即可显示。
 *
 * 刻意**不用 `file_path` 当图片源**：它多是 `/tmp/...` 或容器内路径，运行期
 * 大概率已不存在（本机读不到），base64 才是唯一可靠来源；路径只做文案。
 */
export type ActivityImage = {
  /** 可直接喂给 `<img src>` 的 data URL */
  src: string;
  mimeType: string;
  /** `png` / `jpeg` 之类，后端给的短格式名；缺失时为空串 */
  format: string;
  width: number | null;
  height: number | null;
  sizeBytes: number | null;
  filePath: string;
};

function readPositiveInt(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) && value > 0 ? Math.round(value) : null;
}

/**
 * 从活动记录里取图片数据，取不到返回 null（fail-closed）。
 *
 * 判据（任一不满足即 null，宁可退回文本态也不渲染半张图）：
 * ① 活动类型是 `tool_call` 且工具名是 `read_image`；
 * ② `metadata.tool_result` 是对象（不是数组）；
 * ③ `mime_type` 是非空 `image/*` 字符串；
 * ④ `base64` 是去空白后非空字符串。
 */
export function getActivityImage(activity: AgentActivity): ActivityImage | null {
  if (activity.activity_type !== 'tool_call') {
    return null;
  }
  if (computeToolName(activity) !== 'read_image') {
    return null;
  }
  const result = activity.metadata?.tool_result;
  if (!result || typeof result !== 'object' || Array.isArray(result)) {
    return null;
  }
  const record = result as Record<string, unknown>;
  const mimeType = readTrimmedString(record.mime_type);
  if (!mimeType.startsWith('image/')) {
    return null;
  }
  const rawBase64 = typeof record.base64 === 'string' ? record.base64.replace(/\s+/g, '') : '';
  if (!rawBase64) {
    return null;
  }
  return {
    src: `data:${mimeType};base64,${rawBase64}`,
    mimeType,
    format: readTrimmedString(record.format),
    width: readPositiveInt(record.width),
    height: readPositiveInt(record.height),
    sizeBytes: readPositiveInt(record.size_bytes),
    filePath: readTrimmedString(record.file_path),
  };
}

/** 图片下方那行说明：`171×1000 · png · 24.9 KB · old_edge.png`（缺哪项就省哪项）。 */
export function buildImageMetaText(image: ActivityImage): string {
  const parts: string[] = [];
  if (image.width !== null && image.height !== null) {
    parts.push(`${image.width}×${image.height}`);
  }
  const format = image.format || image.mimeType.replace(/^image\//, '');
  if (format) {
    parts.push(format);
  }
  if (image.sizeBytes !== null) {
    parts.push(image.sizeBytes >= 1024 * 1024
      ? `${(image.sizeBytes / (1024 * 1024)).toFixed(1)} MB`
      : `${Math.max(1, Math.round(image.sizeBytes / 1024))} KB`);
  }
  const fileName = image.filePath.split('/').filter(Boolean).pop() ?? '';
  if (fileName) {
    parts.push(fileName);
  }
  return parts.join(' · ');
}

export const TOOL_RESULT_PREVIEW_MAX_CHARS = 2000;

/**
 * 工具返回体里的**元信息键**：说的是"这次调用怎么样了"，不是"业务数据是什么"。
 *
 * 为什么需要这份名单：`resolveRawToolResult` 原先按 `[message, content, text]` 取第一个
 * 非空值，于是 `{message: "共 3 个任务", tasks: [...]}` 只显示那句 summary，**业务数据被
 * 悄悄吞掉**（卡片上看着"成功了但没内容"）。现在把 `message` 与业务数据分开：先显示
 * `message`，再把剩下的键当数据附在后面。
 *
 * 关键取舍：名单是**白名单式的元信息**，其余键一律当业务数据 ⇒ 后端新增字段时默认
 * **会被显示**（漏显示比多显示更难被发现）；反过来若写成"业务数据白名单"，新字段
 * 默认被吞，就回到原来的 bug。
 *
 * `is_error` / `truncated` / `result_type` / `is_new_created` / `dry_run` 都在这里：
 * 它们会影响"怎么读这个结果"，但重复显示在卡片上没有信息增量。
 *
 * **导出是为了机器可验**：验收侧 import 后直接断言键集，不用读代码或靠 DOM 比对
 * 反推；也就是说"哪些键算元信息"是**契约**，不是实现细节。
 */
export const META_KEYS = new Set<string>([
  'success',
  'error_code',
  'is_error',
  'message',
  'hint',
  'note',
  'example',
  'auto_filled_filters',
  'resolved_from_registry',
  'truncated',
  'result_type',
  'is_new_created',
  'dry_run',
]);
export const TOOL_ARGUMENTS_PREVIEW_MAX_CHARS = 500;

export function truncatePreview(value: string, maxChars: number, singleLine = false): string {
  if (value.length <= maxChars) {
    return value;
  }
  const head = value.slice(0, maxChars);
  return singleLine ? `${head}…` : `${head}\n…（已截断，共 ${value.length} 字符）`;
}

export function readTrimmedString(value: unknown): string {
  return typeof value === 'string' ? value.trim() : '';
}

export function safeTrimEnd(value: unknown): string {
  return typeof value === 'string' ? value.replace(/\s+$/, '') : '';
}

/**
 * 两段文本是否是「同一句话」（#445）：只按**展示口径**归一化后全等比较
 * （去 ANSI 控制码 + 去首尾空白），不做前缀/包含式模糊匹配。
 *
 * 之所以要专门的比较函数：`activity.error_message` 与 `metadata.tool_result.message`
 * 在失败路径上同源（后端 `_execution_result` 就是 `error_message = str(result["message"])`），
 * 但两者进前端后要各自过 `stripAnsi` / `trim`，直接用渲染后的复合串比较会永远不相等。
 */
export function sameDisplayText(left: unknown, right: unknown): boolean {
  const a = stripAnsi(safeTrimEnd(left)).trim();
  const b = stripAnsi(safeTrimEnd(right)).trim();
  return a.length > 0 && a === b;
}

export function formatActivityTime(value: string | null | undefined): string {
  if (!value) {
    return '';
  }
  return value.replace('T', ' ').slice(0, 19);
}

export function formatDuration(durationMs: number | null | undefined): string {
  if (durationMs == null || Number.isNaN(durationMs) || durationMs < 0) {
    return '0ms';
  }
  if (durationMs < 1000) {
    return `${durationMs}ms`;
  }
  return `${(durationMs / 1000).toFixed(durationMs >= 10_000 ? 0 : 1)}s`;
}

export function computeToolName(activity: AgentActivity): string {
  const metadataToolName = activity.metadata?.tool_name;
  if (typeof metadataToolName === 'string' && metadataToolName.trim()) {
    return metadataToolName.trim();
  }
  const detail = activity.detail.trim();
  return activity.activity_type === 'tool_call' ? detail : '';
}

export function computeRoomName(activity: AgentActivity): string {
  // send_chat_msg 的目标房间存放在 tool_arguments.room_name
  const toolArguments = activity.metadata?.tool_arguments;
  if (toolArguments && typeof toolArguments === 'object') {
    const argRoomName = (toolArguments as { room_name?: unknown }).room_name;
    if (typeof argRoomName === 'string' && argRoomName.trim()) {
      return argRoomName.trim();
    }
  }
  return '';
}

export function activityStatusSymbol(status: AgentActivity['status']): string {
  if (status === 'started') {
    return '●';
  }
  if (status === 'succeeded') {
    return '✓';
  }
  return '×';
}

export function shouldShowToolName(activity: AgentActivity, toolName: string): boolean {
  return activity.activity_type === 'tool_call'
    && toolName !== 'send_chat_msg'
    && toolName !== 'create_task'
    && toolName !== 'update_task'
    && toolName !== 'finish_action'
    && toolName !== 'start_chat'
    && toolName.length > 0;
}

export function displayToolName(t: Translate, toolName: string): string {
  if (!toolName) {
    return '';
  }
  const i18nKey = `agent.toolNames.${toolName}`;
  const translated = t(i18nKey);
  // 如果翻译后的内容包含 key 路径，说明没有定义翻译，回退到原始名称
  return translated !== i18nKey ? translated : toolName;
}

export function activityTitle(t: Translate, activity: AgentActivity, toolName: string): string {
  if (activity.activity_type === 'agent_state') {
    const detail = activity.detail.trim().toUpperCase();
    if (detail === 'ACTIVE') {
      return t('agent.activityType.startActivity');
    }
    if (detail === 'IDLE') {
      return t('agent.activityType.stopAction');
    }
  }

  if (activity.activity_type === 'tool_call') {
    if (toolName === 'send_chat_msg') {
      return t('agent.activityType.sendMessage');
    }
    if (toolName === 'create_task') {
      return t('agent.activityType.createTask');
    }
    if (toolName === 'update_task') {
      return t('agent.activityType.updateTask');
    }
    if (toolName === 'finish_action') {
      return t('agent.activityType.finishAction');
    }
    if (toolName === 'start_chat') {
      return t('agent.activityType.startChat');
    }
  }

  switch (activity.activity_type) {
    case 'agent_state':
      return t('agent.activityType.agentState');
    case 'llm_infer':
      return t('agent.activityType.llmInfer');
    case 'reasoning':
      return t('agent.activityType.reasoning');
    case 'chat_reply':
      return t('agent.activityType.chatReply');
    case 'tool_call':
      return t('agent.activityType.toolCall');
    case 'compact':
      return t('agent.activityType.compact');
    case 'message_received':
      return t('agent.activityType.messageReceived');
    case 'task_received':
      return t('agent.activityType.taskReceived');
    case 'unknown':
      return t('agent.activityType.unknown');
    default:
      return t('agent.activityType.unknown');
  }
}

export function getActivityTaskTitle(t: Translate, activity: AgentActivity, toolName: string): string {
  if (activity.activity_type === 'task_received') {
    return readTrimmedString(activity.detail);
  }

  if (toolName !== 'create_task' && toolName !== 'update_task') {
    return '';
  }

  // 优先从 tool_result 中取（后端通常会返回最新的 task 对象）
  const toolResult = activity.metadata?.tool_result;
  if (toolResult && typeof toolResult === 'object') {
    // 兼容两种格式：直接在 result 中，或在 result.task 中
    const title = readTrimmedString((toolResult as { title?: unknown }).title)
      || readTrimmedString((toolResult as { task?: { title?: unknown } }).task?.title);
    if (title) {
      return title;
    }
  }

  // 兜底：如果是 create_task，可以从参数里取
  if (toolName === 'create_task') {
    const toolArguments = activity.metadata?.tool_arguments;
    if (toolArguments && typeof toolArguments === 'object') {
      const title = readTrimmedString((toolArguments as { title?: unknown }).title);
      if (title) {
        return title;
      }
    }
  }

  return '';
}

export function getReceivedMessages(activity: AgentActivity): Array<{ sender: string; content: string }> {
  const messages = activity.metadata?.messages;
  if (!Array.isArray(messages)) {
    return [];
  }
  return messages.filter(
    (m): m is { sender: string; content: string } =>
      m != null && typeof m.sender === 'string' && typeof m.content === 'string',
  );
}

export function getActivityToolCommand(activity: AgentActivity): string {
  const command = activity.metadata?.command;
  return typeof command === 'string' ? command : '';
}

export function getExecuteBashDescription(activity: AgentActivity, toolName: string): string {
  if (activity.activity_type !== 'tool_call' || toolName !== 'execute_bash') {
    return '';
  }
  const toolArguments = activity.metadata?.tool_arguments;
  if (!toolArguments || typeof toolArguments !== 'object') {
    return '';
  }
  return readTrimmedString((toolArguments as { description?: unknown }).description);
}

export function getActivityToolArguments(t: Translate, activity: AgentActivity, toolName: string): string {
  const toolArguments = activity.metadata?.tool_arguments;
  if (toolArguments == null) {
    return '';
  }

  if (typeof toolArguments !== 'object' || toolArguments === null) {
    return t('agent.parseFailed');
  }

  if (toolName === 'execute_bash') {
    const command = readTrimmedString((toolArguments as { command?: unknown }).command);
    if (command) {
      return command;
    }
  }

  if (toolName === 'write_file' || toolName === 'read_file' || toolName === 'edit') {
    const filePath = readTrimmedString((toolArguments as { file_path?: unknown }).file_path);
    if (filePath) {
      return filePath;
    }
  }

  if (toolName === 'create_container') {
    const image = readTrimmedString((toolArguments as { image?: unknown }).image);
    return image || '';
  }

  if (toolName === 'enter_container') {
    return readTrimmedString((toolArguments as { container_id?: unknown }).container_id);
  }

  if (toolName === 'list_containers' || toolName === 'exit_to_host') {
    return '';
  }

  if (toolName === 'get_time') {
    return readTrimmedString((toolArguments as { timezone?: unknown }).timezone);
  }

  if (toolName === 'get_room_info') {
    return readTrimmedString((toolArguments as { room_name?: unknown }).room_name);
  }

  // 无参数工具不展示 `{}`，避免活动行出现无意义的参数胶囊。
  if (Object.keys(toolArguments as Record<string, unknown>).length === 0) {
    return '';
  }

  return JSON.stringify(toolArguments);
}

export function getSendMessageContent(t: Translate, activity: AgentActivity): string {
  const toolArguments = activity.metadata?.tool_arguments;
  if (toolArguments == null || typeof toolArguments !== 'object') {
    return toolArguments == null ? '' : t('agent.parseFailed');
  }

  const candidate = toolArguments as { msg?: unknown; content?: unknown; text?: unknown };
  const message = [candidate.msg, candidate.content, candidate.text]
    .map((item) => readTrimmedString(item))
    .find(Boolean);
  return message || t('agent.parseFailed');
}

export function getSendMessagePrefix(t: Translate, roomName: string): string {
  if (!roomName) {
    return '';
  }
  return t('agent.sendToRoomPrefix', { room: roomName });
}

export function getStartChatTarget(t: Translate, activity: AgentActivity, toolName: string): string {
  if (toolName !== 'start_chat') {
    return '';
  }
  const toolArguments = activity.metadata?.tool_arguments;
  if (!toolArguments || typeof toolArguments !== 'object') {
    return '';
  }
  const agentName = readTrimmedString((toolArguments as { agent_name?: unknown }).agent_name);
  return agentName ? t('agent.startChatTarget', { agent: agentName }) : '';
}

export function getTaskRoomLabel(
  t: Translate,
  activity: AgentActivity,
  toolName: string,
  resolveTaskRoomName: ActivityViewInput['resolveTaskRoomName'],
): string {
  if (
    activity.activity_type !== 'message_received'
    && !(activity.activity_type === 'tool_call' && toolName === 'finish_action')
  ) {
    return '';
  }
  const taskRoomId = activity.metadata?.task_room_id;
  if (typeof taskRoomId !== 'number') {
    return '';
  }
  const taskRoomName = resolveTaskRoomName(activity.team_id, taskRoomId);
  if (!taskRoomName) {
    return '';
  }
  return t('agent.finishActionRoomLabel', { room: taskRoomName });
}

export function getExecuteBashStdout(activity: AgentActivity): string {
  const toolResult = activity.metadata?.tool_result;
  if (!toolResult || typeof toolResult !== 'object') {
    return '';
  }
  return stripAnsi(safeTrimEnd((toolResult as { stdout?: unknown }).stdout));
}

export function getExecuteBashStderr(activity: AgentActivity): string {
  const toolResult = activity.metadata?.tool_result;
  if (!toolResult || typeof toolResult !== 'object') {
    return '';
  }
  return stripAnsi(safeTrimEnd((toolResult as { stderr?: unknown }).stderr));
}

export function getExecuteBashExitCode(activity: AgentActivity): string {
  const toolResult = activity.metadata?.tool_result;
  if (!toolResult || typeof toolResult !== 'object') {
    return '';
  }
  const exitCode = (toolResult as { exit_code?: unknown }).exit_code;
  return typeof exitCode === 'number' ? `return_code=${exitCode}` : '';
}

export function getActivityToolResult(t: Translate, activity: AgentActivity, toolName: string): string {
  return truncatePreview(resolveRawToolResult(t, activity, toolName), TOOL_RESULT_PREVIEW_MAX_CHARS);
}

function resolveRawToolResult(t: Translate, activity: AgentActivity, toolName: string): string {
  if (toolName === 'execute_bash') {
    return [getExecuteBashStdout(activity), getExecuteBashStderr(activity)].filter(Boolean).join('\n');
  }

  if (toolName === 'write_file') {
    const toolArguments = activity.metadata?.tool_arguments;
    if (toolArguments && typeof toolArguments === 'object') {
      const candidate = toolArguments as { content?: unknown; text?: unknown };
      const writeContent = [candidate.content, candidate.text]
        .map((item) => stripAnsi(safeTrimEnd(item)))
        .find(Boolean);
      if (writeContent) {
        return writeContent;
      }
    }
  }

  const toolResult = activity.metadata?.tool_result;
  if (toolResult == null) {
    return '';
  }
  if (toolResult && typeof toolResult === 'object' && !Array.isArray(toolResult)) {
    // read_image：图片由 ActivityImageResult 渲染，不再把 base64 当文本预览打出来
    // （否则卡片里是一屏被截断的 base64 JSON，看着像「没有图」）。仅有 base64 时省略，
    // 失败/非图片结果（无 base64）继续走下面的文本分支，错误信息不会丢。
    if (getActivityImage(activity) !== null) {
      return '';
    }
  }
  if (typeof toolResult === 'string') {
    return stripAnsi(toolResult.replace(/\s+$/, ''));
  }
  if (typeof toolResult === 'number' || typeof toolResult === 'boolean') {
    return String(toolResult);
  }
  if (typeof toolResult === 'object') {
    const candidate = toolResult as { message?: unknown; content?: unknown; text?: unknown };
    // ① 格式化正文优先：`text` / `content` 是"已经排好版的正文"
    //    （help、mcp list/call 文本模式、read_file），直接显示，不再套 JSON。
    // 两者都在时保持改动前的相对次序（content 先于 text），只把 message 让到后面。
    const bodyText = [candidate.content, candidate.text]
      .map((item) => stripAnsi(safeTrimEnd(item)))
      .find(Boolean);
    if (bodyText) {
      return bodyText;
    }
    // ② 纯 `message` 回执 vs `message` + 业务数据：后者不许被前者遮蔽。
    const messageText = stripAnsi(safeTrimEnd(candidate.message));
    if (messageText) {
      const record = toolResult as Record<string, unknown>;
      const dataEntries = Object.fromEntries(
        Object.entries(record).filter(([key]) => !META_KEYS.has(key)),
      );
      if (Object.keys(dataEntries).length === 0) {
        return messageText;
      }
      let dataText: string;
      try {
        dataText = JSON.stringify(dataEntries, null, 2);
      } catch {
        // 业务数据里有循环引用等无法序列化的值：退回只显示 message ——
        // 宁可少显示数据，也不要把整张卡片变成"解析失败"。
        return messageText;
      }
      // ③ #445：message 与本条活动的 `error_message` 同源时，这句话已经由
      //    模板里独立的错误行（`agent-activity-item__error`）渲染过一次，
      //    这里只留业务数据，否则同一句话在一张卡片里出现两遍。
      //    判据是「同源」，不是「长得像」：只做归一化后的全等比较，不模糊匹配。
      if (sameDisplayText(messageText, activity.error_message)) {
        return dataText;
      }
      return `${messageText}\n${dataText}`;
    }
    try {
      return JSON.stringify(toolResult, null, 2);
    } catch {
      return t('agent.parseFailed');
    }
  }
  return t('agent.parseFailed');
}

/**
 * 执行环境徽标文案（§8：容器状态直接展示 Docker 原值，不翻译）。
 *
 * 后端 `AgentActivityMeta.to_dict()` 会剔掉值为 None 的字段，所以宿主态下
 * `current_container_id` / `container_name` 的**键可能直接不存在**（不是 null），
 * 判断环境只能认 `metadata.exec_env` 本身，不能拿 `=== null` 猜。
 * 宿主态是默认环境，不渲染徽标；三键全缺失（老记录、Native driver 不带该字段）
 * 时同样返回空串 ⇒ 不渲染任何徽标。
 */
export function execEnvBadgeText(t: Translate, activity: AgentActivity): string {
  if (activity.metadata?.exec_env !== 'container') {
    return '';
  }
  const containerName = readTrimmedString(activity.metadata?.container_name);
  if (containerName) {
    return containerName;
  }
  const containerId = readTrimmedString(activity.metadata?.current_container_id);
  if (containerId) {
    // 后端正常回填 12 位短 ID；长度不合预期时截断成短 ID，避免撑爆 chip。
    return containerId.slice(0, 12);
  }
  // 环境已知是容器，但容器标识缺失：给环境名而不是空白胶囊。
  return t('agent.execEnv.container');
}

/** 徽标 hover 提示：容器态给完整容器 ID（徽标里是截断的短 ID）。 */
export function execEnvBadgeTitle(t: Translate, activity: AgentActivity): string {
  const containerName = readTrimmedString(activity.metadata?.container_name);
  const containerId = readTrimmedString(activity.metadata?.current_container_id);
  const identity = [containerName, containerId].filter(Boolean).join(' · ');
  return identity ? `${t('agent.execEnv.container')} · ${identity}` : t('agent.execEnv.container');
}

export function getActivityModel(activity: AgentActivity): string {
  const model = activity.metadata?.model;
  return typeof model === 'string' ? model : '';
}

export function getActivityRetryState(activity: AgentActivity): string {
  const retryState = activity.metadata?.request_state;
  return typeof retryState === 'string' ? retryState.trim().toUpperCase() : '';
}

export function getActivityRetryAttempt(activity: AgentActivity): number | null {
  const retryAttempt = activity.metadata?.retry_attempt;
  return typeof retryAttempt === 'number' ? retryAttempt : null;
}

export function getActivityRetryMaxAttempts(activity: AgentActivity): number | null {
  const retryMaxAttempts = activity.metadata?.retry_max_attempts;
  return typeof retryMaxAttempts === 'number' ? retryMaxAttempts : null;
}

export function getActivityRetryDelaySeconds(activity: AgentActivity): number | null {
  const retryDelaySeconds = activity.metadata?.retry_delay_seconds;
  return typeof retryDelaySeconds === 'number' && retryDelaySeconds > 0 ? retryDelaySeconds : null;
}

export function getActivityLastRetryError(activity: AgentActivity): string {
  if (activity.activity_type !== 'llm_infer') {
    return '';
  }
  return readTrimmedString(activity.metadata?.last_retry_error);
}

export function getActivityRetryText(t: Translate, activity: AgentActivity): string {
  if (activity.activity_type !== 'llm_infer') {
    return '';
  }
  const retryState = getActivityRetryState(activity);
  const attempt = getActivityRetryAttempt(activity);
  const maxAttempts = getActivityRetryMaxAttempts(activity);
  const delaySeconds = getActivityRetryDelaySeconds(activity);

  if (retryState === 'RETRY_SCHEDULED' && attempt !== null && maxAttempts !== null && delaySeconds !== null) {
    return t('agent.retryScheduled', { seconds: delaySeconds, attempt, max: maxAttempts });
  }
  if (retryState === 'RETRYING' && attempt !== null && maxAttempts !== null) {
    return t('agent.retryingProgress', { attempt, max: maxAttempts });
  }
  return '';
}

export function getActivityRetryHistoryText(t: Translate, activity: AgentActivity): string {
  if (activity.activity_type !== 'llm_infer') {
    return '';
  }
  const retryState = getActivityRetryState(activity);
  if (retryState) {
    return '';
  }
  const attempt = getActivityRetryAttempt(activity);
  if (attempt === null) {
    return '';
  }
  const retryCount = attempt - 1;
  if (retryCount <= 0) {
    return '';
  }
  if (activity.status === 'succeeded') {
    return t('agent.retrySucceededAfter', { count: retryCount });
  }
  if (activity.status === 'failed') {
    return t('agent.retryFailedAfter', { count: retryCount });
  }
  return t('agent.retryUsed', { count: retryCount });
}

export function getActivityToolName(activity: AgentActivity): string {
  const metadataToolName = activity.metadata?.tool_name;
  return typeof metadataToolName === 'string' ? metadataToolName : '';
}

export function activitySummary(
  t: Translate,
  activity: AgentActivity,
  summaryToolName: string,
  showToolName: boolean,
  toolArguments: string,
  toolCommand: string,
): string {
  if (activity.activity_type === 'tool_call') {
    if (summaryToolName === 'send_chat_msg' || summaryToolName === 'create_task' || summaryToolName === 'update_task') {
      return '';
    }
    if (summaryToolName === 'finish_action') {
      return '';
    }
    if (summaryToolName === 'execute_bash') {
      return getExecuteBashDescription(activity, summaryToolName);
    }
    if (showToolName && toolArguments) {
      return '';
    }
  }

  if (activity.activity_type === 'task_received') {
    return '';
  }

  if (activity.activity_type === 'chat_reply') {
    return '';
  }

  // 思考内容单独成块展示（默认三行），不再挤进单行摘要里当 `💭 ...` 截断。
  if (activity.activity_type === 'reasoning') {
    return '';
  }

  if ((activity.activity_type === 'llm_infer' || activity.activity_type === 'compact') && activity.status === 'failed') {
    return '';
  }

  if (toolCommand) {
    return toolCommand;
  }

  const detail = activity.detail.trim();
  if (activity.activity_type === 'agent_state' && (detail.toUpperCase() === 'ACTIVE' || detail.toUpperCase() === 'IDLE')) {
    return '';
  }
  if (detail && detail !== summaryToolName) {
    return detail;
  }

  return activity.error_message?.trim() ?? '';
}

/** 活动对象 → 模板直接用的一组展示字段。逐字段与拆分前的 computed 等价。 */
export function buildActivityView(input: ActivityViewInput): ActivityView {
  const { activity, t, resolveTaskRoomName } = input;
  const currentToolName = computeToolName(activity);
  const isFinishTurnActivity = activity.activity_type === 'tool_call' && currentToolName === 'finish_action';
  const currentTitle = activityTitle(t, activity, currentToolName);
  const currentToolCommand = getActivityToolCommand(activity);
  const currentToolArguments = truncatePreview(
    getActivityToolArguments(t, activity, currentToolName),
    TOOL_ARGUMENTS_PREVIEW_MAX_CHARS,
    true,
  );
  const currentModel = getActivityModel(activity);
  const currentMetadataToolName = getActivityToolName(activity);
  const currentDisplayToolName = displayToolName(t, currentToolName);
  const showToolName = shouldShowToolName(activity, currentToolName);
  const currentRoomName = computeRoomName(activity);
  const currentSendMessagePrefix = currentToolName === 'send_chat_msg'
    ? getSendMessagePrefix(t, currentRoomName)
    : '';
  const currentStartChatTarget = currentToolName === 'start_chat'
    ? getStartChatTarget(t, activity, currentToolName)
    : '';
  const currentTaskRoomLabel = getTaskRoomLabel(t, activity, currentToolName, resolveTaskRoomName);
  const executeBashResult = activity.activity_type === 'tool_call' && currentToolName === 'execute_bash';
  const currentExecuteBashDescription = executeBashResult
    ? getExecuteBashDescription(activity, currentToolName)
    : '';
  const hasExecuteBashDetails = executeBashResult
    && (Boolean(currentExecuteBashDescription) || Boolean(currentToolCommand));
  const currentStdout = executeBashResult
    ? truncatePreview(getExecuteBashStdout(activity), TOOL_RESULT_PREVIEW_MAX_CHARS)
    : '';
  const currentStderr = executeBashResult
    ? truncatePreview(getExecuteBashStderr(activity), TOOL_RESULT_PREVIEW_MAX_CHARS)
    : '';
  const currentExitCode = executeBashResult ? getExecuteBashExitCode(activity) : '';
  const currentImage = getActivityImage(activity);
  const currentToolResult = getActivityToolResult(t, activity, currentToolName);
  const currentErrorMessage = readTrimmedString(activity.error_message);
  const currentRetryText = getActivityRetryText(t, activity);
  const currentRetryHistoryText = getActivityRetryHistoryText(t, activity);
  const currentLastRetryError = getActivityLastRetryError(activity);
  const currentRetryErrorText = currentLastRetryError
    ? t('agent.retryError', { message: currentLastRetryError })
    : '';
  const expandedToolResult = activity.activity_type === 'tool_call'
    && currentToolName !== 'send_chat_msg'
    && (!isFinishTurnActivity || activity.status === 'failed')
    && Boolean(currentToolResult);
  const expandedMessage = activity.activity_type === 'tool_call' && currentToolName === 'send_chat_msg';
  const sendChatMsgContent = expandedMessage ? getSendMessageContent(t, activity) : '';
  const sendChatMsgTruncated = sendChatMsgContent.split('\n').length > 5 || sendChatMsgContent.length > 350;
  const sendChatMsgError = expandedMessage && activity.status === 'failed'
    ? (currentErrorMessage || currentToolResult)
    : '';
  const receivedMessages = getReceivedMessages(activity);
  const expandedContent = activity.activity_type === 'chat_reply' || expandedMessage || expandedToolResult
    || hasExecuteBashDetails
    || Boolean(currentImage)
    || (activity.activity_type === 'message_received' && receivedMessages.length > 0);
  const currentTaskTitle = getActivityTaskTitle(t, activity, currentToolName);
  const currentExecEnvBadge = execEnvBadgeText(t, activity);
  const currentExecEnvBadgeTitle = currentExecEnvBadge ? execEnvBadgeTitle(t, activity) : '';
  const currentSummary = activitySummary(
    t,
    activity,
    currentToolName,
    showToolName,
    currentToolArguments,
    currentToolCommand,
  );
  const inlineTitle = (
    !(
      Boolean(currentSummary)
      || showToolName
      || (activity.activity_type !== 'tool_call' && Boolean(currentMetadataToolName))
    ) || activity.activity_type === 'message_received' || activity.activity_type === 'compact'
  ) && !(activity.activity_type === 'reasoning' && activity.detail.trim());
  const chatReplyContent = activity.activity_type === 'chat_reply' ? activity.detail.trim() : '';
  const chatReplyIsLong = chatReplyContent.split('\n').length > 5 || chatReplyContent.length > 350;
  // 思考内容默认展示三行（超出可展开），因此不看「是否很长」——三行以外的部分
  // 一律由 CSS 裁掉，按钮只在确实有被裁内容时出现。
  const reasoningContent = activity.activity_type === 'reasoning' ? activity.detail.trim() : '';

  // #445 同一句 error_message 在一张卡片里只出现一次。三个可能的展示位置：
  //   ① 独立错误行（`__error`，红字，showErrorMessage）
  //   ② 摘要行回落（`activitySummary` 的兜底分支会 return error_message）
  //   ③ 工具结果块的 message 段（`resolveRawToolResult` 的复合串分支）
  // 位置 ① 保留（错误要有独立的视觉语义），② ③ 与 ① 同源时让位。
  // 判据用 `sameDisplayText`（归一化后全等），不做模糊匹配：宁可偶尔留一条冗余，
  // 也不要把「长得像但其实不同」的两段话吞掉一段。

  return {
    chatReplyContent,
    chatReplyIsLong,
    reasoningContent,
    durationText: formatDuration(activity.duration_ms),
    executeBashDescription: currentExecuteBashDescription,
    displayToolName: currentDisplayToolName,
    executeBashCommand: executeBashResult && currentToolCommand ? `$ ${currentToolCommand}` : '',
    executeBashResult,
    expandedContent,
    expandedMessage,
    expandedToolResult,
    execEnvBadge: currentExecEnvBadge,
    execEnvBadgeTitle: currentExecEnvBadgeTitle,
    taskRoomLabel: currentTaskRoomLabel,
    receivedMessages,
    showReceivedMessages: activity.activity_type === 'message_received' && receivedMessages.length > 0,
    exitCode: currentExitCode,
    inlineTitle,
    metadataToolName: currentMetadataToolName,
    model: currentModel,
    showModelInLlmInfer: activity.activity_type === 'llm_infer' && Boolean(currentModel),
    showModelOutsideLlmInfer: activity.activity_type !== 'llm_infer' && Boolean(currentModel),
    showMetadataToolName: activity.activity_type !== 'tool_call' && Boolean(currentMetadataToolName),
    taskTitle: currentTaskTitle,
    image: currentImage,
    sendChatMsgContent,
    sendChatMsgError,
    sendChatMsgTruncated,
    sendMessagePrefix: currentSendMessagePrefix,
    retryHistoryText: currentRetryHistoryText,
    retryErrorText: currentRetryErrorText,
    retryText: currentRetryText,
    showRetryErrorMessage: activity.status !== 'failed' && Boolean(currentRetryErrorText) && currentLastRetryError !== currentErrorMessage,
    startChatTarget: currentStartChatTarget,
    showErrorMessage: Boolean(currentErrorMessage) && currentErrorMessage !== currentToolResult && !expandedMessage,
    showSummary: Boolean(currentSummary) && !sameDisplayText(currentSummary, currentErrorMessage),
    showToolArguments: showToolName && Boolean(currentToolArguments) && !executeBashResult,
    showToolName,
    startedAtText: formatActivityTime(activity.started_at),
    stateSymbol: activityStatusSymbol(activity.status),
    stderr: currentStderr,
    stdout: currentStdout,
    summary: currentSummary,
    summaryIsCode: (executeBashResult && Boolean(currentExecuteBashDescription)) || (Boolean(currentToolCommand) && !executeBashResult),
    // bash 描述被压成单行（超出省略），展开态也保留 hover 看全文的机会。
    summaryTitle: expandedContent && !(executeBashResult && Boolean(currentExecuteBashDescription))
      ? ''
      : currentSummary,
    title: currentTitle,
    toolArguments: currentToolArguments,
    toolName: currentToolName,
    toolResult: currentToolResult,
  };
}

/** 房间名解析的默认实现依赖 runtimeStore；组件用它组装 resolveTaskRoomName。 */
export function resolveTaskRoomNameFromRooms(rooms: readonly RoomState[], taskRoomId: number): string {
  const room = rooms.find((item) => item.room_id === taskRoomId);
  if (!room) {
    return '';
  }
  return displayName({ name: room.room_name, i18n: room.i18n });
}
