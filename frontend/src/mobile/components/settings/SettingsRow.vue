<script setup lang="ts">
/**
 * 设置页「行式入口」（#507 对齐参考图）。
 *
 * 一行 = 图标 + 名称 +（当前值）+（右箭头）。两种形态都在这一个组件里：
 * - `interactive`（默认）= 可点，渲染成 `<button>`，右侧带箭头，点开页内二级选择层；
 * - 非交互（如「版本」）= 渲染成 `<div>`，右侧只有值、**不画箭头**——画了箭头就暗示能点进去，
 *   那是树形控件里的谎言。
 *
 * 组件不发请求、不改状态，只把点击抛给页面，便于单测。
 */
import SettingsIcon from './SettingsIcon.vue';

withDefaults(defineProps<{
  /** 图标语义名（见 SettingsIcon）。 */
  icon: 'appearance' | 'language' | 'team' | 'system' | 'version' | 'account' | 'server';
  /** 图标色调。 */
  tone?: 'blue' | 'green' | 'amber' | 'violet' | 'gray';
  /** 行名称。 */
  label: string;
  /** 右侧当前值（如「深色」「English」），省略则不显示。 */
  value?: string;
  /** 值是否用弱化色（默认弱化；失败态由调用方传 tone 类，不走这里）。 */
  valueTone?: 'normal' | 'muted' | 'danger';
  /** 是否可点（渲染 button + 箭头）。 */
  interactive?: boolean;
  /** 禁用（可点行但当前不可操作，如切换中）。 */
  disabled?: boolean;
}>(), {
  tone: 'blue',
  value: '',
  valueTone: 'muted',
  interactive: true,
  disabled: false,
});

const emit = defineEmits<{
  select: [];
}>();

function onClick(): void {
  emit('select');
}
</script>

<template>
  <component
    :is="interactive ? 'button' : 'div'"
    class="mx-set-row"
    :class="{ 'mx-set-row--static': !interactive, 'is-disabled': disabled }"
    :type="interactive ? 'button' : undefined"
    :disabled="interactive ? disabled : undefined"
    @click="interactive && onClick()"
  >
    <SettingsIcon :name="icon" :tone="tone" />
    <span class="mx-set-row__label">{{ label }}</span>
    <span v-if="value" class="mx-set-row__value" :class="`is-${valueTone}`">{{ value }}</span>
    <svg
      v-if="interactive"
      class="mx-set-row__chevron"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      stroke-width="2"
      stroke-linecap="round"
      stroke-linejoin="round"
      aria-hidden="true"
    >
      <path d="M9 5l7 7-7 7" />
    </svg>
  </component>
</template>

<style scoped>
.mx-set-row {
  display: flex;
  /* 显式 border-box：`button` 默认就是 border-box，`div`（不可点行）却是 content-box，
     不写这一行会让静态行比卡片宽出 padding 的 28px，值被裁在卡片外面。 */
  box-sizing: border-box;
  width: 100%;
  align-items: center;
  gap: 12px;
  min-height: 54px;
  padding: 0 14px;
  border: 0;
  background: transparent;
  color: var(--text-primary);
  font: inherit;
  font-size: 0.94rem;
  text-align: left;
  cursor: pointer;
  -webkit-tap-highlight-color: transparent;
}

.mx-set-row + .mx-set-row,
.mx-set-row + .mx-set-row--static {
  border-top: 1px solid var(--border-subtle);
}

.mx-set-row--static {
  cursor: default;
}

.mx-set-row:active:not(.is-disabled):not(.mx-set-row--static) {
  background: var(--mx-row-selected-bg);
}

.mx-set-row.is-disabled {
  opacity: 0.55;
  cursor: default;
}

.mx-set-row__label {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mx-set-row__value {
  flex: none;
  max-width: 46%;
  overflow: hidden;
  font-size: 0.86rem;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mx-set-row__value.is-muted {
  color: var(--text-tertiary);
}

.mx-set-row__value.is-normal {
  color: var(--text-secondary);
}

.mx-set-row__value.is-danger {
  color: var(--text-danger-strong);
}

.mx-set-row__chevron {
  flex: none;
  width: 16px;
  height: 16px;
  color: var(--text-tertiary);
  opacity: 0.8;
}
</style>
