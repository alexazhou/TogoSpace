<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { getAgentActivitiesPage } from '../../../api';
import type { AgentActivity } from '../../../types';
import {
  activityTitle,
  computeToolName,
  displayToolName,
  formatActivityTime,
  formatDuration,
  shouldShowToolName,
} from '../../../components/agent/activity/activityViewModel';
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

const { t } = useI18n();

/** 与 PC `AgentActivityPanel` 的 ACTIVITY_PAGE_SIZE 同量级：一屏 20 条，翻页用 before_id。 */
const PAGE_SIZE = 20;

const activities = ref<AgentActivity[]>([]);
const loading = ref(false);
const loadingMore = ref(false);
const failed = ref(false);
const hasMore = ref(false);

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

    <SettingsSection v-else :title="t(agentCardTabLabelKey('activities'))">
      <ul class="mx-agent-panel__list">
        <li
          v-for="activity in activities"
          :key="activity.id"
          class="mx-activity"
          :data-status="activity.status"
          :data-type="activity.activity_type"
        >
          <div class="mx-activity__main">
            <p class="mx-activity__title">{{ titleOf(activity) }}</p>
            <p v-if="toolNameOf(activity)" class="mx-activity__tool">{{ toolNameOf(activity) }}</p>
            <p v-if="activityErrorText(activity)" class="mx-activity__error">
              {{ activityErrorText(activity) }}
            </p>
            <p class="mx-activity__meta">
              <time v-if="timeOf(activity)" :datetime="activity.started_at ?? undefined">{{ timeOf(activity) }}</time>
              <span v-if="durationOf(activity)" class="mx-activity__duration">{{ durationOf(activity) }}</span>
            </p>
          </div>
          <span class="mx-activity__state" :data-status="activity.status">
            {{ t(activityStateLabelKey(activity.status)) }}
          </span>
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
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 14px;
  border-top: 1px solid var(--border-subtle);
}

.mx-activity:first-child {
  border-top: 0;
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
