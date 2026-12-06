<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRoute, useRouter } from 'vue-router';
import { getTaskDetail, getTeamTasks } from '../../api';
import { useTeamAgents } from '../../realtime/selectors';
import { displayName } from '../../utils';
import type { AgentTask } from '../../types';
import { useMobileRuntime } from '../composables/useMobileRuntime';
import MobileTaskDetailPanel from '../components/tasks/MobileTaskDetailPanel.vue';
import MobileTaskRow from '../components/tasks/MobileTaskRow.vue';
import {
  FETCH_LIMIT,
  PAGE_STEP,
  groupTasks,
  maybeTruncated,
  nextVisibleCount,
  remainingCount,
  taskOwnerName,
  visibleSlice,
} from '../components/tasks/taskView';

/**
 * 手机端「任务」tab（#492 第三个 tab，#502 补列表可用性与详情）。
 *
 * 数据全部复用 PC 同一套接口（`GET /teams/{id}/tasks.json`、`GET /tasks/{id}.json`），
 * 不新增接口、不做写操作；状态文案复用 `agent.taskStatus.*`，不新造中文。
 *
 * 详情用 query 承载（`#/tasks?task=123`）：深链/刷新后仍在详情，且不必改公共 `router.ts`
 * ——公共路由由 PM 排三单时序，未批之前不碰。
 */
const { t } = useI18n();
const route = useRoute();
const router = useRouter();
const { teamId } = useMobileRuntime();
const agents = useTeamAgents(teamId);

const tasks = ref<AgentTask[]>([]);
const loading = ref(false);
const failed = ref(false);

/** 每个分组当前显示多少条，用于「显示更多」分批渲染（不丢项、不重复）。 */
const openVisible = ref(PAGE_STEP);
const closedVisible = ref(PAGE_STEP);

const agentNameById = computed(() => {
  const map = new Map<number, string>();
  for (const agent of agents.value) {
    if (typeof agent.id === 'number') {
      map.set(agent.id, displayName(agent));
    }
  }
  return map;
});

const grouped = computed(() => groupTasks(tasks.value));
const openTasks = computed(() => grouped.value.open);
const closedTasks = computed(() => grouped.value.closed);

const visibleOpen = computed(() => visibleSlice(openTasks.value, openVisible.value));
const visibleClosed = computed(() => visibleSlice(closedTasks.value, closedVisible.value));
const openRemaining = computed(() => remainingCount(openTasks.value, openVisible.value));
const closedRemaining = computed(() => remainingCount(closedTasks.value, closedVisible.value));

/** 是否疑似被后端 limit 截断（拿满即视为「可能还有更早的任务」）。 */
const truncated = computed(() => maybeTruncated(tasks.value.length, FETCH_LIMIT));

const selectedTaskId = computed<number | null>(() => {
  const raw = route.query.task;
  const value = Array.isArray(raw) ? raw[0] : raw;
  if (typeof value !== 'string' || value.trim() === '') {
    return null;
  }
  const parsed = Number(value);
  return Number.isInteger(parsed) && parsed > 0 ? parsed : null;
});

const detail = ref<AgentTask | null>(null);
const detailLoading = ref(false);
const detailError = ref('');

/**
 * 列表快照：详情接口未返回（或失败）时垫屏用。
 *
 * 必须是 computed 而不是在 `loadDetail` 里取一次——深链场景下详情 watch 在 setup 期就触发，
 * 那时列表还在路上；取一次会拿到 null，导致「详情失败」时只剩一行报错、没有内容可看。
 */
const listSnapshot = computed<AgentTask | null>(() => {
  const id = selectedTaskId.value;
  if (id === null) {
    return null;
  }
  return tasks.value.find((item) => item.id === id) ?? null;
});

const viewTask = computed<AgentTask | null>(() => detail.value ?? listSnapshot.value);

function resetPaging(): void {
  openVisible.value = PAGE_STEP;
  closedVisible.value = PAGE_STEP;
}

async function load(): Promise<void> {
  if (teamId.value === null) {
    return;
  }
  loading.value = true;
  failed.value = false;
  resetPaging();
  try {
    tasks.value = await getTeamTasks(teamId.value, true, FETCH_LIMIT);
  } catch (error) {
    failed.value = true;
    tasks.value = [];
    console.error('[mobile][tasks] load failed', error);
  } finally {
    loading.value = false;
  }
}

/**
 * 详情加载：先用列表快照垫屏（避免空白/一直 loading），再换成详情接口结果。
 * 失败时保留快照 + 一行提示（`agent.taskDetailLoadFailed`，与 PC 同一句）。
 */
async function loadDetail(id: number): Promise<void> {
  detailLoading.value = true;
  detailError.value = '';
  detail.value = null;
  try {
    const fresh = await getTaskDetail(id);
    if (selectedTaskId.value === id) {
      detail.value = fresh;
    }
  } catch (error) {
    console.error('[mobile][tasks] detail load failed', error);
    if (selectedTaskId.value === id) {
      detailError.value = t('agent.taskDetailLoadFailed');
    }
  } finally {
    if (selectedTaskId.value === id) {
      detailLoading.value = false;
    }
  }
}

