<script setup lang="ts">
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import { useMobileTheme } from '../composables/useMobileTheme';

/**
 * 手机端日/夜主题切换按钮。
 *
 * 会话页顶栏与任务页的合并头部共用这一个组件：两处各写一遍图标与文案，
 * 迟早会漂成「一个能切、一个文案不对」两套实现。
 */
const { t } = useI18n();
const { isDark, toggle } = useMobileTheme();

const label = computed(() => (isDark.value ? t('topbar.switchToLight') : t('topbar.switchToDark')));
</script>

<template>
  <button type="button" class="mx-theme-btn" :aria-label="label" :title="label" @click="toggle">
    <!-- 当前是暗色 → 按钮给出「切换到亮色」的太阳；反之给月亮 -->
    <svg v-if="isDark" viewBox="0 0 24 24" class="mx-theme-btn__icon" aria-hidden="true">
      <circle cx="12" cy="12" r="4.2" fill="none" stroke="currentColor" stroke-width="1.8" />
      <path
        d="M12 3v2.2M12 18.8V21M3 12h2.2M18.8 12H21M5.6 5.6l1.6 1.6M16.8 16.8l1.6 1.6M18.4 5.6l-1.6 1.6M7.2 16.8l-1.6 1.6"
        fill="none"
        stroke="currentColor"
        stroke-width="1.7"
        stroke-linecap="round"
      />
    </svg>
    <svg v-else viewBox="0 0 24 24" class="mx-theme-btn__icon" aria-hidden="true">
      <path
        d="M20 14.2A8.2 8.2 0 0 1 9.8 4a8.6 8.6 0 1 0 10.2 10.2z"
        fill="none"
        stroke="currentColor"
        stroke-width="1.8"
        stroke-linejoin="round"
      />
    </svg>
  </button>
</template>

<style scoped>
.mx-theme-btn {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  justify-content: center;
  width: 38px;
  height: 38px;
  border: 0;
  border-radius: 11px;
  background: transparent;
  color: var(--text-secondary);
  -webkit-tap-highlight-color: transparent;
}

.mx-theme-btn:active {
  background: var(--surface-panel-muted);
  color: var(--text-primary);
}

.mx-theme-btn__icon {
  width: 21px;
  height: 21px;
}
</style>
