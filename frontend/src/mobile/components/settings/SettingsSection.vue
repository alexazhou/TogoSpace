<script setup lang="ts">
/**
 * 设置页的分组容器（#503）。
 *
 * 只做三件事：分组标题、通栏卡片（细分隔线由子行自己画）、可选的一句说明。
 * 视觉跟列表页同一套：白/深底 + 1px 细分隔线 + 大圆角卡片，不引入新的视觉语言。
 */
defineProps<{
  /** 分组标题，留空则不渲染标题行。 */
  title?: string;
  /** 标题下的一句说明，用于解释「这一组改了会怎样」。 */
  hint?: string;
}>();
</script>

<template>
  <section class="mx-set-section">
    <h2 v-if="title" class="mx-set-section__title">{{ title }}</h2>
    <div class="mx-set-section__card">
      <slot />
    </div>
    <p v-if="hint" class="mx-set-section__hint">{{ hint }}</p>
  </section>
</template>

<style scoped>
.mx-set-section {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-top: 18px;
}

.mx-set-section:first-of-type {
  margin-top: 0;
}

.mx-set-section__title {
  margin: 0;
  padding: 0 2px;
  color: var(--text-tertiary);
  font-size: 0.74rem;
  font-weight: 600;
  letter-spacing: 0.04em;
  text-transform: uppercase;
}

.mx-set-section__card {
  border: 1px solid var(--border-subtle);
  border-radius: 16px;
  background: var(--surface-panel);
  overflow: hidden;
}

.mx-set-section__hint {
  margin: 0;
  padding: 0 2px;
  color: var(--text-tertiary);
  font-size: 0.76rem;
  line-height: 1.5;
}
</style>
