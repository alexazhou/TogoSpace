<script setup lang="ts">
import { computed, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import { updateSystemConfig } from '../../api';
import { darkTheme, lightTheme, themeMode } from '../../appUiState';
import {
  getPresetsByMode,
  normalizeDarkTheme,
  normalizeLightTheme,
  type ThemePresetMeta,
} from '../../theme/presets';
import ConfirmDialog from '../ui/ConfirmDialog.vue';
import SettingsBreadcrumb from './SettingsBreadcrumb.vue';
import UiTag from '../ui/UiTag.vue';
import type { SettingsBreadcrumbItem } from './types';

defineProps<{
  breadcrumbItems: SettingsBreadcrumbItem[];
}>();

const emit = defineEmits<{
  navigateBreadcrumb: [key: string];
}>();

const { t } = useI18n();
const saving = ref(false);
const pendingSwitchPreset = ref<ThemePresetMeta | null>(null);

const lightPresets = computed(() => getPresetsByMode('light'));
const darkPresets = computed(() => getPresetsByMode('dark'));

const switchDialogTitle = computed(() => {
  if (!pendingSwitchPreset.value) return '';
  return pendingSwitchPreset.value.mode === 'dark'
    ? t('settings.appearance.switchToDarkTitle')
    : t('settings.appearance.switchToLightTitle');
});

const switchDialogMessage = computed(() => {
  if (!pendingSwitchPreset.value) return '';
  const name = t(pendingSwitchPreset.value.labelKey);
  return pendingSwitchPreset.value.mode === 'dark'
    ? t('settings.appearance.switchToDarkMsg', { name })
    : t('settings.appearance.switchToLightMsg', { name });
});

function isSelected(preset: ThemePresetMeta): boolean {
  return preset.mode === 'light'
    ? lightTheme.value === preset.id
    : darkTheme.value === preset.id;
}

async function applyPresetSelection(preset: ThemePresetMeta): Promise<void> {
  if (saving.value) return;
  saving.value = true;
  try {
    if (preset.mode === 'light') {
      if (lightTheme.value !== preset.id) {
        const result = await updateSystemConfig({ light_theme: preset.id });
        lightTheme.value = normalizeLightTheme(result.light_theme);
      }
    } else {
      if (darkTheme.value !== preset.id) {
        const result = await updateSystemConfig({ dark_theme: preset.id });
        darkTheme.value = normalizeDarkTheme(result.dark_theme);
      }
    }
  } catch (error) {
    console.error('Failed to update theme preset:', error);
  } finally {
    saving.value = false;
  }
}

async function selectPreset(preset: ThemePresetMeta): Promise<void> {
  if (saving.value) return;
  if (preset.mode !== themeMode.value) {
    pendingSwitchPreset.value = preset;
    return;
  }
  if (isSelected(preset)) return;
  await applyPresetSelection(preset);
}

function closeSwitchDialog(): void {
  pendingSwitchPreset.value = null;
}

async function confirmSwitchMode(): Promise<void> {
  const preset = pendingSwitchPreset.value;
  pendingSwitchPreset.value = null;
  if (!preset) return;
  await applyPresetSelection(preset);
  themeMode.value = preset.mode;
}
</script>

<template>
  <section id="appearance" class="config-section appearance-section">
    <SettingsBreadcrumb :items="breadcrumbItems" @navigate="emit('navigateBreadcrumb', $event)" />

    <div class="appearance-groups">
      <section class="appearance-panel panel">
        <header class="appearance-group-head">
          <div>
            <h4>{{ t('settings.appearance.lightGroupTitle') }}</h4>
            <p>{{ t('settings.appearance.lightGroupDesc') }}</p>
          </div>
        </header>

        <div class="theme-preset-grid">
          <button
            v-for="preset in lightPresets"
            :key="preset.id"
            type="button"
            class="theme-preset-card"
            :class="{ 'is-selected': isSelected(preset) }"
            :disabled="saving"
            @click="selectPreset(preset)"
          >
            <div
              class="theme-preview"
              :style="{
                background: preset.preview.page,
                borderColor: preset.preview.border,
              }"
            >
              <div
                class="theme-preview-panel"
                :style="{
                  background: preset.preview.panel,
                  borderColor: preset.preview.border,
                }"
              >
                <span
                  class="theme-preview-accent"
                  :style="{ background: preset.preview.accent }"
                />
                <span
                  class="theme-preview-line"
                  :style="{ background: preset.preview.border }"
                />
              </div>
            </div>

            <div class="theme-preset-meta">
              <div class="theme-preset-title-row">
                <strong>{{ t(preset.labelKey) }}</strong>
                <div class="theme-preset-tags">
                  <UiTag v-if="preset.isDefault" tone="muted" size="sm">
                    {{ t('settings.appearance.defaultBadge') }}
                  </UiTag>
                  <UiTag v-if="isSelected(preset)" tone="info" size="sm">
                    {{ t('settings.appearance.selectedBadge') }}
                  </UiTag>
                </div>
              </div>
              <span class="theme-preset-desc">{{ t(preset.descKey) }}</span>
            </div>
          </button>
        </div>
      </section>

      <section class="appearance-panel panel">
        <header class="appearance-group-head">
          <div>
            <h4>{{ t('settings.appearance.darkGroupTitle') }}</h4>
            <p>{{ t('settings.appearance.darkGroupDesc') }}</p>
          </div>
        </header>

        <div class="theme-preset-grid">
          <button
            v-for="preset in darkPresets"
            :key="preset.id"
            type="button"
            class="theme-preset-card"
            :class="{ 'is-selected': isSelected(preset) }"
            :disabled="saving"
            @click="selectPreset(preset)"
          >
            <div
              class="theme-preview"
              :style="{
                background: preset.preview.page,
                borderColor: preset.preview.border,
              }"
            >
              <div
                class="theme-preview-panel"
                :style="{
                  background: preset.preview.panel,
                  borderColor: preset.preview.border,
                }"
              >
                <span
                  class="theme-preview-accent"
                  :style="{ background: preset.preview.accent }"
                />
                <span
                  class="theme-preview-line"
                  :style="{ background: preset.preview.border }"
                />
              </div>
            </div>

            <div class="theme-preset-meta">
              <div class="theme-preset-title-row">
                <strong>{{ t(preset.labelKey) }}</strong>
                <div class="theme-preset-tags">
                  <UiTag v-if="preset.isDefault" tone="muted" size="sm">
                    {{ t('settings.appearance.defaultBadge') }}
                  </UiTag>
                  <UiTag v-if="isSelected(preset)" tone="info" size="sm">
                    {{ t('settings.appearance.selectedBadge') }}
                  </UiTag>
                </div>
              </div>
              <span class="theme-preset-desc">{{ t(preset.descKey) }}</span>
            </div>
          </button>
        </div>
      </section>
    </div>

    <ConfirmDialog
      :open="pendingSwitchPreset !== null"
      :title="switchDialogTitle"
      :message="switchDialogMessage"
      :confirm-label="t('settings.appearance.switchConfirmBtn')"
      @close="closeSwitchDialog"
      @confirm="confirmSwitchMode"
    />
  </section>
