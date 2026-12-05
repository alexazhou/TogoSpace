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
 * 所以用 `role="button"` 的 span（与 `room-avatar-clickable` 同一套做法），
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
                  class="room-avatar-wrap room-avatar-clickable"
                  role="button"
                  tabindex="0"
                  :title="displayName(privateRoomAgent(room)!)"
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
                    <span
                      v-if="privateRoomAgent(room) && (privateRoomAgent(room)!.status === 'active' || privateRoomAgent(room)!.status === 'failed')"
                      class="room-avatar-status"
                      :class="`status-${privateRoomAgent(room)!.status}`"
                    ></span>
                    <span v-if="isDeptRoom(room)" class="room-tag room-tag-dept">
                      <span class="room-tag-dept__label">{{ t('room.deptGroup') }}</span>
                    </span>
                    <!-- #472：置顶标记。只由 `pin_order` 驱动 —— 取消置顶后自然消失。 -->
                    <span
                      v-if="isPinned(room)"
                      class="room-pin-mark"
                      :title="t('room.pinned')"
                      :aria-label="t('room.pinned')"
                      data-testid="room-pin-mark"
                    >
                      <svg viewBox="0 0 24 24" aria-hidden="true">
                        <path
                          fill="currentColor"
                          d="M9 3h6v2h-1v5.6l3 3V15h-4v6h-2v-6H7v-1.4l3-3V5H9V3Z"
                        />
                      </svg>
                    </span>
                  </div>
                  <!-- #472：置顶段内的上移 / 下移。只对已置顶房间出现（未置顶的房间没有段内位置），
                       平时不占视觉、hover 或键盘聚焦时出现；到边界时禁用而不是「点了没反应」。 -->
                  <div v-if="isPinned(room)" class="room-pin-move" data-testid="room-pin-move">
                    <span
                      class="room-pin-arrow"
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
                        <path fill="currentColor" d="M12 5l6 7h-4v7h-4v-7H6l6-7Z" />
                      </svg>
                    </span>
                    <span
                      class="room-pin-arrow"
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
                        <path fill="currentColor" d="M12 19l-6-7h4V5h4v7h4l-6 7Z" />
                      </svg>
                    </span>
                  </div>
                  <span
                    class="room-pin-toggle"
                    :class="{ 'is-pinned': isPinned(room) }"
                    role="button"
                    tabindex="0"
                    :title="isPinned(room) ? t('room.unpinRoom') : t('room.pinRoom')"
                    :aria-label="isPinned(room) ? t('room.unpinRoom') : t('room.pinRoom')"
                    :aria-pressed="isPinned(room) ? 'true' : 'false'"
                    data-testid="room-pin-toggle"
                    @click.stop="handleTogglePin(room)"
                    @keydown.enter.stop.prevent="handleTogglePin(room)"
                    @keydown.space.stop.prevent="handleTogglePin(room)"
                  >
                    <svg viewBox="0 0 24 24" aria-hidden="true">
                      <path
                        fill="currentColor"
                        d="M9 3h6v2h-1v5.6l3 3V15h-4v6h-2v-6H7v-1.4l3-3V5H9V3Z"
                      />
                    </svg>
                  </span>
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

.room-avatar-clickable {
  cursor: pointer;
  transition: transform 120ms ease, box-shadow 120ms ease;
}

.room-avatar-clickable:hover,
.room-avatar-clickable:focus-visible {
  outline: none;
  box-shadow: 0 0 0 2px var(--interactive-focus-border);
}

.room-avatar-single {
  width: 100%;
  height: 100%;
  border-radius: 8px;
  object-fit: cover;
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
  padding: 0;
  display: grid;
  gap: 0;
  overflow: hidden;
}

.room-avatar-collage[data-count='1'] {
  grid-template-columns: 1fr;
  grid-template-rows: 1fr;
}

.room-avatar-collage[data-count='2'] {
  grid-template-columns: repeat(2, minmax(0, 1fr));
  grid-template-rows: 1fr;
}

.room-avatar-collage[data-count='3'] {
  grid-template-columns: repeat(2, minmax(0, 1fr));
  grid-template-rows: repeat(2, minmax(0, 1fr));
}

