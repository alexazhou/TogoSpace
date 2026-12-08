<script setup lang="ts">
/**
 * 手机端开关（#512）。
 *
 * PC 侧有 `components/ui/ToggleSwitch.vue`，但它长在 PC 的视觉语言里（`--text-strong` 等一套
 * PC token + hover 态），手机端颜色锚点是 `theme/tokens.css` 里两端共用的那批，
 * 交互手感也不同（iOS 开关是 51×31 的胶囊 + 44px 触摸目标）。所以这里单独做，
 * 不把 PC 组件硬塞进来 —— 也不去改 PC 组件的样式，避免两头互相污染。
 *
 * 纯受控组件：不发请求、不改状态，值靠 `v-model`，业务在面板里做。
 */
withDefaults(defineProps<{
  /** 当前是否打开。 */
  modelValue: boolean;
  /** 无障碍名（开关本身不显示文字，文字在旁边的行里）。 */
  label?: string;
  /** 忙碌/禁用：置灰且不响应点击。 */
  disabled?: boolean;
}>(), {
  label: '',
  disabled: false,
});

const emit = defineEmits<{
  'update:modelValue': [value: boolean];
}>();
</script>

<template>
  <button
    type="button"
    role="switch"
    class="mx-toggle"
    :class="{ 'is-on': modelValue, 'is-disabled': disabled }"
    :aria-checked="modelValue"
    :aria-label="label || undefined"
    :disabled="disabled"
    @click="emit('update:modelValue', !modelValue)"
  >
    <span class="mx-toggle__knob" />
  </button>
</template>

<style scoped>
/* 触摸目标 44px 高（iOS HIG），视觉胶囊 51×31 居中放进去 */
.mx-toggle {
  position: relative;
  display: inline-flex;
  flex: none;
  align-items: center;
  width: 51px;
  height: 31px;
  padding: 0;
  border: 0;
  border-radius: 999px;
  background: var(--surface-panel-muted);
  box-shadow: inset 0 0 0 1px var(--border-subtle);
  cursor: pointer;
  transition: background-color 0.18s ease;
  -webkit-tap-highlight-color: transparent;
}

/* 用伪元素把可点区域撑到 44px，不改变视觉尺寸 */
.mx-toggle::after {
  position: absolute;
  inset: -7px -2px;
  content: '';
}

.mx-toggle.is-on {
  background: var(--state-success);
  box-shadow: none;
}

.mx-toggle.is-disabled {
  opacity: 0.55;
  cursor: default;
}

.mx-toggle__knob {
  width: 27px;
  height: 27px;
  margin-left: 2px;
  border-radius: 999px;
  background: #fff;
  box-shadow: 0 1px 3px rgb(0 0 0 / 24%);
  transition: transform 0.18s ease;
}

.mx-toggle.is-on .mx-toggle__knob {
  transform: translateX(20px);
}

/* 深色底上白色滑块对比更强，不需要额外处理；浅色底同理。 */
</style>
