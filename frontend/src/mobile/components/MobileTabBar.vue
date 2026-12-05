<script setup lang="ts">
import { useI18n } from 'vue-i18n';
import { useRouter } from 'vue-router';

defineProps<{ active: 'rooms' | 'settings' }>();

const router = useRouter();
const { t } = useI18n();

type TabKey = 'rooms' | 'settings';

const tabs: { key: TabKey; labelKey: string; routeName: string }[] = [
  { key: 'rooms', labelKey: 'room.chatRooms', routeName: 'mobile-rooms' },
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
        <svg v-if="tab.key === 'rooms'" viewBox="0 0 24 24" width="22" height="22">
          <path
            d="M4 5.5A2.5 2.5 0 0 1 6.5 3h11A2.5 2.5 0 0 1 20 5.5v8A2.5 2.5 0 0 1 17.5 16H9l-5 4v-4.2A2.5 2.5 0 0 1 4 13.5z"
            fill="none"
            stroke="currentColor"
            stroke-width="1.7"
            stroke-linejoin="round"
          />
        </svg>
        <svg v-else viewBox="0 0 24 24" width="22" height="22">
          <circle cx="12" cy="8.5" r="3.6" fill="none" stroke="currentColor" stroke-width="1.7" />
          <path
            d="M4.8 20c0-3.6 3.2-5.6 7.2-5.6s7.2 2 7.2 5.6"
            fill="none"
            stroke="currentColor"
            stroke-width="1.7"
            stroke-linecap="round"
          />
        </svg>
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
  padding: 6px 8px calc(6px + env(safe-area-inset-bottom, 0px));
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
  font-size: 0.7rem;
  font-family: inherit;
  -webkit-tap-highlight-color: transparent;
  transition: color 0.15s ease, background 0.15s ease;
}

.mx-tabbar__item--active {
  color: var(--text-primary);
  background: var(--surface-elevated);
}

.mx-tabbar__item:active {
  background: var(--surface-panel-muted);
}

.mx-tabbar__icon {
  display: flex;
}
</style>
