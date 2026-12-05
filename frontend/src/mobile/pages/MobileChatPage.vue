<script setup lang="ts">
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRouter } from 'vue-router';
import { useMobileRuntime } from '../composables/useMobileRuntime';
import { useTeamAgents, useTeamRooms } from '../../realtime/selectors';
import { getAgentAvatarUrl } from '../../avatar';
import { displayName, i18nText } from '../../utils';

/**
 * 聊天页骨架（#479 只落路由与壳）：
 * - 路由参数 roomId 通过 props 传入（`/mobile.html#/rooms/:roomId` 可直接进）；
 * - 房间与成员数据复用 PC 的 selector（runtimeStore），不额外拉接口；
 * - 消息流、输入框、发送等业务交互留待后续单，这里不铺。
 */
const props = defineProps<{ roomId: number }>();

const router = useRouter();
const { t } = useI18n();
const { teamId } = useMobileRuntime();

const rooms = useTeamRooms(teamId);
const agents = useTeamAgents(teamId);

const room = computed(() => rooms.value.find((item) => item.room_id === props.roomId) ?? null);

const roomTitle = computed(() => (
  room.value ? i18nText(room.value.i18n, 'room_name', room.value.room_name) : ''
));

// 头像取图复用 src/avatar.ts（与 PC 同一条规则：/avatars/NNN.png，由 agent 名哈希得出）。
const headerAgent = computed(() => {
  const current = room.value;
  if (!current) {
    return null;
  }
  const turnAgentId = current.current_turn_agent_id;
  const target = agents.value.find((agent) => agent.id === turnAgentId)
    ?? agents.value.find((agent) => current.agents.includes(Number(agent.id)))
    ?? null;
  return target ? { name: displayName(target), avatarUrl: getAgentAvatarUrl(target.name) } : null;
});

const memberCount = computed(() => room.value?.agents.length ?? 0);

function goBack(): void {
  // 直接深链进聊天页时没有上一页，回退会离开应用，这时改为回列表。
  if (window.history.length > 1) {
    router.back();
    return;
  }
  void router.replace({ name: 'mobile-rooms' });
}
</script>

<template>
  <section class="mx-page mx-page--detail">
    <header class="mx-page__header mx-page__header--detail">
      <button type="button" class="mx-back" :aria-label="t('common.back')" @click="goBack">
        <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true">
          <path
            d="M14.5 5.5 8 12l6.5 6.5"
            fill="none"
            stroke="currentColor"
            stroke-width="1.9"
            stroke-linecap="round"
            stroke-linejoin="round"
          />
        </svg>
      </button>

      <img
        v-if="headerAgent"
        class="mx-chat__avatar"
        :src="headerAgent.avatarUrl"
        :alt="headerAgent.name"
        width="34"
        height="34"
      />

      <div class="mx-page__title-block">
        <h1 class="mx-page__title mx-page__title--detail">{{ roomTitle || t('chat.noRoom') }}</h1>
        <p v-if="room" class="mx-page__subtitle">
          {{ t('room.membersCount', { count: memberCount }) }}
        </p>
      </div>
    </header>

    <div class="mx-chat__stream" role="log">
      <p class="mx-chat__empty">{{ t('message.noMessage') }}</p>
    </div>

    <footer class="mx-chat__composer">
      <div class="mx-chat__input-placeholder">{{ t('chat.inputPlaceholder') }}</div>
    </footer>
  </section>
</template>

<style scoped>
.mx-chat__avatar {
  flex: 0 0 auto;
  border-radius: 10px;
  background: var(--surface-chip);
}

.mx-chat__stream {
  flex: 1 1 auto;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 16px;
  overflow-y: auto;
  overscroll-behavior-y: contain;
  -webkit-overflow-scrolling: touch;
}

.mx-chat__empty {
  margin: 0;
  color: var(--text-tertiary);
  font-size: 0.86rem;
}

.mx-chat__composer {
  flex: 0 0 auto;
  padding: 10px 12px calc(10px + env(safe-area-inset-bottom, 0px));
  border-top: 1px solid var(--border-subtle);
  background: var(--surface-panel);
}

.mx-chat__input-placeholder {
  padding: 10px 14px;
  border: 1px dashed var(--border-default);
  border-radius: 12px;
  color: var(--text-tertiary);
  font-size: 0.86rem;
}
</style>
