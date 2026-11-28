<script setup lang="ts">
/**
 * 统一错误横幅。
 *
 * 只收口「圆角 / 背景 / 边框 / 文字色 / 内边距」这五项（此前 6 个面板各抄一份 scoped CSS）。
 * 外边距属于各面板自己的排版上下文（块级面板 `margin: 0 10px 10px`、flex+gap 面板不叠加），
 * 因此留在调用方的 `.error-banner` 规则里，组件不写 margin。
 *
 * 根元素保留 `.error-banner` class：现有单测（如 AgentMemoryPanel.test.ts）直接按这个 class 断言文案。
 */
withDefaults(
  defineProps<{
    /** 文案；不传则渲染默认插槽（两者都给时插槽优先）。 */
    message?: string;
    /**
     * `compact`：设置页表单区沿用的旧视觉（更小内边距与字号、danger 混色底、`--text-strong` 文字色）。
     * 默认样式吃 `--banner-error-*` token，兼容暗/浅色主题。
     */
    compact?: boolean;
  }>(),
  {
    message: '',
    compact: false,
  },
);
</script>

<template>
  <div class="error-banner" :class="{ 'error-banner--compact': compact }">
    <slot>{{ message }}</slot>
  </div>
</template>

<style scoped>
.error-banner {
  padding: 14px;
  border-radius: 10px;
  border: 1px solid var(--banner-error-border);
  background: var(--banner-error-bg);
  color: var(--banner-error-text);
}

.error-banner--compact {
  padding: 8px 12px;
  border-radius: 8px;
  border-color: color-mix(in srgb, var(--danger) 40%, var(--panel-border) 60%);
  background: color-mix(in srgb, var(--danger) 12%, var(--panel-bg) 88%);
  color: var(--text-strong);
  font-size: 0.82rem;
}
</style>
