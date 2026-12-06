<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { getAgentAvatarUrl } from '../../avatar';
import { useResizeObserver } from '../../composables/useResizeObserver';
import { isPinnedRoom } from '../../realtime/roomOrdering';
import type { AgentInfo, RoomState } from '../../types';
import { displayName, formatRoomListTime, i18nText } from '../../utils';

const props = defineProps<{
  loading: boolean;
  rooms: RoomState[];
  agents?: AgentInfo[];
  currentRoomId: number | null;
  createDisabled?: boolean;
  embedded?: boolean;
  emptyText?: string;
}>();

const emit = defineEmits<{
  selectRoom: [roomId: number];
  createRoom: [];
  selectAgent: [agentId: number];
  /** #465：置顶 / 取消置顶。由容器组件负责调接口并回写 store。 */
  togglePin: [roomId: number, pinned: boolean];
  /** #472：置顶段内移动。`toIndex` 是置顶段内的目标位置（0-based）。 */
  movePin: [roomId: number, toIndex: number];
}>();

const { t } = useI18n();

/**
 * #472：置顶段内的移动箭头。
 *
 * `pin_order` 是后端保证的 0..n-1 密集整数，所以它同时就是「段内第几位」：
 * 上移 = 序号 - 1、下移 = 序号 + 1，边界由服务端钳位（这里只做按钮禁用，不自己算顺序）。
 * 之所以还要 `pinnedCount`：最后一间房的「下移」没有意义，禁用比「点了没反应」清楚。
 */
const pinnedCount = computed(() => props.rooms.filter(isPinnedRoom).length);

function isPinned(room: RoomState): boolean {
  return isPinnedRoom(room);
}

function canMoveUp(room: RoomState): boolean {
  return isPinned(room) && (room.pin_order ?? 0) > 0;
}

function canMoveDown(room: RoomState): boolean {
  return isPinned(room) && (room.pin_order ?? 0) < pinnedCount.value - 1;
}
const scrollEl = ref<HTMLElement | null>(null);
const isScrolling = ref(false);
const isThumbHovered = ref(false);
const isDraggingThumb = ref(false);
const thumbHeightPct = ref(100);
const thumbTopPct = ref(0);
let scrollHideTimer: ReturnType<typeof setTimeout> | null = null;

function updateThumbMetrics(): void {
  const el = scrollEl.value;
  if (!el) {
    thumbHeightPct.value = 100;
    thumbTopPct.value = 0;
    return;
  }
  const { clientHeight, scrollHeight, scrollTop } = el;
  if (clientHeight <= 0 || scrollHeight <= clientHeight + 1) {
    thumbHeightPct.value = 100;
    thumbTopPct.value = 0;
    return;
  }
  const nextHeightPct = Math.max(12, Math.min(95, (clientHeight / scrollHeight) * 100));
  const maxScroll = scrollHeight - clientHeight;
  const progress = maxScroll > 0 ? Math.min(1, Math.max(0, scrollTop / maxScroll)) : 0;
  thumbHeightPct.value = nextHeightPct;
  thumbTopPct.value = progress * (100 - nextHeightPct);
}

function scheduleScrollbarHide(): void {
  isScrolling.value = true;
  if (scrollHideTimer !== null) {
    clearTimeout(scrollHideTimer);
  }
  scrollHideTimer = setTimeout(() => {
    isScrolling.value = false;
    scrollHideTimer = null;
  }, 3000);
}

function handleListScroll(): void {
  updateThumbMetrics();
  scheduleScrollbarHide();
}

function startThumbDrag(event: PointerEvent): void {
  const el = scrollEl.value;
  if (!el || thumbHeightPct.value >= 100) {
    return;
  }
  event.preventDefault();
  isDraggingThumb.value = true;
  scheduleScrollbarHide();

  const startY = event.clientY;
  const startScrollTop = el.scrollTop;
  const trackHeight = Math.max(1, el.clientHeight - 4);
  const maxThumbTravel = Math.max(1, trackHeight * ((100 - thumbHeightPct.value) / 100));
  const maxScrollTop = Math.max(1, el.scrollHeight - el.clientHeight);

  const onMove = (moveEvent: PointerEvent) => {
    const deltaY = moveEvent.clientY - startY;
    el.scrollTop = startScrollTop + (deltaY / maxThumbTravel) * maxScrollTop;
    updateThumbMetrics();
    scheduleScrollbarHide();
  };

  const onUp = () => {
    isDraggingThumb.value = false;
    scheduleScrollbarHide();
    window.removeEventListener('pointermove', onMove);
    window.removeEventListener('pointerup', onUp);
  };

  window.addEventListener('pointermove', onMove);
  window.addEventListener('pointerup', onUp, { once: true });
}

