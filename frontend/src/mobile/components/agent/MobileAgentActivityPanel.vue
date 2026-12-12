<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { escalateMessageToImmediate, getAgentActivitiesPage, superviseAgent } from '../../../api';
import AgentActivityItem from '../../../components/agent/AgentActivityItem.vue';
import PendingMessageDock from '../../../components/chat/pending/PendingMessageDock.vue';
import { useAgentPendingMessages } from '../../../composables/useAgentPendingMessages';
import { useStickToBottom } from '../../../composables/useStickToBottom';
import { useAgentActivities } from '../../../realtime/selectors';
import type { AgentActivity } from '../../../types';
import MobileChatComposer from '../chat/MobileChatComposer.vue';
import { describeRejectedImages } from '../chat/imageNotice';
import {
  MAX_CHAT_IMAGE_SIZE_MB,
  useChatImageAttachments,
} from '../../../composables/useChatImageAttachments';
import SettingsSection from '../settings/SettingsSection.vue';
import { hasMoreActivities } from './agentCardView';

/**
 * 手机端「运行活动」面板（#514）。
 *
 * 与 PC `AgentActivityPanel` + `AgentActivityDialog` 对齐同一套模型：
 * - 列表按 `id` 升序排列（旧在上、新在下），自动贴底跟随；
 * - 向上滚动到顶部时自动加载更早一页（`before_id` 游标），并保持滚动位置不跳；
 * - 实时活动通过 `useAgentActivities` 合并更新；
 * - 底部提供待读督导区（`PendingMessageDock`）与指令输入框（`superviseAgent`）。
 */
const props = withDefaults(defineProps<{
  agentId: number;
  teamId?: number | null;
}>(), {
  teamId: null,
});

const { t } = useI18n();

const PAGE_SIZE = 20;

const listRef = ref<HTMLElement | null>(null);
const contentRef = ref<HTMLElement | null>(null);
const activities = ref<AgentActivity[]>([]);
const realtimeActivities = useAgentActivities(() => props.agentId);
const loading = ref(false);
const loadingMore = ref(false);
const failed = ref(false);
const hasMore = ref(false);
let lastScrollTop = 0;

const superviseDraft = ref('');
const supervising = ref(false);
const superviseError = ref('');

/**
 * #528：督导指令也支持带图（设计 §3.2 —— 房间对话页与 Agent 督导页共用同一个 composer，
 * 这里同样在「真正发消息的那一层」持有图片状态机）。
 */
const superviseImages = useChatImageAttachments();

const superviseCanSend = computed(() => superviseImages.canSend(superviseDraft.value));

const superviseImageNotice = computed(() => describeRejectedImages(
  superviseImages.rejected.value,
  t,
  MAX_CHAT_IMAGE_SIZE_MB,
));

function handleAddImages(files: File[]): void {
  superviseImages.addFiles(files);
}

function handleRemoveImage(localId: string): void {
  superviseImages.remove(localId);
}

function handleRetryImage(localId: string): void {
  const currentTeamId = props.teamId ?? null;
  if (currentTeamId === null) {
    return;
  }
  void superviseImages.retryUpload(currentTeamId, localId);
}

const stickToBottom = useStickToBottom();

const pendingState = useAgentPendingMessages({
  agentId: () => props.agentId,
  teamId: () => props.teamId ?? null,
  open: () => true,
});
const pendingItems = pendingState.pendingItems;
const escalatingPendingIds = ref<number[]>([]);

watch(
  () => pendingItems.value.length,
  () => {
    stickToBottom.notifyContentChanged();
  },
  { flush: 'post' },
);

/** 合并 HTTP 快照与 WS 实时推送，后写入的实时数据覆盖同 id 旧快照；按 id 升序排列（与 PC 一致）。 */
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
    .sort((left, right) => left.id - right.id);
});

const canLoadMore = computed(() => hasMoreActivities(hasMore.value, activities.value.length));

async function load(): Promise<void> {
  loading.value = true;
  failed.value = false;
  activities.value = [];
  hasMore.value = false;
  lastScrollTop = 0;
  try {
    const page = await getAgentActivitiesPage(props.agentId, { limit: PAGE_SIZE });
    activities.value = [...page.activities].sort((left, right) => left.id - right.id);
    hasMore.value = page.hasMore;
    await nextTick();
    stickToBottom.scrollToLatest();
  } catch (error) {
    failed.value = true;
    console.error('[mobile][agent-card] activities load failed', error);
  } finally {
    loading.value = false;
  }
}

