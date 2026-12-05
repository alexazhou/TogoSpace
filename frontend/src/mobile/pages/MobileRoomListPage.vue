<script setup lang="ts">
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRouter } from 'vue-router';
import { useMobileRuntime } from '../composables/useMobileRuntime';
import { useTeamAgents, useTeamRooms } from '../../realtime/selectors';
import { sortRoomsForSidebar } from '../../realtime/roomOrdering';
import { displayName, i18nText, formatRoomListTime } from '../../utils';
import { teams } from '../../teamStore';
import { ROOM_TAG, type RoomState } from '../../types';

const router = useRouter();
const { t } = useI18n();
const { teamId, ready, error } = useMobileRuntime();

// 复用 PC 同一套 selector 与排序规则（房间/成员都从 runtimeStore 读）。
const rooms = useTeamRooms(teamId);
const agents = useTeamAgents(teamId);

const orderedRooms = computed<RoomState[]>(() => sortRoomsForSidebar(rooms.value, agents.value));
const teamName = computed(() => {
  const team = teams.value.find((item) => item.id === teamId.value) ?? null;
  return team ? displayName(team) : '';
});

function roomTitle(room: RoomState): string {
  return i18nText(room.i18n, 'room_name', room.room_name);
}

function isDeptGroup(room: RoomState): boolean {
  // 与 PC 同一判定：部门群用 tags 里的 'DEPT'（见 types/index.ts 的 ROOM_TAG）。
  return (room.tags ?? []).includes(ROOM_TAG.DEPT);
}

function roomTypeLabel(room: RoomState): string {
  // RoomType 只有 private / group 两种；部门群是 tags 维度的事，不在这里判类型。
  if (room.room_type === 'group') {
    return isDeptGroup(room) ? t('room.deptGroup') : t('room.group');
  }
  return t('room.private');
}

function openRoom(room: RoomState): void {
  void router.push({ name: 'mobile-chat', params: { roomId: String(room.room_id) } });
}
</script>

<template>
  <section class="mx-page">
    <header class="mx-page__header">
      <div class="mx-page__title-block">
        <h1 class="mx-page__title">{{ t('room.chatRooms') }}</h1>
        <p v-if="teamName" class="mx-page__subtitle">{{ teamName }}</p>
      </div>
    </header>

    <div class="mx-page__body">
      <p v-if="!ready && !error" class="mx-hint">{{ t('room.syncing') }}</p>
      <p v-else-if="error" class="mx-hint mx-hint--error">{{ error }}</p>
      <p v-else-if="orderedRooms.length === 0" class="mx-hint">{{ t('room.noRooms') }}</p>

      <ul v-else class="mx-rooms">
        <li v-for="room in orderedRooms" :key="room.room_id">
          <button type="button" class="mx-room" @click="openRoom(room)">
            <span class="mx-room__main">
              <span class="mx-room__line">
                <span class="mx-room__name">{{ roomTitle(room) }}</span>
                <span v-if="room.pin_order !== null && room.pin_order !== undefined" class="mx-room__pin" aria-hidden="true">📌</span>
                <span class="mx-room__time">{{ formatRoomListTime(room.last_message_time) }}</span>
              </span>
              <span class="mx-room__line mx-room__line--sub">
                <span class="mx-room__preview">{{ room.preview || t('message.noMessage') }}</span>
                <span v-if="room.unread > 0" class="mx-room__badge">{{ room.unread > 99 ? '99+' : room.unread }}</span>
              </span>
            </span>
            <span class="mx-room__type">{{ roomTypeLabel(room) }}</span>
          </button>
        </li>
      </ul>
    </div>
  </section>
</template>

<style scoped>
.mx-rooms {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.mx-room {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  min-height: 62px;
  padding: 11px 12px;
  border: 1px solid var(--border-subtle);
  border-radius: 14px;
  background: var(--surface-panel);
  color: inherit;
  font-family: inherit;
  text-align: left;
  -webkit-tap-highlight-color: transparent;
  transition: transform 0.12s ease, background 0.12s ease;
}

.mx-room:active {
  transform: scale(0.985);
  background: var(--surface-panel-muted);
}

.mx-room__main {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.mx-room__line {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.mx-room__name {
  overflow: hidden;
  color: var(--text-primary);
  font-size: 0.98rem;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mx-room__pin {
  font-size: 0.75rem;
}

.mx-room__time {
  margin-left: auto;
  color: var(--text-tertiary);
  font-size: 0.72rem;
  white-space: nowrap;
}

.mx-room__line--sub {
  color: var(--text-secondary);
  font-size: 0.82rem;
}

.mx-room__preview {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mx-room__badge {
  flex: 0 0 auto;
  min-width: 18px;
  margin-left: auto;
  padding: 1px 5px;
  border-radius: 9px;
  background: var(--state-danger);
  color: #fff;
  font-size: 0.68rem;
  font-weight: 700;
  text-align: center;
}

.mx-room__type {
  flex: 0 0 auto;
  padding: 2px 7px;
  border-radius: 8px;
  border: 1px solid var(--border-subtle);
  background: var(--surface-chip);
  /* 用小号字 + 次级色，但不用 tertiary：深色主题下 tertiary 打在 chip 上对比不足，
     截图上「部门群」几乎糊成一团。 */
  color: var(--text-secondary);
  font-size: 0.68rem;
}
</style>
