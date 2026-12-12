<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { getAgentDetail, resumeAgent, stopAgent, superviseAgent } from '../../api';
import { connectionState, showGlobalSuccessToast } from '../../appUiState';
import { displayName, formatConnectionState } from '../../utils';
import { useAgentContextUsage, useAgentStatus } from '../../realtime/selectors';
import { seedAgentContextUsage } from '../../realtime/runtimeStore';
import AgentCardBase from './AgentCardBase.vue';
import AgentContextCapacityMeter from './AgentContextCapacityMeter.vue';
import AgentActivityDialogShell from './AgentActivityDialogShell.vue';
import AgentActivityPanel from './AgentActivityPanel.vue';
import AgentTaskPanel from './AgentTaskPanel.vue';
import AgentMemoryPanel from './AgentMemoryPanel.vue';
import AgentPropertiesPanel from './AgentPropertiesPanel.vue';
import AgentContainerPanel from './AgentContainerPanel.vue';
import ChatImagePreviewStrip from '../chat/ChatImagePreviewStrip.vue';
import {
  MAX_CHAT_IMAGE_SIZE_MB,
  useChatImageAttachments,
  type RejectedImage,
} from '../../composables/useChatImageAttachments';
import { pickClipboardImages, pickImageFiles } from '../../utils/imageInput';
import type { AgentDetail, AgentStatus } from '../../types';

const { t } = useI18n();

const props = defineProps<{
  open: boolean;
  agentId: number | null;
  agentName: string | null;
  /** 头像取图种子：使用 Agent 的稳定 name，避免 i18n display_name 导致同一 Agent 头像不一致。 */
  agentAvatarSeed?: string | null;
  agentStatus?: AgentStatus | null;
  roleTemplateName?: string | null;
}>();

const emit = defineEmits<{
  close: [];
  'navigate-to-chat': [agentId: number];
}>();

const agent = ref<AgentDetail | null>(null);
const loading = ref(false);
const errorMessage = ref('');
const resuming = ref(false);
const stopping = ref(false);
const activeTab = ref<'activities' | 'tasks' | 'memories' | 'properties' | 'container'>('activities');
const taskPanelCount = ref(0);
const memoryPanelCount = ref(0);
const superviseContent = ref('');
const supervising = ref(false);
const superviseError = ref('');
const superviseFocused = ref(false);
const superviseComposing = ref(false);
const superviseTextareaRef = ref<HTMLTextAreaElement | null>(null);
const isActivitiesFollowing = ref(true);
const activityPanelRef = ref<InstanceType<typeof AgentActivityPanel> | null>(null);

const runtimeStatus = useAgentStatus(() => props.agentId);
// 上下文用量：先由详情接口播种初值，之后只由 WS 事件推进（见 runtimeStore）。
const contextUsage = useAgentContextUsage(() => props.agentId);

const displayAgent = computed<AgentDetail | null>(() => {
  if (!agent.value || agent.value.id !== props.agentId) {
    return null;
  }
  return agent.value;
});

const currentStatus = computed<AgentStatus | null>(() => {
  if (runtimeStatus.value) {
    return runtimeStatus.value;
  }
  if (props.agentStatus) {
    return props.agentStatus;
  }
  return displayAgent.value?.status ?? null;
});

const statusLabel = computed(() => {
  if (!currentStatus.value) {
    return '';
  }
  if (currentStatus.value === 'active') return t('agent.status.active');
  if (currentStatus.value === 'failed') return t('agent.status.failed');
  if (currentStatus.value === 'closed') return t('agent.status.closed');
  return t('agent.status.idle');
});

const failureMessage = computed(() => {
  if (currentStatus.value !== 'failed') {
    return '';
  }
  return agent.value?.error_message?.trim() ?? '';
});

const failurePreview = computed(() => {
  const message = failureMessage.value;
  if (!message) {
    return '';
  }
  const preview = message.slice(0, 320).trimEnd();
  if (preview.length === message.length) {
    return preview;
  }
  return `${preview}...`;
});

