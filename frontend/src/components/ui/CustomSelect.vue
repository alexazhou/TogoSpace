<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, type CSSProperties } from 'vue';

type CustomSelectOption = {
  value: string;
  label: string;
  /**
   * 可选分组标题：同一 `group` 的选项在菜单里归到该组，前边渲染一条组标题。
   * 省略时按平铺列表渲染（既有调用方行为不变）。
   */
  group?: string;
  /** 当前值已不可用（例如引用的供应商模型被删除/禁用），仅做视觉弱化提示。 */
  unavailable?: boolean;
};

const props = defineProps<{
  modelValue: string;
  options: CustomSelectOption[];
  placeholder?: string;
  disabled?: boolean;
  compact?: boolean;
}>();

const emit = defineEmits<{
  'update:modelValue': [value: string];
}>();

const rootRef = ref<HTMLElement | null>(null);
const buttonRef = ref<HTMLElement | null>(null);
const menuRef = ref<HTMLElement | null>(null);
const open = ref(false);

const selectedOption = computed(() =>
  props.options.find((option) => option.value === props.modelValue) ?? null,
);

/** 按出现顺序把选项切成组；没有 `group` 的项归到 `group: null` 的匿名组。 */
const optionGroups = computed(() => {
  const groups: { group: string | null; options: CustomSelectOption[] }[] = [];
  for (const option of props.options) {
    const key = option.group ?? null;
    const last = groups[groups.length - 1];
    if (last && last.group === key) {
      last.options.push(option);
      continue;
    }
    groups.push({ group: key, options: [option] });
  }
  return groups;
});

const hasGroupedOptions = computed(() => props.options.some((option) => Boolean(option.group)));

const buttonLabel = computed(() => selectedOption.value?.label || props.placeholder || '请选择');

const menuStyle = computed<CSSProperties>(() => {
  const btn = buttonRef.value;
  if (!btn) return {};
  const rect = btn.getBoundingClientRect();
  const computedBtnStyle = typeof window !== 'undefined' ? window.getComputedStyle(btn) : null;
  return {
    position: 'fixed',
    top: `${rect.bottom + 6}px`,
    left: `${rect.left}px`,
    width: `${rect.width}px`,
    fontSize: computedBtnStyle ? computedBtnStyle.fontSize : undefined,
    fontFamily: computedBtnStyle ? computedBtnStyle.fontFamily : undefined,
  };
});

function closeMenu(): void {
  open.value = false;
}

function toggleMenu(): void {
  if (props.disabled) return;
  open.value = !open.value;
}

function selectOption(value: string): void {
  emit('update:modelValue', value);
  closeMenu();
}

// 点击外部关闭（包括点击另一个 CustomSelect 的按钮）
function handleDocumentPointerDown(event: PointerEvent): void {
  if (!open.value) return;
  const target = event.target;
  if (!(target instanceof Node)) return;
  const inRoot = rootRef.value?.contains(target);
  const inMenu = menuRef.value?.contains(target);
  if (!inRoot && !inMenu) {
    closeMenu();
  }
}

function handleEscape(event: KeyboardEvent): void {
  if (event.key === 'Escape' && open.value) {
    closeMenu();
  }
}

onMounted(() => {
  document.addEventListener('pointerdown', handleDocumentPointerDown);
  document.addEventListener('keydown', handleEscape);
});

onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', handleDocumentPointerDown);
  document.removeEventListener('keydown', handleEscape);
});
</script>