async function loadMore(): Promise<void> {
  const oldest = activities.value[0];
  const listEl = listRef.value;
  if (!oldest || loadingMore.value || !canLoadMore.value) {
    return;
  }
  const prevHeight = listEl?.scrollHeight ?? 0;
  const prevScrollTop = listEl?.scrollTop ?? 0;
  loadingMore.value = true;
  try {
    const page = await getAgentActivitiesPage(props.agentId, {
      limit: PAGE_SIZE,
      beforeId: oldest.id,
    });
    const seen = new Set(activities.value.map((item) => item.id));
    const older = page.activities.filter((item) => !seen.has(item.id));
    if (older.length > 0) {
      activities.value = [...older, ...activities.value].sort((left, right) => left.id - right.id);
      await nextTick();
      if (listEl && listRef.value === listEl) {
        listEl.scrollTop = listEl.scrollHeight - prevHeight + prevScrollTop;
        lastScrollTop = listEl.scrollTop;
      }
    }
    hasMore.value = page.hasMore;
  } catch (error) {
    console.error('[mobile][agent-card] activities load more failed', error);
  } finally {
    loadingMore.value = false;
  }
}

function handleScroll(): void {
  const listEl = listRef.value;
  if (!listEl) {
    return;
  }
  const currentScrollTop = listEl.scrollTop;
  const scrollingUp = currentScrollTop < lastScrollTop;
  lastScrollTop = currentScrollTop;
  if (scrollingUp && currentScrollTop <= 24) {
    void loadMore();
  }
}

async function handlePendingEscalate(dbId: number): Promise<void> {
  const roomId = pendingState.controlRoomId.value;
  if (roomId === null || escalatingPendingIds.value.includes(dbId)) {
    return;
  }
  escalatingPendingIds.value = [...escalatingPendingIds.value, dbId];
  try {
    await escalateMessageToImmediate(roomId, dbId);
  } catch (error) {
    console.error(error);
  } finally {
    escalatingPendingIds.value = escalatingPendingIds.value.filter((id) => id !== dbId);
  }
}

async function sendSupervise(): Promise<void> {
  const text = superviseDraft.value.trim();
  const hasImages = superviseImages.items.value.length > 0;
  if (supervising.value || (!text && !hasImages)) {
    return;
  }
  supervising.value = true;
  superviseError.value = '';

  // 与房间对话页同一口径：发送时机统一上传，失败保留草稿与已选图片（可重试，不重传已成功项）。
  let resourceIds: number[] = [];
  if (hasImages) {
    const currentTeamId = props.teamId ?? null;
    if (currentTeamId === null) {
      superviseError.value = t('chat.imageUploadFailed');
      supervising.value = false;
      return;
    }
    const uploaded = await superviseImages.uploadAll(currentTeamId);
    if (uploaded.failed.length > 0) {
      superviseError.value = t('chat.imageUploadFailed');
      supervising.value = false;
      return;
    }
    resourceIds = uploaded.resourceIds;
  }

  try {
    const result = await superviseAgent(props.agentId, text, true, resourceIds);
    superviseDraft.value = '';
    superviseImages.clear();
    if (result && typeof result.room_id === 'number') {
      pendingState.notifyControlRoom(result.room_id);
    }
    await nextTick();
    stickToBottom.scrollToLatest();
  } catch (error) {
    superviseError.value = error instanceof Error ? error.message : String(error);
  } finally {
    supervising.value = false;
  }
}

watch(
  () => [listRef.value, contentRef.value] as const,
  ([listEl, contentEl]) => {
    stickToBottom.bind(listEl ?? null, contentEl ?? null);
  },
  { flush: 'post', immediate: true },
);

onBeforeUnmount(() => {
  // 预览用的 blob: 地址必须显式释放（#528 §4.1）。
  superviseImages.dispose();
});

onMounted(load);
watch(() => props.agentId, () => void load());
</script>

