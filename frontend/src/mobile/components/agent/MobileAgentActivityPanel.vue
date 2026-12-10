<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { getAgentActivitiesPage } from '../../../api';
import AgentActivityItem from '../../../components/agent/AgentActivityItem.vue';
import { useAgentActivities } from '../../../realtime/selectors';
import type { AgentActivity } from '../../../types';
import SettingsSection from '../settings/SettingsSection.vue';
import { hasMoreActivities } from './agentCardView';

/**
 * 手机端「运行活动」面板（#514）。
 *
 * 数据走 PC 同一个接口 `GET /agents/<id>/activities.json`（`getAgentActivitiesPage`，
 * `exclude=AGENT_STATE` 由 api 层固定），展示直接复用 PC 的 `AgentActivityItem`，
 * 滚动到底部哨兵时自动加载更早一页（`before_id` 游标分页）。
 */
const props = defineProps<{ agentId: number }>();

const { t } = useI18n();

/** 与 PC `AgentActivityPanel` 的 ACTIVITY_PAGE_SIZE 同量级：一屏 20 条，翻页用 before_id。 */
const PAGE_SIZE = 20;

const activities = ref<AgentActivity[]>([]);
const realtimeActivities = useAgentActivities(() => props.agentId);
const loading = ref(false);
const loadingMore = ref(false);
const failed = ref(false);
const hasMore = ref(false);
const sentinelRef = ref<HTMLElement | null>(null);
let observer: IntersectionObserver | null = null;

/** 合并首屏/翻页拉取的 HTTP 快照与 WS 实时推送，后写入的实时数据覆盖同 id 旧快照；按 id 降序排列。 */
const visibleActivities = computed(() => {
  const merged = new Map<number, AgentActivity>();
  for (const activity of activities.value) {
    merged.set(activity.id, activity);
  }
  for (const activity of realtimeActivities.value) {
    merged.set(activity.id, activity);
  }
  return [...merged.values()]
    .filter((activity) => activity.activity_type !== 'agent_state')
    .sort((left, right) => right.id - left.id);
});

const canLoadMore = computed(() => hasMoreActivities(hasMore.value, activities.value.length));

async function load(): Promise<void> {
  loading.value = true;
  failed.value = false;
  activities.value = [];
  hasMore.value = false;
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
  if (!last || loadingMore.value || !canLoadMore.value) {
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

function teardownObserver(): void {
  observer?.disconnect();
  observer = null;
}

watch(
  [sentinelRef, canLoadMore],
  ([el, more]) => {
    teardownObserver();
    if (!el || !more || typeof IntersectionObserver === 'undefined') {
      return;
    }
    observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          void loadMore();
        }
      },
      { rootMargin: '120px 0px' },
    );
    observer.observe(el);
  },
  { flush: 'post' },
);

onBeforeUnmount(teardownObserver);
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
    <p v-else-if="visibleActivities.length === 0" class="mx-hint">{{ t('agent.noActivities') }}</p>

    <div v-else class="mx-section">
      <ul class="mx-agent-panel__list mx-activity-list">
        <li
          v-for="activity in visibleActivities"
          :key="activity.id"
          class="mx-activity"
          :data-status="activity.status"
          :data-type="activity.activity_type"
        >
          <AgentActivityItem :activity="activity" />
        </li>
      </ul>

      <div v-if="canLoadMore" ref="sentinelRef" class="mx-activity-sentinel" aria-hidden="true">
        <p v-if="loadingMore" class="mx-hint">{{ t('agent.loadingEarlierActivities') }}</p>
      </div>
    </div>
  </div>
</template>

<style scoped>
.mx-activity-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.mx-activity-sentinel {
  min-height: 1px;
  padding: 6px 0;
}

.mx-activity :deep(.agent-activity-item) {
  padding: 10px 12px;
}

.mx-activity :deep(.agent-activity-item__row) {
  flex-wrap: wrap;
}

.mx-activity :deep(.agent-activity-item__chat-reply-toggle) {
  min-height: 32px;
  padding: 4px 10px;
}
</style>
