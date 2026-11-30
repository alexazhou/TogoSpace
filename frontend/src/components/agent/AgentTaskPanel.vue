<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { getAgentTasks, getAgentsByTeamId } from '../../api';
import type { AgentInfo, AgentTask } from '../../types';
import { displayName } from '../../utils';
import { sortTasksByLatestUpdate } from '../../utils/taskOrder';
import { subscribeRealtimeEvents } from '../../realtime/wsClient';
import AgentTaskCard from './AgentTaskCard.vue';
import AgentTaskDetailModal from './AgentTaskDetailModal.vue';
import ErrorBanner from '../ui/ErrorBanner.vue';

const props = defineProps<{
  open: boolean;
  agentId: number | null;
  teamId: number | null;
}>();

const emit = defineEmits<{
  'count-change': [count: number];
}>();

const { t } = useI18n();

const tasksLoading = ref(false);
const tasksErrorMessage = ref('');
const tasks = ref<AgentTask[]>([]);
const teamAgents = ref<AgentInfo[]>([]);
const taskFilter = ref<'all' | 'done' | 'undone'>('undone');
const selectedTaskId = ref<number | null>(null);
// 用 computed 从列表派生，任务被推送更新时弹窗内容会跟着变（不再是打开瞬间的快照）。
const selectedTask = computed(() => (
  selectedTaskId.value === null
    ? null
    : tasks.value.find((task) => task.id === selectedTaskId.value) ?? null
));
let tasksRequestToken = 0;
let teamAgentsRequestToken = 0;

const DONE_STATUSES = new Set(['DONE', 'CANCELLED']);

const visibleTasks = computed(() => {
  const filtered = taskFilter.value === 'all'
    ? tasks.value
    : taskFilter.value === 'done'
      ? tasks.value.filter((task) => DONE_STATUSES.has(task.status))
      : tasks.value.filter((task) => !DONE_STATUSES.has(task.status));
  // 后端按 updated_at 倒序取数；这里再排一次是为了实时推送的原地合并
  // 也能把「刚改过的任务」顶到最上面（列表不重取接口）。
  return sortTasksByLatestUpdate(filtered).slice(0, 30);
});

watch(
  () => visibleTasks.value.length,
  (count) => {
    emit('count-change', count);
  },
  { immediate: true },
);

function taskActorLabel(id: number | null): string {
  if (typeof id !== 'number' || id <= 0) {
    return t('common.notSet');
  }
  const matched = teamAgents.value.find((item) => item.id === id);
  return matched ? displayName(matched) : `#${id}`;
}

function taskActorDetailLabel(id: number | null): string {
  if (typeof id !== 'number' || id <= 0) {
    return t('common.none');
  }
  const matched = teamAgents.value.find((item) => item.id === id);
  return matched ? displayName(matched) : `#${id}`;
}

function taskRoomDetailLabel(id: number | null): string {
  if (typeof id !== 'number' || id <= 0) {
    return t('common.none');
  }
  return `#${id}`;
}

function openTaskDetail(task: AgentTask): void {
  selectedTaskId.value = task.id;
}

function closeTaskDetail(): void {
  selectedTaskId.value = null;
}

async function loadTasks(): Promise<void> {
  if (!props.open || props.agentId === null) {
    tasks.value = [];
    tasksErrorMessage.value = '';
    tasksLoading.value = false;
    emit('count-change', 0);
    return;
  }

  const requestToken = ++tasksRequestToken;
  tasksLoading.value = true;
  tasksErrorMessage.value = '';

  try {
    const nextTasks = await getAgentTasks(props.agentId, taskFilter.value !== 'undone');
    if (requestToken !== tasksRequestToken) {
      return;
    }
    tasks.value = nextTasks;
  } catch (error) {
    if (requestToken !== tasksRequestToken) {
      return;
    }
    tasksErrorMessage.value = t('agent.tasksLoadFailed');
    console.error(error);
  } finally {
    if (requestToken === tasksRequestToken) {
      tasksLoading.value = false;
    }
  }
}

async function loadTeamAgents(): Promise<void> {
  if (!props.open || props.teamId === null) {
    teamAgents.value = [];
    return;
  }

  const requestToken = ++teamAgentsRequestToken;

  try {
    const nextAgents = await getAgentsByTeamId(props.teamId);
    if (requestToken !== teamAgentsRequestToken) {
      return;
    }
    teamAgents.value = nextAgents;
  } catch (error) {
    if (requestToken !== teamAgentsRequestToken) {
      return;
    }
    console.error(error);
  }
}

watch(
  () => [props.open, props.agentId] as const,
  () => {
    taskFilter.value = 'undone';
    selectedTaskId.value = null;
    loadTasks().catch(console.error);
  },
  { immediate: true },
);

watch(
  () => [props.open, props.teamId] as const,
  () => {
    loadTeamAgents().catch(console.error);
  },
  { immediate: true },
);

