<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { getAgentActivitiesPage } from '../../../api';
import type { AgentActivity } from '../../../types';
import {
  activityTitle,
  buildActivityView,
  computeToolName,
  displayToolName,
  formatActivityTime,
  formatDuration,
  getActivityToolArguments,
  getActivityToolCommand,
  resolveTaskRoomNameFromRooms,
  shouldShowToolName,
  type Translate,
} from '../../../components/agent/activity/activityViewModel';
import { getTeamRooms } from '../../../realtime/runtimeStore';
import SettingsSection from '../settings/SettingsSection.vue';
import { activityErrorText, activityStateLabelKey, agentCardTabLabelKey, hasMoreActivities } from './agentCardView';

/**
 * 手机端「运行活动」面板（#514）。
 *
 * 数据走 PC 同一个接口 `GET /agents/<id>/activities.json`（`getAgentActivitiesPage`，
 * `exclude=AGENT_STATE` 由 api 层固定），只读、不分页游标以外的参数。
 *
 * 与 PC 的差别只在呈现：PC 一条活动是一张可展开的大卡片，手机上一屏放不下，
 * 这里压成「状态符号 + 标题 + 工具名 + 时间/耗时」两行；失败时多一行错误摘要。
 * 标题复用 PC 的 `activityTitle()`，保证两端同一活动显示同一个名字，不各写一份映射。
 */
const props = defineProps<{ agentId: number }>();

const emit = defineEmits<{
  detailChange: [title: string];
}>();

const { t } = useI18n();

/** 与 PC `AgentActivityPanel` 的 ACTIVITY_PAGE_SIZE 同量级：一屏 20 条，翻页用 before_id。 */
const PAGE_SIZE = 20;

const activities = ref<AgentActivity[]>([]);
const loading = ref(false);
const loadingMore = ref(false);
const failed = ref(false);
const hasMore = ref(false);
const selectedActivity = ref<AgentActivity | null>(null);

function activityPreviewOf(activity: AgentActivity, view: ReturnType<typeof buildActivityView>): string {
  if (view.reasoningContent) {
    return view.reasoningContent;
  }
  if (view.sendChatMsgContent) {
    return view.sendChatMsgContent;
  }
  if (activity.activity_type === 'chat_reply' && activity.detail?.trim()) {
    return activity.detail.trim();
  }
  if (view.receivedMessages.length) {
    const first = view.receivedMessages[0];
    return first.sender ? `${first.sender}: ${first.content}` : first.content;
  }
  if (view.executeBashDescription) {
    return view.executeBashDescription;
  }
  const cmd = getActivityToolCommand(activity);
  if (cmd) {
    return cmd;
  }
  if (view.toolArguments) {
    return view.toolArguments;
  }
  if (view.model) {
    return view.model;
  }
  if (view.summary && view.summary !== titleOf(activity)) {
    return view.summary;
  }
  return '';
}

const activityRows = computed(() =>
  activities.value.map((activity) => {
    const view = buildActivityView({
      activity,
      t: t as unknown as Translate,
      resolveTaskRoomName: (teamId, taskRoomId) =>
        resolveTaskRoomNameFromRooms(getTeamRooms(teamId), taskRoomId),
    });
    return {
      activity,
      view,
      preview: activityPreviewOf(activity, view),
    };
  }),
);

const selectedView = computed(() => {
  if (!selectedActivity.value) {
    return null;
  }
  return buildActivityView({
    activity: selectedActivity.value,
    t: t as unknown as Translate,
    resolveTaskRoomName: (teamId, taskRoomId) =>
      resolveTaskRoomNameFromRooms(getTeamRooms(teamId), taskRoomId),
  });
});

const selectedFullArgs = computed(() => {
  if (!selectedActivity.value) {
    return '';
  }
  const toolName = computeToolName(selectedActivity.value);
  return getActivityToolArguments(t as unknown as Translate, selectedActivity.value, toolName);
});

const selectedToolCommand = computed(() =>
  selectedActivity.value ? getActivityToolCommand(selectedActivity.value) : '',
);

const selectedErrorText = computed(() =>
  selectedActivity.value ? activityErrorText(selectedActivity.value) : '',
);

const selectedChatText = computed(() => {
  if (!selectedActivity.value || !selectedView.value) {
    return '';
  }
  if (selectedView.value.sendChatMsgContent) {
    return selectedView.value.sendChatMsgContent;
  }
  if (selectedActivity.value.activity_type === 'chat_reply') {
    return selectedActivity.value.detail?.trim() || '';
  }
  return '';
});

