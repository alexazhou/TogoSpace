<script setup lang="ts">
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRouter } from 'vue-router';
import { useTeamRooms } from '../../realtime/selectors';
import { useMobileRuntime } from '../composables/useMobileRuntime';

/**
 * 手机端底部 tab（#492 标准 4）：按设计稿 3 个 tab（Chats / Tasks / Settings）。
 *
 * 未读总数角标只挂在 Chats 上：它是「所有房间未读之和」，与列表里的逐行红点同源
 * （`useTeamRooms` 读 runtimeStore，WS 推来的未读会即时反应），不是另算一套。
 */
defineProps<{ active: 'rooms' | 'tasks' | 'settings' }>();

const router = useRouter();
const { t } = useI18n();
const { teamId } = useMobileRuntime();

const rooms = useTeamRooms(teamId);
const unreadTotal = computed(() => rooms.value.reduce((sum, room) => sum + (room.unread > 0 ? room.unread : 0), 0));

type TabKey = 'rooms' | 'tasks' | 'settings';

const tabs: { key: TabKey; labelKey: string; routeName: string }[] = [
  // #513：底部 tab 文案从「聊天室」改成「消息」（Operator 2026-12-09 定）。
  // 用移动端专用键而不是改 `room.chatRooms`：那个键 PC 侧还在用（`RoomListSection` /
  // `ConsolePage` 三处标题），改值会顺带改掉 PC 端文案，越过本单「不改 PC 端」的边界。
  { key: 'rooms', labelKey: 'mobile.messagesTab', routeName: 'mobile-rooms' },
  { key: 'tasks', labelKey: 'console.viewTasks', routeName: 'mobile-tasks' },
  { key: 'settings', labelKey: 'settings.title', routeName: 'mobile-settings' },
];

function go(name: string): void {
  // tab 之间切换不堆历史（replace），否则返回键会在 tab 间来回跳。
  void router.replace({ name });
}
</script>

<template>
  <nav class="mx-tabbar" aria-label="main">
    <button
      v-for="tab in tabs"
      :key="tab.key"
      type="button"
      class="mx-tabbar__item"
      :class="{ 'mx-tabbar__item--active': active === tab.key }"
      :aria-current="active === tab.key ? 'page' : undefined"
      @click="go(tab.routeName)"
    >
      <span class="mx-tabbar__icon" aria-hidden="true">
        <svg v-if="tab.key === 'rooms'" viewBox="0 0 24 24" width="23" height="23">
          <path
            d="M4 5.5A2.5 2.5 0 0 1 6.5 3h11A2.5 2.5 0 0 1 20 5.5v8A2.5 2.5 0 0 1 17.5 16H9l-5 4v-4.2A2.5 2.5 0 0 1 4 13.5z"
            fill="none"
            stroke="currentColor"
            stroke-width="1.7"
            stroke-linejoin="round"
          />
        </svg>
        <svg v-else-if="tab.key === 'tasks'" viewBox="0 0 24 24" width="23" height="23">
          <rect x="3.4" y="4.4" width="17.2" height="15.2" rx="3.2" fill="none" stroke="currentColor" stroke-width="1.7" />
          <path d="M7.6 12.2l2.5 2.5 5.4-5.6" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
        <svg v-else viewBox="0 0 24 24" width="23" height="23">
          <circle cx="12" cy="12" r="3.1" fill="none" stroke="currentColor" stroke-width="1.7" />
          <path
            d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9c.26.6.85 1 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"
            fill="none"
            stroke="currentColor"
            stroke-width="1.7"
            stroke-linecap="round"
            stroke-linejoin="round"
          />
        </svg>
        <span
          v-if="tab.key === 'rooms' && unreadTotal > 0"
          class="mx-tabbar__badge"
          :aria-label="t('mobile.unreadCount', { count: unreadTotal })"
        >{{ unreadTotal > 99 ? '99+' : unreadTotal }}</span>
      </span>
      <span class="mx-tabbar__label">{{ t(tab.labelKey) }}</span>
    </button>
  </nav>
</template>

<style scoped>
.mx-tabbar {
  display: flex;
  flex: 0 0 auto;
  align-items: stretch;
  gap: 4px;
  /* standalone 下 --mx-safe-bottom 为 34px，减 12px（下限 6px）使底栏总高贴近原生 iOS（~74px），
     避免文本下方留出过宽白边；浏览器模式下 --mx-safe-bottom 为 0px，回落为 6px。 */
  padding: 6px 8px max(6px, calc(var(--mx-safe-bottom) - 12px));
  border-top: 1px solid var(--border-subtle);
  background: var(--surface-panel);
  /* iOS 上 tab 栏不吞触摸滚动 */
  touch-action: manipulation;
}

.mx-tabbar__item {
  flex: 1 1 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 2px;
  min-height: 46px;
  padding: 4px 6px;
  border: 0;
  border-radius: 12px;
  background: transparent;
  color: var(--text-tertiary);
  /* #523：0.7rem≈11.2px 低于 HIG 的 tab 标签 10pt（≈13.3px）。0.8rem≈12.8px，
     既贴近 HIG 又不至于挤爆 393px 下的四等分宽度。 */
  font-size: 0.8rem;
  font-family: inherit;
  -webkit-tap-highlight-color: transparent;
  transition: color 0.15s ease, background 0.15s ease;
}

.mx-tabbar__item--active {
  color: var(--state-info);
}

.mx-tabbar__item:active {
  background: var(--surface-panel-muted);
}

.mx-tabbar__icon {
  position: relative;
  display: flex;
}

/* 未读总数：贴在 Chats 图标右上角（设计稿底栏那个红点计数） */
.mx-tabbar__badge {
  position: absolute;
  top: -5px;
  left: 13px;
  min-width: 18px;
  padding: 0 4px;
  border-radius: 9px;
  background: var(--state-danger);
  color: #fff;
  /* #523：0.62rem≈9.9px 太小，与标签同步放大到 0.68rem≈10.9px */
  font-size: 0.68rem;
  font-weight: 700;
  line-height: 16px;
  text-align: center;
}
</style>
