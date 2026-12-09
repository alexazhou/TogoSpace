<script setup lang="ts">
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import MarkdownContent from '../../../components/ui/MarkdownContent.vue';
import type { AgentTask, AgentTaskDependencySummary, AgentTaskStage } from '../../../types';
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

const assigneeLabel = computed(() => (props.task ? resolveAgentName(props.task.assignee_id, props.nameById) : ''));
const reviewerLabel = computed(() => (props.task ? taskReviewerName(props.task, props.nameById) : ''));
const ownerLabel = computed(() => (props.task ? taskOwnerName(props.task, props.nameById) : ''));

const createdAtLabel = computed(() => formatBackendDateTime(props.task?.created_at) || t('common.notSet'));
const updatedAtLabel = computed(() => (
  formatBackendDateTime(props.task?.updated_at) || t('common.notSet')
));

const description = computed(() => (props.task?.description ?? '').trim());
const blockReason = computed(() => (props.task?.current_block_reason ?? '').trim());

const dependencies = computed<AgentTaskDependencySummary[]>(() => props.task?.depends_on_details ?? []);
const stages = computed<AgentTaskStage[]>(() => props.task?.stages ?? []);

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

/**
 * 步骤状态文案（与 PC `AgentTaskWorkflowGraph` 同一套 key）。
 *
 * 简化一处：打回态（`agent.taskStageStatusRejected`）需要事件数据才能判定，本页不取事件，
 * 所以不做猜测——宁可不显示，也不显示错的。
 */
function stageStatusLabel(stage: AgentTaskStage): string {
  const taskStatus = props.task?.status;
  if (stage.stage_status === 'APPROVED' || taskStatus === 'DONE') {
    return stage.node_type === 'REVIEW'
      ? t('agent.taskStageStatusApproved')
      : t('agent.taskStageStatusCompleted');
  }
  if (stage.stage_status === 'ACTIVE') {
    if (taskStatus === 'PENDING') return t('agent.taskStatus.PENDING');
    if (taskStatus === 'TODO') return t('agent.taskWorkflowPendingClaim');
    if (taskStatus === 'ON_HOLD') return t('agent.taskStatus.ON_HOLD');
    if (taskStatus === 'CANCELLED') return t('agent.taskStatus.CANCELLED');
    return stage.node_type === 'REVIEW' ? t('agent.taskStatus.REVIEWING') : t('agent.taskStatus.IN_PROGRESS');
  }
  if (taskStatus === 'CANCELLED') return t('agent.taskStatus.CANCELLED');
  return t('agent.taskStageStatusWaiting');
}

function stageTypeLabel(stage: AgentTaskStage): string {
  return stage.node_type === 'REVIEW' ? t('agent.taskStageTypeReview') : t('agent.taskStageTypeExecution');
}