const hasSpecializedContent = computed(() => {
  if (!selectedView.value) {
    return false;
  }
  return Boolean(
    selectedView.value.reasoningContent ||
      selectedToolCommand.value ||
      selectedView.value.executeBashDescription ||
      selectedFullArgs.value ||
      selectedView.value.stdout ||
      selectedView.value.stderr ||
      (selectedView.value.expandedToolResult && selectedView.value.toolResult) ||
      selectedChatText.value ||
      selectedView.value.receivedMessages.length,
  );
});

watch(selectedView, (view) => {
  emit('detailChange', view ? view.title || t('agent.activityDetail') : '');
});

function handleBack(): boolean {
  if (selectedActivity.value) {
    selectedActivity.value = null;
    return true;
  }
  return false;
}

defineExpose({ handleBack });

const canLoadMore = computed(() => hasMoreActivities(hasMore.value, activities.value.length));

function titleOf(activity: AgentActivity): string {
  return activityTitle(t, activity, computeToolName(activity));
}

function toolNameOf(activity: AgentActivity): string {
  const toolName = computeToolName(activity);
  if (!shouldShowToolName(activity, toolName)) {
    return '';
  }
  return displayToolName(t, toolName);
}

function timeOf(activity: AgentActivity): string {
  return formatActivityTime(activity.started_at ?? activity.created_at ?? null);
}

function durationOf(activity: AgentActivity): string {
  if (activity.duration_ms === null || activity.duration_ms === undefined) {
    return '';
  }
  return formatDuration(activity.duration_ms);
}

async function load(): Promise<void> {
  loading.value = true;
  failed.value = false;
  activities.value = [];
  hasMore.value = false;
  selectedActivity.value = null;
  try {
    const page = await getAgentActivitiesPage(props.agentId, { limit: PAGE_SIZE });
    activities.value = page.activities;
    hasMore.value = page.hasMore;
  } catch (error) {
    failed.value = true;
    console.error('[mobile][agent-card] activities load failed', error);
  } finally {
    loading.value = false;
  }
}

async function loadMore(): Promise<void> {
  const last = activities.value[activities.value.length - 1];
  if (!last || loadingMore.value) {
    return;
  }
  loadingMore.value = true;
  try {
    const page = await getAgentActivitiesPage(props.agentId, {
      limit: PAGE_SIZE,
      beforeId: last.id,
    });
    // 按 id 去重后再追加：翻页边界上后端可能重发同一条，重复渲染比少一条更难解释。
    const seen = new Set(activities.value.map((item) => item.id));
    activities.value = [...activities.value, ...page.activities.filter((item) => !seen.has(item.id))];
    hasMore.value = page.hasMore;
  } catch (error) {
    console.error('[mobile][agent-card] activities load more failed', error);
  } finally {
    loadingMore.value = false;
  }
}

onMounted(load);
watch(() => props.agentId, () => void load());
</script>

