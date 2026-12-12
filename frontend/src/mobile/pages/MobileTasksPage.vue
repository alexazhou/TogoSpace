<script setup lang="ts">
import { computed, onMounted, ref, useTemplateRef, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRoute, useRouter } from 'vue-router';
import { getTaskDetail, getTeamTasks } from '../../api';
import { getAgentAvatarUrl } from '../../avatar';
import { useTeamAgents } from '../../realtime/selectors';
import { displayName } from '../../utils';
import type { AgentTask } from '../../types';
import { useKeyboardViewport } from '../composables/useKeyboardViewport';
import { useMobileBack } from '../composables/useMobileBack';
import { useMobileRuntime } from '../composables/useMobileRuntime';
import { usePullToRefresh } from '../composables/usePullToRefresh';
import MobilePullRefresh from '../components/MobilePullRefresh.vue';
import MobileThemeButton from '../components/MobileThemeButton.vue';
import MobileTaskDetailPanel from '../components/tasks/MobileTaskDetailPanel.vue';
import MobileTaskRow from '../components/tasks/MobileTaskRow.vue';
import {
  FETCH_LIMIT,
  PAGE_STEP,
  TASK_FILTERS,
  filterTasks,
  groupTasks,
  maybeTruncated,
  nextVisibleCount,
  normalizeTaskFilter,
  remainingCount,
  taskFilterCounts,
  taskOwnerName,
  visibleSlice,
  type TaskFilter,
} from '../components/tasks/taskView';

/**
 * 手机端「任务」tab（#492 第三个 tab，#502 补列表可用性与详情）。
 *
 * 数据全部复用 PC 同一套接口（`GET /teams/{id}/tasks.json`、`GET /tasks/{id}.json`），
 * 不新增接口、不做写操作；状态文案复用 `agent.taskStatus.*`，不新造中文。
 *
 * 列表与详情是**同一条路由链上的两级**：`/tasks` 与 `/tasks/:taskId`，两条路由共用本组件，
 * `taskId` 由路由 prop 传入。详情走路由而不是页内 query，是因为「详情隐藏底部 tab」只能通过
 * `route.meta.hideTabBar` 表达（`MobileApp.vue` 只认这一个通道）。
 */
const props = defineProps<{ taskId?: number }>();

const { t } = useI18n();
const router = useRouter();
const route = useRoute();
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

/** 头像按 **原始 name** 取（`getAgentAvatarUrl` 的哈希规则用 name，不是展示名）。 */
const agentKeyById = computed(() => {
  const map = new Map<number, string>();
  for (const agent of agents.value) {
    if (typeof agent.id === 'number' && agent.name) {
      map.set(agent.id, agent.name);
    }
  }
  return map;
});

/**
 * 当前筛选档（#508）。**放在路由 query 里**，不放组件内部 state：
 * 详情是另一条路由记录（`/tasks/:taskId`），组件实例会被重建；只有 query 才能
 * 「进详情 → 返回」后原样恢复筛选。query 不改变 `router.ts` 的任何路由条目。
 */
const activeFilter = computed<TaskFilter>(() => normalizeTaskFilter(route.query.filter));
const filterCounts = computed(() => taskFilterCounts(tasks.value));

const filteredTasks = computed(() => filterTasks(tasks.value, activeFilter.value));
const grouped = computed(() => groupTasks(filteredTasks.value));
const openTasks = computed(() => grouped.value.open);
const closedTasks = computed(() => grouped.value.closed);

const visibleOpen = computed(() => visibleSlice(openTasks.value, openVisible.value));
const visibleClosed = computed(() => visibleSlice(closedTasks.value, closedVisible.value));
const openRemaining = computed(() => remainingCount(openTasks.value, openVisible.value));
const closedRemaining = computed(() => remainingCount(closedTasks.value, closedVisible.value));

/** 是否疑似被后端 limit 截断（拿满即视为「可能还有更早的任务」）。 */
const truncated = computed(() => maybeTruncated(tasks.value.length, FETCH_LIMIT));

