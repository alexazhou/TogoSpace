<script setup lang="ts">
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import { useTeamAgentsWithDepartmentPath } from '../../realtime/selectors';
import { displayName } from '../../utils';
import AgentListSection from '../agent/AgentListSection.vue';

const props = defineProps<{
  teamId: number | null;
  embedded?: boolean;
  searchQuery?: string;
}>();

const emit = defineEmits<{
  selectAgent: [agentId: number];
}>();

const { t } = useI18n();
const agents = useTeamAgentsWithDepartmentPath(() => props.teamId);
const visibleAgents = computed(() => {
  const members = agents.value.filter((agent) =>
    !agent.special && String(agent.employ_status ?? '').toUpperCase() !== 'OFF_BOARD',
  );
  // 活跃成员置顶；同组内保持接口原有顺序，避免空闲成员之间来回跳动。
  return members.sort((a, b) =>
    Number(b.status === 'active') - Number(a.status === 'active'),
  );
});
const filteredAgents = computed(() => {
  const keyword = (props.searchQuery ?? '').trim().toLowerCase();
  if (!keyword) {
    return visibleAgents.value;
  }
  return visibleAgents.value.filter((agent) => (
    displayName(agent).toLowerCase().includes(keyword)
    || agent.name.toLowerCase().includes(keyword)
    || (agent.departmentPath ?? '').toLowerCase().includes(keyword)
    || (agent.model ?? '').toLowerCase().includes(keyword)
  ));
});
const emptyText = computed(() => (
  (props.searchQuery ?? '').trim() ? t('console.noMatchingAgents') : undefined
));
</script>

<template>
  <div class="console-panel">
    <AgentListSection
      :agents="filteredAgents"
      :embedded="embedded"
      :empty-text="emptyText"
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