const agentTemplateLabel = computed(() => {
  if (props.roleTemplateName?.trim()) {
    return props.roleTemplateName.trim();
  }
  if (!displayAgent.value) {
    return t('agent.noTemplate');
  }
  if (typeof displayAgent.value.role_template_id === 'number' && displayAgent.value.role_template_id > 0) {
    return t('agent.templateFallback', { id: displayAgent.value.role_template_id });
  }
  return t('agent.noTemplate');
});

const displayAgentName = computed(() => {
  if (displayAgent.value) {
    return displayName(displayAgent.value);
  }
  return props.agentName ?? 'Agent';
});

const avatarSeed = computed(() => (
  displayAgent.value?.name || props.agentAvatarSeed || displayAgentName.value
));

const displayEmployeeNumber = computed(() => String(displayAgent.value?.employee_number ?? ''));
const activityRealtimeState = computed(() => connectionState.value);
const activityBadgeLabel = computed(() =>
  activityRealtimeState.value === 'connected' ? t('agent.realtimeConnected') : formatConnectionState(activityRealtimeState.value),
);
const taskCountLabel = computed(() => t('agent.taskCount', { count: taskPanelCount.value }));
const memoryCountLabel = computed(() => t('agent.memoryCount', { count: memoryPanelCount.value }));

async function loadDetail(): Promise<void> {
  if (!props.open || props.agentId === null) {
    agent.value = null;
    errorMessage.value = '';
    loading.value = false;
    return;
  }

  loading.value = true;
  errorMessage.value = '';

  try {
    const detail = await getAgentDetail(props.agentId);
    agent.value = detail;
    // 首屏快照：接口给的 `context_usage` 是权威初值（可能为 null = 不知道）。
    seedAgentContextUsage(props.agentId, detail.context_usage);
  } catch (error) {
    errorMessage.value = t('agent.infoLoadFailed');
    console.error(error);
  } finally {
    loading.value = false;
  }
}

function handleAgentSaved(updated: AgentDetail): void {
  // modify_properties 只返回配置信息，容器与失败信息保留详情页已加载的值
  agent.value = agent.value
    ? { ...agent.value, ...updated, containers: agent.value.containers, error_message: agent.value.error_message }
    : updated;
}

async function handleResume(): Promise<void> {
  if (props.agentId === null || currentStatus.value !== 'failed' || resuming.value) {
    return;
  }

  resuming.value = true;

  try {
    await resumeAgent(props.agentId);
    showGlobalSuccessToast(t('agent.resumeSuccess'));
  } catch (error) {
    console.error(error);
  } finally {
    resuming.value = false;
  }
}

async function handleStop(): Promise<void> {
  if (props.agentId === null || currentStatus.value !== 'active' || stopping.value) {
    return;
  }

  stopping.value = true;

  try {
    await stopAgent(props.agentId);
    showGlobalSuccessToast(t('agent.stopSuccess'));
  } catch (error) {
    console.error(error);
  } finally {
    stopping.value = false;
  }
}

async function copyFailureMessage(): Promise<void> {
  if (!failureMessage.value) {
    return;
  }

  try {
    await navigator.clipboard.writeText(failureMessage.value);
    showGlobalSuccessToast(t('agent.copiedError'));
  } catch (error) {
    console.error(error);
  }
}

/**
 * #527：督导输入区与房间输入区共用同一份图片共享层。
 * 团队 ID 取 Agent 详情里的 `team_id`（上传必须落在该团队下）。
 */
const superviseImages = useChatImageAttachments();
onBeforeUnmount(() => {
  // #527：组件卸载时释放 blob 预览 URL，避免内存泄漏。
  superviseImages.dispose();
});
const superviseImageDropActive = ref(false);
const superviseFileInputRef = ref<HTMLInputElement | null>(null);

const superviseTeamId = computed(() => agent.value?.team_id ?? null);

