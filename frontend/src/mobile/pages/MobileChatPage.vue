<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, useTemplateRef, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRouter } from 'vue-router';
import MobileChatComposer from '../components/chat/MobileChatComposer.vue';
import MobileBackButton from '../components/MobileBackButton.vue';
import MobileMessageList from '../components/chat/MobileMessageList.vue';
import { describeRejectedImages } from '../components/chat/imageNotice';
import { useKeyboardViewport } from '../composables/useKeyboardViewport';
import { useMobileBack } from '../composables/useMobileBack';
import { useMobileRuntime } from '../composables/useMobileRuntime';
import {
  useAgentStatus,
  useRoomMessageHistory,
  useRoomMessages,
  useTeamAgents,
  useTeamRooms,
} from '../../realtime/selectors';
import { loadOlderRoomMessagesState, loadRoomMessagesState } from '../../realtime/runtimeActions';
import { setActiveRealtimeContext } from '../../realtime/runtimeStore';
import { postRoomMessage } from '../../api';
import {
  MAX_CHAT_IMAGE_SIZE_MB,
  useChatImageAttachments,
} from '../../composables/useChatImageAttachments';
import { getAgentAvatarUrl } from '../../avatar';
import { displayName, i18nText } from '../../utils';

/**
 * 手机端对话页（#501）。
 *
 * 只做「接线」，三块能力全部复用 PC 那套底层，不复制、不改公共文件：
 * - 历史消息：`loadRoomMessagesState` 取最近一页；`loadOlderRoomMessagesState` 上翻取更早（两者都带
 *   `has_more`、都会去重排序写进 store）；
 * - 实时：`useRoomMessages` 是 runtimeStore 的计算属性，WS 推来的消息由 store 追加，
 *   页面**不把消息快照进本地 ref** —— 所以「无需刷新即可见」是接线正确性的直接结果；
 * - 发送：`postRoomMessage` 走现成接口，失败保留草稿（再按发送即重试），不做静默丢弃。
 *
 * 键盘：iOS 弹键盘时布局视口不变，输入条会被盖住。这里用 `visualViewport.height` 给页面
 * 设高度（`--mx-vv-height`），键盘一开页面就缩短到可见区域，输入条自然贴在键盘上沿。
 */
const props = defineProps<{ roomId: number }>();

const router = useRouter();
const { t } = useI18n();
const { teamId } = useMobileRuntime();

const rooms = useTeamRooms(teamId);
const agents = useTeamAgents(teamId);
const messages = useRoomMessages(() => props.roomId);
const history = useRoomMessageHistory(() => props.roomId);

const room = computed(() => rooms.value.find((item) => item.room_id === props.roomId) ?? null);

const roomTitle = computed(() => (
  room.value ? i18nText(room.value.i18n, 'room_name', room.value.room_name) : ''
));

const roomMembers = computed(() => {
  const current = room.value;
  if (!current) {
    return [];
  }
  const memberIds = new Set(current.agents.map((id) => Number(id)));
  return agents.value
    .filter((agent): agent is typeof agent & { id: number } => (
      typeof agent.id === 'number' && agent.id > 0 && memberIds.has(agent.id)
    ))
    .map((agent) => ({
      id: agent.id,
      /** 展示名：给界面显示（成员抽屉、标题）。 */
      name: displayName(agent),
      /** #535：内部名 `agent.name` —— 头像哈希只认它，才与 PC 端同一张图。 */
      stableName: agent.name,
      avatarUrl: getAgentAvatarUrl(agent.name),
    }));
});

/**
 * #535：给消息流用的 `sender_id → 内部名` 表。
 * 头像按名字哈希取图，PC 传 `agent.name`；手机端消息原先只带 `sender_display_name`（展示名），
 * 于是内部名 ≠ 展示名的成员（18 个里 14 个）两端头像不同。这里把内部名传下去。
 */
