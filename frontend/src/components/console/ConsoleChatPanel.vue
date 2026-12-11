<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useTemplateRef, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { escalateMessageToImmediate, postRoomMessage } from '../../api';
import { useConsoleMessageScroll } from '../../composables/useConsoleMessageScroll';
import {
  MAX_CHAT_IMAGE_SIZE_MB,
  useChatImageAttachments,
  type RejectedImage,
} from '../../composables/useChatImageAttachments';
import { displayName, findDepartmentPath, findDepartmentPathByDept } from '../../utils';
import ChatPanel from '../chat/ChatPanel.vue';
import RoomSettingsDialog from './RoomSettingsDialog.vue';
import type {
  AgentInfo,
  DeptTreeNode,
  MessageInfo,
  RoleTemplateSummary,
  RoomMemberProfile,
  RoomState,
} from '../../types';

const props = defineProps<{
  currentRoom: RoomState | null;
  agents: AgentInfo[];
  deptTree: DeptTreeNode | null;
  roleTemplates: RoleTemplateSummary[];
  messages: MessageInfo[];
  hasMoreHistory: boolean;
  loadingOlderMessages: boolean;
  errorMessage: string;
  reloadingMessages: boolean;
  teamEnabled: boolean;
  /** #527：当前团队 ID（图片上传与内容拉取都要它）。 */
  teamId?: number | null;
}>();

const emit = defineEmits<{
  updateError: [value: string];
  clickWorkingAgent: [agentId: number];
  clickAgent: [agentId: number];
  loadOlderMessages: [];
  roomUpdated: [];
}>();

const messageViewport = useTemplateRef('messageViewport');
const draft = defineModel<string>('draft', { default: '' });
const escalatingMessageIds = ref<number[]>([]);

const {
  shouldFollowMessages,
  bindMessageScrollListener,
  scrollMessagesToBottom,
  cleanupMessageScroll,
} = useConsoleMessageScroll(messageViewport);
const { t } = useI18n();
const OPERATOR_MEMBER_ID = -1;
const roomSettingsOpen = ref(false);

const canOperatorCompose = computed(() => (
  Boolean(props.currentRoom && props.currentRoom.agents.includes(OPERATOR_MEMBER_ID))
));

const composerNotice = computed(() => {
  if (!props.teamEnabled) {
    return t('chat.teamDisabled');
  }
  if (!props.currentRoom || canOperatorCompose.value) {
    return '';
  }
  return t('chat.observeMode');
});

function isDeptRoom(room: RoomState | null): boolean {
  return Boolean(room && Array.isArray(room.tags) && room.tags.includes('DEPT'));
}

function parseDeptIdFromBizId(bizId: string | null | undefined): number | null {
  const matched = String(bizId ?? '').match(/^DEPT:(\d+)$/);
  if (!matched) {
    return null;
  }

  const deptId = Number(matched[1]);
  return Number.isFinite(deptId) ? deptId : null;
}

function findDeptNodeById(tree: DeptTreeNode | null, deptId: number): DeptTreeNode | null {
  if (!tree) {
    return null;
  }
  if (tree.id === deptId) {
    return tree;
  }
  for (const child of tree.children) {
    const matched = findDeptNodeById(child, deptId);
    if (matched) {
      return matched;
    }
  }
  return null;
}

function findDeptNodeByName(tree: DeptTreeNode | null, deptName: string): DeptTreeNode | null {
  if (!tree) {
    return null;
  }
  if (tree.name === deptName) {
    return tree;
  }
  for (const child of tree.children) {
    const matched = findDeptNodeByName(child, deptName);
    if (matched) {
      return matched;
    }
  }
  return null;
}

const currentDeptLeaderId = computed<number | null>(() => {
  const room = props.currentRoom;
  if (!room || !isDeptRoom(room)) {
    return null;
  }

  const deptId = parseDeptIdFromBizId(room.biz_id);
  const deptNode = deptId !== null
    ? findDeptNodeById(props.deptTree, deptId)
    : findDeptNodeByName(props.deptTree, room.room_name);
  if (!deptNode || typeof deptNode.manager_id !== 'number') {
    return null;
  }
  return deptNode.manager_id;
});