.room-avatar-collage[data-count='3'] .collage-cell:first-child {
  grid-row: 1 / -1;
}

.room-avatar-collage[data-count='4'] {
  grid-template-columns: repeat(2, minmax(0, 1fr));
  grid-template-rows: repeat(2, minmax(0, 1fr));
}

.collage-cell {
  width: 100%;
  height: 100%;
  overflow: hidden;
  display: block;
}

.collage-tile {
  width: 100%;
  height: 100%;
  border-radius: 0;
  object-fit: cover;
  display: block;
  background: var(--surface-elevated);
}

/* 头像 PNG 四角自带轻微透明圆角；仅在 1:1 正方形小格内微调裁切，
   1:2 竖长条格子已由 object-fit: cover 裁切，不再额外放大避免裁到人物。 */
.room-avatar-collage[data-count='4'] .collage-tile,
.room-avatar-collage[data-count='3'] .collage-cell:not(:first-child) .collage-tile {
  transform: scale(1.14);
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

.room-head {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  align-items: baseline;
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

/* #465 置顶标记：与 DEPT 标签同尺寸的图标徽标，颜色走 warning（「被钉住」的语义色）。
   用图标而不是再加一个文字标签 —— 标题行已经可能同时出现状态点与 DEPT 标签，
   再叠一个中文标签会把房间名挤没。 */
.room-pin-mark {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: 0 0 auto;
  width: 18px;
  height: 18px;
  border-radius: 6px;
  border: 1px solid color-mix(in srgb, var(--state-warning) 26%, var(--border-default) 74%);
  background: color-mix(in srgb, var(--state-warning) 14%, var(--surface-panel) 86%);
  color: color-mix(in srgb, var(--state-warning) 86%, var(--text-primary) 14%);
}

.room-pin-mark svg {
  width: 12px;
  height: 12px;
}

/* #465 置顶入口：平时不占视觉、指针进入卡片（或键盘聚焦）时出现；
   已置顶的房间常显且高亮，让「这个房间被钉住了」不必 hover 才能看见。 */
.room-pin-toggle {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: 0 0 auto;
  width: 20px;
  height: 20px;
  border-radius: 6px;
  color: var(--text-secondary);
  opacity: 0;
  cursor: pointer;
  transition: opacity 120ms ease, color 120ms ease, background 120ms ease;
}

.room-pin-toggle svg {
  width: 13px;
  height: 13px;
}

.room-card:hover .room-pin-toggle,
.room-card:focus-visible .room-pin-toggle,
.room-pin-toggle:focus-visible {
  opacity: 1;
}

.room-pin-toggle.is-pinned {
  opacity: 1;
  color: color-mix(in srgb, var(--state-warning) 86%, var(--text-primary) 14%);
}

.room-pin-toggle:hover,
.room-pin-toggle:focus-visible {
  background: color-mix(in srgb, var(--state-warning) 14%, transparent 86%);
}

/* #472 上移 / 下移：与置顶按钮同一套「hover 才出现」的显隐策略（避免列表常态变吵），
   但只有已置顶房间渲染它。到达段首/段尾时置灰并禁用点击/键盘，而不是「点了没反应」。 */
.room-pin-move {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  flex: 0 0 auto;
  opacity: 0;
  transition: opacity 120ms ease;
}

.room-card:hover .room-pin-move,
.room-card:focus-within .room-pin-move,
.room-pin-move:focus-within {
  opacity: 1;
}

.room-pin-arrow {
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

.room-pin-arrow svg {
  width: 12px;
  height: 12px;
}

.room-pin-arrow:hover,
.room-pin-arrow:focus-visible {
  background: color-mix(in srgb, var(--state-warning) 14%, transparent 86%);
  color: color-mix(in srgb, var(--state-warning) 86%, var(--text-primary) 14%);
}

.room-pin-arrow.is-disabled {
  cursor: default;
  opacity: 0.35;
  pointer-events: none;
}

/* 无障碍：动效敏感者不要过渡。 */
@media (prefers-reduced-motion: reduce) {
  .room-pin-toggle,
  .room-pin-move,
  .room-pin-arrow {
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