const memberNames = computed(() => roomMembers.value.map((member) => ({
  id: member.id,
  name: member.stableName,
})));

// 头像取图复用 src/avatar.ts（与 PC 同一条规则：/avatars/NNN.png，由 agent 名哈希得出）。
// 1:1 聊天优先取房间内非操作者 Agent（避免轮次指针命中操作者时显示成操作者头像）。
const headerAgent = computed(() => {
  const current = room.value;
  if (!current) {
    return null;
  }
  const members = roomMembers.value;
  if (members.length === 1) {
    return members[0];
  }
  const matchedByTitle = members.find((member) => member.name === roomTitle.value);
  if (matchedByTitle) {
    return matchedByTitle;
  }
  const turnAgentId = current.current_turn_agent_id;
  if (typeof turnAgentId === 'number' && turnAgentId > 0) {
    const turnMember = members.find((member) => member.id === turnAgentId);
    if (turnMember) {
      return turnMember;
    }
  }
  return members[0] ?? null;
});

const memberCount = computed(() => room.value?.agents.length ?? 0);
const membersDrawerOpen = ref(false);

/**
 * #536：「处理中」标记 —— 判定口径**照抄 PC**（`ChatPanel.workingAgent`）：
 * 房间在调度中（`state === 'scheduling'`）+ 当前轮到某 Agent（`current_turn_agent_id`）
 * + 该 Agent 状态为 `active`，三者同时成立才显示。
 *
 * 为什么不在手机端另发明一套：两端同一房间出现「PC 显示处理中、手机端不显示」正是本单要消除的形态，
 * 判定必须同源（同一个 `room.state` / `current_turn_agent_id` / `useAgentStatus`）。
 */
const isScheduling = computed(() => room.value?.state === 'scheduling');
const currentTurnAgentId = computed(() => room.value?.current_turn_agent_id ?? null);
const turnAgentStatus = useAgentStatus(currentTurnAgentId);
const workingAgent = computed(() => {
  if (!isScheduling.value) {
    return null;
  }
  const agentId = currentTurnAgentId.value;
  if (agentId === null || turnAgentStatus.value !== 'active') {
    return null;
  }
  // 成员表里查不到就不显示（PC 同样用 memberProfiles.find，取不到即 null）。
  return roomMembers.value.find((member) => member.id === agentId) ?? null;
});

const pageRef = useTemplateRef<HTMLElement>('pageRef');
const listRef = useTemplateRef<InstanceType<typeof MobileMessageList>>('listRef');

const draft = ref('');
const sending = ref(false);
const sendError = ref('');

/**
 * #528：待发送图片状态机（与 PC `ConsoleChatPanel` 同一形态 —— 由「真正发消息的那一层」持有）。
 * 输入区只渲染 `items`，上传/重试/失败保留都在这里。
 */
const imageAttachments = useChatImageAttachments();

const canSendMessage = computed(() => imageAttachments.canSend(draft.value));

/** 图片被拒/上传失败的可读提示（产品 §3.2.2：选择/粘贴当下即提示）。 */
const imageNotice = computed(() => describeRejectedImages(
  imageAttachments.rejected.value,
  t,
  MAX_CHAT_IMAGE_SIZE_MB,
));

function handleRetryImage(localId: string): void {
  const currentTeamId = teamId.value;
  if (currentTeamId === null) {
    return;
  }
  void imageAttachments.retryUpload(currentTeamId, localId);
}
const loadingInitial = ref(false);
const loadError = ref('');

/**
 * 首屏/切房装载。`force` 用于「加载失败后重试」与「同一房间再进来重新对齐」。
 * 失败不静默：页面保留错误条 + 刷新按钮，同时不影响已经拿到的历史消息。
 */
