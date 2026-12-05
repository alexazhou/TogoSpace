<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted } from 'vue';
import { RouterView, useRoute } from 'vue-router';
import { useI18n } from 'vue-i18n';
import MobileTabBar from './components/MobileTabBar.vue';
import { useMobileRuntime } from './composables/useMobileRuntime';

const route = useRoute();
const { t } = useI18n();
const { ready, error, bootstrap, teardown } = useMobileRuntime();

// tab 高亮由路由 meta 决定：聊天页属于 rooms 这一支（meta.tab = 'rooms'）。
const activeTab = computed<'rooms' | 'settings'>(() => (
  route.meta.tab === 'settings' ? 'settings' : 'rooms'
));

// 详情页（聊天）隐藏底部 tab：列表 → 聊天是明确的层级推进，不是平级 tab 切换。
const showTabBar = computed(() => route.meta.hideTabBar !== true);

onMounted(() => {
  void bootstrap();
});

onBeforeUnmount(() => {
  teardown();
});
</script>

<template>
  <div class="mx-app">
    <RouterView />

    <div v-if="!ready && !error" class="mx-boot" role="status">{{ t('common.loading') }}</div>
    <div v-else-if="error" class="mx-boot mx-boot--error" role="alert">{{ error }}</div>

    <MobileTabBar v-if="showTabBar" :active="activeTab" />
  </div>
</template>

<style scoped>
.mx-app {
  position: relative;
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
}

.mx-boot {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  background: var(--surface-page);
  color: var(--text-secondary);
  font-size: 0.92rem;
  text-align: center;
}

.mx-boot--error {
  color: var(--state-danger);
}
</style>
