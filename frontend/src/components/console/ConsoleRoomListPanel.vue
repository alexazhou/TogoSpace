<script setup lang="ts">
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import { setTeamRoomPinned } from '../../api/rooms';
import { sortRoomsForSidebar } from '../../realtime/roomOrdering';
import { seedTeamRooms } from '../../realtime/runtimeStore';
import { useTeamAgents, useTeamRooms } from '../../realtime/selectors';
import { i18nText } from '../../utils';
import RoomListSection from './RoomListSection.vue';

const emit = defineEmits<{
  selectRoom: [roomId: number];
  createRoom: [];
  selectAgent: [agentId: number];
}>();

const props = defineProps<{
  teamId: number | null;
  loading: boolean;
  currentRoomId: number | null;
  embedded?: boolean;
  searchQuery?: string;
  showAgentChats?: boolean;
}>();

const { t } = useI18n();
const rooms = useTeamRooms(() => props.teamId);
const agents = useTeamAgents(() => props.teamId);
const createDisabled = computed(() => props.loading || !agents.value.length);
const filteredRooms = computed(() => {
  const keyword = (props.searchQuery ?? '').trim().toLowerCase();
  const includeAgentChats = props.showAgentChats !== false;
  return rooms.value.filter((room) => {
    if (!includeAgentChats && !room.agents.includes(-1)) {
      return false;
    }
    if (!keyword) {
      return true;
    }
    const label = i18nText(room.i18n, 'display_name', room.room_name).toLowerCase();
    return label.includes(keyword) || room.room_name.toLowerCase().includes(keyword);
  });
});
/**
 * #465 三段排序（置顶 / 忙碌控制房 / 其余）。
 *
 * 放在这里而不是 `RoomListSection` 里：容器组件同时持有 rooms 与 agents，
 * 排序要跟着 `agent_status` 实时变（任务开始上浮、结束回落），
 * 用 computed 依赖 agents 即可自动重排；展示组件只管按给定顺序渲染。
 * 先过滤再排序 —— 搜索只影响「显示哪些」，不影响「怎么排」。
 */
const sortedRooms = computed(() => sortRoomsForSidebar(filteredRooms.value, agents.value));

/**
 * 置顶 / 取消置顶。
 *
 * 接口返回**持久化后的真实值**，这里只回写这一间房的 `pinned_at` / `pin_order`，
 * 不重拉整张房间表（重拉会让 preview / 未读跟着抖一次）。
 * 失败时不再额外提示：`requestJson` 已统一弹全局错误，这里只需吞掉 rejection 防止控制台报错。
 */
async function handleTogglePin(roomId: number, pinned: boolean): Promise<void> {
  const teamId = props.teamId;
  if (teamId === null) {
    return;
  }
  try {
    const result = await setTeamRoomPinned(teamId, roomId, pinned);
    seedTeamRooms(
      teamId,
      rooms.value.map((room) => (
        room.room_id === roomId
          ? { ...room, pinned_at: result.pinned_at, pin_order: result.pin_order }
          : room
      )),
    );
  } catch {
    // 全局错误提示由 requestJson 负责，这里保持列表原状即可。
  }
}

const emptyText = computed(() => (
  (props.searchQuery ?? '').trim() ? t('console.noMatchingRooms') : undefined
));
</script>

<template>
  <div class="console-panel">
    <RoomListSection
      :loading="loading"
      :rooms="sortedRooms"
      :agents="agents"
      :current-room-id="currentRoomId"
      :create-disabled="createDisabled"
      :embedded="embedded"
      :empty-text="emptyText"
      @select-room="emit('selectRoom', $event)"
      @create-room="emit('createRoom')"
      @select-agent="emit('selectAgent', $event)"
      @toggle-pin="handleTogglePin"
    />
  </div>
</template>

<style scoped>
.console-panel {
  min-height: 0;
  min-width: 0;
  display: flex;
}

.console-panel > * {
  flex: 1 1 auto;
  min-height: 0;
  min-width: 0;
  height: 100%;
  width: 100%;
}
</style>