useResizeObserver(scrollEl, () => {
  updateThumbMetrics();
});

watch(
  () => [props.rooms.length, props.loading],
  () => {
    nextTick(() => updateThumbMetrics());
  },
);

onBeforeUnmount(() => {
  if (scrollHideTimer !== null) {
    clearTimeout(scrollHideTimer);
    scrollHideTimer = null;
  }
});

const agentById = computed(() => {
  const map = new Map<number, AgentInfo>();
  for (const agent of props.agents ?? []) {
    if (typeof agent.id === 'number') {
      map.set(agent.id, agent);
    }
  }
  return map;
});

function isDeptRoom(room: RoomState): boolean {
  return Array.isArray(room.tags) && room.tags.includes('DEPT');
}

function roomMemberAgents(room: RoomState): AgentInfo[] {
  const list: AgentInfo[] = [];
  for (const id of room.agents) {
    if (id <= 0) {
      continue;
    }
    const agent = agentById.value.get(id);
    if (agent) {
      list.push(agent);
    }
  }
  return list;
}

function privateRoomAgent(room: RoomState): AgentInfo | null {
  if (room.room_type !== 'private') {
    return null;
  }
  const members = roomMemberAgents(room);
  return members.length === 1 ? members[0] : null;
}

function groupRoomAvatars(room: RoomState): AgentInfo[] {
  return roomMemberAgents(room).slice(0, 4);
}

function showMemberCount(room: RoomState): boolean {
  return room.room_type === 'group' || roomMemberAgents(room).length > 1;
}

function roomPreviewText(room: RoomState): string {
  const preview = room.preview ?? '';
  if (!privateRoomAgent(room)) {
    return preview;
  }
  const colonIndex = preview.indexOf(': ');
  return colonIndex > 0 ? preview.slice(colonIndex + 2) : preview;
}

function handlePrivateAvatarClick(agent: AgentInfo): void {
  if (typeof agent.id === 'number') {
    emit('selectAgent', agent.id);
  }
}

/**
 * 切换置顶。卡片本身是 `<button>`，内部不能再嵌 `<button>`，
 * 所以用 `role="button"` 的 span（与可点击头像 `.avatar-lift` 同一套做法），
 * 并 `@click.stop` 阻止冒泡到卡片的「选中房间」。
 */
function handleTogglePin(room: RoomState): void {
  emit('togglePin', room.room_id, !isPinned(room));
}

/** #472：上移 / 下移一格。目标位置交给容器组件调接口，这里只算 `pin_order ± 1`。 */
function handleMovePin(room: RoomState, delta: number): void {
  if (!isPinned(room)) {
    return;
  }
  const current = room.pin_order ?? 0;
  const target = current + delta;
  if (target < 0 || target > pinnedCount.value - 1) {
    return;
  }
  emit('movePin', room.room_id, target);
}
</script>

