<script setup lang="ts">
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import MarkdownContent from '../../../components/ui/MarkdownContent.vue';
import AgentTaskWorkflowGraph from '../../../components/agent/AgentTaskWorkflowGraph.vue';
import SettingsSection from '../settings/SettingsSection.vue';
import type { AgentTask, AgentTaskDependencySummary } from '../../../types';
import { formatBackendDateTime } from '../../../utils';
import { resolveAgentName, taskOwnerName, taskReviewerName } from './taskView';

/**
 * 任务详情面板（#502）。
 *
 * 数据来源优先详情接口（`getTaskDetail`），未到达前用列表快照垫着，绝不出现空白屏；
 * 详情失败时保留快照并给一行提示（与 PC `AgentTaskDetailModal` 同一句 `agent.taskDetailLoadFailed`）。
 *
 * 只读：这里没有任何写操作入口。
 * 范围：只呈现「现有接口能取到的关键信息」——不含事件时间线（另单），
 * 因此步骤里的「打回」态不渲染（打回要靠事件数据判定，不猜）。
 */
const props = defineProps<{
  /** 视图数据：详情优先，回退列表快照。 */
  task: AgentTask | null;
  /** 详情请求进行中（有快照时仍渲染快照，只在顶部提示）。 */
  loading: boolean;
  /** 详情请求失败的可读提示（空串表示无错误）。 */
  errorText: string;
  nameById: Map<number, string>;
}>();

const emit = defineEmits<{ back: [] }>();

const { t } = useI18n();

const title = computed(() => props.task?.title ?? '');
const statusLabel = computed(() => (props.task ? t(`agent.taskStatus.${props.task.status}`) : ''));
const priorityLabel = computed(() => (props.task ? t(`agent.taskPriority.${props.task.priority}`) : ''));

const creatorLabel = computed(() => (props.task ? resolveAgentName(props.task.creator_id, props.nameById) : ''));
const assigneeLabel = computed(() => (props.task ? resolveAgentName(props.task.assignee_id, props.nameById) : ''));
const reviewerLabel = computed(() => (props.task ? taskReviewerName(props.task, props.nameById) : ''));
const ownerLabel = computed(() => (props.task ? taskOwnerName(props.task, props.nameById) : ''));

function actorLabel(id: number): string {
  return resolveAgentName(id, props.nameById);
}

const createdAtLabel = computed(() => formatBackendDateTime(props.task?.created_at) || t('common.notSet'));
const updatedAtLabel = computed(() => (
  formatBackendDateTime(props.task?.updated_at) || t('common.notSet')
));

const description = computed(() => (props.task?.description ?? '').trim());
const blockReason = computed(() => (props.task?.current_block_reason ?? '').trim());

const dependencies = computed<AgentTaskDependencySummary[]>(() => props.task?.depends_on_details ?? []);

function dependencyLabel(dep: AgentTaskDependencySummary): string {
  const dependencyTitle = dep.title || t('common.unknown');
  if (dep.status === 'UNKNOWN') {
    return t('agent.taskDependencyDeleted', { title: dependencyTitle });
  }
  return t('agent.taskDependencyItem', {
    title: dependencyTitle,
    status: t(`agent.taskStatus.${dep.status}`),
  });
}
</script>

