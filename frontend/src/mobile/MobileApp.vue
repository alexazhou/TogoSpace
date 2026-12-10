<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted } from 'vue';
import { RouterView, useRoute } from 'vue-router';
import { useI18n } from 'vue-i18n';
import MobileTabBar from './components/MobileTabBar.vue';
import MobileLoginPage from './pages/MobileLoginPage.vue';
import { useMobileRuntime } from './composables/useMobileRuntime';
import { useMobileAuth } from './composables/useMobileAuth';

const route = useRoute();
const { t } = useI18n();
const { ready, error, bootstrap, teardown } = useMobileRuntime();
const {
  authenticated,
  checking,
  busy,
  message,
  restore,
  retry,
  submitToken,
  watchAuthExpiry,
} = useMobileAuth();

// tab 高亮由路由 meta 决定：三个平级 tab（rooms / tasks / settings），聊天页属于 rooms 这一支。
const activeTab = computed<'rooms' | 'tasks' | 'settings'>(() => {
  if (route.meta.tab === 'tasks') {
    return 'tasks';
  }
  return route.meta.tab === 'settings' ? 'settings' : 'rooms';
});

// 详情页（聊天）隐藏底部 tab：列表 → 聊天是明确的层级推进，不是平级 tab 切换。
const showTabBar = computed(() => route.meta.hideTabBar !== true);

// 「连不上后端」才给重试按钮；「token 错了」是重输，不需要重试。
const canRetry = computed(() => !authenticated.value && !!message.value && !busy.value);

async function onLoginSubmit(token: string): Promise<void> {
  const ok = await submitToken(token);
  if (ok) {
    // 登录成功后才拉起运行时数据与 WebSocket（此前不连，避免 401 空转）。
    await bootstrap();
  }
}

onMounted(async () => {
  watchAuthExpiry();
  await restore();
  if (authenticated.value) {
    await bootstrap();
  }
});

onBeforeUnmount(() => {
  teardown();
});
</script>

<template>
  <div class="mx-app">
    <!-- 判定身份中：只显示加载态，避免首帧先闪一下登录页再跳走 -->
    <div v-if="checking" class="mx-boot" role="status">{{ t('common.loading') }}</div>

    <!-- 需要 token 且尚未通过：手机端自己的登录页（不套 PC 的 TokenDialog） -->
    <MobileLoginPage
      v-else-if="!authenticated"
      :busy="busy"
      :message="message"
      :can-retry="canRetry"
      @submit="onLoginSubmit"
      @retry="retry"
    />

    <template v-else>
      <RouterView />

      <div v-if="!ready && !error" class="mx-boot" role="status">{{ t('common.loading') }}</div>
      <div v-else-if="error" class="mx-boot mx-boot--error" role="alert">{{ error }}</div>

      <MobileTabBar v-if="showTabBar" :active="activeTab" />
    </template>
  </div>
</template>

<style scoped>
.mx-app {
  position: relative;
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  /* 横屏左右安全区：在**壳**上内缩一次就覆盖顶栏 / 页面 / 底栏 / 聊天输入区
     （它们都在正常流里，逐个组件写一遍既容易漏、也会出现「有的地方让了、有的地方没让」）。
     无刘海设备上 --mx-safe-left/right = 0px ⇒ 与改动前逐像素一致，不多出空白。
     铺满视口的固定层（sheet / drawer）不在这个盒子里，各自单独处理。 */
  padding-left: var(--mx-safe-left);
  padding-right: var(--mx-safe-right);
}

.mx-boot {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  /* 盖在页面上的加载/报错层用页面底色，否则会先闪一屏 PC 灰（#f2f2f2） */
  background: var(--mx-page-bg);
  color: var(--text-secondary);
  font-size: 0.92rem;
  text-align: center;
}

.mx-boot--error {
  color: var(--state-danger);
}
</style>