<template>
  <div class="mx-agent-panel">
    <p v-if="loading" class="mx-hint">{{ t('agent.loadingActivities') }}</p>
    <SettingsSection v-else-if="failed">
      <p class="mx-hint mx-hint--error">{{ t('agent.loadFailed') }}</p>
      <button type="button" class="mx-cell-action mx-cell-action--primary mx-agent-panel__retry" @click="load">
        {{ t('common.refresh') }}
      </button>
    </SettingsSection>
    <p v-else-if="activities.length === 0" class="mx-hint">{{ t('agent.noActivities') }}</p>

    <!-- 活动详情子页（点击列表行 › 推入） -->
    <template v-else-if="selectedActivity && selectedView">
      <SettingsSection :title="t('agent.activityDetail')">
        <div class="mx-kv-row">
          <span class="mx-kv-row__label">{{ t('agent.activityStatusLabel') }}</span>
          <span class="mx-kv-row__value mx-activity__state" :data-status="selectedActivity.status">
            {{ t(activityStateLabelKey(selectedActivity.status)) }}
          </span>
        </div>
        <div v-if="selectedView.startedAtText" class="mx-kv-row">
          <span class="mx-kv-row__label">{{ t('agent.activityTimeLabel') }}</span>
          <span class="mx-kv-row__value">{{ selectedView.startedAtText }}</span>
        </div>
        <div v-if="selectedView.durationText" class="mx-kv-row">
          <span class="mx-kv-row__label">{{ t('agent.activityDurationLabel') }}</span>
          <span class="mx-kv-row__value">{{ selectedView.durationText }}</span>
        </div>
        <div v-if="selectedView.showToolName && selectedView.displayToolName" class="mx-kv-row">
          <span class="mx-kv-row__label">{{ t('agent.activityToolLabel') }}</span>
          <span class="mx-kv-row__value">{{ selectedView.displayToolName }}</span>
        </div>
        <div v-if="selectedView.model" class="mx-kv-row">
          <span class="mx-kv-row__label">{{ t('agent.activityModelLabel') }}</span>
          <span class="mx-kv-row__value mx-act-mono">{{ selectedView.model }}</span>
        </div>
        <div v-if="selectedView.execEnvBadge" class="mx-kv-row">
          <span class="mx-kv-row__label">{{ t('agent.execEnv.label') }}</span>
          <span class="mx-kv-row__value">{{ selectedView.execEnvBadge }}</span>
        </div>
        <div v-if="selectedView.exitCode" class="mx-kv-row">
          <span class="mx-kv-row__label">Exit</span>
          <span class="mx-kv-row__value mx-act-mono">{{ selectedView.exitCode }}</span>
        </div>
      </SettingsSection>

      <SettingsSection
        v-if="selectedErrorText || selectedView.retryErrorText || selectedView.retryText"
        :title="t('agent.activityErrorLabel')"
      >
        <p v-if="selectedErrorText" class="mx-act-block mx-act-block--error">{{ selectedErrorText }}</p>
        <p v-if="selectedView.retryText" class="mx-act-block">{{ selectedView.retryText }}</p>
        <p v-if="selectedView.retryErrorText" class="mx-act-block mx-act-block--error">{{ selectedView.retryErrorText }}</p>
      </SettingsSection>

      <SettingsSection v-if="selectedView.reasoningContent" :title="t('agent.activityReasoningLabel')">
        <p class="mx-act-block">{{ selectedView.reasoningContent }}</p>
      </SettingsSection>

      <SettingsSection
        v-if="selectedView.executeBashDescription || selectedToolCommand || selectedFullArgs"
        :title="t('agent.activityCommandLabel')"
      >
        <p v-if="selectedView.executeBashDescription" class="mx-act-block">{{ selectedView.executeBashDescription }}</p>
        <pre v-if="selectedToolCommand" class="mx-act-pre">{{ selectedToolCommand }}</pre>
        <pre v-else-if="selectedFullArgs" class="mx-act-pre">{{ selectedFullArgs }}</pre>
      </SettingsSection>

      <SettingsSection v-if="selectedView.stdout || selectedView.stderr" :title="t('agent.activityOutputLabel')">
        <pre v-if="selectedView.stdout" class="mx-act-pre">{{ selectedView.stdout }}</pre>
        <pre v-if="selectedView.stderr" class="mx-act-pre mx-act-block--error">{{ selectedView.stderr }}</pre>
      </SettingsSection>

      <SettingsSection
        v-else-if="selectedView.expandedToolResult && selectedView.toolResult"
        :title="t('agent.activityResultLabel')"
      >
        <pre class="mx-act-pre">{{ selectedView.toolResult }}</pre>
      </SettingsSection>

      <SettingsSection
        v-if="selectedChatText"
        :title="selectedView.sendMessagePrefix || selectedView.title"
      >
        <p class="mx-act-block">{{ selectedChatText }}</p>
      </SettingsSection>

      <SettingsSection v-if="selectedView.receivedMessages.length" :title="selectedView.title">
        <div v-for="(msg, idx) in selectedView.receivedMessages" :key="idx" class="mx-act-msg">
          <p class="mx-act-msg__sender">{{ msg.sender }}</p>
          <p class="mx-act-msg__body">{{ msg.content }}</p>
        </div>
      </SettingsSection>

      <SettingsSection
        v-if="!hasSpecializedContent && selectedActivity.detail"
        :title="t('agent.activityDetailLabel')"
      >
        <p class="mx-act-block">{{ selectedActivity.detail }}</p>
      </SettingsSection>
    </template>

    <!-- 活动列表（iOS Disclosure Rows） -->
    <SettingsSection v-else :title="t(agentCardTabLabelKey('activities'))">
      <ul class="mx-agent-panel__list">
        <li
          v-for="row in activityRows"
          :key="row.activity.id"
          class="mx-activity"
          :data-status="row.activity.status"
          :data-type="row.activity.activity_type"
        >
          <button type="button" class="mx-menu-row mx-act-row" @click="selectedActivity = row.activity">
            <span class="mx-menu-row__main">
              <span class="mx-menu-row__label mx-activity__title">{{ row.view.title }}</span>
              <span v-if="toolNameOf(row.activity)" class="mx-menu-row__sub mx-activity__tool">{{ toolNameOf(row.activity) }}</span>
              <span v-if="row.preview" class="mx-menu-row__sub mx-act-preview">{{ row.preview }}</span>
              <span v-if="activityErrorText(row.activity)" class="mx-menu-row__sub mx-activity__error">
                {{ activityErrorText(row.activity) }}
              </span>
              <span class="mx-menu-row__sub mx-activity__meta">
                <time v-if="timeOf(row.activity)" :datetime="row.activity.started_at ?? undefined">{{ timeOf(row.activity) }}</time>
                <span v-if="durationOf(row.activity)" class="mx-activity__duration">{{ durationOf(row.activity) }}</span>
              </span>
            </span>
            <span class="mx-menu-row__right">
              <span class="mx-activity__state" :data-status="row.activity.status">
                {{ t(activityStateLabelKey(row.activity.status)) }}
              </span>
              <span class="mx-menu-row__chevron" aria-hidden="true">›</span>
            </span>
          </button>
        </li>
      </ul>

      <button
        v-if="canLoadMore"
        type="button"
        class="mx-cell-action mx-cell-action--primary mx-agent-panel__more"
        :disabled="loadingMore"
        @click="loadMore"
      >
        {{ loadingMore ? t('agent.loadingEarlierActivities') : t('agent.taskEventsLoadMore') }}
      </button>
    </SettingsSection>
  </div>