async function loadInitial(): Promise<void> {
  const currentTeamId = teamId.value;
  if (currentTeamId === null) {
    return;
  }
  loadingInitial.value = true;
  loadError.value = '';
  try {
    await loadRoomMessagesState(currentTeamId, props.roomId);
    // 告诉 store「我现在正在这个房间」：未读数清零、以及后续实时事件的归属判断。
    setActiveRealtimeContext(currentTeamId, props.roomId);
    await nextTick();
    await listRef.value?.scrollToBottom();
  } catch (error) {
    loadError.value = t('console.loadFailed');
    console.error('[mobile][chat] load messages failed', error);
  } finally {
    loadingInitial.value = false;
  }
}

/** 上翻加载更早一页；`loadOlderRoomMessagesState` 内部已做「没有更多/正在加载」的短路。 */
async function handleLoadOlder(): Promise<void> {
  const currentTeamId = teamId.value;
  if (currentTeamId === null) {
    return;
  }
  try {
    await loadOlderRoomMessagesState(currentTeamId, props.roomId);
  } catch (error) {
    // 历史翻页失败不覆盖主列表（已加载的消息仍然可用），只在控制台留证据。
    console.error('[mobile][chat] load older messages failed', error);
  }
}

async function handleSubmit(): Promise<void> {
  const content = draft.value.trim();
  const hasImages = imageAttachments.items.value.length > 0;
  if (sending.value || (!content && !hasImages)) {
    return;
  }

  sending.value = true;
  sendError.value = '';

  try {
    // 上传在发送时机统一做（设计 §1）：已成功的项有 `uploadedResource` 缓存，
    // 失败后重试只补传没成功的那几张。
    let resourceIds: number[] = [];
    if (hasImages) {
      const currentTeamId = teamId.value;
      if (currentTeamId === null) {
        sendError.value = t('chat.imageUploadFailed');
        return;
      }
      const uploaded = await imageAttachments.uploadAll(currentTeamId);
      if (uploaded.failed.length > 0) {
        // 上传失败：**草稿与已选图片都留着**，用户直接再按发送就是重试。
        sendError.value = t('chat.imageUploadFailed');
        return;
      }
      resourceIds = uploaded.resourceIds;
    }

    await postRoomMessage(props.roomId, content, false, resourceIds);
    draft.value = '';
    imageAttachments.clear();
    await nextTick();
    await listRef.value?.scrollToBottom(true);
  } catch (error) {
    // 草稿**不清空**：用户再按一次发送就是重试，消息不会因为失败而消失。
    sendError.value = t('chat.sendFailed');
    console.error('[mobile][chat] send message failed', error);
  } finally {
    sending.value = false;
  }
}

const goBack = useMobileBack({ name: 'mobile-rooms' }, { allowedBackPaths: ['/rooms', '/'] });

/**
 * 点消息里的 Agent 头像/名字 → 开该 Agent 的活动卡片（#514）。
 *
 * 用 `push` 而不是 `replace`：卡片是叠在聊天页之上的一层，返回时应当回到
 * **这个房间**（`router.back()` 回到本页，`props.roomId` 不变，不需要重载消息）。
 */
function openAgentCard(agentId: number): void {
  if (!Number.isInteger(agentId) || agentId <= 0) {
    return;
  }
  void router.push({ name: 'mobile-agent-card', params: { agentId: String(agentId) } });
}

useKeyboardViewport(pageRef, {
  onResize: () => {
    // 键盘弹出后列表可视高度变小：贴回底部，避免用户要在盲区里手动找最后一条。
    void listRef.value?.scrollToBottom();
  },
});