const memberProfiles = computed<RoomMemberProfile[]>(() => {
  if (!props.currentRoom) {
    return [];
  }

  const agentMap = new Map(props.agents.map((agent) => [agent.id, agent]));
  const templateMap = new Map(props.roleTemplates.map((template) => [template.id, displayName(template)]));
  const memberAgents: AgentInfo[] = [];

  for (const agentId of props.currentRoom.agents) {
    const agent = agentMap.get(agentId);
    if (agent) {
      memberAgents.push(agent);
    }
  }

  return memberAgents.map((agent) => {
    const templateName = agent.role_template_id ? (templateMap.get(agent.role_template_id) ?? null) : null;
    return {
      id: agent.id as number,
      name: agent.name,
      i18n: agent.i18n,
      employee_number: typeof agent.employee_number === 'number' ? agent.employee_number : null,
      role_template_name: templateName,
      is_leader: agent.id === currentDeptLeaderId.value,
    };
  });
});

const controlAgentMeta = computed(() => {
  const room = props.currentRoom;
  if (!room) {
    return null;
  }

  if (isDeptRoom(room)) {
    const deptId = parseDeptIdFromBizId(room.biz_id);
    const departmentPath = findDepartmentPathByDept(props.deptTree, deptId, room.room_name)?.join(' / ') ?? null;
    return {
      roleName: t('room.deptGroup'),
      departmentPath,
    };
  }

  if (room.room_type !== 'private' || !room.agents.includes(OPERATOR_MEMBER_ID)) {
    return null;
  }

  const aiMembers = memberProfiles.value.filter((member) => member.id > 0);
  if (aiMembers.length !== 1) {
    return null;
  }

  const target = aiMembers[0];
  const departmentPath = findDepartmentPath(props.deptTree, target.id)?.join(' / ') ?? null;
  const roleName = target.role_template_name ?? null;
  if (!departmentPath && !roleName) {
    return null;
  }
  return {
    departmentPath,
    roleName,
  };
});

/**
 * #527：待发送图片状态。放在「真正发消息的那一层」——
 * 上传、重试、失败保留草稿都在这里，输入区只是渲染。
 */
const imageAttachments = useChatImageAttachments();
const imageDropUnsupportedNotice = ref('');

const canSendMessage = computed(() => (
  canOperatorCompose.value && imageAttachments.canSend(draft.value)
));

/** 把「被拒原因」翻成一句可读提示（产品 §3.2.2：选择/粘贴当下即提示）。 */
function describeRejected(rejected: RejectedImage[]): string {
  if (rejected.length === 0) {
    return '';
  }
  const first = rejected[0];
  const more = rejected.length > 1 ? `（+${rejected.length - 1}）` : '';
  switch (first.reason) {
    case 'unsupported-type':
      return `${t('chat.imageRejectedUnsupported', { name: first.fileName })}${more}`;
    case 'empty':
      return `${t('chat.imageRejectedEmpty', { name: first.fileName })}${more}`;
    case 'too-large':
      return `${t('chat.imageRejectedTooLarge', {
        name: first.fileName,
        limit: `${MAX_CHAT_IMAGE_SIZE_MB} MB`,
        detail: first.detail,
      })}${more}`;
    case 'too-many':
      return t('chat.imageRejectedTooMany', { count: Number(first.detail) || 4 });
    default:
      return '';
  }
}

const imageNotice = computed(() => {
  if (imageDropUnsupportedNotice.value) {
    return imageDropUnsupportedNotice.value;
  }
  return describeRejected(imageAttachments.rejected.value);
});

function handleAddImages(files: File[]): void {
  imageDropUnsupportedNotice.value = '';
  imageAttachments.addFiles(files);
}

function handleRemoveImage(localId: string): void {
  imageAttachments.remove(localId);
}

function handleRetryImage(localId: string): void {
  const teamId = props.teamId;
  if (teamId === null || teamId === undefined) {
    return;
  }
  void imageAttachments.retryUpload(teamId, localId);
}

function handleImageDropUnsupported(): void {
  imageDropUnsupportedNotice.value = t('chat.imageDropUnsupported');
}

