<script setup lang="ts">
/**
 * 标题行右侧的主题快捷按钮（#507 对齐参考图右上角那个圆形按钮）。
 *
 * 三种模式各有自己的字形，不靠颜色区别（深色界面里颜色差异不可靠）：
 * - `light` → 太阳
 * - `dark` → 月亮
 * - `system` → 半明半暗的圆（「跟随系统」，与 SettingsIcon 里 appearance 同一语汇）
 * 当模式是 `system` 时，字形用**半圆**表示「由系统决定」，并额外给底色加一圈虚线边，
 * 让「现在实际是亮还是暗」与「由谁决定」两个信息都能看出。
 *
 * 组件只发 `toggle` 事件，切换语义（循环顺序、持久化、失败提示）由页面决定。
 */
import { computed } from 'vue';

const props = defineProps<{
  /** 用户选择的模式。 */
  mode: 'light' | 'dark' | 'system';
  /** 当前实际生效的外观（system 模式下由 OS 决定）。 */
  resolved: 'light' | 'dark';
  /** 无障碍标签（由页面按当前语言给出，含「当前：xx」信息）。 */
  label: string;
}>();

const emit = defineEmits<{
  toggle: [];
}>();

const isSystem = computed(() => props.mode === 'system');
</script>

<template>
  <button
    type="button"
    class="mx-theme-shortcut"
    :class="{ 'is-system': isSystem }"
    :aria-label="label"
    :title="label"
    @click="emit('toggle')"
  >
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
      <!-- 明：太阳 -->
      <g v-if="mode === 'light'">
        <circle cx="12" cy="12" r="4.2" />
        <path d="M12 3v2.2M12 18.8V21M4.2 12H2M22 12h-2.2M6.3 6.3L4.8 4.8M19.2 19.2l-1.5-1.5M17.7 6.3l1.5-1.5M4.8 19.2l1.5-1.5" />
      </g>
      <!-- 暗：月亮 -->
      <g v-else-if="mode === 'dark'">
        <path d="M20 14.2A8.2 8.2 0 0 1 9.8 4a8.4 8.4 0 1 0 10.2 10.2z" />
      </g>
      <!-- 跟随系统：半明半暗 -->
      <g v-else>
        <circle cx="12" cy="12" r="8" />
        <path d="M12 4a8 8 0 0 1 0 16z" fill="currentColor" stroke="none" opacity="0.7" />
      </g>
    </svg>
    <!-- system 模式下用一个小点标出「实际生效」的那一侧，避免用户以为按钮失灵 -->
    <span v-if="isSystem" class="mx-theme-shortcut__resolved" :data-resolved="resolved" aria-hidden="true" />
  </button>
</template>

<style scoped>
.mx-theme-shortcut {
  display: inline-flex;
  flex: none;
  align-items: center;
  justify-content: center;
  width: 38px;
  height: 38px;
  border: 1px solid var(--border-subtle);
  border-radius: 50%;
  background: var(--surface-chip);
  color: var(--text-secondary);
  cursor: pointer;
  -webkit-tap-highlight-color: transparent;
}

.mx-theme-shortcut:active {
  background: var(--mx-row-selected-bg);
}

/* 跟随系统：虚线边表示「不是我定的」 */
.mx-theme-shortcut.is-system {
  border-style: dashed;
}

.mx-theme-shortcut svg {
  width: 19px;
  height: 19px;
}

.mx-theme-shortcut__resolved {
  position: absolute;
  width: 6px;
  height: 6px;
  margin: 22px 0 0 22px;
  border-radius: 50%;
  background: var(--text-tertiary);
}

.mx-theme-shortcut__resolved[data-resolved='light'] {
  background: var(--state-warning, #e5a13a);
}

.mx-theme-shortcut__resolved[data-resolved='dark'] {
  background: var(--accent, #4a9eff);
}
</style>