<template>
  <section :class="embedded ? 'embedded-section' : 'sidebar-card panel'">
    <div v-if="!embedded" class="block-head">
      <h2>{{ t('room.chatRooms') }}</h2>
      <div class="room-list-head-actions">
        <span>{{ loading ? 0 : rooms.length }}</span>
        <button
          type="button"
          class="room-add-button"
          :disabled="createDisabled"
          :aria-label="t('room.newRoom')"
          @click="emit('createRoom')"
        >
          +
        </button>
      </div>
    </div>

    <div class="room-list-shell">
      <div
        ref="scrollEl"
        class="room-list-scroll"
        @scroll.passive="handleListScroll"
        @wheel.passive="handleListScroll"
      >
        <div v-if="loading" class="placeholder">{{ t('room.syncing') }}</div>

        <template v-else-if="rooms.length > 0">
          <button
            v-for="room in rooms"
            :key="room.room_id"
            class="room-card"
            :class="{ selected: room.room_id === currentRoomId }"
            type="button"
            @click="emit('selectRoom', room.room_id)"
          >
            <div class="room-row">
              <div class="room-avatar-slot">
                <span
                  v-if="privateRoomAgent(room)"
                  class="room-avatar-wrap avatar-lift"
                  role="button"
                  tabindex="0"
                  :title="t('common.viewAgentStatus', { name: displayName(privateRoomAgent(room)!) })"
                  :aria-label="t('common.viewAgentStatus', { name: displayName(privateRoomAgent(room)!) })"
                  data-testid="room-agent-avatar"
                  @click.stop="handlePrivateAvatarClick(privateRoomAgent(room)!)"
                  @keydown.enter.stop.prevent="handlePrivateAvatarClick(privateRoomAgent(room)!)"
                >
                  <img
                    class="room-avatar-single"
                    :src="getAgentAvatarUrl(privateRoomAgent(room)!.name)"
                    :alt="displayName(privateRoomAgent(room)!)"
                  />
                </span>

                <span
                  v-else-if="groupRoomAvatars(room).length > 0"
                  class="room-avatar-wrap room-avatar-collage"
                  :data-count="groupRoomAvatars(room).length"
                >
                  <span
                    v-for="member in groupRoomAvatars(room)"
                    :key="member.id ?? member.name"
                    class="collage-cell"
                  >
                    <img
                      class="collage-tile"
                      :src="getAgentAvatarUrl(member.name)"
                      :alt="displayName(member)"
                    />
                  </span>
                </span>

                <span
                  v-else
                  class="room-avatar-wrap room-avatar-fallback"
                  :class="room.room_type === 'private' ? 'fallback-private' : 'fallback-group'"
                >
                  <svg v-if="room.room_type === 'group'" viewBox="0 0 24 24" aria-hidden="true">
                    <path
                      fill="currentColor"
                      d="M16 11c1.66 0 2.99-1.34 2.99-3S17.66 5 16 5s-3 1.34-3 3 1.34 3 3 3Zm-8 0c1.66 0 2.99-1.34 2.99-3S9.66 5 8 5 5 6.34 5 8s1.34 3 3 3Zm0 2c-2.33 0-7 1.17-7 3.5V19h14v-2.5C15 14.17 10.33 13 8 13Zm8 0c-.29 0-.62.02-.97.05 1.16.84 1.97 1.97 1.97 3.45V19h6v-2.5c0-2.33-4.67-3.5-7-3.5Z"
                    />
                  </svg>
                  <svg v-else viewBox="0 0 24 24" aria-hidden="true">
                    <path
                      fill="currentColor"
                      d="M12 12c2.21 0 4-1.79 4-4s-1.79-4-4-4-4 1.79-4 4 1.79 4 4 4Zm0 2c-2.67 0-8 1.34-8 4v2h16v-2c0-2.66-5.33-4-8-4Z"
                    />
                  </svg>
                </span>
              </div>

              <div class="room-content">
                <div class="room-head">
                  <div class="room-title">
                    <strong>{{ i18nText(room.i18n, 'display_name', room.room_name) }}</strong>
                    <!-- #475：置顶入口与标记合并成一个 cluster，紧跟在房间名后面 —— 图钉是这个名字
                         的状态标记，放在行尾（时间戳旁边）会被读成另一条信息。状态圆点排在图钉之后：
                         图钉答「这个名字被钉住了吗」，圆点答「这个房间现在跑得怎么样」，先身份后状态。
                         原来的结构是「`room-pin-mark`（带框图钉）+ 常驻 ↑↓ + `room-pin-toggle`（第二个图钉）」，
                         一行里出现两枚图钉、四个置顶元素。现在：
                         - 未置顶：只有一个「置顶」入口（hover/聚焦出现，行为与 #465 一致）；
                         - 已置顶：只有一枚无边框图钉，hover/聚焦到它才展开
                           「取消置顶 / 上移 / 下移」三个同风格操作，移开恢复单图标。 -->
                    <span
                      v-if="!isPinned(room)"
                      class="room-pin-toggle"
                      role="button"
                      tabindex="0"
                      :title="t('room.pinRoom')"
                      :aria-label="t('room.pinRoom')"
                      aria-pressed="false"
                      data-testid="room-pin-toggle"
                      @click.stop="handleTogglePin(room)"
                      @keydown.enter.stop.prevent="handleTogglePin(room)"
                      @keydown.space.stop.prevent="handleTogglePin(room)"
                    >
                      <svg viewBox="0 0 24 24" aria-hidden="true">
                        <path
                          fill="currentColor"
                          d="M16 9V4h1c.55 0 1-.45 1-1s-.45-1-1-1H7c-.55 0-1 .45-1 1s.45 1 1 1h1v5c0 1.66-1.34 3-3 3v2h5.97v7l1 1 1-1v-7H19v-2c-1.66 0-3-1.34-3-3Z"
                        />
                      </svg>
                    </span>
                    <div
                      v-else
                      class="room-pin-cluster"
                      role="group"
                      tabindex="0"
                      :aria-label="t('room.pinned')"
                      data-testid="room-pin-cluster"
                    >
                      <!-- 收起态：唯一的一枚图钉。无边框/底色，视觉重量与状态圆点、时间戳相当。 -->
                      <span
                        class="room-pin-mark"
                        :title="t('room.pinned')"
                        :aria-label="t('room.pinned')"
                        data-testid="room-pin-mark"
                      >
                        <svg viewBox="0 0 24 24" aria-hidden="true">
                          <path
                            fill="currentColor"
                            d="M16 9V4h1c.55 0 1-.45 1-1s-.45-1-1-1H7c-.55 0-1 .45-1 1s.45 1 1 1h1v5c0 1.66-1.34 3-3 3v2h5.97v7l1 1 1-1v-7H19v-2c-1.66 0-3-1.34-3-3Z"
                          />
                        </svg>
                      </span>
                      <!-- 展开态：取消置顶 / 上移 / 下移。三者同一套尺寸与色板，不再「灰箭头 + 金图钉」混搭。
                           顺序：取消置顶放最左 —— 它就是收起态那枚图钉换个样子，展开时原地变成可点的「拔钉」，
                           视线不用横跳；上移 / 下移 是调顺序，排在后面。 -->
                      <span class="room-pin-actions" data-testid="room-pin-actions">
                        <span
                          class="room-pin-action"
                          role="button"
                          tabindex="0"
                          :title="t('room.unpinRoom')"
                          :aria-label="t('room.unpinRoom')"
                          data-testid="room-pin-unpin"
                          @click.stop="handleTogglePin(room)"
                          @keydown.enter.stop.prevent="handleTogglePin(room)"
                          @keydown.space.stop.prevent="handleTogglePin(room)"
                        >
                          <svg viewBox="0 0 24 24" aria-hidden="true">
                            <path
                              fill="currentColor"
                              d="M16 9V4h1c.55 0 1-.45 1-1s-.45-1-1-1H7c-.55 0-1 .45-1 1s.45 1 1 1h1v5c0 1.66-1.34 3-3 3v2h5.97v7l1 1 1-1v-7H19v-2c-1.66 0-3-1.34-3-3Z"
                            />
                            <path
                              d="M4 3.6L20.4 20"
                              fill="none"
                              stroke="currentColor"
                              stroke-width="2"
                              stroke-linecap="round"
                            />
                          </svg>
                        </span>
                        <span
                          class="room-pin-action"
                          :class="{ 'is-disabled': !canMoveUp(room) }"
                          role="button"
                          :tabindex="canMoveUp(room) ? 0 : -1"
                          :aria-disabled="canMoveUp(room) ? 'false' : 'true'"
                          :title="t('room.movePinUp')"
                          :aria-label="t('room.movePinUp')"
                          data-testid="room-pin-move-up"
                          @click.stop="canMoveUp(room) && handleMovePin(room, -1)"
                          @keydown.enter.stop.prevent="canMoveUp(room) && handleMovePin(room, -1)"
                          @keydown.space.stop.prevent="canMoveUp(room) && handleMovePin(room, -1)"
                        >
                          <svg viewBox="0 0 24 24" aria-hidden="true">
                            <path fill="currentColor" d="M12 4l7 8.5h-4.4V20H9.4v-7.5H5L12 4Z" />
                          </svg>
                        </span>
                        <span
                          class="room-pin-action"
                          :class="{ 'is-disabled': !canMoveDown(room) }"
                          role="button"
                          :tabindex="canMoveDown(room) ? 0 : -1"
                          :aria-disabled="canMoveDown(room) ? 'false' : 'true'"
                          :title="t('room.movePinDown')"
                          :aria-label="t('room.movePinDown')"
                          data-testid="room-pin-move-down"
                          @click.stop="canMoveDown(room) && handleMovePin(room, 1)"
                          @keydown.enter.stop.prevent="canMoveDown(room) && handleMovePin(room, 1)"
                          @keydown.space.stop.prevent="canMoveDown(room) && handleMovePin(room, 1)"
                        >
                          <svg viewBox="0 0 24 24" aria-hidden="true">
                            <path fill="currentColor" d="M12 20l-7-8.5h4.4V4h5.2v7.5H19L12 20Z" />
                          </svg>
                        </span>
                      </span>
                    </div>
                    <span
                      v-if="privateRoomAgent(room) && (privateRoomAgent(room)!.status === 'active' || privateRoomAgent(room)!.status === 'failed')"
                      class="room-avatar-status"
                      :class="`status-${privateRoomAgent(room)!.status}`"
                    ></span>
                    <span v-if="isDeptRoom(room)" class="room-tag room-tag-dept">
                      <span class="room-tag-dept__label">{{ t('room.deptGroup') }}</span>
                    </span>
                  </div>
                  <div v-if="formatRoomListTime(room.last_message_time) || room.unread > 0" class="room-head-right">
                    <span v-if="formatRoomListTime(room.last_message_time)" class="room-time">
                      {{ formatRoomListTime(room.last_message_time) }}
                    </span>
                    <span v-if="room.unread > 0" class="room-unread-badge">
                      {{ room.unread > 99 ? '99+' : room.unread }}
                    </span>
                  </div>
                </div>
                <div class="room-subline">
                  <p class="room-preview">{{ roomPreviewText(room) }}</p>
                  <span v-if="showMemberCount(room)" class="room-meta">
                    {{ t('room.membersCount', { count: room.agents.length }) }}
                  </span>
                </div>
              </div>
            </div>
          </button>
        </template>

        <div v-else class="placeholder">{{ emptyText || t('room.noRooms') }}</div>
      </div>

      <div
        v-show="thumbHeightPct < 100"
        class="room-scrollbar"
        :class="{ visible: isScrolling || isThumbHovered || isDraggingThumb }"
        @mouseenter="isThumbHovered = true"
        @mouseleave="isThumbHovered = false; scheduleScrollbarHide()"
      >
        <div
          class="room-scrollbar-thumb"
          :class="{ dragging: isDraggingThumb }"
          :style="{ height: `${thumbHeightPct}%`, top: `${thumbTopPct}%` }"
          @pointerdown="startThumbDrag"
        ></div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.sidebar-card.panel {
  box-shadow: inset 0 0 0 1px var(--panel-border-soft);
}