// 跟随推送更新本地列表：任务卡片与已打开的弹窗都要能看到最新状态。
// （本面板走独立请求，不读 runtimeStore，因此需要自己订阅一次。）
let unsubscribe: (() => void) | null = null;
watch(
  () => [props.open, props.agentId] as const,
  ([open, agentId]) => {
    unsubscribe?.();
    unsubscribe = null;
    if (!open || agentId === null) {
      return;
    }
    unsubscribe = subscribeRealtimeEvents((event) => {
      if (event.type !== 'task_event_appended') {
        return;
      }
      const nextTask = event.task;
      // 不再按 assignee_id / reviewer_id 早退过滤：多段执行、多级审核链上，中间棒次
      // 负责人既不是首棒也不是兼容快照里的验收人，早退会把它们的实时更新整条丢掉。
      const idx = tasks.value.findIndex((task) => task.id === nextTask.id);
      if (idx < 0) {
        // 列表里没有这条任务：若接力棒刚传到该 Agent 手上（中间棒次 / 多级审核），
        // 它本来就不在当前列表里，更新无处落位，重拉一次让新接棒任务即时出现。
        if (nextTask.current_owner_id === agentId) {
          loadTasks().catch(console.error);
        }
        return;
      }
      const updated = [...tasks.value];
      updated[idx] = { ...updated[idx], ...nextTask };
      tasks.value = updated;
    });
  },
  { immediate: true },
);

onBeforeUnmount(() => {
  unsubscribe?.();
  unsubscribe = null;
});
</script>

<template>
  <div class="agent-task-panel-body">
    <div class="agent-task-filter">
      <button
        type="button"
        class="agent-task-filter__btn"
        :class="{ 'is-active': taskFilter === 'undone' }"
        @click="taskFilter = 'undone'; loadTasks()"
      >{{ t('agent.taskFilterUndone') }}</button>
      <button
        type="button"
        class="agent-task-filter__btn"
        :class="{ 'is-active': taskFilter === 'done' }"
        @click="taskFilter = 'done'; loadTasks()"
      >{{ t('agent.taskFilterDone') }}</button>
      <button
        type="button"
        class="agent-task-filter__btn"
        :class="{ 'is-active': taskFilter === 'all' }"
        @click="taskFilter = 'all'; loadTasks()"
      >{{ t('agent.taskFilterAll') }}</button>
    </div>

    <ErrorBanner v-if="tasksErrorMessage" :message="tasksErrorMessage" />
    <div v-else-if="tasksLoading && !visibleTasks.length" class="loading-card">{{ t('agent.loadingTasks') }}</div>
    <div v-else-if="!tasksLoading && !visibleTasks.length" class="agent-activity-empty">
      {{ taskFilter === 'undone' ? t('agent.noTasks') : taskFilter === 'done' ? t('agent.taskFilterNoTasksDone') : t('agent.taskFilterNoTasksAll') }}
    </div>
    <div v-else class="agent-task-list sidebar-scroll">
      <AgentTaskCard
        v-for="task in visibleTasks"
        :key="task.id"
        :task="task"
        :assignee-label="taskActorLabel(task.assignee_id)"
        :reviewer-label="task.reviewer_id !== null ? taskActorDetailLabel(task.reviewer_id) : null"
        clickable
        @select="openTaskDetail"
      />
    </div>

    <AgentTaskDetailModal
      :task-id="selectedTaskId"
      :task="selectedTask"
      :creator-label="selectedTask ? taskActorLabel(selectedTask.creator_id) : ''"
      :assignee-label="selectedTask ? taskActorLabel(selectedTask.assignee_id) : ''"
      :reviewer-label="selectedTask ? taskActorDetailLabel(selectedTask.reviewer_id) : ''"
      :room-label="selectedTask ? taskRoomDetailLabel(selectedTask.room_id) : ''"
      :actor-label="taskActorDetailLabel"
      @close="closeTaskDetail"
    />
  </div>
</template>

<style scoped>
.agent-task-panel-body {
  min-height: 0;
  flex: 1;
  display: flex;
  flex-direction: column;
}

.agent-task-list {
  flex: 1;
  min-height: 0;
  overflow: auto;
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 8px 0;
}

.agent-task-filter {
  display: flex;
  flex-shrink: 0;
  gap: 6px;
  padding: 8px 12px 4px;
}

.agent-task-filter__btn {
  padding: 3px 10px;
  border-radius: 99px;
  border: 1px solid var(--panel-border);
  background: transparent;
  color: var(--text-secondary);
  font-size: 12px;
  cursor: pointer;
  transition: background 0.15s, color 0.15s, border-color 0.15s;
}

.agent-task-filter__btn:hover {
  background: color-mix(in srgb, var(--surface-soft) 60%, transparent);
  color: var(--text-primary);
}

.agent-task-filter__btn.is-active {
  background: color-mix(in srgb, var(--interactive-selected) 22%, var(--surface-pill) 78%);
  border-color: color-mix(in srgb, var(--interactive-selected) 34%, var(--panel-border) 66%);
  color: var(--text-strong);
}

.agent-activity-empty {
  min-height: 120px;
  display: grid;
  place-items: center;
  color: var(--muted);
  margin: 0 0 10px;
}

.loading-card {
  padding: 14px;
  border: 1px solid var(--panel-border);
  border-radius: 14px;
  background: var(--surface-soft);
}

/* 视觉参数（圆角/背景/边框/文字色/内边距）由 ui/ErrorBanner.vue 提供，
   这里只留本面板的排版外边距。 */
.error-banner {
  margin: 0 10px 10px;
}
</style>