<template>
  <div
    ref="rootRef"
    class="custom-select"
    :class="{ 'is-open': open, 'is-disabled': disabled, 'is-compact': compact }"
  >
    <button
      ref="buttonRef"
      type="button"
      class="custom-select__button"
      :disabled="disabled"
      :aria-expanded="open"
      aria-haspopup="listbox"
      @click="toggleMenu"
    >
      <span class="custom-select__label">{{ buttonLabel }}</span>
      <svg class="custom-select__icon" viewBox="0 0 16 16" aria-hidden="true">
        <path d="m4 6 4 4 4-4" />
      </svg>
    </button>

    <Teleport to="body">
      <div
        v-if="open"
        ref="menuRef"
        class="custom-select__menu"
        :class="{ 'is-compact': compact }"
        role="listbox"
        :style="menuStyle"
      >
        <template v-if="hasGroupedOptions">
          <div v-for="(group, index) in optionGroups" :key="`group-${index}-${group.group ?? 'plain'}`" class="custom-select__group">
            <div v-if="group.group" class="custom-select__group-title" role="presentation">{{ group.group }}</div>
            <button
              v-for="option in group.options"
              :key="option.value"
              type="button"
              class="custom-select__option"
              :class="{ 'is-selected': option.value === modelValue, 'is-unavailable': option.unavailable }"
              role="option"
              :aria-selected="option.value === modelValue"
              @click="selectOption(option.value)"
            >
              <span>{{ option.label }}</span>
              <span v-if="option.value === modelValue" class="custom-select__check">✓</span>
            </button>
          </div>
        </template>
        <button
          v-else
          v-for="option in options"
          :key="option.value"
          type="button"
          class="custom-select__option"
          :class="{ 'is-selected': option.value === modelValue }"
          role="option"
          :aria-selected="option.value === modelValue"
          @click="selectOption(option.value)"
        >
          <span>{{ option.label }}</span>
          <span v-if="option.value === modelValue" class="custom-select__check">✓</span>
        </button>
      </div>
    </Teleport>
  </div>
</template>

<style scoped>
.custom-select {
  position: relative;
}

.custom-select__button {
  width: 100%;
  min-height: 48px;
  padding: 10px 12px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  border: 1px solid var(--panel-border);
  border-radius: 12px;
  background: var(--panel-bg);
  color: var(--text-strong);
  cursor: pointer;
  font: inherit;
  font-size: 0.88rem;
  text-align: left;
}

.custom-select__button:hover,
.custom-select__button:focus-visible,
.custom-select.is-open .custom-select__button {
  border-color: var(--focus-border);
}

.custom-select__button:disabled {
  cursor: not-allowed;
  border: 1px dashed var(--form-input-readonly-border);
  background: var(--form-input-readonly-bg);
  color: var(--form-input-readonly-text);
  -webkit-text-fill-color: var(--form-input-readonly-text);
}

.custom-select__button:disabled .custom-select__icon {
  stroke: var(--form-input-readonly-text);
}

.is-compact .custom-select__button {
  padding: 2px 8px;
  min-height: 28px;
  border-radius: 6px;
  font-size: 13px;
}

.custom-select__menu.is-compact {
  padding: 3px;
  gap: 1px;
}

.custom-select__menu.is-compact .custom-select__option {
  min-height: 24px;
  padding: 0 6px;
  border-radius: 4px;
  font-size: 13px;
}

.custom-select__group {
  display: flex;
  flex-direction: column;
}

.custom-select__group-title {
  padding: 6px 8px 2px;
  color: var(--text-muted, #7c8698);
  font-size: 0.74rem;
  letter-spacing: 0.02em;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.custom-select__group + .custom-select__group .custom-select__group-title {
  border-top: 1px solid var(--panel-border);
  margin-top: 2px;
}

.custom-select__option.is-unavailable {
  color: var(--text-muted, #7c8698);
  font-style: italic;
}

.custom-select__label {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.custom-select__icon {
  width: 12px;
  height: 12px;
  flex: 0 0 auto;
  fill: none;
  stroke: var(--accent);
  stroke-width: 1.8;
  stroke-linecap: round;
  stroke-linejoin: round;
}

.custom-select__menu {
  position: fixed;
  z-index: 9999;
  max-height: 240px;
  overflow: auto;
  padding: 4px;
  display: grid;
  gap: 2px;
  border: 1px solid var(--panel-border);
  border-radius: 10px;
  background: color-mix(in srgb, var(--panel-bg) 96%, var(--surface-soft) 4%);
  box-shadow: 0 10px 24px rgba(0, 0, 0, 0.14);
  font-size: 0.88rem;
}

:root[data-theme='light'] .custom-select__menu {
  background: #ffffff;
}

.custom-select__option {
  width: 100%;
  min-height: 28px;
  padding: 0 8px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  border: 1px solid transparent;
  border-radius: 6px;
  background: transparent;
  color: var(--text-strong);
  cursor: pointer;
  font: inherit;
  font-size: inherit;
  line-height: 1.35;
  text-align: left;
  overflow: hidden;
}

.custom-select__option > span {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.custom-select__option:hover,
.custom-select__option:focus-visible,
.custom-select__option.is-selected {
  border-color: color-mix(in srgb, var(--focus-border) 42%, transparent);
  background: color-mix(in srgb, var(--selected) 72%, var(--surface-soft) 28%);
}

.custom-select__check {
  color: var(--accent);
  font-size: 0.9em;
}
</style>