<template>
  <div class="mx-activity-pane">
    <div ref="listRef" class="mx-activity-scroll" @scroll="handleScroll">
      <div class="mx-agent-panel">
        <p v-if="loading" class="mx-hint">{{ t('agent.loadingActivities') }}</p>
        <SettingsSection v-else-if="failed">
          <p class="mx-hint mx-hint--error">{{ t('agent.loadFailed') }}</p>
          <button type="button" class="mx-cell-action mx-cell-action--primary mx-agent-panel__retry" @click="load">
            {{ t('common.refresh') }}
          </button>
        </SettingsSection>
        <p v-else-if="visibleActivities.length === 0 && !pendingItems.length" class="mx-hint">
          {{ t('agent.noActivities') }}
        </p>

        <div v-else ref="contentRef" class="mx-section">
          <p v-if="loadingMore" class="mx-hint">{{ t('agent.loadingEarlierActivities') }}</p>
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
        </div>
      </div>
    </div>

    <PendingMessageDock
      v-if="pendingItems.length > 0"
      :items="pendingItems"
      :escalating-ids="escalatingPendingIds"
      @escalate="handlePendingEscalate"
    />

    <MobileChatComposer
      v-model="superviseDraft"
      chrome="wechat"
      :sending="supervising"
      :send-error="superviseError"
      :attachments="superviseImages.items.value"
      :can-send="superviseCanSend"
      :image-notice="superviseImageNotice"
      :placeholder="t('agent.supervise.mobilePlaceholder')"
      :send-label="t('agent.supervise.send')"
      @submit="sendSupervise"
      @add-images="handleAddImages"
      @remove-image="handleRemoveImage"
      @retry-image="handleRetryImage"
    />
  </div>
</template>

<style scoped>
.mx-activity-pane {
  flex: 1 1 auto;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.mx-activity-scroll {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  -webkit-overflow-scrolling: touch;
  padding: 8px 12px 10px;
}

.mx-activity-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.mx-activity :deep(.agent-activity-item) {
  padding: 8px 10px;
}

.mx-activity :deep(.agent-activity-item__row) {
  flex-wrap: wrap;
}

/* 模型推理行保持单行：空间不足时压缩中间的模型名徽标（省略号截断），避免 token 数换行。 */
.mx-activity[data-type='llm_infer'] :deep(.agent-activity-item__row) {
  flex-wrap: nowrap;
}

.mx-activity[data-type='llm_infer'] :deep(.agent-activity-item__chip) {
  display: inline-block;
  flex: 0 1 auto;
  min-width: 0;
  line-height: 17px;
}

/* #537 思考条目：✓ 与 💭 正文保持同一行（与 PC 一致），长文本在正文块内折行。
   上面的 `wrap` 是给其它类型（长 chip / summary）留的，不能一刀切删，所以按 data-type 定向覆盖。 */
.mx-activity[data-type='reasoning'] :deep(.agent-activity-item__row) {
  flex-wrap: nowrap;
}

/* #537 思考条目续行缩进：💭 是正文里的行内首字符，块内换行时续行会退回块左边界，
   首行文字就比续行右移一个标记宽度（实测 17px = 💭 14 + 间距 3）。
   这里用悬挂缩进把两者拉到同一条竖线：容器左内边距 = 标记列宽，首行再反向缩进同样宽度，
   💭 正好挂在左内边距里。列宽用变量两处共用，改值只改一处。
   只在本文件的 `.mx-activity` 作用域内生效——PC 端组件不加任何规则，视觉零变化。 */
.mx-activity[data-type='reasoning'] :deep(.agent-activity-item__reasoning) {
  --reasoning-mark-width: 14px;
  --reasoning-mark-gap: 3px;
  padding-left: calc(var(--reasoning-mark-width) + var(--reasoning-mark-gap));
  text-indent: calc(-1 * (var(--reasoning-mark-width) + var(--reasoning-mark-gap)));
}

/* 标记占固定宽的列（不靠字形宽度撑），否则换平台/字号时列宽漂移、续行又对不齐。
   只约束布局宽度，不裁剪字形（不设 overflow），宽 1px 也不吃掉文字。 */
.mx-activity[data-type='reasoning'] :deep(.agent-activity-item__reasoning-mark) {
  display: inline-block;
  width: var(--reasoning-mark-width);
  margin-right: var(--reasoning-mark-gap);
  text-align: center;
}

.mx-activity :deep(.agent-activity-item__chat-reply-toggle) {
  min-height: 32px;
  padding: 4px 10px;
}
</style>
