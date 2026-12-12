<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import ChatMessageItem from './ChatMessageItem.vue';
import MobileImagePreview from './MobileImagePreview.vue';
import { buildMessageRows, messageKey } from './messageRows';
import { resolveSenderAvatarName } from './senderAvatarName';
import type { MessageInfo } from '../../../types';

/**
 * 手机端消息流（#501）。
 *
 * 三件事都在这里定，页面只管接线：
 * 1. **滚动**：首次进入 / 收到新消息时贴底；上翻到顶自动向页面要更早的一页，
 *    并且**在插入更早消息后把可视位置钉住**（否则列表会“跳”到历史中间）。
 * 2. **空态**：只有「加载完成 + 无错误 + 0 条消息」才显示空态，
 *    加载中/加载失败都不显示（有消息的房间绝不会出现空态）。
 * 3. **分组**：连续同一个人发言只在首条显示名字头像（见 `messageRows.ts`）。
 */
const props = withDefaults(defineProps<{
  messages: MessageInfo[];
  hasMoreHistory?: boolean;
  loadingHistory?: boolean;
  loadingInitial?: boolean;
  loadError?: string;
  /** #528：图片附件按 `(teamId, resourceId)` 拉内容；`null` 时只显示占位。 */
  teamId?: number | null;
  /**
   * #535：房间成员的「id → **内部名**（`agent.name`）」表。
   *
   * 头像按名字哈希取图（`avatar.ts`），PC 传内部名；手机端原先拿 `sender_display_name`
   * （展示名）取图 ⇒ 同一个人在两端头像不同。这里由页面把内部名传下来，列表层再交给气泡，
   * 保证「房间列表 / 消息流 / 成员卡」用的是同一套名字。
   */
  memberNames?: ReadonlyArray<{ id: number; name: string }>;
}>(), {
  hasMoreHistory: false,
  loadingHistory: false,
  loadingInitial: false,
  loadError: '',
  teamId: null,
  memberNames: () => [],
});

const emit = defineEmits<{
  loadOlder: [];
  retryLoad: [];
  /** 点某条消息的发送者（头像/名字）→ 交给页面去开该 Agent 的活动卡片（#514）。 */
  openAgent: [agentId: number];
}>();

/**
 * #535：`sender_id → 内部名`。头像按名字哈希取图，只有内部名与 PC 一致：
 * PC 用 `agent.name`，手机端原先用 `sender_display_name`（展示名）⇒ 两端不同图。
 */
const memberNameById = computed(() => {
  const map = new Map<number, string>();
  for (const member of props.memberNames) {
    if (typeof member?.id === 'number' && member.name) {
      map.set(member.id, member.name);
    }
  }
  return map;
});

/** 与 PC `MessageStream.resolveSenderStableName` 同口径（含 `-1`/`-2` 与查不到时的兜底）。 */
function avatarNameFor(senderId: number): string {
  return resolveSenderAvatarName(senderId, memberNameById.value.get(senderId));
}

/**
 * #528：全屏预览层放在列表这一层持有 —— 每个气泡各持一份状态会让「滑动切换」
 * 变成只能在单条消息内部翻页；在这里持有，点任意一张图进入的都是同一层覆盖物。
 */
const previewImages = ref<Array<{ url: string; filename: string }>>([]);
const previewIndex = ref(0);
const previewOpen = computed(() => previewImages.value.length > 0);

function openImagePreview(index: number, images: Array<{ url: string; filename: string }>): void {
  previewImages.value = images;
  previewIndex.value = index;
}

function closeImagePreview(): void {
  previewImages.value = [];
  previewIndex.value = 0;
}

const { t } = useI18n();

const viewportRef = ref<HTMLElement | null>(null);
const contentRef = ref<HTMLElement | null>(null);

const rows = computed(() => buildMessageRows(props.messages));
const isEmpty = computed(
  () => !props.loadingInitial && !props.loadError && props.messages.length === 0,
);

/** 距底部多少像素内算「跟手状态」：这个范围内收到新消息才自动贴底。 */
const NEAR_BOTTOM_PX = 96;
/** 距顶部多少像素内触发「加载更早」。 */
const NEAR_TOP_PX = 64;

function viewport(): HTMLElement | null {
  return viewportRef.value;
}

function distanceToBottom(): number {
  const element = viewport();
  if (!element) {
    return 0;
  }
  return element.scrollHeight - element.scrollTop - element.clientHeight;
}

function isNearBottom(): boolean {
  return distanceToBottom() <= NEAR_BOTTOM_PX;
}