.embedded-section {
  display: flex;
  flex-direction: column;
  min-height: 0;
  min-width: 0;
  width: 100%;
  height: 100%;
  overflow: hidden;
}

.room-list-shell {
  position: relative;
  flex: 1 1 auto;
  min-height: 0;
  min-width: 0;
  display: flex;
  overflow: hidden;
}

.room-list-scroll {
  flex: 1 1 auto;
  min-height: 0;
  min-width: 0;
  overflow-y: auto;
  padding: 0 10px 0 2px;
  scrollbar-width: none;
}

.room-list-scroll::-webkit-scrollbar {
  display: none;
}

.room-scrollbar {
  position: absolute;
  top: 2px;
  bottom: 2px;
  right: 1px;
  width: 6px;
  opacity: 0;
  transition: opacity 0.25s ease;
  pointer-events: none;
  z-index: 2;
}

.room-scrollbar.visible {
  opacity: 1;
  pointer-events: auto;
}

.room-scrollbar-thumb {
  position: absolute;
  left: 0;
  right: 0;
  border-radius: 999px;
  background: var(--scrollbar-thumb);
  cursor: pointer;
  transition: background 120ms ease;
}

.room-scrollbar-thumb:hover,
.room-scrollbar-thumb.dragging {
  background: var(--scrollbar-thumb-hover);
}