<template>
  <section class="mx-page mx-page--detail">
    <header class="mx-page__header mx-page__header--detail">
      <button type="button" class="mx-back" :aria-label="t('common.back')" @click="emit('back')">
        <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true">
          <path
            d="M14.5 5.5 8 12l6.5 6.5"
            fill="none"
            stroke="currentColor"
            stroke-width="1.9"
            stroke-linecap="round"
            stroke-linejoin="round"
          />
        </svg>
      </button>

      <div class="mx-page__title-block">
        <h1 class="mx-page__title mx-page__title--detail">{{ title || t('agent.taskDetail') }}</h1>
        <p class="mx-page__subtitle">
          <span v-if="task">#{{ task.id }}</span>
          <span v-if="task"> · {{ statusLabel }}</span>
        </p>
      </div>
    </header>

    <div class="mx-page__body mx-task-detail__body">
      <p v-if="loading && !task" class="mx-hint">{{ t('common.loading') }}</p>
      <p v-else-if="!task" class="mx-hint mx-hint--error">{{ errorText || t('agent.taskDetailLoadFailed') }}</p>

      <template v-else>
        <p v-if="errorText" class="mx-task-detail__notice">{{ errorText }}</p>

        <SettingsSection :title="t('agent.taskDetail')">
          <div class="mx-task-detail__title-row">
            <p class="mx-task-detail__title">{{ title }}</p>
          </div>
          <div class="mx-kv-row">
            <span class="mx-kv-row__label">{{ t('agent.activityStatusLabel') }}</span>
            <span class="mx-kv-row__value mx-task-detail__status" :data-status="task.status">{{ statusLabel }}</span>
          </div>
          <div class="mx-kv-row">
            <span class="mx-kv-row__label">{{ t('agent.taskPriorityLabel') }}</span>
            <span class="mx-kv-row__value">{{ priorityLabel }}</span>
          </div>
          <div class="mx-kv-row">
            <span class="mx-kv-row__label">{{ t('agent.taskAssigneeLabel') }}</span>
            <span class="mx-kv-row__value">{{ assigneeLabel || t('common.unknown') }}</span>
          </div>
          <div class="mx-kv-row">
            <span class="mx-kv-row__label">{{ t('agent.taskReviewerLabel') }}</span>
            <span class="mx-kv-row__value">{{ reviewerLabel || t('common.none') }}</span>
          </div>
          <div v-if="ownerLabel && ownerLabel !== assigneeLabel" class="mx-kv-row">
            <span class="mx-kv-row__label">{{ t('agent.taskWorkflowLabel') }}</span>
            <span class="mx-kv-row__value">{{ ownerLabel }}</span>
          </div>
          <div class="mx-kv-row">
            <span class="mx-kv-row__label">{{ t('agent.taskCreatedAtLabel') }}</span>
            <span class="mx-kv-row__value">{{ createdAtLabel }}</span>
          </div>
          <div class="mx-kv-row">
            <span class="mx-kv-row__label">{{ t('agent.memoryUpdatedLabel') }}</span>
            <span class="mx-kv-row__value">{{ updatedAtLabel }}</span>
          </div>
          <div v-if="task.room_id" class="mx-kv-row">
            <span class="mx-kv-row__label">{{ t('agent.taskRoomLabel') }}</span>
            <span class="mx-kv-row__value">#{{ task.room_id }}</span>
          </div>
        </SettingsSection>

        <SettingsSection :title="t('agent.taskWorkflowLabel')">
          <div class="mx-task-detail__graph-wrap">
            <AgentTaskWorkflowGraph
              :task="task"
              :creator-label="creatorLabel"
              :assignee-label="assigneeLabel"
              :reviewer-label="reviewerLabel"
              :actor-label="actorLabel"
            />
          </div>
        </SettingsSection>

        <SettingsSection :title="t('agent.taskDescriptionLabel')">
          <div v-if="description" class="mx-task-detail__markdown-wrap">
            <MarkdownContent :content="description" class="mx-task-detail__markdown" />
          </div>
          <p v-else class="mx-empty">{{ t('agent.noTaskDescription') }}</p>
        </SettingsSection>

        <SettingsSection v-if="blockReason" :title="t('agent.taskBlockReasonLabel')">
          <div class="mx-task-detail__markdown-wrap">
            <MarkdownContent :content="blockReason" class="mx-task-detail__markdown mx-task-detail__markdown--warn" />
          </div>
        </SettingsSection>

        <SettingsSection v-if="dependencies.length > 0" :title="t('agent.taskDependsOnLabel')">
          <div v-for="dep in dependencies" :key="dep.task_id" class="mx-kv-row">
            <span class="mx-kv-row__label">#{{ dep.task_id }}</span>
            <span class="mx-kv-row__value">{{ dependencyLabel(dep) }}</span>
          </div>
        </SettingsSection>
      </template>
    </div>
  </section>
</template>

<style scoped>
.mx-task-detail__body {
  padding: 12px 14px 28px;
  display: flex;
  flex-direction: column;
  gap: 16px;
  background: var(--mx-settings-bg, var(--bg-app));
}

.mx-task-detail__notice {
  margin: 0;
  padding: 10px 12px;
  border-radius: 10px;
  background: color-mix(in srgb, var(--state-danger) 12%, transparent);
  color: var(--state-danger);
  font-size: 0.84rem;
}

.mx-task-detail__title-row {
  padding: 12px 14px;
}

.mx-task-detail__title {
  margin: 0;
  font-size: 0.98rem;
  font-weight: 600;
  line-height: 1.45;
  color: var(--text-primary);
  word-break: break-word;
}

.mx-task-detail__status {
  font-weight: 500;
}

.mx-task-detail__status[data-status='IN_PROGRESS'],
.mx-task-detail__status[data-status='REVIEWING'],
.mx-task-detail__status[data-status='WAIT_REVIEW'] {
  color: var(--state-info);
}

.mx-task-detail__status[data-status='DONE'] {
  color: var(--state-success);
}

.mx-task-detail__status[data-status='CANCELLED'],
.mx-task-detail__status[data-status='ON_HOLD'] {
  color: var(--state-danger);
}

.mx-task-detail__markdown-wrap {
  padding: 12px 14px;
}

.mx-task-detail__markdown {
  font-size: 0.9rem;
  line-height: 1.6;
  color: var(--text-primary);
}

.mx-task-detail__markdown--warn {
  color: var(--state-danger);
}

.mx-task-detail__graph-wrap :deep(.task-workflow-graph) {
  background: transparent;
  border-radius: 0;
  padding: 14px;
}
</style>