const selectedTaskId = computed<number | null>(() => {
  const id = props.taskId;
  return typeof id === 'number' && Number.isInteger(id) && id > 0 ? id : null;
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

/**
 * 下拉刷新（#523）：触发的是页面既有的 `load`（同一份 `getTeamTasks` + 重置分批游标），
 * 不新造接口；失败重试按钮与筛选 chip 一条都不动。
 */
const { containerRef, distance, armed, refreshing, threshold } = usePullToRefresh({
  onRefresh: load,
  threshold: 64,
  maxPull: 96,
});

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

// 换档等于换一份列表：分批计数必须归零，否则「新档 3 条」会沿用上一档的 30 条游标（看不出问题，
// 但一旦某档超过一屏就会漏掉「显示更多」）。读屏与视觉上的选中态由 chip 的 aria-pressed 表达。
watch(activeFilter, () => {
  resetPaging();
});

const closeDetail = useMobileBack({ name: 'mobile-tasks' });

function openTask(task: AgentTask): void {
  void router.push({ name: 'mobile-task-detail', params: { taskId: String(task.id) } });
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

/** 负责人头像：优先进详情接口给的持棒人，其次执行人；取不到原始 name 就不渲染头像。 */
function avatarOf(task: AgentTask): string {
  const id = task.current_owner_id ?? task.assignee_id;
  if (typeof id !== 'number') {
    return '';
  }
  const name = agentKeyById.value.get(id);
  return name ? getAgentAvatarUrl(name) : '';
}

/** chip 文案：`all` 复用既有 `agent.taskFilterAll`，另两档不新造状态名。 */
function filterLabel(filter: TaskFilter): string {
  if (filter === 'open') {
    // 「在办」与分组标题同一口径（未结束）；#515 之前这里用 `agent.taskStatus.IN_PROGRESS`
    // （进行中），与分组「在办 N 个」不是同一集合，会自相矛盾。
    return t('agent.taskFilterOpen');
  }
  if (filter === 'review') {
    return t('agent.taskChipReview');
  }
  return t('agent.taskFilterAll');
}

/**
 * 切档写进 query：`all` 不留参数（地址干净），其余写 `?filter=`。
 * 用 `replace` 而不是 `push`——用户点筛选不该在返回栈里堆一层，「返回」仍是一次回上一页。
 */
function selectFilter(filter: TaskFilter): void {
  if (filter === activeFilter.value) {
    return;
  }
  void router.replace({
    name: 'mobile-tasks',
    query: filter === 'all' ? {} : { filter },
  });
}
  useKeyboardViewport(useTemplateRef<HTMLElement>('pageRef'));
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

  <section v-else ref="pageRef" class="mx-page">
    <!-- 头部一条到底：标题 + 条数 + 主题切换 + 筛选 chips（不再叠「顶栏 / 标题条」两层）。
         **不给团队切换**——任务列表跟随当前团队，在这一页切团队只会让人分不清看到的是哪队任务；
         也**不给搜索与新建任务**（搜索后端无接口、手机端无新建任务能力，放上去是空壳）。 -->
    <header class="mx-page__header mx-tasks__header">
      <div class="mx-tasks__header-row">
        <div class="mx-page__title-block">
          <h1 class="mx-page__title">{{ t('console.taskListTitle') }}</h1>
          <p class="mx-page__subtitle">
            {{ t('console.taskSummary', { count: tasks.length }) }}
          </p>
        </div>
        <MobileThemeButton />
      </div>

      <!-- 筛选 chips（#508）：三档 + **真实条数**，数字与切档后列表条数同源（见 taskFilterCounts）。
           加载中/失败时不渲染，避免显示一排 0 让人以为「真的没有任务」。 -->
      <div
        v-if="!loading && !failed && tasks.length > 0"
        class="mx-filters"
        role="group"
        :aria-label="t('console.taskListTitle')"
      >
        <button
          v-for="filter in TASK_FILTERS"
          :key="filter"
          type="button"
          class="mx-filters__chip"
          :class="{ 'mx-filters__chip--active': activeFilter === filter }"
          :aria-pressed="activeFilter === filter"
          @click="selectFilter(filter)"
        >
          {{ filterLabel(filter) }}
          <span class="mx-filters__count">({{ filterCounts[filter] }})</span>
        </button>
      </div>
    </header>

    <div ref="containerRef" class="mx-page__body">
      <MobilePullRefresh
        :distance="distance"
        :armed="armed"
        :refreshing="refreshing"
        :threshold="threshold"
      />
      <p v-if="loading" class="mx-hint">{{ t('console.loadingTasks') }}</p>
      <template v-else-if="failed">
        <p class="mx-hint mx-hint--error">{{ t('console.tasksLoadFailed') }}</p>
        <button type="button" class="mx-tasks__retry" @click="load">{{ t('agent.taskEventsRetry') }}</button>
      </template>
      <p v-else-if="tasks.length === 0" class="mx-hint">{{ t('console.noTasks') }}</p>
      <!-- 有数据但当前档为空：必须与「真的没有任务」分开说，否则用户会以为任务被删了 -->
      <p v-else-if="filteredTasks.length === 0" class="mx-hint">{{ t('agent.taskFilterEmpty') }}</p>

      <template v-else>
        <!-- 两个分组都渲染：某组为空时在**该组内**说「暂无」，不在两组之间说一句会与另一组行数矛盾的话 -->
        <section class="mx-tasks__group">
          <h2 class="mx-tasks__group-title">{{ t('agent.taskListOpenCount', { count: openTasks.length }) }}</h2>
          <p v-if="openTasks.length === 0" class="mx-tasks__group-empty">
            {{ t('agent.taskListActiveEmpty') }}
          </p>
          <template v-else>
            <ul class="mx-tasks">
              <li v-for="task in visibleOpen" :key="task.id">
                <MobileTaskRow
                  :task="task"
                  :owner="ownerLabel(task)"
                  :avatar-url="avatarOf(task)"
                  @open="openTask(task)"
                />
              </li>
            </ul>
            <button
              v-if="openRemaining > 0"
              type="button"
              class="mx-tasks__more"
              @click="showMoreOpen"
            >
              {{ t('agent.taskListShowMore', { count: openRemaining }) }}
            </button>
          </template>
        </section>

        <section class="mx-tasks__group">
          <h2 class="mx-tasks__group-title">
            {{ t('agent.taskListClosedCount', { count: closedTasks.length }) }}
          </h2>
          <p v-if="closedTasks.length === 0" class="mx-tasks__group-empty">
            {{ t('agent.taskListClosedEmpty') }}
          </p>
          <template v-else>
            <ul class="mx-tasks">
              <li v-for="task in visibleClosed" :key="task.id">
                <MobileTaskRow
                  :task="task"
                  :owner="ownerLabel(task)"
                  :avatar-url="avatarOf(task)"
                  @open="openTask(task)"
                />
              </li>
            </ul>
            <button
              v-if="closedRemaining > 0"
              type="button"
              class="mx-tasks__more"
              @click="showMoreClosed"
            >
              {{ t('agent.taskListShowMore', { count: closedRemaining }) }}
            </button>
          </template>
        </section>

        <p v-if="truncated" class="mx-tasks__truncated">
          {{ t('agent.taskListTruncated', { limit: FETCH_LIMIT }) }}
        </p>
      </template>
    </div>
  </section>
</template>

<style scoped>
/* 合并头部：标题行 + 筛选 chips 合成一条，只画一道下边框。
   基础内边距来自 `.mx-page__header`（含 `--mx-safe-top`），这里只把方向改成竖排。 */
.mx-tasks__header {
  flex-direction: column;
  align-items: stretch;
  gap: 12px;
}

.mx-tasks__header-row {
  display: flex;
  align-items: center;
  gap: 10px;
}

.mx-tasks__header-row .mx-page__title-block {
  flex: 1 1 auto;
}

/* 筛选 chips（#508）：胶囊 + 真实条数；选中态用既有 info 色实心，不用装饰色。
   #515 两处修正：
   1) `flex: 0 0 auto` —— 缺这一行时它是可压缩的 flex item，列表一长（实测 484 条）就被
      压到 8px 内容高，chip 只剩 14px、底边被 `overflow` 裁掉，看起来像「chips 被切了一半」；
      条数少时不会出现，所以只有在真实积压数据上才暴露。
   2) 左右留白跟随头部（16px）——chips 现在是标题行下面的同一块头部内容，
      与标题左对齐；列表文字仍在自己那一列（body 12 + 行内 16）。 */
.mx-filters {
  display: flex;
  flex: 0 0 auto;
  gap: 8px;
  overflow-x: auto;
  scrollbar-width: none;
}

.mx-filters::-webkit-scrollbar {
  display: none;
}

.mx-filters__chip {
  flex: 0 0 auto;
  padding: 6px 13px;
  border: 1px solid var(--mx-row-divider);
  border-radius: 999px;
  background: transparent;
  color: var(--text-secondary);
  font: inherit;
  font-size: 0.78rem;
  white-space: nowrap;
  -webkit-tap-highlight-color: transparent;
}

.mx-filters__chip:active {
  background: var(--surface-panel-muted);
}

.mx-filters__chip--active {
  border-color: transparent;
  background: var(--state-info);
  color: var(--text-on-accent, #fff);
  font-weight: 600;
}

.mx-filters__count {
  margin-left: 2px;
  font-variant-numeric: tabular-nums;
}

.mx-tasks__group {
  margin: 14px 14px 0;
}

.mx-tasks__group-title {
  margin: 0 0 6px;
  padding: 0 4px;
  color: var(--text-tertiary);
  font-size: 0.76rem;
  font-weight: 600;
  letter-spacing: 0.02em;
}

/* iOS Inset Grouped 列表卡片 */
.mx-tasks {
  margin: 0;
  padding: 0;
  list-style: none;
  border-radius: 14px;
  background: var(--surface-panel);
  border: 1px solid var(--panel-border, var(--border-subtle));
  overflow: hidden;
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

/* 组内空态：只在该组自己的标题下面说「暂无」，与另一组的行数不冲突 */
.mx-tasks__group-empty {
  margin: 0;
  padding: 10px 16px 14px;
  color: var(--text-tertiary);
  font-size: 0.84rem;
}

.mx-tasks__truncated {
  margin: 0 16px 16px;
  color: var(--text-tertiary);
  font-size: 0.74rem;
}
</style>
