<script setup lang="ts">
import { useI18n } from 'vue-i18n';
import SettingsSection from './SettingsSection.vue';

export interface CheckPickerOption {
  value: string;
  label: string;
  sub?: string;
  dataTest?: string;
}

withDefaults(
  defineProps<{
    options: CheckPickerOption[];
    modelValue: string | null | undefined;
    title?: string;
    showCancel?: boolean;
    rowClass?: string;
  }>(),
  {
    title: undefined,
    showCancel: true,
    rowClass: undefined,
  },
);

const emit = defineEmits<{
  select: [value: string];
  cancel: [];
}>();

const { t } = useI18n();
</script>

<template>
  <SettingsSection v-if="title !== undefined" :title="title">
    <button
      v-for="opt in options"
      :key="opt.value"
      type="button"
      class="mx-menu-row mx-pick-row"
      :class="rowClass"
      :data-test="opt.dataTest"
      @click="emit('select', opt.value)"
    >
      <span class="mx-menu-row__main">
        <span class="mx-menu-row__label">{{ opt.label }}</span>
        <span v-if="opt.sub" class="mx-menu-row__sub">{{ opt.sub }}</span>
      </span>
      <span class="mx-menu-row__right">
        <span v-if="modelValue === opt.value" class="mx-check-mark">✓</span>
      </span>
    </button>
    <button v-if="showCancel" type="button" class="mx-cell-action" @click="emit('cancel')">
      {{ t('common.cancel') }}
    </button>
  </SettingsSection>

  <div v-else class="mx-panel-block">
    <button
      v-for="opt in options"
      :key="opt.value"
      type="button"
      class="mx-menu-row mx-pick-row"
      :class="rowClass"
      :data-test="opt.dataTest"
      @click="emit('select', opt.value)"
    >
      <span class="mx-menu-row__main">
        <span class="mx-menu-row__label">{{ opt.label }}</span>
        <span v-if="opt.sub" class="mx-menu-row__sub">{{ opt.sub }}</span>
      </span>
      <span class="mx-menu-row__right">
        <span v-if="modelValue === opt.value" class="mx-check-mark">✓</span>
      </span>
    </button>
    <button v-if="showCancel" type="button" class="mx-cell-action" @click="emit('cancel')">
      {{ t('common.cancel') }}
    </button>
  </div>
</template>
