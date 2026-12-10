<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { getAgentTasks } from '../../../api';
import { formatBackendDateTime } from '../../../utils';
import type { AgentTask } from '../../../types';
import SettingsSection from '../settings/SettingsSection.vue';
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
    <SettingsSection v-else-if="failed">
      <p class="mx-hint mx-hint--error">{{ t('agent.tasksLoadFailed') }}</p>
      <button type="button" class="mx-cell-action mx-cell-action--primary mx-agent-panel__retry" @click="load">
        {{ t('common.refresh') }}
      </button>
    </SettingsSection>
    <p v-else-if="tasks.length === 0" class="mx-hint">{{ t('agent.taskFilterNoTasksAll') }}</p>

    <template v-else>
      <SettingsSection :title="`${t('agent.taskFilterUndone')} (${openTasks.length})`">
        <p v-if="openTasks.length === 0" class="mx-empty">{{ t('agent.noTasks') }}</p>
        <ul v-else class="mx-agent-panel__list">
          <li v-for="task in openTasks" :key="task.id" class="mx-agent-task" :data-status="task.status">
            <div class="mx-agent-task__main">
              <p class="mx-agent-task__title">{{ task.title }}</p>
              <p class="mx-agent-task__meta">
                #{{ task.id }} · {{ priorityLabel(task) }}<template v-if="updatedLabel(task)"> · {{ updatedLabel(task) }}</template>
              </p>
            </div>
            <span class="mx-agent-task__status" :data-status="task.status">{{ statusLabel(task) }}</span>
          </li>
        </ul>
      </SettingsSection>

      <SettingsSection :title="`${t('agent.taskFilterDone')} (${closedTasks.length})`">
        <p v-if="closedTasks.length === 0" class="mx-empty">{{ t('agent.taskFilterNoTasksDone') }}</p>
        <ul v-else class="mx-agent-panel__list">
          <li v-for="task in closedTasks" :key="task.id" class="mx-agent-task" :data-status="task.status">
            <div class="mx-agent-task__main">
              <p class="mx-agent-task__title">{{ task.title }}</p>
              <p class="mx-agent-task__meta">
                #{{ task.id }} · {{ priorityLabel(task) }}<template v-if="updatedLabel(task)"> · {{ updatedLabel(task) }}</template>
              </p>
            </div>
            <span class="mx-agent-task__status" :data-status="task.status">{{ statusLabel(task) }}</span>
          </li>
        </ul>
      </SettingsSection>
    </template>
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

.mx-agent-task {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 14px;
  border-top: 1px solid var(--border-subtle);
}

.mx-agent-task:first-child {
  border-top: 0;
}

.mx-agent-task__main {
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.mx-agent-task__status {
  flex: 0 0 auto;
  font-size: 0.82rem;
  font-weight: 500;
  color: var(--text-secondary);
  white-space: nowrap;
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
  font-size: 0.92rem;
  color: var(--text-primary);
  word-break: break-word;
}

.mx-agent-task__meta {
  margin: 0;
  font-size: 0.78rem;
  color: var(--text-tertiary, var(--muted));
}
</style>
