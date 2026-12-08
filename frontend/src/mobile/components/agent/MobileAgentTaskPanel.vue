<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { getAgentTasks } from '../../../api';
import { formatBackendDateTime } from '../../../utils';
import type { AgentTask } from '../../../types';
import { isClosedTask, taskPriorityLabelKey, taskStatusLabelKey } from './agentCardView';

/**
 * 手机端「任务」面板（#514）。
 *
 * 数据走 PC 同一接口 `GET /agents/<id>/tasks.json`（`getAgentTasks`）。
 * `includeClosed = true`：PC 面板默认档是「全部任务」（`taskFilter !== 'undone'`），
 * 手机端对齐同一口径——只看未完成会把「这个 Agent 到底交付过什么」看漏。
 *
 * 分两段（未完成 / 已结束）是为了让「当前在办」不被一堆已完成任务淹掉；
 * 两段的空态各自说话，不合并成一句，否则会和另一段的条数自相矛盾。
 */
const props = defineProps<{ agentId: number }>();

const { t } = useI18n();

const tasks = ref<AgentTask[]>([]);
const loading = ref(false);
const failed = ref(false);

const openTasks = computed(() => tasks.value.filter((task) => !isClosedTask(task)));
const closedTasks = computed(() => tasks.value.filter((task) => isClosedTask(task)));

function statusLabel(task: AgentTask): string {
  return t(taskStatusLabelKey(task.status));
}

function priorityLabel(task: AgentTask): string {
  return t(taskPriorityLabelKey(task.priority));
}

function updatedLabel(task: AgentTask): string {
  return formatBackendDateTime(task.updated_at) || formatBackendDateTime(task.created_at);
}

async function load(): Promise<void> {
  loading.value = true;
  failed.value = false;
  tasks.value = [];
  try {
    tasks.value = await getAgentTasks(props.agentId, true);
  } catch (error) {
    failed.value = true;
    console.error('[mobile][agent-card] tasks load failed', error);
  } finally {
    loading.value = false;
  }
}

onMounted(load);
watch(() => props.agentId, () => void load());
</script>

<template>
  <div class="mx-agent-panel">
    <p v-if="loading" class="mx-hint">{{ t('agent.loadingTasks') }}</p>
    <template v-else-if="failed">
      <p class="mx-hint mx-hint--error">{{ t('agent.tasksLoadFailed') }}</p>
      <button type="button" class="mx-agent-panel__retry" @click="load">{{ t('common.refresh') }}</button>
    </template>
    <p v-else-if="tasks.length === 0" class="mx-hint">{{ t('agent.taskFilterNoTasksAll') }}</p>

    <template v-else>
      <section class="mx-agent-group">
        <h2 class="mx-agent-group__title">{{ t('agent.taskFilterUndone') }} ({{ openTasks.length }})</h2>
        <p v-if="openTasks.length === 0" class="mx-hint">{{ t('agent.noTasks') }}</p>
        <ul v-else class="mx-agent-panel__list">
          <li v-for="task in openTasks" :key="task.id" class="mx-agent-task" :data-status="task.status">
            <div class="mx-agent-task__head">
              <span class="mx-agent-task__id">#{{ task.id }}</span>
              <span class="mx-agent-task__status" :data-status="task.status">{{ statusLabel(task) }}</span>
              <span class="mx-agent-task__priority">{{ priorityLabel(task) }}</span>
            </div>
            <p class="mx-agent-task__title">{{ task.title }}</p>
            <p v-if="updatedLabel(task)" class="mx-agent-task__meta">{{ updatedLabel(task) }}</p>
          </li>
        </ul>
      </section>

      <section class="mx-agent-group">
        <h2 class="mx-agent-group__title">{{ t('agent.taskFilterDone') }} ({{ closedTasks.length }})</h2>
        <p v-if="closedTasks.length === 0" class="mx-hint">{{ t('agent.taskFilterNoTasksDone') }}</p>
        <ul v-else class="mx-agent-panel__list">
          <li v-for="task in closedTasks" :key="task.id" class="mx-agent-task" :data-status="task.status">
            <div class="mx-agent-task__head">
              <span class="mx-agent-task__id">#{{ task.id }}</span>
              <span class="mx-agent-task__status" :data-status="task.status">{{ statusLabel(task) }}</span>
              <span class="mx-agent-task__priority">{{ priorityLabel(task) }}</span>
            </div>
            <p class="mx-agent-task__title">{{ task.title }}</p>
            <p v-if="updatedLabel(task)" class="mx-agent-task__meta">{{ updatedLabel(task) }}</p>
          </li>
        </ul>
      </section>
    </template>
  </div>
</template>

<style scoped>
.mx-agent-panel {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.mx-agent-group {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.mx-agent-group__title {
  margin: 0;
  font-size: 0.78rem;
  font-weight: 600;
  color: var(--text-secondary);
}

.mx-agent-panel__list {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.mx-agent-task {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 10px;
  border-radius: 12px;
  background: var(--surface-panel, var(--surface-soft));
  border: 1px solid var(--panel-border, var(--border-subtle));
}

.mx-agent-task__head {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  font-size: 0.7rem;
  color: var(--text-tertiary, var(--muted));
}

.mx-agent-task__status {
  padding: 1px 6px;
  border-radius: 6px;
  background: color-mix(in srgb, var(--surface-pill, var(--surface-soft)) 86%, transparent);
  color: var(--text-secondary);
}

.mx-agent-task__status[data-status='IN_PROGRESS'],
.mx-agent-task__status[data-status='REVIEWING'],
.mx-agent-task__status[data-status='WAIT_REVIEW'] {
  color: var(--state-info, var(--accent));
}

.mx-agent-task__status[data-status='DONE'] {
  color: var(--state-success, var(--good));
}

.mx-agent-task__status[data-status='CANCELLED'] {
  color: var(--state-danger, var(--danger));
}

.mx-agent-task__title {
  margin: 0;
  font-size: 0.88rem;
  color: var(--text-primary);
  word-break: break-word;
}

.mx-agent-task__meta {
  margin: 0;
  font-size: 0.7rem;
  color: var(--text-tertiary, var(--muted));
}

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