</template>

<style scoped>
.mx-agent-panel {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.mx-agent-panel__list {
  margin: 0;
  padding: 0;
  list-style: none;
}

.mx-activity {
  border-top: 1px solid var(--border-subtle);
}

.mx-activity:first-child {
  border-top: 0;
}

.mx-act-row {
  padding-right: 14px;
}

.mx-act-preview {
  color: var(--text-secondary);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  word-break: break-word;
}

.mx-act-mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 0.84rem;
}

.mx-act-block {
  margin: 0;
  padding: 12px 14px;
  font-size: 0.9rem;
  line-height: 1.55;
  color: var(--text-primary);
  white-space: pre-wrap;
  word-break: break-word;
  border-top: 1px solid var(--border-subtle);
}

.mx-act-block:first-child {
  border-top: 0;
}

.mx-act-block--error {
  color: var(--state-danger, var(--danger));
}

.mx-act-pre {
  margin: 0;
  padding: 12px 14px;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 0.82rem;
  line-height: 1.5;
  color: var(--text-secondary);
  white-space: pre-wrap;
  word-break: break-word;
  overflow-x: auto;
  border-top: 1px solid var(--border-subtle);
}

.mx-act-pre:first-child {
  border-top: 0;
}

.mx-act-msg {
  padding: 10px 14px;
  border-top: 1px solid var(--border-subtle);
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.mx-act-msg:first-child {
  border-top: 0;
}

.mx-act-msg__sender {
  margin: 0;
  font-size: 0.78rem;
  font-weight: 600;
  color: var(--text-secondary);
}

.mx-act-msg__body {
  margin: 0;
  font-size: 0.88rem;
  line-height: 1.5;
  color: var(--text-primary);
  white-space: pre-wrap;
  word-break: break-word;
}

.mx-activity__state {
  flex: 0 0 auto;
  font-size: 0.82rem;
  font-weight: 500;
  color: var(--text-secondary);
  white-space: nowrap;
}

.mx-activity__state[data-status='succeeded'] {
  color: var(--state-success, var(--good));
}

.mx-activity__state[data-status='failed'] {
  color: var(--state-danger, var(--danger));
}

.mx-activity__state[data-status='started'] {
  color: var(--state-info, var(--accent));
}

.mx-activity__main {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.mx-activity__title {
  margin: 0;
  font-size: 0.88rem;
  font-weight: 600;
  color: var(--text-primary);
  word-break: break-word;
}

.mx-activity__tool,
.mx-activity__meta {
  margin: 0;
  font-size: 0.72rem;
  color: var(--text-tertiary, var(--muted));
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  word-break: break-all;
}

.mx-activity__error {
  margin: 0;
  font-size: 0.72rem;
  color: var(--state-danger, var(--danger));
  word-break: break-word;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.mx-agent-panel__more,
.mx-agent-panel__retry {
  align-self: center;
  padding: 8px 14px;
  border-radius: 10px;
  border: 1px solid var(--panel-border, var(--border-subtle));
  background: transparent;
  color: var(--text-secondary);
  font-size: 0.8rem;
}
</style>