function describeRejectedImage(rejected: RejectedImage[]): string {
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

const superviseImageNotice = computed(() => describeRejectedImage(superviseImages.rejected.value));

const canSendSupervise = computed(() => (
  !supervising.value
  && (superviseContent.value.trim().length > 0 || superviseImages.items.value.length > 0)
));

function handleSupervisePaste(event: ClipboardEvent): void {
  const files = pickClipboardImages(event.clipboardData);
  if (files.length === 0) {
    return;
  }
  superviseImages.addFiles(files);
  if ((event.clipboardData?.getData('text/plain') ?? '').length === 0) {
    event.preventDefault();
  }
}

function handleSuperviseDragOver(event: DragEvent): void {
  if (Array.from(event.dataTransfer?.types ?? []).includes('Files')) {
    event.preventDefault();
    superviseImageDropActive.value = true;
  }
}

function handleSuperviseDragLeave(): void {
  superviseImageDropActive.value = false;
}

function handleSuperviseDrop(event: DragEvent): void {
  const files = Array.from(event.dataTransfer?.files ?? []);
  if (files.length === 0) {
    return;
  }
  event.preventDefault();
  superviseImageDropActive.value = false;
  const images = pickImageFiles(files);
  if (images.length > 0) {
    superviseImages.addFiles(images);
  }
}

function openSuperviseImagePicker(): void {
  superviseFileInputRef.value?.click();
}

function handleSuperviseFileInput(event: Event): void {
  const input = event.target as HTMLInputElement;
  const files = Array.from(input.files ?? []);
  if (files.length > 0) {
    superviseImages.addFiles(files);
  }
  input.value = '';
}

function retrySuperviseImage(localId: string): void {
  const teamId = superviseTeamId.value;
  if (teamId === null) {
    return;
  }
  void superviseImages.retryUpload(teamId, localId);
}

async function sendSupervise(): Promise<void> {
  if (!props.agentId || !canSendSupervise.value) {
    return;
  }
  const hasImages = superviseImages.items.value.length > 0;
  const teamId = superviseTeamId.value;
  if (hasImages && teamId === null) {
    superviseError.value = t('chat.imageUploadFailed');
    return;
  }

  supervising.value = true;
  superviseError.value = '';
  try {
    let resourceIds: number[] = [];
    if (hasImages && teamId !== null) {
      // 上传失败：保留草稿与已选图片，已成功项有缓存，重试不重传。
      const uploaded = await superviseImages.uploadAll(teamId);
      if (uploaded.failed.length > 0) {
        superviseError.value = t('chat.imageUploadFailed');
        return;
      }
      resourceIds = uploaded.resourceIds;
    }

    const result = await superviseAgent(
      props.agentId,
      superviseContent.value.trim(),
      true,
      resourceIds,
    );
    superviseContent.value = '';
    superviseImages.clear();
    if (superviseTextareaRef.value) {
      superviseTextareaRef.value.style.height = '';
    }
    // 第一次督导时控制房是这次请求刚建出来的：把 room_id 交给面板，待读区立刻接上
    // （此时 teamRooms 里可能还没有它，靠 WS room_added 推送会晚一拍）。
    if (result && typeof result.room_id === 'number') {
      activityPanelRef.value?.notifyControlRoom(result.room_id);
    }
  } catch (error) {
    superviseError.value = error instanceof Error ? error.message : String(error);
  } finally {
    supervising.value = false;
  }
}

function autoGrowSupervise(): void {
  const el = superviseTextareaRef.value;
  if (!el) {
    return;
  }
  el.style.height = 'auto';
  el.style.height = `${el.scrollHeight}px`;
}

/** Enter 发送、Shift+Enter 换行（与聊天输入框一致）；输入法组词中的 Enter 不算发送。 */
function handleSuperviseEnter(e: KeyboardEvent): void {
  if (superviseComposing.value || e.isComposing || e.keyCode === 229) {
    return;
  }
  e.preventDefault();
  void sendSupervise();
}

watch(
  () => [props.open, props.agentId, props.agentName],
  () => {
    activeTab.value = 'activities';
    taskPanelCount.value = 0;
    loadDetail().catch(console.error);
  },
  { immediate: true },
);

watch(
  () => connectionState.value,
  (state, previousState) => {
    if (
      !props.open
      || props.agentId === null
      || state !== 'connected'
      || previousState === 'connected'
      || previousState === 'connecting'
    ) {
      return;
    }
    loadDetail().catch(console.error);
  },
);

watch(
  () => currentStatus.value,
  (status, previousStatus) => {
    if (
      props.open
      && props.agentId !== null
      && status === 'failed'
      && previousStatus !== 'failed'
    ) {
      loadDetail().catch(console.error);
    }
  },
);
</script>

<template>
    <AgentActivityDialogShell
    :open="open"
    :close-label="t('common.close')"
    :active-tab="activeTab"
    :panel-tabs-label="t('agent.panelTabs')"
    :activities-label="t('agent.activities')"
    :tasks-label="t('agent.tasks')"
    :memories-label="t('agent.memories')"
    :properties-label="t('agent.properties')"
    :container-label="t('agent.containerTab')"
    :activity-badge-label="activityBadgeLabel"
    :activity-realtime-state="activityRealtimeState"
    :task-count-label="taskCountLabel"
    :memory-count-label="memoryCountLabel"
    :error-message="errorMessage"
    :loading-message="t('agent.loadingInfo')"
    :show-loading="loading && !displayAgent && !agentName"
    :show-stage="Boolean(displayAgent || agentName)"
    :show-supervise="activeTab === 'activities'"
    @close="$emit('close')"
    @update:active-tab="activeTab = $event"
  >
    <template #left>
      <div class="agent-detail-stage__card-stack">
        <AgentCardBase
          :title="displayAgentName"
          :subtitle="agentTemplateLabel"
          :employee-number="displayEmployeeNumber"
          :avatar-name="displayAgentName"
          :avatar-seed="avatarSeed"
          variant="profile"
          readonly
        />
        <AgentContextCapacityMeter
          :usage="contextUsage"
          :status="currentStatus"
          :agent-id="props.agentId"
        />
        <div class="agent-action-row">
          <div class="agent-status-panel" :data-status="currentStatus ?? undefined">
            <span class="status-dot"></span>
            <span class="agent-status-panel__value">{{ statusLabel }}</span>
          </div>
          <button
            v-if="currentStatus === 'active' && props.agentId"
            type="button"
            class="agent-icon-button agent-icon-button--danger"
            :disabled="stopping"
            :title="stopping ? t('agent.stopping') : t('agent.stop')"
            :aria-label="stopping ? t('agent.stopping') : t('agent.stop')"
            @click="handleStop"
          >
            <svg viewBox="0 0 16 16" aria-hidden="true">
              <rect x="4.5" y="4.5" width="7" height="7" rx="1.5" fill="currentColor" stroke="none" />
            </svg>
          </button>
          <button
            v-if="currentStatus === 'failed' && props.agentId"
            type="button"
            class="agent-icon-button"
            :disabled="resuming"
            :title="resuming ? t('agent.resuming') : t('agent.resume')"
            :aria-label="resuming ? t('agent.resuming') : t('agent.resume')"
            @click="handleResume"
          >
            <svg viewBox="0 0 16 16" aria-hidden="true">
              <path d="M13 8a5 5 0 1 1-1.6-3.7" />
              <path d="M13 2.8V5.2h-2.4" />
            </svg>
          </button>
        </div>
        <button
          v-if="props.agentId"
          type="button"
          class="secondary-button agent-action-button"
          @click="emit('navigate-to-chat', props.agentId!)"
        >
          {{ t('agent.goToChat', '打开房间') }}
        </button>
        <div v-if="failureMessage" class="agent-error-panel">
          <p class="agent-error-message">{{ failurePreview }}</p>
          <button type="button" class="agent-error-panel__copy" @click="copyFailureMessage">
            {{ t('agent.copyAll') }}
          </button>
        </div>
      </div>
    </template>

    <template #panel>
      <AgentActivityPanel
        v-show="activeTab === 'activities'"
        ref="activityPanelRef"
        :open="open"
        :agent-id="agentId"
        :team-id="displayAgent?.team_id ?? null"
        @follow-change="isActivitiesFollowing = $event"
      />
      <AgentTaskPanel
        v-show="activeTab === 'tasks'"
        :open="open"
        :agent-id="agentId"
        :team-id="displayAgent?.team_id ?? null"
        @count-change="taskPanelCount = $event"
      />
      <AgentMemoryPanel
        v-show="activeTab === 'memories'"
        :open="open"
        :agent-id="agentId"
        @count-change="memoryPanelCount = $event"
      />
      <AgentPropertiesPanel
        v-show="activeTab === 'properties'"

        :agent-id="agentId"
        :initial-agent="displayAgent"
        :role-template-name="agentTemplateLabel"
        @saved="handleAgentSaved"
      />
      <AgentContainerPanel
        v-show="activeTab === 'container'"
        :initial-agent="displayAgent"
      />
    </template>

    <template #supervise>
      <section
        class="agent-supervise-section"
        :class="{
          'is-following': isActivitiesFollowing && activeTab === 'activities',
          'is-image-drag': superviseImageDropActive,
        }"
        @dragover="handleSuperviseDragOver"
        @dragleave="handleSuperviseDragLeave"
        @drop="handleSuperviseDrop"
      >
        <div class="agent-supervise-section__input-row">
          <div class="agent-supervise-section__editor" :class="{ 'is-focused': superviseFocused }">
            <!-- #527：待发送图片预览条，与房间输入区共用同一组件 -->
            <ChatImagePreviewStrip
              :items="superviseImages.items.value"
              @remove="superviseImages.remove"
              @retry="retrySuperviseImage"
            />
            <textarea
              ref="superviseTextareaRef"
              v-model="superviseContent"
              class="agent-supervise-section__textarea"
              :placeholder="t('agent.supervise.placeholder')"
              rows="1"
              :disabled="supervising"
              @focus="superviseFocused = true"
              @blur="superviseFocused = false"
              @input="autoGrowSupervise"
              @paste="handleSupervisePaste"
              @compositionstart="superviseComposing = true"
              @compositionend="superviseComposing = false"
              @keydown.enter.exact="handleSuperviseEnter"
            />
            <div class="agent-supervise-section__actions">
              <input
                ref="superviseFileInputRef"
                class="agent-supervise-section__file-input"
                type="file"
                accept="image/png,image/jpeg,image/webp,image/gif"
                multiple
                :disabled="supervising"
                @change="handleSuperviseFileInput"
              />
              <button
                type="button"
                class="agent-supervise-section__attach"
                :title="t('chat.imagePick')"
                :aria-label="t('chat.imagePick')"
                :disabled="supervising"
                @click="openSuperviseImagePicker"
              >
                {{ t('chat.imagePick') }}
              </button>
            </div>
          </div>
          <button
            type="button"
            class="agent-supervise-section__send"
            :disabled="!canSendSupervise"
            @click="sendSupervise"
          >
            {{ supervising ? t('agent.supervise.sending') : t('agent.supervise.send') }}
          </button>
        </div>
        <p v-if="superviseImageNotice" class="agent-supervise-section__image-notice">{{ superviseImageNotice }}</p>
        <p v-if="superviseError" class="agent-supervise-section__error">{{ superviseError }}</p>
      </section>
    </template>
  </AgentActivityDialogShell>