onMounted(load);

watch(teamId, () => {
  tasks.value = [];
  void load();
});

watch(selectedTaskId, (id) => {
  if (id === null) {
    detail.value = null;
    detailError.value = '';
    detailLoading.value = false;
    return;
  }
  void loadDetail(id);
}, { immediate: true });

function openTask(task: AgentTask): void {
  void router.push({ name: 'mobile-tasks', query: { ...route.query, task: String(task.id) } });
}

function closeDetail(): void {
  // 深链直接进详情时没有上一页，回退会离开应用，这时改为回列表。
  if (window.history.length > 1) {
    router.back();
    return;
  }
  void router.replace({ name: 'mobile-tasks' });
}

function showMoreOpen(): void {
  openVisible.value = nextVisibleCount(openVisible.value, openTasks.value.length);
}

function showMoreClosed(): void {
  closedVisible.value = nextVisibleCount(closedVisible.value, closedTasks.value.length);
}

function ownerLabel(task: AgentTask): string {
  return taskOwnerName(task, agentNameById.value);
}
</script>

<template>
  <MobileTaskDetailPanel
    v-if="selectedTaskId !== null"
    :task="viewTask"
    :loading="detailLoading"
    :error-text="detailError"
    :name-by-id="agentNameById"
    @back="closeDetail"
  />

  <section v-else class="mx-page">
    <header class="mx-page__header">
      <div class="mx-page__title-block">
        <h1 class="mx-page__title">{{ t('console.taskListTitle') }}</h1>
        <p class="mx-page__subtitle">
          {{ t('console.taskSummary', { count: tasks.length }) }}
        </p>
      </div>
    </header>

    <div class="mx-page__body">
      <p v-if="loading" class="mx-hint">{{ t('console.loadingTasks') }}</p>
      <template v-else-if="failed">
        <p class="mx-hint mx-hint--error">{{ t('console.tasksLoadFailed') }}</p>
        <button type="button" class="mx-tasks__retry" @click="load">{{ t('agent.taskEventsRetry') }}</button>
      </template>
      <p v-else-if="tasks.length === 0" class="mx-hint">{{ t('console.noTasks') }}</p>

      <template v-else>
        <section v-if="openTasks.length > 0" class="mx-tasks__group">
          <h2 class="mx-tasks__group-title">{{ t('mobile.tasksOpenCount', { count: openTasks.length }) }}</h2>
          <ul class="mx-tasks">
            <li v-for="task in visibleOpen" :key="task.id">
              <MobileTaskRow :task="task" :owner="ownerLabel(task)" @open="openTask(task)" />
            </li>
          </ul>
          <button
            v-if="openRemaining > 0"
            type="button"
            class="mx-tasks__more"
            @click="showMoreOpen"
          >
            {{ t('mobile.tasksShowMore', { count: openRemaining }) }}
          </button>
        </section>

        <p v-if="openTasks.length === 0" class="mx-tasks__all-done">
          {{ t('agent.taskFilterNoTasksDone') }}
        </p>

        <section v-if="closedTasks.length > 0" class="mx-tasks__group">
          <h2 class="mx-tasks__group-title">
            {{ t('mobile.tasksClosedCount', { count: closedTasks.length }) }}
          </h2>
          <ul class="mx-tasks">
            <li v-for="task in visibleClosed" :key="task.id">
              <MobileTaskRow :task="task" :owner="ownerLabel(task)" @open="openTask(task)" />
            </li>
          </ul>
          <button
            v-if="closedRemaining > 0"
            type="button"
            class="mx-tasks__more"
            @click="showMoreClosed"
          >
            {{ t('mobile.tasksShowMore', { count: closedRemaining }) }}
          </button>
        </section>

        <p v-if="truncated" class="mx-tasks__truncated">
          {{ t('mobile.tasksTruncated', { limit: FETCH_LIMIT }) }}
        </p>
      </template>
    </div>
  </section>
</template>

<style scoped>
.mx-tasks__group {
  margin-bottom: 18px;
}

.mx-tasks__group-title {
  margin: 0 0 6px;
  padding: 0 16px;
  color: var(--text-tertiary);
  font-size: 0.74rem;
  font-weight: 600;
  letter-spacing: 0.02em;
}

/* 通栏行自己带 1px 分割线，列表去掉默认样式与左右留白（设计稿的「无卡片」语言）。 */
.mx-tasks {
  margin: 0;
  padding: 0;
  list-style: none;
}

.mx-tasks__more,
.mx-tasks__retry {
  display: block;
  width: 100%;
  padding: 12px 16px;
  border: 0;
  background: transparent;
  color: var(--state-info);
  font: inherit;
  font-size: 0.84rem;
  text-align: center;
  -webkit-tap-highlight-color: transparent;
}

.mx-tasks__more:active,
.mx-tasks__retry:active {
  background: var(--surface-panel-muted);
}

.mx-tasks__all-done {
  margin: 12px 16px 18px;
  color: var(--text-tertiary);
  font-size: 0.84rem;
}

.mx-tasks__truncated {
  margin: 0 16px 16px;
  color: var(--text-tertiary);
  font-size: 0.74rem;
}
</style>