async function scrollToBottom(smooth = false): Promise<void> {
  await nextTick();
  const element = viewport();
  if (!element) {
    return;
  }
  element.scrollTo({ top: element.scrollHeight, behavior: smooth ? 'smooth' : 'auto' });
}

function onScroll(): void {
  const element = viewport();
  if (!element) {
    return;
  }
  if (element.scrollTop > NEAR_TOP_PX) {
    return;
  }
  if (!props.hasMoreHistory || props.loadingHistory) {
    return;
  }
  emit('loadOlder');
}

let previousFirstKey: string | null = null;
let previousCount = 0;

/**
 * 数据变化时决定「要不要跟着滚」：
 * - 首条变了且条数变多 ⇒ 上面插入了历史，**保住当前可视位置**（scrollHeight 差补进 scrollTop）；
 * - 否则条数变多且原本就在底部附近 ⇒ 贴底（新消息）。
 * 用 `flush: 'pre'`：回调跑在 DOM 更新之前，`scrollHeight` 还是旧值，才能算出插入了多少高度。
 */
watch(
  () => props.messages,
  async (next) => {
    const element = viewport();
    const nextFirstKey = next.length > 0 ? messageKey(next[0]) : null;
    const grew = next.length > previousCount;
    const prepended = grew && previousFirstKey !== null && nextFirstKey !== previousFirstKey;
    const wasNearBottom = isNearBottom();
    const beforeHeight = element?.scrollHeight ?? 0;
    const beforeTop = element?.scrollTop ?? 0;

    previousFirstKey = nextFirstKey;
    previousCount = next.length;

    if (!element || !grew) {
      return;
    }
    if (prepended) {
      await nextTick();
      element.scrollTop = element.scrollHeight - beforeHeight + beforeTop;
      return;
    }
    if (wasNearBottom) {
      await scrollToBottom();
    }
  },
  { flush: 'pre' },
);

onMounted(() => {
  previousFirstKey = props.messages.length > 0 ? messageKey(props.messages[0]) : null;
  previousCount = props.messages.length;
  void scrollToBottom();
});

defineExpose({ scrollToBottom, isNearBottom });
</script>

<template>
  <div ref="viewportRef" class="mx-stream" role="log" aria-live="polite" @scroll.passive="onScroll">
    <div ref="contentRef" class="mx-stream__content">
      <p v-if="loadingHistory" class="mx-stream__hint">{{ t('chat.loadingOlderMessages') }}</p>

      <p v-if="loadingInitial" class="mx-stream__hint">{{ t('chat.loadingMessages') }}</p>

      <div v-else-if="loadError" class="mx-stream__error">
        <p class="mx-stream__hint mx-hint--error">{{ loadError }}</p>
        <button type="button" class="mx-stream__retry" @click="emit('retryLoad')">
          {{ t('common.refresh') }}
        </button>
      </div>

      <p v-else-if="isEmpty" class="mx-stream__empty">{{ t('message.noMessage') }}</p>

      <ChatMessageItem
        v-for="row in rows"
        :key="row.key"
        :message="row.message"
        :show-sender="row.showSender"
        :show-avatar="row.showAvatar"
        :team-id="props.teamId"
        :avatar-name="avatarNameFor(row.message.sender_id)"
        @open-agent="emit('openAgent', $event)"
        @open-image="openImagePreview"
      />
    </div>

    <MobileImagePreview
      v-if="previewOpen"
      :images="previewImages"
      :start-index="previewIndex"
      @close="closeImagePreview"
    />
  </div>
</template>

<style scoped>
.mx-stream {
  flex: 1 1 auto;
  min-height: 0;
  padding: 12px 14px;
  overflow-y: auto;
  overscroll-behavior-y: contain;
  -webkit-overflow-scrolling: touch;
}

.mx-stream__content {
  display: flex;
  flex-direction: column;
  justify-content: flex-end;
  min-height: 100%;
}

.mx-stream__hint {
  margin: 6px 0 10px;
  color: var(--text-tertiary);
  font-size: 0.74rem;
  text-align: center;
}

.mx-stream__hint--muted {
  margin-top: 0;
  opacity: 0.7;
}

.mx-stream__empty {
  margin: auto;
  padding: 40px 0;
  color: var(--text-tertiary);
  font-size: 0.86rem;
  text-align: center;
}

.mx-stream__error {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
  margin: 24px 0;
}

.mx-stream__retry {
  padding: 7px 18px;
  border: 1px solid var(--border-default);
  border-radius: 999px;
  background: var(--surface-panel);
  color: var(--text-secondary);
  font-size: 0.8rem;
  -webkit-tap-highlight-color: transparent;
}

.mx-stream__retry:active {
  background: var(--surface-panel-muted);
}
</style>