</template>

<style scoped>
.agent-detail-stage__card-stack {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 12px;
  justify-content: center;
  min-height: 100%;
  width: fit-content;
  max-width: 100%;
}

.agent-detail-stage__card-stack :deep(.entity-card) {
  cursor: default;
  margin: 0 auto;
  transform: scale(0.96);
  transform-origin: top center;
}

.agent-detail-stage__card-stack :deep(.entity-card:hover) {
  transform: scale(0.96);
}

/* 状态标记与操作图标同一行：状态在左，图标按钮紧跟其后。 */
.agent-action-row {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  min-height: 24px;
}

.agent-status-panel {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--muted);
  font-size: 0.82rem;
  line-height: 1;
}

.agent-status-panel__value {
  color: inherit;
  font-size: inherit;
  font-weight: 600;
  line-height: inherit;
}

.agent-status-panel[data-status='failed'],
.agent-status-panel[data-status='closed'] {
  color: var(--danger, #f85149);
}

.agent-action-button {
  width: 100%;
  min-width: 0;
  height: 28px;
  min-height: 28px;
  padding: 0 10px;
  font-size: 0.78rem;
  border-radius: 6px;
  margin-top: 0;
}

/* 停止 / 重试：只保留图标，避免大通栏按钮压过卡片本身。 */
.agent-icon-button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 16px;
  height: 16px;
  padding: 0;
  border: 1px solid var(--border-default);
  border-radius: 4px;
  background: transparent;
  color: var(--muted);
  cursor: pointer;
  transition:
    color 0.18s ease,
    border-color 0.18s ease,
    background 0.18s ease;
}