.room-card {
  position: relative;
  width: 100%;
  min-width: 0;
  display: block;
  padding: 9px 8px;
  border: none;
  border-radius: 6px;
  background: transparent;
  color: inherit;
  text-align: left;
  transition:
    background 120ms ease,
    box-shadow 120ms ease;
  cursor: pointer;
}

.room-row {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.room-avatar-slot {
  position: relative;
  width: 36px;
  height: 36px;
  flex: 0 0 36px;
}

.room-avatar-wrap {
  position: relative;
  width: 36px;
  height: 36px;
  border-radius: 8px;
  background: var(--surface-panel-muted);
  box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--border-strong) 28%, transparent);
  display: flex;
  align-items: center;
  justify-content: center;
}

.room-unread-badge {
  min-width: 16px;
  height: 16px;
  padding: 0 5px;
  border-radius: 999px;
  background: var(--unread-text, #ef4444);
  color: #ffffff;
  font-size: 0.65rem;
  font-weight: 600;
  line-height: 16px;
  text-align: center;
  font-variant-numeric: tabular-nums;
  pointer-events: none;
}

/* 私聊行的头像 hover「浮起」走全局 `.avatar-lift`（见 src/style.css，消息流共用同一套）。 */

/* 指针落到头像上时整张卡片不再点亮：否则头像看起来就是卡片的一部分，
   两个热区在视觉上是同一块，用户根本不会意识到点哪里去往不同地方。
   选中态不受影响 —— 选中的是房间，不该随悬停变化。 */
.room-card:has(.avatar-lift:hover):not(.selected),
.room-card:has(.avatar-lift:focus-visible):not(.selected) {
  background: transparent;
  box-shadow: none;
}

.room-avatar-single {
  width: 100%;
  height: 100%;
  border-radius: 8px;
  object-fit: contain;
  image-rendering: pixelated;
  display: block;
}

.room-avatar-status {
  width: 7px;
  height: 7px;
  flex: 0 0 7px;
  border-radius: 999px;
  pointer-events: none;
}

.room-avatar-status.status-active {
  background: var(--state-success);
  box-shadow: 0 0 0 2.5px color-mix(in srgb, var(--state-success) 24%, transparent);
  animation: room-avatar-pulse 1.6s ease-in-out infinite;
}

.room-avatar-status.status-failed {
  background: var(--state-danger, #ef4444);
  box-shadow: 0 0 0 2.5px color-mix(in srgb, var(--state-danger, #ef4444) 24%, transparent);
}

@keyframes room-avatar-pulse {
  0%,
  100% {
    opacity: 1;
    transform: scale(1);
  }
  50% {
    opacity: 0.65;
    transform: scale(0.86);
  }
}

.room-avatar-collage {
  padding: 1px;
  box-sizing: border-box;
  display: grid;
  gap: 2px;
  overflow: hidden;
}

.room-avatar-collage[data-count='1'] {
  grid-template-columns: 1fr;
  grid-template-rows: 1fr;
}

.room-avatar-collage[data-count='2'] {
  position: relative;
  display: block;
}

.room-avatar-collage[data-count='2'] .collage-cell {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  display: block;
}

.room-avatar-collage[data-count='2'] .collage-cell:first-child {
  clip-path: polygon(0 0, calc(100% - 1px) 0, 0 calc(100% - 1px));
}

.room-avatar-collage[data-count='2'] .collage-cell:first-child .collage-tile {
  position: absolute;
  top: 0;
  left: 0;
  width: 24px;
  height: 24px;
}

.room-avatar-collage[data-count='2'] .collage-cell:last-child {
  clip-path: polygon(100% 1px, 100% 100%, 1px 100%);
}

.room-avatar-collage[data-count='2'] .collage-cell:last-child .collage-tile {
  position: absolute;
  right: 0;
  bottom: 0;
  width: 24px;
  height: 24px;
}

.room-avatar-collage[data-count='3'] {
  grid-template-columns: repeat(2, minmax(0, 1fr));
  grid-template-rows: repeat(2, minmax(0, 1fr));
}

.room-avatar-collage[data-count='3'] .collage-cell:first-child {
  grid-row: 1 / -1;
  align-self: center;
}

.room-avatar-collage[data-count='4'] {
  grid-template-columns: repeat(2, minmax(0, 1fr));
  grid-template-rows: repeat(2, minmax(0, 1fr));
}

.collage-cell {
  width: 100%;
  aspect-ratio: 1;
  overflow: hidden;
  display: flex;
  align-items: flex-end;
  justify-content: center;
}

.collage-tile {
  width: 100%;
  height: 100%;
  border-radius: 0;
  object-fit: contain;
  object-position: center bottom;
  image-rendering: pixelated;
  display: block;
  background: transparent;
}

.room-avatar-fallback {
  color: var(--text-secondary);
}

.room-avatar-fallback.fallback-group {
  background: var(--room-group-bg);
  color: var(--room-group-text);
}

.room-avatar-fallback.fallback-private {
  background: var(--room-private-bg);
  color: var(--room-private-text);
}

.room-avatar-fallback svg {
  width: 18px;
  height: 18px;
}

.room-content {
  flex: 1 1 auto;
  min-width: 0;
}

.room-card + .room-card::before {
  content: '';
  position: absolute;
  top: 0;
  left: 54px;
  right: 8px;
  height: 1px;
  background: var(--border-subtle);
  pointer-events: none;
}

.room-card:hover::before,
.room-card.selected::before,
.room-card:hover + .room-card::before,
.room-card.selected + .room-card::before {
  opacity: 0;
}

/* 进入瞬时、离开淡出（#400 方案 A）：
   基础规则里的 120ms transition 只管「离开」时的淡出；
   指针进入时本规则的 transition:none 生效，高亮当帧到位——快速划过列表时中间
   卡也能闪一下，而不是像 120ms 过渡那样只跑到 ~17% 就反向。
   颜色/描边/圆角/时长参数一个都没改，只改「进入」的时序。
   `.selected` 不在此列：选中态不是 hover，保持原来的 120ms 节奏。 */
.room-card:hover,
.room-card:focus-visible {
  background: var(--interactive-hover-neutral);
  box-shadow: none;
  transition: none;
}

.room-card.selected,
.room-card.selected:hover {
  background: var(--interactive-selected);
  box-shadow: inset 0 0 0 1px var(--room-card-border-active);
}

/* 表头一行三块：标题 / 置顶图钉 / 时间戳。
   不能用 baseline：图钉是 20px 的方形热区、内部只有 svg 没有文字，baseline 会退回成
   「盒子底边」，于是整枚图钉被挂到文字基线之上（比时间高半格），行高也被它从 ~16px 撑到 ~23px。
   改成 center 后，20px 的图钉热区与 `.room-head-right`（内部同样是 center）的中心对齐，
   图钉的视觉中心与时间文本中心落在同一条横轴上。 */
.room-head {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  align-items: center;
  min-width: 0;
}

.room-head-right {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex: 0 0 auto;
}

.room-time {
  flex: 0 0 auto;
  font-size: 0.7rem;
  line-height: 1.15;
  color: var(--text-secondary);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.room-subline {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-top: 3px;
  min-width: 0;
}

.room-title {
  display: flex;
  flex: 1 1 auto;
  align-items: center;
  gap: 5px;
  min-width: 0;
}

.room-title strong {
  font-size: 0.88rem;
  line-height: 1.15;
  color: var(--text-primary);
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.room-icon {
  width: 16px;
  height: 16px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: 4px;
  font-size: 0.72rem;
  line-height: 1;
  padding-top: 0.5px;
  flex: 0 0 auto;
}

.room-icon-private {
  border: 1px solid var(--room-private-border);
  background: var(--room-private-bg);
  color: var(--room-private-text);
}

.room-icon-group {
  border: 1px solid var(--room-group-border);
  background: var(--room-group-bg);
  color: var(--room-group-text);
}

.unread-inline {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 18px;
  height: 15px;
  margin-left: 4px;
  padding: 0 5px;
  border-radius: 999px;
  background: var(--unread-bg);
  color: var(--unread-text);
  font-size: 0.66rem;
  font-weight: 600;
  line-height: 1;
  align-self: center;
}

.room-head-right {
  display: flex;
  align-items: center;
  gap: 6px;
  justify-content: flex-end;
  flex: 0 0 auto;
}

.room-tag {
  display: inline-flex;
  align-items: center;
  height: 18px;
  padding: 0 7px;
  border-radius: 6px;
  font-size: 0.66rem;
  line-height: 1;
  white-space: nowrap;
}

.room-tag-dept {
  border: 1px solid color-mix(in srgb, var(--state-success) 24%, var(--border-default) 76%);
  background: color-mix(in srgb, var(--state-success) 12%, var(--surface-panel) 88%);
  color: color-mix(in srgb, var(--state-success) 84%, var(--text-primary) 16%);
}

.room-tag-dept__label {
  display: inline-block;
  line-height: normal;
}

/* #475 置顶标记：一枚**无边框、无底色**的图钉（原来带圆角方框 + 底色的那个已被 Operator 否掉）。
   颜色走中性灰（`--text-secondary`，与时间戳、未置顶时的置顶入口同一级），
   整条置顶区不出现任何彩色 —— 「已置顶」靠图钉本身表意，不靠颜色强调。
   视觉重量与同行的状态圆点、时间戳相当，不再为「可点」造一个框：可点区域由外层的 cluster 承担。

   图形斜 45°：正视图钉（针尖朝正下方）看着像一枚「向上」的箭头，跟紧挨着的上移/下移混在一起；
   转成斜插进桌面的样子后，一眼就读出「被钉住了」。 */
.room-pin-mark {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: 0 0 auto;
  width: 18px;
  height: 18px;
  color: var(--text-secondary);
  transition: opacity 120ms ease;
}

.room-pin-mark svg {
  width: 12px;
  height: 12px;
  transform: rotate(45deg);
}

/* 已置顶房间的置顶区：收起态只有上面那枚图钉，hover / 键盘聚焦时换成三个操作。
   热区就是 cluster 本身，所以「hover 到标记上」与「hover 到操作条上」是同一块区域，
   展开后鼠标不会因为元素位移而掉出去（除非真的移开一整条）。 */
.room-pin-cluster {
  position: relative;
  display: inline-flex;
  align-items: center;
  flex: 0 0 auto;
  height: 20px;
  /* 图标本体 12px，热区 18~20px，盒子两侧各余 3~4px 空白；再叠上 `.room-title` 的
     5px gap，视觉间距就变成 8~9px 了。往回缩 6px 抵掉这段 padding，让图钉真正贴着名字。 */
  margin-left: -6px;
  /* 右侧同理：标记盒子里 12px 图标居中留出的 3px 空白 + `.room-title` 的 5px gap，
     会让图钉和后面那颗状态圆点隔出 8px，比「名字→图钉」「名字→圆点」都宽。往回缩 3px 拉平。 */
  margin-right: -3px;
  border-radius: 6px;
  outline: none;
}

.room-pin-cluster:focus-visible {
  box-shadow: 0 0 0 2px color-mix(in srgb, var(--text-secondary) 45%, transparent 55%);
}

/* 展开态收起时宽度为 0：常态只占一枚图钉，列表不吵。
   不用 display 切换，是因为置顶标记后面紧跟状态圆点 —— display 一换，整行会在 hover 的瞬间
   跳位；用 max-width + overflow 收起，圆点是平滑滑开的，视线跟得上。 */
.room-pin-actions {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  max-width: 0;
  overflow: hidden;
  opacity: 0;
  transition: max-width 140ms ease, opacity 120ms ease;
}

.room-pin-cluster:hover .room-pin-mark,
.room-pin-cluster:focus-within .room-pin-mark {
  display: none;
}

.room-pin-cluster:hover .room-pin-actions,
.room-pin-cluster:focus-within .room-pin-actions {
  max-width: 64px;
  opacity: 1;
}

/* 三个操作同一套尺寸与色板：不再「灰色细箭头 + 金色图钉」混搭（Operator 明确点名观感割裂）。
   现在整组一律中性灰，hover / 聚焦只提亮不染色。 */
.room-pin-action {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 18px;
  height: 20px;
  border-radius: 6px;
  color: var(--text-secondary);
  cursor: pointer;
  transition: color 120ms ease, background 120ms ease;
}

.room-pin-action svg {
  width: 13px;
  height: 13px;
}

.room-pin-action:hover,
.room-pin-action:focus-visible {
  background: color-mix(in srgb, var(--text-primary) 8%, transparent 92%);
  color: var(--text-primary);
}

.room-pin-action:focus-visible {
  outline: 2px solid color-mix(in srgb, var(--text-secondary) 70%, transparent 30%);
  outline-offset: -1px;
}

/* 段首禁上移 / 段尾禁下移：置灰 + 不可点 + 键盘不落焦（`tabindex=-1` 由模板给）。 */
.room-pin-action.is-disabled {
  cursor: default;
  opacity: 0.35;
  pointer-events: none;
}

/* 未置顶房间的「置顶」入口：#465 行为不变 —— 指针进入卡片或键盘聚焦时出现。
   但它夹在房间名和状态圆点之间，静止时必须不占位：宽度 0、负 margin 抵掉 `.room-title` 的 gap，
   圆点才会贴着名字。hover / 聚焦时展开成热区，圆点平滑右移，而不是被永久推开 18px。
   展开后的 18px 与已置顶的标记同宽同偏移，钉上 / 取消置顶时图标不左右跳。 */
.room-pin-toggle {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: 0 0 auto;
  width: 0;
  height: 20px;
  margin-left: -6px;
  overflow: hidden;
  border-radius: 6px;
  color: var(--text-secondary);
  opacity: 0;
  cursor: pointer;
  transition: width 140ms ease, margin-right 140ms ease, opacity 120ms ease, color 120ms ease,
    background 120ms ease;
}

.room-pin-toggle svg {
  width: 12px;
  height: 12px;
  /* 与已置顶的标记同一姿态，钉上前后的图标不换形。 */
  transform: rotate(45deg);
}

.room-card:hover .room-pin-toggle,
.room-card:focus-visible .room-pin-toggle,
.room-pin-toggle:focus-visible {
  width: 18px;
  /* 与已置顶的标记同一套左右间距：展开后图钉到圆点也是 5px，不随状态变宽变窄。 */
  margin-right: -3px;
  opacity: 1;
}

.room-pin-toggle:hover,
.room-pin-toggle:focus-visible {
  background: color-mix(in srgb, var(--text-primary) 8%, transparent 92%);
  color: var(--text-primary);
}

/* 无障碍：动效敏感者不要过渡。 */
@media (prefers-reduced-motion: reduce) {
  .room-pin-toggle,
  .room-pin-mark,
  .room-pin-action,
  .room-pin-actions {
    transition: none;
  }
}

.room-meta {
  margin: 0;
  color: var(--text-secondary);
  font-size: 0.72rem;
  white-space: nowrap;
}

.room-preview {
  flex: 1 1 auto;
  min-width: 0;
  margin: 0;
  color: var(--text-secondary);
  line-height: 1.25;
  font-size: 0.74rem;
  overflow: hidden;
  display: -webkit-box;
  -webkit-line-clamp: 1;
  -webkit-box-orient: vertical;
}

.placeholder {
  padding: 8px 10px;
  border-radius: 6px;
  background: var(--surface-panel-muted);
  color: var(--text-secondary);
  font-size: 0.78rem;
}

.room-list-head-actions {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.room-add-button {
  width: 22px;
  height: 22px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: 1px solid var(--border-strong);
  border-radius: 999px;
  background: var(--surface-panel);
  color: var(--text-primary);
  font-size: 0.92rem;
  line-height: 1;
  cursor: pointer;
  transition:
    border-color 0.18s ease,
    background 0.18s ease,
    transform 0.18s ease;
}

.room-add-button:hover:not(:disabled) {
  border-color: var(--interactive-focus-border);
  background: var(--interactive-selected);
  transform: translateY(-1px);
}

.room-add-button:disabled {
  opacity: 0.56;
  cursor: not-allowed;
  transform: none;
}
</style>
