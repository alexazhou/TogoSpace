<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { getTeamTasks } from '../../api';
import { useTeamAgents } from '../../realtime/selectors';
import { displayName, formatRoomListTime } from '../../utils';
import type { AgentTask } from '../../types';
import { useMobileRuntime } from '../composables/useMobileRuntime';

/**
 * 手机端「任务」tab（#492 标准 4 的第三个 tab）。
 *
 * 只读：复用 PC 同一个接口 `GET /teams/{id}/tasks.json`（`api.getTeamTasks`），
 * 不新建接口、不做增删改——设计稿只给了入口，没有给任务详情设计，本轮不自行发明交互。
 * 状态文案直接复用 `agent.taskStatus.*`（与 PC 任务面板同一套中文）。
 */
const { t } = useI18n();
const { teamId } = useMobileRuntime();
const agents = useTeamAgents(teamId);

const tasks = ref<AgentTask[]>([]);
const loading = ref(false);
const failed = ref(false);

const agentNameById = computed(() => {
  const map = new Map<number, string>();
  for (const agent of agents.value) {
    if (typeof agent.id === 'number') {
      map.set(agent.id, displayName(agent));
    }
  }
  return map;
});

const openTasks = computed(() => tasks.value.filter((task) => task.status !== 'DONE' && task.status !== 'CANCELLED'));
const closedCount = computed(() => tasks.value.length - openTasks.value.length);

async function load(): Promise<void> {
  if (teamId.value === null) {
    return;
  }
  loading.value = true;
  failed.value = false;
  try {
    tasks.value = await getTeamTasks(teamId.value, false, 200);
  } catch (error) {
    failed.value = true;
    console.error('[mobile][tasks] load failed', error);
  } finally {
    loading.value = false;
  }
}

onMounted(load);
// 切团队后重新拉：任务属于团队维度。
watch(teamId, () => {
  tasks.value = [];
  void load();
});

function ownerLabel(task: AgentTask): string {
  const owner = task.current_owner_name ?? agentNameById.value.get(task.current_owner_id ?? -1) ?? agentNameById.value.get(task.assignee_id);
  return owner ?? '';
}

function statusLabel(task: AgentTask): string {
  return t(`agent.taskStatus.${task.status}`);
}

function timeLabel(task: AgentTask): string {
  return formatRoomListTime(task.updated_at ?? task.created_at);
}
</script>

<template>
  <section class="mx-page">
    <header class="mx-page__header">
      <div class="mx-page__title-block">
        <h1 class="mx-page__title">{{ t('console.taskListTitle') }}</h1>
        <p v-if="openTasks.length > 0" class="mx-page__subtitle">{{ t('console.taskOpenCount', { count: openTasks.length }) }}</p>
      </div>
    </header>

    <div class="mx-page__body">
      <p v-if="loading" class="mx-hint">{{ t('console.loadingTasks') }}</p>
      <p v-else-if="failed" class="mx-hint mx-hint--error">{{ t('console.tasksLoadFailed') }}</p>
      <p v-else-if="openTasks.length === 0" class="mx-hint">{{ t('console.noTasks') }}</p>

      <ul v-else class="mx-tasks">
        <li v-for="task in openTasks" :key="task.id" class="mx-task">
          <span class="mx-task__head">
            <span class="mx-task__title">{{ task.title }}</span>
            <span class="mx-task__status" :class="`mx-task__status--${task.status.toLowerCase()}`">{{ statusLabel(task) }}</span>
          </span>
          <span class="mx-task__meta">
            <span v-if="ownerLabel(task)" class="mx-task__owner">{{ ownerLabel(task) }}</span>
            <span class="mx-task__time">{{ timeLabel(task) }}</span>
          </span>
        </li>
      </ul>

      <p v-if="!loading && !failed && closedCount > 0" class="mx-hint">
        {{ t('console.taskSummary', { count: closedCount }) }}
      </p>
    </div>
  </section>
</template>

<style scoped>
.mx-tasks {
  display: flex;
  flex-direction: column;
  gap: 0;
  margin: 0;
  padding: 0;
  list-style: none;
}

/* 与列表页同一套「通栏行 + 1px 分割线」语言，视觉体系保持一致。 */
.mx-task {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 12px 16px;
  border-bottom: 1px solid var(--border-subtle);
}

.mx-task__head {
  display: flex;
  align-items: flex-start;
  gap: 8px;
}

.mx-task__title {
  flex: 1 1 auto;
  color: var(--text-primary);
  font-size: 0.94rem;
  font-weight: 600;
  line-height: 1.35;
}

.mx-task__status {
  flex: 0 0 auto;
  padding: 1px 7px;
  border-radius: 7px;
  background: var(--surface-chip);
  color: var(--text-secondary);
  font-size: 0.66rem;
  white-space: nowrap;
}

.mx-task__status--in_progress,
.mx-task__status--wait_review {
  background: color-mix(in srgb, var(--state-info) 22%, transparent);
  color: var(--state-info);
}

.mx-task__status--reviewing {
  background: color-mix(in srgb, var(--state-warning) 22%, transparent);
  color: var(--state-warning);
}

.mx-task__meta {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--text-tertiary);
  font-size: 0.74rem;
}

.mx-task__owner {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mx-task__time {
  margin-left: auto;
}
</style>