.agent-icon-button svg {
  width: 8px;
  height: 8px;
  fill: none;
  stroke: currentColor;
  stroke-width: 1.6;
  stroke-linecap: round;
  stroke-linejoin: round;
}

.agent-icon-button:hover:not(:disabled) {
  color: var(--text-strong);
  border-color: var(--interactive-focus-border);
}

.agent-icon-button:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.agent-icon-button--danger {
  color: #e5484d;
  border-color: color-mix(in srgb, #e5484d 55%, transparent);
}

.agent-icon-button--danger:hover:not(:disabled) {
  color: #e5484d;
  border-color: #e5484d;
  background: color-mix(in srgb, #e5484d 14%, transparent);
}

.agent-error-panel {
  width: min(260px, 100%);
  margin: 0;
  padding: 10px 12px;
  border-radius: 14px;
  border: 1px solid color-mix(in srgb, var(--danger, #f85149) 18%, var(--panel-border) 82%);
  background: color-mix(in srgb, var(--danger, #f85149) 5%, var(--panel-bg) 95%);
}

.agent-error-message {
  margin: 0;
  max-height: 132px;
  overflow: hidden;
  color: color-mix(in srgb, var(--danger, #f85149) 88%, var(--text) 12%);
  font-size: 0.72rem;
  line-height: 1.4;
  text-align: left;
  white-space: pre-wrap;
  word-break: break-word;
  display: -webkit-box;
  -webkit-line-clamp: 8;
  -webkit-box-orient: vertical;
}

.agent-error-panel__copy {
  margin-top: 6px;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--accent);
  font-size: 0.7rem;
  line-height: 1;
  cursor: pointer;
}

.status-dot {
  width: 7px;
  height: 7px;
  border-radius: 999px;
  background: var(--status-dot-idle);
}

.agent-status-panel[data-status='active'] .status-dot {
  background: var(--state-success);
  box-shadow: none;
  animation: status-dot-blink 2s steps(1, end) infinite;
}

@keyframes status-dot-blink {
  0%,
  49% {
    opacity: 1;
  }
  50%,
  100% {
    opacity: 0;
  }
}

.agent-status-panel[data-status='failed'] .status-dot,
.agent-status-panel[data-status='closed'] .status-dot {
  background: var(--danger, #f85149);
  box-shadow: none;
}

.agent-supervise-section {
  position: relative;
  margin-top: 0;
  padding: 4px 0 0;
  flex-shrink: 0;
  background: transparent;
  border: 0;
  border-radius: 0;
  box-shadow: none;
}

.agent-supervise-section::after {
  content: '';
  position: absolute;
  top: -2px;
  left: 0;
  right: 0;
  height: 1px;
  background: var(--agent-divider-emphasis, color-mix(in srgb, var(--panel-border) 94%, var(--border-subtle) 6%));
  box-shadow: 0 1px 0 color-mix(in srgb, var(--agent-divider-emphasis, var(--panel-border)) 24%, transparent);
  pointer-events: none;
  transition: background 0.2s ease, box-shadow 0.2s ease;
}

.agent-supervise-section.is-following::after {
  background: var(--accent);
  box-shadow: 0 1px 0 color-mix(in srgb, var(--accent) 30%, transparent);
}

.agent-supervise-section__input-row {
  display: flex;
  align-items: flex-end;
  gap: 8px;
}

.agent-supervise-section__editor {
  flex: 1;
  min-width: 0;
  position: relative;
  background: var(--surface-input);
  border: 1px solid color-mix(in srgb, var(--border-subtle) 78%, var(--border-default) 22%);
  border-radius: 8px;
  overflow: hidden;
  transition:
    border-color 160ms ease,
    box-shadow 160ms ease;
}

.agent-supervise-section__editor.is-focused {
  border-color: var(--input-focus-border);
  box-shadow: 0 0 0 2px var(--input-focus-ring);
}

.agent-supervise-section__textarea {
  display: block;
  width: 100%;
  resize: none;
  border: none;
  border-radius: 0;
  /* 右侧留出选图按钮的宽度，正文不会压到按钮下面 */
  padding: 7px 62px 7px 10px;
  font-size: 0.8rem;
  font-family: inherit;
  background: transparent;
  color: var(--text-primary);
  line-height: 1.4;
  min-height: 30px;
  max-height: 160px;
  overflow-y: auto;
  outline: none;
}

.agent-supervise-section.is-image-drag .agent-supervise-section__editor {
  outline: 1px dashed var(--accent);
  outline-offset: -1px;
}

/* 选图按钮放在输入框内部右侧、垂直居中（不占行、不贴底）；textarea 右侧留出它的位置 */
.agent-supervise-section__actions {
  position: absolute;
  right: 6px;
  top: 50%;
  transform: translateY(-50%);
  display: flex;
  align-items: center;
  gap: 6px;
}

.agent-supervise-section__file-input {
  display: none;
}

.agent-supervise-section__attach {
  padding: 1px 6px;
  border: 1px solid var(--border-subtle);
  border-radius: 4px;
  background: transparent;
  color: var(--text-secondary);
  font-size: 0.72rem;
  font-family: inherit;
  cursor: pointer;
}

.agent-supervise-section__attach:hover:not(:disabled) {
  color: var(--text-primary);
  border-color: var(--accent);
}

.agent-supervise-section__attach:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.agent-supervise-section__image-notice {
  margin: 4px 4px 0;
  font-size: 0.72rem;
  color: var(--warning, #c98a2b);
}

.agent-supervise-section__textarea::placeholder {
  color: var(--text-secondary);
}

.agent-supervise-section__textarea:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.agent-supervise-section__send {
  flex-shrink: 0;
  border: 0;
  border-radius: 6px;
  padding: 5px 10px;
  background: var(--interactive-selected);
  color: var(--text-primary);
  font-weight: 700;
  cursor: pointer;
  font-size: 0.74rem;
  white-space: nowrap;
  transition: opacity 0.15s;
}

.agent-supervise-section__send:disabled {
  cursor: not-allowed;
  opacity: 0.4;
}

.agent-supervise-section__error {
  margin: 5px 4px 0;
  font-size: 0.75rem;
  color: var(--color-error, #ef4444);
}

@media (max-width: 720px) {
  .agent-detail-stage__card-stack {
    width: 100%;
  }
}
</style>
