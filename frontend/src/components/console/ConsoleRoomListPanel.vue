<script setup lang="ts">
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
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
const emptyText = computed(() => (
  (props.searchQuery ?? '').trim() ? t('console.noMatchingRooms') : undefined
));
</script>

<template>
  <div class="console-panel">
    <RoomListSection
      :loading="loading"
      :rooms="filteredRooms"
      :agents="agents"
      :current-room-id="currentRoomId"
      :create-disabled="createDisabled"
      :embedded="embedded"
      :empty-text="emptyText"
      @select-room="emit('selectRoom', $event)"
      @create-room="emit('createRoom')"
      @select-agent="emit('selectAgent', $event)"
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
