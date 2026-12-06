<script setup lang="ts">
/**
 * 设置页的操作反馈条（#503 标准 6）：每次操作完给一句可见的结果。
 *
 * 为什么不用 PC 的 toast 组件：那是 PC 的 `appUiState` 通知链，手机端没有那套 UI 载体，
 * 引入它等于把 PC 的弹窗样式搬进手机页面（单面也明确禁止动 `utils/**`、`composables/**`）。
 *
 * `role="status"` + `aria-live="polite"`：读屏会念出这行结果，不静默成功/失败。
 */
defineProps<{
  message: string;
  tone?: 'info' | 'success' | 'error';
}>();
</script>

<template>
  <p class="mx-set-toast" :class="`is-${tone ?? 'info'}`" role="status" aria-live="polite">
    {{ message }}
  </p>
</template>

<style scoped>
.mx-set-toast {
  position: fixed;
  left: 50%;
  bottom: calc(76px + var(--mx-safe-bottom, 0px));
  z-index: 20;
  max-width: min(320px, calc(100vw - 48px));
  margin: 0;
  padding: 9px 14px;
  border: 1px solid var(--border-subtle);
  border-radius: 999px;
  background: var(--surface-elevated);
  color: var(--text-primary);
  font-size: 0.8rem;
  line-height: 1.4;
  text-align: center;
  box-shadow: 0 6px 20px rgba(0, 0, 0, 0.18);
  transform: translateX(-50%);
  animation: mx-set-toast-in 0.16s ease-out;
}

.mx-set-toast.is-success {
  border-color: var(--state-success);
  color: var(--state-success);
}

.mx-set-toast.is-error {
  border-color: var(--state-danger);
  color: var(--state-danger);
}

@keyframes mx-set-toast-in {
  from {
    opacity: 0;
    transform: translate(-50%, 6px);
  }
  to {
    opacity: 1;
    transform: translate(-50%, 0);
  }
}
</style>