/**
 * #539：处理中标记出现/消失时，**原本贴底**的用户要跟着贴回底部。
 *
 * 补的是 #536 漏掉的那一步：标记（`.mx-working`）在消息流**之外**（列表与输入条之间），
 * 它一出现列表可视高度就少掉这一行（真页面实测 −40px = 标记 36 + 间距 4），
 * 原本停在底部的人最后一条会被裁掉一截，直到再滚动或收到新消息。PC 侧对应实现是
 * `MessageStream.vue` 的 `watch(() => props.workingAgent)`：先取「是否贴底」→ `nextTick()` → `scrollToBottom()`。
 *
 * 三个口径说明：
 * 1. **只跟随贴底的人**：用列表自己的 `isNearBottom()`（96px 内，见 `MobileMessageList`），
 *    正在往上翻历史的人一律不动——「一律滚到底」会把人的阅读位置抢走，PC 也不是这么做的。
 * 2. **只在「有 ↔ 无」切换时动作**：watch 的是 `Boolean(workingAgent)`，换人（A→B）不触发。
 *    换人不改变标记高度、贴底的人本来就在底部，滚与不滚结果相同，省掉一次无意义的吸附。
 * 3. **`flush: 'pre'` 是判据的一部分**：回调跑在 DOM 更新之前，此刻 `isNearBottom()`
 *    读到的还是**标记出现前**的几何；放到更新后就变成「已经被裁掉 36px 之后」的位置，
 *    贴底的人会被误判成「不在底部」从而永远不跟随（与 PC 先读 `stickToBottom` 再 `nextTick` 同序）。
 */
watch(
  () => Boolean(workingAgent.value),
  async () => {
    const stickToBottom = listRef.value?.isNearBottom() ?? false;
    if (!stickToBottom) {
      return;
    }
    await nextTick();
    await listRef.value?.scrollToBottom();
  },
  { flush: 'pre' },
);

onBeforeUnmount(() => {
  // 预览用的 blob: 地址必须显式释放，#528 §4.1。
  imageAttachments.dispose();
  // 离开房间后不再把新消息算到这个房间的未读上。
  setActiveRealtimeContext(teamId.value, null);
});

// 团队就绪（可能晚于页面挂载）或房间 id 变化时装载一次。
watch(
  () => [teamId.value, props.roomId] as const,
  ([currentTeamId]) => {
    if (currentTeamId === null) {
      return;
    }
    void loadInitial();
  },
  { immediate: true },
);
</script>