</template>

<style scoped>
.appearance-section {
  padding: 12px 0 0;
}

.appearance-groups {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.appearance-panel {
  border: 1px solid var(--panel-border);
  border-radius: 14px;
  background: var(--surface-soft);
  padding: 14px 16px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.appearance-group-head h4 {
  margin: 0;
  font-size: 0.96rem;
  color: var(--text-strong);
}

.appearance-group-head p {
  margin: 4px 0 0;
  font-size: 0.82rem;
  color: var(--muted);
}

.theme-preset-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(240px, 1fr));
  gap: 10px;
}

.theme-preset-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 12px;
  border: 1px solid var(--panel-border);
  border-radius: 12px;
  background: var(--panel-bg);
  color: var(--text-strong);
  text-align: left;
  cursor: pointer;
  transition:
    border-color 0.16s ease,
    box-shadow 0.16s ease,
    transform 0.16s ease;
}

.theme-preset-card:hover:not(:disabled) {
  border-color: var(--interactive-hover-border);
  transform: translateY(-1px);
}

.theme-preset-card.is-selected {
  border-color: var(--interactive-focus-border);
  box-shadow: 0 0 0 2px var(--interactive-focus-ring);
}

.theme-preset-card:disabled {
  opacity: 0.72;
  cursor: wait;
}

.theme-preview {
  height: 56px;
  border-radius: 8px;
  border: 1px solid transparent;
  padding: 8px;
  display: flex;
  align-items: center;
}

.theme-preview-panel {
  width: 100%;
  height: 100%;
  border-radius: 6px;
  border: 1px solid transparent;
  padding: 0 10px;
  display: flex;
  align-items: center;
  gap: 8px;
}

.theme-preview-accent {
  width: 14px;
  height: 14px;
  border-radius: 999px;
  flex: none;
}

.theme-preview-line {
  height: 6px;
  flex: 1;
  border-radius: 999px;
}

.theme-preset-meta {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.theme-preset-title-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.theme-preset-title-row strong {
  font-size: 0.88rem;
  color: var(--text-strong);
}

.theme-preset-tags {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.theme-preset-desc {
  font-size: 0.78rem;
  color: var(--muted);
  line-height: 1.4;
}
</style>
