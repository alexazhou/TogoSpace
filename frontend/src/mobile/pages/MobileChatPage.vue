<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useTemplateRef, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRouter } from 'vue-router';
import MobileChatComposer from '../components/chat/MobileChatComposer.vue';
import MobileBackButton from '../components/MobileBackButton.vue';
import MobileMessageList from '../components/chat/MobileMessageList.vue';
import { describeRejectedImages } from '../components/chat/imageNotice';
import { useMobileBack } from '../composables/useMobileBack';
import { useMobileRuntime } from '../composables/useMobileRuntime';
import { useRoomMessageHistory, useRoomMessages, useTeamAgents, useTeamRooms } from '../../realtime/selectors';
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
      name: displayName(agent),
      avatarUrl: getAgentAvatarUrl(agent.name),
    }));
});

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

function handleAddImages(files: File[]): void {
  imageAttachments.addFiles(files);
}

function handleRemoveImage(localId: string): void {
  imageAttachments.remove(localId);
}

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

  // 上传在发送时机统一做（设计 §1）：已成功的项有 `uploadedResource` 缓存，
  // 失败后重试只补传没成功的那几张。
  let resourceIds: number[] = [];
  if (hasImages) {
    const currentTeamId = teamId.value;
    if (currentTeamId === null) {
      sendError.value = t('chat.imageUploadFailed');
      sending.value = false;
      return;
    }
    const uploaded = await imageAttachments.uploadAll(currentTeamId);
    if (uploaded.failed.length > 0) {
      // 上传失败：**草稿与已选图片都留着**，用户直接再按发送就是重试。
      sendError.value = t('chat.imageUploadFailed');
      sending.value = false;
      return;
    }
    resourceIds = uploaded.resourceIds;
  }

  try {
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

/**
 * 键盘/可见区域同步：`visualViewport` 在 iOS 上会随键盘缩放，布局视口不会。
 * 只在键盘真的挡住内容时（可见高度比布局高度小 80px 以上）收紧页面高度，
 * 其余情况清掉变量交回 100%，避免 PWA standalone 下把安全区算错。
 *
 * #533：`scroll` 事件在键盘动画期间会连续触发（每帧一次），因此这里记住上一次的
 * 键盘态与高度，**值没变就不重设变量、也不抢滚动** —— 重复 setProperty 会让 iOS 在
 * 键盘动画中重排，表现为输入条抖动 / 页面被顶飞；抢 `scrollToBottom` 还会和用户手指抢滚动。
 */
let lastKeyboardOpen = false;
let lastViewportHeight = 0;

/**
 * 取不随 iOS 软键盘缩小的布局基准高度。
 *
 * iOS WebKit 真机（尤其 PWA standalone）弹起键盘时，`window.innerHeight` 会随
 * `visualViewport.height` 一同缩小（如整屏 896 → 两者都变为 480），单靠
 * `window.innerHeight - viewport.height` 恒得 0，会导致键盘态漏判；
 * 而 `documentElement.clientHeight`（848）与 `documentElement.offsetHeight`（100lvh = 896）
 * 仍保留布局高度。取最大值同时兼容 iOS 真机、普通浏览器与单测环境。
 */
function getLayoutBaselineHeight(): number {
  const docEl = document.documentElement;
  return Math.max(
    window.innerHeight,
    docEl?.clientHeight ?? 0,
    docEl?.offsetHeight ?? 0,
  );
}

/**
 * 复位被 iOS WebKit 聚焦输入框时推偏的外层文档滚动（如 scrollY=416 / offsetTop=368）。
 * 对话页高度收缩到 `visualViewport.height` 后，顶栏与输入条已在 0..height 可见区内，
 * 外层一旦滚偏就会把顶栏顶出屏幕外并在底部留白。
 */
function resetWindowScroll(viewport?: VisualViewport | null): void {
  const hasWindowScroll = window.scrollY !== 0 || window.scrollX !== 0;
  const hasViewportOffset = Boolean(
    viewport && ((viewport.offsetTop ?? 0) > 0 || (viewport.pageTop ?? 0) > 0),
  );
  if (hasWindowScroll || hasViewportOffset) {
    window.scrollTo(0, 0);
  }
}

function handleWindowScroll(): void {
  if (lastKeyboardOpen && (window.scrollY !== 0 || window.scrollX !== 0)) {
    window.scrollTo(0, 0);
  }
}

function syncViewportHeight(): void {
  const element = pageRef.value;
  const viewport = window.visualViewport;
  if (!element || !viewport) {
    return;
  }
  const height = Math.round(viewport.height);
  const keyboardOpen = getLayoutBaselineHeight() - height > 80;
  if (!keyboardOpen) {
    if (!lastKeyboardOpen) {
      return;
    }
    lastKeyboardOpen = false;
    lastViewportHeight = 0;
    element.style.removeProperty('--mx-vv-height');
    // 键盘收起后 home indicator 重新露出来，底部安全区要还回去。
    element.style.removeProperty('--mx-composer-inset-bottom');
    resetWindowScroll(viewport);
    return;
  }
  if (lastKeyboardOpen && height === lastViewportHeight) {
    // 同高度动画帧不重写 CSS 变量、不抢列表滚动，但若外层文档被 iOS 推偏仍需拉回 (0, 0)。
    resetWindowScroll(viewport);
    return;
  }
  lastKeyboardOpen = true;
  lastViewportHeight = height;
  element.style.setProperty('--mx-vv-height', `${height}px`);
  // 键盘已盖住 home indicator：PWA standalone 下 env(safe-area-inset-bottom) 仍是 34px，
  // 输入条再垫这段安全区就多出 34pt 空隙，所以展开期间把它压成 0（收起时移除该变量复原）。
  element.style.setProperty('--mx-composer-inset-bottom', '0px');
  resetWindowScroll(viewport);
  // 键盘弹出后列表可视高度变小：贴回底部，避免用户要在盲区里手动找最后一条。
  void listRef.value?.scrollToBottom();
}

onMounted(() => {
  window.visualViewport?.addEventListener('resize', syncViewportHeight);
  window.visualViewport?.addEventListener('scroll', syncViewportHeight);
  window.addEventListener('scroll', handleWindowScroll, { passive: true });
  syncViewportHeight();
});

onBeforeUnmount(() => {
  // 预览用的 blob: 地址必须显式释放，#528 §4.1。
  imageAttachments.dispose();
  window.visualViewport?.removeEventListener('resize', syncViewportHeight);
  window.visualViewport?.removeEventListener('scroll', syncViewportHeight);
  window.removeEventListener('scroll', handleWindowScroll);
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
      @load-older="handleLoadOlder"
      @retry-load="loadInitial"
      @open-agent="openAgentCard"
    />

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
      @add-images="handleAddImages"
      @remove-image="handleRemoveImage"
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
              <span class="mx-chat-drawer__info">
                <span class="mx-chat-drawer__name">{{ member.name }}</span>
              </span>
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

.mx-chat-drawer__info {
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.mx-chat-drawer__name {
  font-size: 0.92rem;
  font-weight: 500;
}

.mx-chat-drawer__role {
  font-size: 0.76rem;
  color: var(--text-tertiary);
}

.mx-chat-drawer__chevron {
  font-size: 1.2rem;
  color: var(--text-tertiary);
}
</style>
