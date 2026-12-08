<script setup lang="ts">
/**
 * 主题预设选择（#512，对齐 PC `AppearanceSettingsSection.vue` 的预设卡片）。
 *
 * PC 上有两个分组：**浅色预设**（`light-white` 默认 / `light-blue`）与
 * **深色预设**（`dark-blue` 默认），每张卡片是「配色预览块 + 名称 + 默认/已选标记」。
 * 手机端保持同一组预设与同一份数据来源（`theme/presets.ts` 的 `THEME_PRESETS`），
 * 只把卡片改成竖排整行 —— 393px 宽放不下 PC 的 `minmax(240px, 1fr)` 网格（两列会溢出）。
 *
 * 纯展示组件：不发请求、不改状态，选中事件抛给页面，业务在页面里做（便于单测）。
 */
import type { ThemePresetMeta } from '../../../theme/presets';

withDefaults(defineProps<{
  /** 该分组要显示的预设（页面按 mode 过滤后传入）。 */
  presets: ThemePresetMeta[];
  /** 当前生效的预设 id（用于打「已选」标记）。 */
  selectedId: string;
  /** 正在保存时禁用点击，避免连点打出多次写。 */
  disabled?: boolean;
}>(), {
  disabled: false,
});

const emit = defineEmits<{
  select: [preset: ThemePresetMeta];
}>();
</script>

<template>
  <div class="mx-preset-list">
    <button
      v-for="preset in presets"
      :key="preset.id"
      type="button"
      class="mx-preset"
      :class="{ 'is-selected': preset.id === selectedId }"
      :disabled="disabled"
      :aria-pressed="preset.id === selectedId"
      @click="emit('select', preset)"
    >
      <!-- 预览块：直接用预设自己声明的三个颜色，不在这里另编一套配色 -->
      <span
        class="mx-preset__preview"
        :style="{ background: preset.preview.page, borderColor: preset.preview.border }"
        aria-hidden="true"
      >
        <span
          class="mx-preset__preview-panel"
          :style="{ background: preset.preview.panel, borderColor: preset.preview.border }"
        >
          <span class="mx-preset__dot" :style="{ background: preset.preview.accent }" />
          <span class="mx-preset__line" :style="{ background: preset.preview.border }" />
        </span>
      </span>

      <span class="mx-preset__meta">
        <span class="mx-preset__name">
          {{ $t(preset.labelKey) }}
          <span v-if="preset.isDefault" class="mx-preset__badge">{{ $t('settings.appearance.defaultBadge') }}</span>
        </span>
        <span class="mx-preset__desc">{{ $t(preset.descKey) }}</span>
      </span>

      <svg
        v-if="preset.id === selectedId"
        class="mx-preset__check"
        viewBox="0 0 24 24"
        width="20"
        height="20"
        aria-hidden="true"
      >
        <path
          d="m5 12.5 4.5 4.5L19 7.5"
          fill="none"
          stroke="currentColor"
          stroke-width="2.2"
          stroke-linecap="round"
          stroke-linejoin="round"
        />
      </svg>
    </button>
  </div>
</template>

<style scoped>
.mx-preset-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px 14px 14px;
}

.mx-preset {
  display: flex;
  align-items: center;
  gap: 12px;
  box-sizing: border-box;
  width: 100%;
  min-height: 56px;
  padding: 10px 12px;
  border: 1px solid var(--border-subtle);
  border-radius: 14px;
  background: transparent;
  color: var(--text-primary);
  font-family: inherit;
  text-align: left;
  cursor: pointer;
  transition: border-color 0.16s ease, background-color 0.16s ease;
  -webkit-tap-highlight-color: transparent;
}

.mx-preset.is-selected {
  border-color: var(--state-success);
  background: color-mix(in srgb, var(--state-success) 10%, transparent);
}

.mx-preset:disabled {
  opacity: 0.6;
  cursor: default;
}

.mx-preset__preview {
  display: flex;
  flex: none;
  align-items: center;
  width: 56px;
  height: 38px;
  padding: 5px;
  border: 1px solid transparent;
  border-radius: 9px;
}

.mx-preset__preview-panel {
  display: flex;
  align-items: center;
  gap: 5px;
  width: 100%;
  height: 100%;
  padding: 0 6px;
  border: 1px solid transparent;
  border-radius: 6px;
}

.mx-preset__dot {
  flex: none;
  width: 8px;
  height: 8px;
  border-radius: 999px;
}

.mx-preset__line {
  flex: 1 1 auto;
  height: 4px;
  border-radius: 999px;
}

.mx-preset__meta {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.mx-preset__name {
  display: flex;
  align-items: center;
  gap: 6px;
  color: var(--text-primary);
  font-size: 0.92rem;
  font-weight: 600;
}

.mx-preset__badge {
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--surface-panel-muted);
  color: var(--text-tertiary);
  font-size: 0.68rem;
  font-weight: 500;
}

.mx-preset__desc {
  color: var(--text-tertiary);
  font-size: 0.76rem;
  line-height: 1.4;
}

.mx-preset__check {
  flex: none;
  color: var(--state-success);
}
</style>