<template>
  <section ref="pageRef" class="mx-page mx-page--detail mx-chat-page">
    <header class="mx-page__header mx-page__header--detail">
      <MobileBackButton @click="goBack" />

      <img
        v-if="headerAgent"
        class="mx-chat__avatar"
        :src="headerAgent.avatarUrl"
        :alt="headerAgent.name"
        width="44"
        height="44"
      />

      <div class="mx-page__title-block">
        <h1 class="mx-page__title mx-page__title--detail">{{ roomTitle || t('chat.noRoom') }}</h1>
        <p v-if="room" class="mx-page__subtitle">
          {{ t('room.membersCount', { count: memberCount }) }}
        </p>
      </div>

      <button
        v-if="roomMembers.length"
        type="button"
        class="mx-chat__members-btn"
        :aria-label="t('room.membersCount', { count: memberCount })"
        @click="membersDrawerOpen = true"
      >
        <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true">
          <circle cx="9" cy="8.5" r="3" fill="none" stroke="currentColor" stroke-width="1.7" />
          <path d="M3.5 19c0-2.9 2.5-4.6 5.5-4.6s5.5 1.7 5.5 4.6" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" />
          <circle cx="16.5" cy="9.5" r="2.3" fill="none" stroke="currentColor" stroke-width="1.7" />
          <path d="M16 14.6c2.3.3 4.2 1.7 4.2 4.1" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" />
        </svg>
      </button>
    </header>

    <MobileMessageList
      ref="listRef"
      :messages="messages"
      :has-more-history="history.hasMoreHistory"
      :loading-history="history.loadingHistory"
      :loading-initial="loadingInitial"
      :load-error="loadError"
      :team-id="teamId"
      :member-names="memberNames"
      @load-older="handleLoadOlder"
      @retry-load="loadInitial"
      @open-agent="openAgentCard"
    />

    <!-- #536：处理中标记。放在列表与输入条之间（不入滚动内容）：
         列表高度变化时不会挤动用户正在看的历史，键盘展开态下也始终在输入条上方可见。 -->
    <button
      v-if="workingAgent"
      type="button"
      class="mx-working"
      :aria-label="t('chat.processing', { name: workingAgent.name })"
      @click="openAgentCard(workingAgent.id)"
    >
      <img
        class="mx-working__avatar"
        :src="workingAgent.avatarUrl"
        :alt="workingAgent.name"
        width="22"
        height="22"
      >
      <span class="mx-working__text">{{ t('chat.processing', { name: workingAgent.name }) }}</span>
      <span class="mx-working__dots" aria-hidden="true">
        <i></i><i></i><i></i>
      </span>
      <span class="mx-working__chevron" aria-hidden="true">›</span>
    </button>

    <MobileChatComposer
      v-model="draft"
      chrome="wechat"
      :sending="sending"
      :send-error="sendError"
      :mention-candidates="roomMembers"
      :attachments="imageAttachments.items.value"
      :can-send="canSendMessage"
      :image-notice="imageNotice"
      @submit="handleSubmit"
      @add-images="imageAttachments.addFiles"
      @remove-image="imageAttachments.remove"
      @retry-image="handleRetryImage"
    />

    <div v-if="membersDrawerOpen" class="mx-chat-drawer-overlay" @click.self="membersDrawerOpen = false">
      <div class="mx-chat-drawer" role="dialog" aria-modal="true">
        <div class="mx-chat-drawer__header">
          <h2 class="mx-chat-drawer__title">{{ roomTitle }} · {{ t('room.membersCount', { count: memberCount }) }}</h2>
          <button type="button" class="mx-chat-drawer__close" @click="membersDrawerOpen = false">{{ t('common.close') }}</button>
        </div>
        <ul class="mx-chat-drawer__list">
          <li v-for="member in roomMembers" :key="member.id">
            <button
              type="button"
              class="mx-chat-drawer__item"
              @click="membersDrawerOpen = false; openAgentCard(member.id)"
            >
              <img class="mx-chat-drawer__avatar" :src="member.avatarUrl" :alt="member.name" width="36" height="36" />
              <span class="mx-chat-drawer__name">{{ member.name }}</span>
              <span class="mx-chat-drawer__chevron" aria-hidden="true">›</span>
            </button>
          </li>
        </ul>
      </div>
    </div>
  </section>
</template>

<style scoped>
/* 头像图本身就是「底色 + 半身像」的方形图，直接铺满圆角方块即可。
   之前加了 `padding: 10px 5px 0` + `--surface-chip` 底色 + `contain`，
   方块图缩小后在框里露出一圈灰边（同样的坑在会话行 `.mx-row__avatar-img` 也踩过）。 */
.mx-chat__avatar {
  flex: 0 0 auto;
  width: 44px;
  height: 44px;
  border-radius: 13px;
  object-fit: cover;
}

/* #536：「处理中」标记。放在消息列表与输入条之间（不进滚动内容）：
 * 它出现/消失只改这一行自身的高度，不会挤动用户正在看的历史消息；键盘展开时也在输入条上方。 */
.mx-working {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 0 10px 4px;
  padding: 7px 10px;
  border: 0;
  border-radius: 14px;
  background: var(--surface-panel);
  color: var(--text-secondary);
  font-size: 0.78rem;
  text-align: left;
  animation: mx-working-in 0.18s ease-out;
}

.mx-working:active {
  opacity: 0.72;
}

.mx-working__avatar {
  flex: 0 0 auto;
  width: 22px;
  height: 22px;
  border-radius: 7px;
  object-fit: cover;
}

.mx-working__text {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}

.mx-working__dots {
  flex: 0 0 auto;
  display: inline-flex;
  gap: 3px;
}

