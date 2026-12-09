<script setup lang="ts">
/**
 * 分段选择器（#503）：一组互斥选项，点一下选中并立即生效。
 *
 * 用 `role="radiogroup"` + 每个选项 `role="radio"`：读屏能听出「这是单选组」，
 * 而不是一排认识不清的按钮。选中态同时给 `aria-checked`，不靠颜色单独表达。
 */
export interface SettingsOption {
  value: string;
  label: string;
  /** 选项下方的小字说明，可省略。 */
  note?: string;
}

const props = defineProps<{
  modelValue: string;
  options: SettingsOption[];
  disabled?: boolean;
}>();

const emit = defineEmits<{
  select: [value: string];
}>();

function choose(value: string): void {
  if (props.disabled || value === props.modelValue) {
    return;
  }
  emit('select', value);
}
</script>

<template>
  <div class="mx-set-options" role="radiogroup">
    <button
      v-for="option in options"
      :key="option.value"
      type="button"
      class="mx-set-options__item"
      :class="{ 'is-active': option.value === modelValue }"
      role="radio"
      :aria-checked="option.value === modelValue"
      :disabled="disabled"
      @click="choose(option.value)"
    >
      <span class="mx-set-options__text">
        <span class="mx-set-options__label">{{ option.label }}</span>
        <span v-if="option.note" class="mx-set-options__note">{{ option.note }}</span>
      </span>
      <span v-if="option.value === modelValue" class="mx-set-options__check" aria-hidden="true">✓</span>
    </button>
  </div>
</template>

<style scoped>
.mx-set-options {
  display: flex;
  flex-direction: column;
}

.mx-set-options__item {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  min-height: 48px;
  padding: 12px 14px;
  border: 0;
  border-top: 1px solid var(--border-subtle);
  background: transparent;
  color: var(--text-primary);
  font: inherit;
  font-size: 0.94rem;
  text-align: left;
  cursor: pointer;
  transition: background-color 0.15s ease;
  -webkit-tap-highlight-color: transparent;
}

.mx-set-options__item:first-child {
  border-top: 0;
}

.mx-set-options__item:active:not(:disabled) {
  background: var(--surface-panel-muted);
}

.mx-set-options__item.is-active .mx-set-options__label {
  font-weight: 600;
}

.mx-set-options__item:disabled {
  opacity: 0.55;
  cursor: default;
}

.mx-set-options__text {
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.mx-set-options__note {
  color: var(--text-tertiary);
  font-size: 0.76rem;
  font-weight: 400;
}

.mx-set-options__check {
  flex: 0 0 auto;
  color: var(--state-info);
  font-size: 1rem;
  font-weight: 700;
}
</style>
