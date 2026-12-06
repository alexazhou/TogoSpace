<script setup lang="ts">
import { computed, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRouter } from 'vue-router';
import MobileNewRoomSheet from '../components/MobileNewRoomSheet.vue';
import MobileRoomRow from '../components/MobileRoomRow.vue';
import MobileTopBar from '../components/MobileTopBar.vue';
import { useMobileRuntime } from '../composables/useMobileRuntime';
import { useTeamAgents, useTeamRooms } from '../../realtime/selectors';
import { loadTeamRooms } from '../../realtime/runtimeActions';
import { sortRoomsForSidebar } from '../../realtime/roomOrdering';
import { i18nText } from '../../utils';
import { teams } from '../../teamStore';
import type { RoomState } from '../../types';

/**
 * 手机端会话列表（#492）。
 *
 * 结构：紧凑顶栏（团队切换 / 搜索 / 新建 / 主题）→ 通栏列表行 → 底部 tab（由 MobileApp 渲染）。
 * 视觉规格唯一来源是 `docs/design/2026-12-06-mobile-ui-redesign/`；数据、排序、成员解析全部
 * 复用 PC 同一套（`sortRoomsForSidebar` / `useTeamRooms` / `useTeamAgents`），这里不做二次派生。
 */
const router = useRouter();
const { t } = useI18n();
const { teamId, ready, error, switchTeam } = useMobileRuntime();

const rooms = useTeamRooms(teamId);
const agents = useTeamAgents(teamId);

const orderedRooms = computed<RoomState[]>(() => sortRoomsForSidebar(rooms.value, agents.value));

const query = ref('');
const normalizedQuery = computed(() => query.value.trim().toLowerCase());

/**
 * 搜索：**本地过滤房间名**（口径由小马哥定：不加后端接口）。`/rooms/list.json` 已把当前团队
 * 的全部房间放在 store 里，这里只在内存里过一遍 `i18nText(room.i18n, 'room_name')`。
 * 不搜消息正文——那是另一个量级的检索，需要后端接口，另单。
 */
const visibleRooms = computed<RoomState[]>(() => {
  const needle = normalizedQuery.value;
  if (!needle) {
    return orderedRooms.value;
  }
  return orderedRooms.value.filter((room) => (
    i18nText(room.i18n, 'room_name', room.room_name).toLowerCase().includes(needle)
  ));
});

const searching = computed(() => normalizedQuery.value.length > 0);

/**
 * 刚打开的会话：列表 ↔ 聊天之间来回时高亮该行（对应设计稿里首行的选中底色）。
 * 只存在内存里，刷新页面后没有"当前会话"语义，也就不高亮——不落盘、不伪造状态。
 */
const lastOpenedRoomId = ref<number | null>(null);

const sheetOpen = ref(false);

const teamAgents = computed(() => agents.value.filter((agent) => typeof agent.id === 'number' && agent.id > 0));

function openRoom(room: RoomState): void {
  lastOpenedRoomId.value = room.room_id;
  void router.push({ name: 'mobile-chat', params: { roomId: String(room.room_id) } });
}

async function onTeamSwitch(nextTeamId: number): Promise<void> {
  lastOpenedRoomId.value = null;
  await switchTeam(nextTeamId);
}

async function onRoomCreated(roomName: string): Promise<void> {
  sheetOpen.value = false;
  if (teamId.value === null) {
    return;
  }
  // 房间 id 只有重拉列表后才拿得到（创建接口只回 room_name），与 PC CreateRoomDialog 同一做法。
  const nextRooms = await loadTeamRooms(teamId.value);
  const created = nextRooms.find((room) => room.room_name === roomName) ?? null;
  if (created) {
    openRoom(created);
  }
}

// 供模板判断用（避免在模板里写业务条件表达式）
function rowActive(room: RoomState): boolean {
  return room.room_id === lastOpenedRoomId.value;
}

</script>

<template>
  <section class="mx-page">
    <MobileTopBar
      v-model:query="query"
      :teams="teams"
      :team-id="teamId"
      :result-count="searching ? visibleRooms.length : null"
      @switch-team="onTeamSwitch"
      @new-room="sheetOpen = true"
    />

    <div class="mx-page__body mx-page__body--flush">
      <p v-if="!ready && !error" class="mx-hint">{{ t('room.syncing') }}</p>
      <p v-else-if="error" class="mx-hint mx-hint--error">{{ error }}</p>
      <p v-else-if="visibleRooms.length === 0 && searching" class="mx-hint">{{ t('console.noMatchingRooms') }}</p>
      <p v-else-if="orderedRooms.length === 0" class="mx-hint">{{ t('room.noRooms') }}</p>

      <ul v-else class="mx-rooms">
        <li v-for="room in visibleRooms" :key="room.room_id">
          <MobileRoomRow
            :room="room"
            :agents="teamAgents"
            :active="rowActive(room)"
            @open="openRoom"
          />
        </li>
      </ul>
    </div>

    <MobileNewRoomSheet
      v-if="sheetOpen"
      :team-id="teamId"
      :agents="teamAgents"
      @close="sheetOpen = false"
      @created="onRoomCreated"
    />
  </section>
</template>

<style scoped>
/* 列表自带左右内边距（行要通栏、分割线通栏），所以这里把 .mx-page__body 的 padding 归零。 */
.mx-page__body--flush {
  padding: 0 0 calc(8px + var(--mx-safe-bottom));
}

.mx-rooms {
  display: flex;
  flex-direction: column;
  margin: 0;
  padding: 0;
  list-style: none;
}
</style>