function stageOwnerLabel(stage: AgentTaskStage): string {
  return (stage.owner_name ?? '').trim() || resolveAgentName(stage.owner_id, props.nameById);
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

    <div class="mx-page__body">
      <p v-if="loading && !task" class="mx-hint">{{ t('common.loading') }}</p>
      <p v-else-if="!task" class="mx-hint mx-hint--error">{{ errorText || t('agent.taskDetailLoadFailed') }}</p>

      <template v-else>
        <p v-if="errorText" class="mx-task-detail__notice">{{ errorText }}</p>

        <div class="mx-task-detail__chips">
          <span class="mx-task-detail__chip mx-task-detail__chip--status" :class="`mx-task-detail__chip--${task.status.toLowerCase()}`">
            {{ statusLabel }}
          </span>
          <span class="mx-task-detail__chip">{{ priorityLabel }}</span>
        </div>

        <dl class="mx-task-detail__meta">
          <div class="mx-task-detail__row">
            <dt>{{ t('agent.taskAssigneeLabel') }}</dt>
            <dd>{{ assigneeLabel || t('common.unknown') }}</dd>
          </div>
          <div class="mx-task-detail__row">
            <dt>{{ t('agent.taskReviewerLabel') }}</dt>
            <dd>{{ reviewerLabel || t('common.none') }}</dd>
          </div>
          <div v-if="ownerLabel && ownerLabel !== assigneeLabel" class="mx-task-detail__row">
            <dt>{{ t('agent.taskWorkflowLabel') }}</dt>
            <dd>{{ ownerLabel }}</dd>
          </div>
          <div class="mx-task-detail__row">
            <dt>{{ t('agent.taskCreatedAtLabel') }}</dt>
            <dd>{{ createdAtLabel }}</dd>
          </div>
          <div v-if="task.room_id" class="mx-task-detail__row">
            <dt>{{ t('agent.taskRoomLabel') }}</dt>
            <dd>#{{ task.room_id }}</dd>
          </div>
        </dl>

        <p class="mx-task-detail__stamp">{{ t('agent.memoryUpdatedAt', { time: updatedAtLabel }) }}</p>

        <section class="mx-task-detail__section">
          <h2 class="mx-task-detail__heading">{{ t('agent.taskDescriptionLabel') }}</h2>
          <MarkdownContent v-if="description" :content="description" class="mx-task-detail__markdown" />
          <p v-else class="mx-task-detail__empty">{{ t('agent.noTaskDescription') }}</p>
        </section>

        <section v-if="blockReason" class="mx-task-detail__section">
          <h2 class="mx-task-detail__heading">{{ t('agent.taskBlockReasonLabel') }}</h2>
          <p class="mx-task-detail__text mx-task-detail__text--warn">{{ blockReason }}</p>
        </section>

        <section v-if="dependencies.length > 0" class="mx-task-detail__section">
          <h2 class="mx-task-detail__heading">{{ t('agent.taskDependsOnLabel') }}</h2>
          <ul class="mx-task-detail__list">
            <li v-for="dep in dependencies" :key="dep.task_id" class="mx-task-detail__list-item">
              <span class="mx-task-detail__dep-id">#{{ dep.task_id }}</span>
              <span>{{ dependencyLabel(dep) }}</span>
            </li>
          </ul>
        </section>

        <section v-if="stages.length > 0" class="mx-task-detail__section">
          <h2 class="mx-task-detail__heading">{{ t('agent.taskWorkflowLabel') }}</h2>
          <ol class="mx-task-detail__list">
            <li v-for="stage in stages" :key="stage.stage_index" class="mx-task-detail__list-item">
              <span class="mx-task-detail__stage-index">{{ stage.stage_index + 1 }}</span>
              <span class="mx-task-detail__stage-type">{{ stageTypeLabel(stage) }}</span>
              <span v-if="stageOwnerLabel(stage)" class="mx-task-detail__stage-owner">{{ stageOwnerLabel(stage) }}</span>
              <span class="mx-task-detail__stage-status">{{ stageStatusLabel(stage) }}</span>
            </li>
          </ol>
        </section>
      </template>
    </div>
  </section>
</template>

<style scoped>
.mx-task-detail__notice {
  margin: 0 0 12px;
  padding: 8px 10px;
  border-radius: 10px;
  background: color-mix(in srgb, var(--state-warning) 14%, transparent);
  color: var(--state-warning);
  font-size: 0.78rem;
}

.mx-task-detail__stamp {
  margin: -8px 0 14px;
  color: var(--text-tertiary);
  font-size: 0.74rem;
}

.mx-task-detail__chips {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 12px;
}

.mx-task-detail__chip {
  padding: 3px 9px;
  border-radius: 8px;
  background: var(--surface-chip);
  color: var(--text-secondary);
  font-size: 0.72rem;
}

.mx-task-detail__chip--in_progress,
.mx-task-detail__chip--wait_review,
.mx-task-detail__chip--todo,
.mx-task-detail__chip--pending {
  background: color-mix(in srgb, var(--state-info) 20%, transparent);
  color: var(--state-info);
}

.mx-task-detail__chip--reviewing,
.mx-task-detail__chip--on_hold {
  background: color-mix(in srgb, var(--state-warning) 18%, transparent);
  color: var(--state-warning);
}

/* meta 与步骤沿用列表的「通栏 + 1px 细线」语言：
   不用色块卡片——深色主题下 `--surface-chip` 的行间缝隙会变成一排发亮的横线。 */
.mx-task-detail__meta {
  display: flex;
  flex-direction: column;
  gap: 0;
  margin: 0 0 10px;
}

.mx-task-detail__row {
  display: flex;
  align-items: baseline;
  gap: 12px;
  padding: 9px 0;
  border-bottom: 1px solid var(--mx-row-divider);
}

.mx-task-detail__row:last-child {
  border-bottom: 0;
}

.mx-task-detail__row dt {
  flex: 0 0 5.6em;
  color: var(--text-tertiary);
  font-size: 0.76rem;
}

.mx-task-detail__row dd {
  flex: 1 1 auto;
  margin: 0;
  color: var(--text-primary);
  font-size: 0.84rem;
  word-break: break-word;
}

.mx-task-detail__section {
  margin-bottom: 16px;
}

.mx-task-detail__heading {
  display: flex;
  align-items: baseline;
  gap: 8px;
  margin: 0 0 6px;
  color: var(--text-secondary);
  font-size: 0.78rem;
  font-weight: 600;
}

.mx-task-detail__count {
  color: var(--text-tertiary);
  font-weight: 400;
}

.mx-task-detail__text {
  margin: 0;
  color: var(--text-primary);
  font-size: 0.86rem;
  line-height: 1.55;
  white-space: pre-wrap;
  word-break: break-word;
}

.mx-task-detail__text--warn {
  color: var(--state-warning);
}

.mx-task-detail__empty {
  margin: 0;
  color: var(--text-tertiary);
  font-size: 0.84rem;
}

.mx-task-detail__list {
  display: flex;
  flex-direction: column;
  gap: 0;
  margin: 0;
  padding: 0;
  list-style: none;
}

.mx-task-detail__list-item {
  display: flex;
  align-items: baseline;
  gap: 8px;
  padding: 9px 0;
  border-bottom: 1px solid var(--mx-row-divider);
  color: var(--text-primary);
  font-size: 0.82rem;
  line-height: 1.4;
}

.mx-task-detail__list-item:last-child {
  border-bottom: 0;
}

.mx-task-detail__dep-id,
.mx-task-detail__stage-index {
  flex: 0 0 auto;
  color: var(--text-tertiary);
  font-size: 0.74rem;
}

.mx-task-detail__stage-type {
  flex: 0 0 auto;
  color: var(--text-secondary);
  font-size: 0.74rem;
}

.mx-task-detail__stage-owner {
  flex: 1 1 auto;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mx-task-detail__stage-status {
  flex: 0 0 auto;
  margin-left: auto;
  color: var(--text-tertiary);
  font-size: 0.74rem;
}
</style>
