<script setup lang="ts">
import { computed, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import { useLocalStorageState } from '../../composables/useLocalStorageState';
import { useTeamAgents, useTeamRooms } from '../../realtime/selectors';
import ConsoleRoomListPanel from './ConsoleRoomListPanel.vue';

const SHOW_AGENT_CHATS_STORAGE_KEY = 'console-show-agent-chats';

const props = defineProps<{
  teamId: number | null;
  loading: boolean;
  currentRoomId: number | null;
}>();

const emit = defineEmits<{
  selectRoom: [roomId: number];
  createRoom: [];
  selectAgent: [agentId: number];
}>();

const { t } = useI18n();
const roomSearch = ref('');
const showAgentChatsStorage = useLocalStorageState<boolean>(SHOW_AGENT_CHATS_STORAGE_KEY, {
  parse: (raw) => (raw === 'true' ? true : raw === 'false' ? false : null),
});
const showAgentChats = ref(showAgentChatsStorage.read() ?? true);

const agents = useTeamAgents(() => props.teamId);
const rooms = useTeamRooms(() => props.teamId);

const visibleAgents = computed(() =>
  agents.value.filter(
    (agent) => !agent.special && String(agent.employ_status ?? '').toUpperCase() !== 'OFF_BOARD',
  ),
);

const activeAgentCount = computed(() =>
  visibleAgents.value.filter((agent) => agent.status === 'active').length,
);

const failedAgentCount = computed(() =>
  visibleAgents.value.filter((agent) => agent.status === 'failed').length,
);

const createDisabled = computed(() => props.loading || !agents.value.length);

const hiddenAgentChatCount = computed(() =>
  rooms.value.filter((room) => !room.agents.includes(-1)).length,
);

const agentChatToggleTitle = computed(() => {
  const base = showAgentChats.value
    ? t('console.hideAgentChats')
    : t('console.showAgentChats', { count: hiddenAgentChatCount.value });
  if (activeAgentCount.value > 0) {
    return `${base} · ${t('console.activeAgentsCount', { count: activeAgentCount.value })}`;
  }
  if (failedAgentCount.value > 0) {
    return `${base} · ${t('console.failedAgentsCount', { count: failedAgentCount.value })}`;
  }
  return base;
});

function toggleAgentChats(): void {
  showAgentChats.value = !showAgentChats.value;
  showAgentChatsStorage.write(showAgentChats.value);
}
</script>

<template>
  <section class="sidebar-card panel console-sidebar-panel">
    <div class="sidebar-toolbar">
      <div class="sidebar-search-box">
        <svg class="sidebar-search-icon" viewBox="0 0 20 20" aria-hidden="true">
          <path
            fill="currentColor"
            d="M8.5 3a5.5 5.5 0 1 0 3.473 9.766l3.63 3.63a.75.75 0 1 0 1.06-1.06l-3.63-3.63A5.5 5.5 0 0 0 8.5 3Zm-4 5.5a4 4 0 1 1 8 0 4 4 0 0 1-8 0Z"
          />
        </svg>
        <input
          v-model="roomSearch"
          type="search"
          class="sidebar-search-input"
          :placeholder="t('console.searchRoomsPlaceholder')"
          :aria-label="t('console.searchRoomsPlaceholder')"
        />
        <button
          v-if="roomSearch"
          type="button"
          class="sidebar-search-clear"
          :aria-label="t('common.clear')"
          @click="roomSearch = ''"
        >
          ×
        </button>
      </div>

      <div class="sidebar-toolbar-actions">
        <button
          type="button"
          class="sidebar-icon-button agent-chat-filter-button"
          :class="{ active: showAgentChats }"
          :aria-pressed="showAgentChats"
          :aria-label="agentChatToggleTitle"
          :title="agentChatToggleTitle"
          @click="toggleAgentChats"
        >
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <path
              fill="currentColor"
              d="M16 11c1.66 0 2.99-1.34 2.99-3S17.66 5 16 5s-3 1.34-3 3 1.34 3 3 3Zm-8 0c1.66 0 2.99-1.34 2.99-3S9.66 5 8 5 5 6.34 5 8s1.34 3 3 3Zm0 2c-2.33 0-7 1.17-7 3.5V19h14v-2.5C15 14.17 10.33 13 8 13Zm8 0c-.29 0-.62.02-.97.05 1.16.84 1.97 1.97 1.97 3.45V19h6v-2.5c0-2.33-4.67-3.5-7-3.5Z"
            />
          </svg>
          <span v-if="showAgentChats" class="agent-chat-check" aria-hidden="true">
            <svg viewBox="0 0 12 12">
              <path
                fill="none"
                stroke="currentColor"
                stroke-width="2"
                stroke-linecap="round"
                stroke-linejoin="round"
                d="M2.5 6.2 5 8.6 9.5 3.6"
              />
            </svg>
          </span>
          <span
            v-if="activeAgentCount > 0"
            class="contacts-status-dot status-active"
          ></span>
          <span
            v-else-if="failedAgentCount > 0"
            class="contacts-status-dot status-failed"
          ></span>
        </button>

        <button
          type="button"
          class="sidebar-icon-button room-add-button"
          :disabled="createDisabled"
          :aria-label="t('room.newRoom')"
          :title="t('room.newRoom')"
          @click="emit('createRoom')"
        >
          +
        </button>
      </div>
    </div>

    <div class="sidebar-panel-body">
      <ConsoleRoomListPanel
        :team-id="teamId"
        :loading="loading"
        :current-room-id="currentRoomId"
        :search-query="roomSearch"
        :show-agent-chats="showAgentChats"
        embedded
        @select-room="emit('selectRoom', $event)"
        @create-room="emit('createRoom')"
        @select-agent="emit('selectAgent', $event)"
      />
    </div>
  </section>
</template>

<style scoped>
.console-sidebar-panel {
  box-shadow: inset 0 0 0 1px var(--panel-border-soft);
  gap: 8px;
}

.sidebar-toolbar {
  display: flex;
  align-items: center;
  gap: 4px;
  min-width: 0;
  padding-bottom: 6px;
  border-bottom: 1px solid var(--border-subtle);
}

.sidebar-search-box {
  position: relative;
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  align-items: center;
}

.sidebar-search-icon {
  position: absolute;
  left: 8px;
  width: 13px;
  height: 13px;
  color: var(--text-secondary);
  pointer-events: none;
}

.sidebar-search-input {
  width: 100%;
  height: 28px;
  padding: 0 24px 0 26px;
  border: 1px solid var(--border-subtle);
  border-radius: 7px;
  background: var(--surface-panel-muted);
  color: var(--text-primary);
  font-size: 0.76rem;
  outline: none;
  transition:
    border-color 120ms ease,
    background 120ms ease;
}

.sidebar-search-input::placeholder {
  color: var(--text-secondary);
}

.sidebar-search-input:focus {
  border-color: var(--interactive-focus-border);
  background: var(--surface-panel);
}

.sidebar-search-input::-webkit-search-cancel-button {
  -webkit-appearance: none;
  appearance: none;
}

.sidebar-search-clear {
  position: absolute;
  right: 5px;
  width: 18px;
  height: 18px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: none;
  border-radius: 999px;
  background: transparent;
  color: var(--text-secondary);
  font-size: 0.85rem;
  line-height: 1;
  cursor: pointer;
}

.sidebar-search-clear:hover {
  background: var(--surface-pill);
  color: var(--text-primary);
}

.sidebar-toolbar-actions {
  display: inline-flex;
  align-items: center;
  gap: 1px;
  flex: 0 0 auto;
}

.sidebar-icon-button {
  position: relative;
  width: 22px;
  height: 24px;
  flex: 0 0 22px;
  padding: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: none;
  border-radius: 6px;
  background: transparent;
  color: var(--text-secondary);
  cursor: pointer;
  transition:
    background 140ms ease,
    color 140ms ease;
}

.sidebar-icon-button:hover:not(:disabled) {
  background: var(--surface-panel-muted);
  color: var(--text-primary);
}

.sidebar-icon-button.active {
  background: transparent;
  color: var(--text-primary);
}

.agent-chat-check {
  position: absolute;
  right: 0;
  bottom: 2px;
  width: 8px;
  height: 8px;
  border-radius: 999px;
  background: #18181b;
  color: #ffffff;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  box-shadow: 0 0 0 1px var(--surface-panel);
  pointer-events: none;
}

.agent-chat-check svg {
  width: 5px;
  height: 5px;
}

.sidebar-icon-button:disabled {
  opacity: 0.56;
  cursor: not-allowed;
}

.agent-chat-filter-button svg {
  width: 15px;
  height: 15px;
}

.contacts-status-dot {
  position: absolute;
  top: 2px;
  right: 2px;
  width: 6px;
  height: 6px;
  border-radius: 999px;
  border: 1px solid var(--surface-panel);
}

.contacts-status-dot.status-active {
  background: var(--state-success);
  animation: contacts-dot-pulse 1.6s ease-in-out infinite;
}

.contacts-status-dot.status-failed {
  background: var(--state-danger, #ef4444);
}

@keyframes contacts-dot-pulse {
  0%,
  100% {
    opacity: 1;
    transform: scale(1);
  }
  50% {
    opacity: 0.55;
    transform: scale(0.85);
  }
}

.room-add-button {
  font-size: 1rem;
  font-weight: 500;
  line-height: 1;
}

.sidebar-panel-body {
  flex: 1 1 auto;
  min-height: 0;
  min-width: 0;
  margin: 0 -8px 0 -6px;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.sidebar-panel-body > * {
  flex: 1 1 auto;
  min-height: 0;
  min-width: 0;
}
</style>