.mx-working__dots i {
  width: 4px;
  height: 4px;
  border-radius: 50%;
  background: currentColor;
  opacity: 0.3;
  animation: mx-working-dot 1.1s ease-in-out infinite;
}

.mx-working__dots i:nth-child(2) {
  animation-delay: 0.15s;
}

.mx-working__dots i:nth-child(3) {
  animation-delay: 0.3s;
}

.mx-working__chevron {
  flex: 0 0 auto;
  color: var(--text-tertiary);
  font-size: 1rem;
  line-height: 1;
}

@keyframes mx-working-in {
  from { opacity: 0; transform: translateY(4px); }
  to { opacity: 1; transform: translateY(0); }
}

@keyframes mx-working-dot {
  0%, 80%, 100% { opacity: 0.25; }
  40% { opacity: 1; }
}

@media (prefers-reduced-motion: reduce) {
  .mx-working { animation: none; }
  .mx-working__dots i { animation: none; opacity: 0.6; }
}

/* 键盘弹起时页面收到可见区域高度（--mx-vv-height），没有键盘时 100% 跟随应用壳。
 * 必须同时写 `flex: 0 0 auto`：`.mx-page` 自带 `flex: 1 1 auto`，在应用壳这个 flex column 里
 * 会被拉伸回整屏高度，光设 height 是无效的（真浏览器 393×852 实测过：设了 532px 仍是 852px）。 */
.mx-chat-page {
  flex: 0 0 auto;
  height: var(--mx-vv-height, 100%);
}

.mx-chat__members-btn {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 38px;
  height: 38px;
  margin-left: auto;
  border: 0;
  border-radius: 11px;
  background: transparent;
  color: var(--text-secondary);
  cursor: pointer;
}

.mx-chat__members-btn:active {
  background: var(--surface-panel-muted);
}

.mx-chat-drawer-overlay {
  position: fixed;
  inset: 0;
  z-index: 60;
  display: flex;
  flex-direction: column;
  justify-content: flex-end;
  /* 横屏左右安全区：同 ResourcesPanel 的预览层——蒙版铺满、面板内缩。 */
  padding-left: var(--mx-safe-left);
  padding-right: var(--mx-safe-right);
  background: rgba(5, 10, 18, 0.65);
  backdrop-filter: blur(4px);
}

.mx-chat-drawer {
  display: flex;
  flex-direction: column;
  max-height: 70vh;
  background: var(--surface-panel);
  border-top: 1px solid var(--border-subtle);
  border-radius: 18px 18px 0 0;
  padding-bottom: max(12px, var(--mx-safe-bottom, 0px));
  overflow: hidden;
}

.mx-chat-drawer__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 14px 16px;
  border-bottom: 1px solid var(--border-subtle);
}

.mx-chat-drawer__title {
  margin: 0;
  font-size: 0.96rem;
  font-weight: 600;
  color: var(--text-primary);
}

.mx-chat-drawer__close {
  border: 1px solid var(--border-subtle);
  border-radius: 10px;
  padding: 6px 12px;
  background: var(--surface-panel-muted);
  color: var(--text-primary);
  font-size: 0.82rem;
  cursor: pointer;
}

.mx-chat-drawer__list {
  list-style: none;
  margin: 0;
  padding: 8px 12px;
  overflow-y: auto;
}

.mx-chat-drawer__item {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 8px;
  border: 0;
  border-radius: 12px;
  background: transparent;
  color: var(--text-primary);
  text-align: left;
  cursor: pointer;
}

.mx-chat-drawer__item:active {
  background: var(--surface-panel-muted);
}

.mx-chat-drawer__avatar {
  width: 36px;
  height: 36px;
  border-radius: 10px;
  object-fit: cover;
}

.mx-chat-drawer__name {
  flex: 1 1 auto;
  min-width: 0;
  font-size: 0.92rem;
  font-weight: 500;
}

.mx-chat-drawer__chevron {
  font-size: 1.2rem;
  color: var(--text-tertiary);
}
</style>