async function handleSubmit(): Promise<void> {
  const content = draft.value.trim();
  const room = props.currentRoom;
  const teamId = props.teamId;
  if (!room || !canOperatorCompose.value) {
    return;
  }
  const hasImages = imageAttachments.items.value.length > 0;
  if (!content && !hasImages) {
    return;
  }

  emit('updateError', '');
  imageDropUnsupportedNotice.value = '';

  let resourceIds: number[] = [];
  if (hasImages) {
    if (teamId === null || teamId === undefined) {
      emit('updateError', t('chat.sendFailed'));
      return;
    }
    // 先上传（已成功的项有缓存，重试不会重传），失败则**保留草稿与已选图片**。
    const result = await imageAttachments.uploadAll(teamId);
    if (result.failed.length > 0) {
      emit('updateError', t('chat.imageUploadFailed'));
      return;
    }
    resourceIds = result.resourceIds;
  }

  try {
    await postRoomMessage(room.room_id, content, false, resourceIds);
    draft.value = '';
    imageAttachments.clear();
  } catch (error) {
    // 发消息失败：草稿与图片都留着，用户可直接重试（已上传的图有缓存，不会重复上传）。
    emit('updateError', '消息发送失败。');
    console.error(error);
  }
}

async function handleEscalateMessage(messageId: number): Promise<void> {
  if (!props.currentRoom || escalatingMessageIds.value.includes(messageId)) {
    return;
  }

  emit('updateError', '');
  escalatingMessageIds.value = [...escalatingMessageIds.value, messageId];

  try {
    await escalateMessageToImmediate(props.currentRoom.room_id, messageId);
  } catch (error) {
    emit('updateError', t('chat.escalateFailed'));
    console.error(error);
  } finally {
    escalatingMessageIds.value = escalatingMessageIds.value.filter((id) => id !== messageId);
  }
}

function openRoomSettings(): void {
  if (!props.currentRoom) {
    return;
  }
  roomSettingsOpen.value = true;
}

function closeRoomSettings(): void {
  roomSettingsOpen.value = false;
}

function handleRoomUpdated(): void {
  emit('roomUpdated');
}

watch(
  () => props.currentRoom?.room_id ?? null,
  async () => {
    await nextTick();
    bindMessageScrollListener();
    await scrollMessagesToBottom();
  },
);

watch(
  () => props.messages.length,
  async () => {
    await nextTick();
    bindMessageScrollListener();
    if (!shouldFollowMessages.value) {
      return;
    }
    await scrollMessagesToBottom();
  },
);

onMounted(() => {
  bindMessageScrollListener();
});

onBeforeUnmount(() => {
  cleanupMessageScroll();
});
</script>

<template>
  <div ref="messageViewport" class="console-chat-panel">
    <ChatPanel
      :current-room="currentRoom"
      :member-profiles="memberProfiles"
      :control-agent-meta="controlAgentMeta"
      :messages="messages"
      :has-more-history="hasMoreHistory"
      :loading-older-messages="loadingOlderMessages"
      :error-message="errorMessage"
      :reloading-messages="reloadingMessages"
      :draft="draft"
      :composer-notice="composerNotice"
      :team-id="props.teamId ?? null"
      :image-attachments="imageAttachments.items.value"
      :can-send="canSendMessage"
      :image-notice="imageNotice"
      :escalating-message-ids="escalatingMessageIds"
      @update-draft="draft = $event"
      @submit="handleSubmit"
      @click-agent="emit('clickAgent', $event)"
      @click-working-agent="emit('clickWorkingAgent', $event)"
      @load-older-messages="emit('loadOlderMessages')"
      @escalate-message="handleEscalateMessage"
      @open-room-settings="openRoomSettings"
      @add-images="handleAddImages"
      @remove-image="handleRemoveImage"
      @retry-image="handleRetryImage"
      @image-drop-unsupported="handleImageDropUnsupported"
    />
    <RoomSettingsDialog
      :open="roomSettingsOpen"
      :room="currentRoom"
      @close="closeRoomSettings"
      @updated="handleRoomUpdated"
    />
  </div>
</template>

<style scoped>
.console-chat-panel {
  flex: 1 1 auto;
  min-height: 0;
  min-width: 0;
  height: 100%;
  width: 100%;
  display: flex;
}

.console-chat-panel > * {
  flex: 1 1 auto;
  min-height: 0;
  min-width: 0;
  height: 100%;
  width: 100%;
}
</style>
