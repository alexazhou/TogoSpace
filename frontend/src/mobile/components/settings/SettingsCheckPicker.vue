<script setup lang="ts">
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import SettingsSection from './SettingsSection.vue';

export interface CheckPickerOption {
  value: string;
  label: string;
  sub?: string;
  group?: string;
  dataTest?: string;
}

const props = withDefaults(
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

const hasGroups = computed(() => props.options.some((opt) => Boolean(opt.group)));

const groupedSections = computed(() => {
  const map = new Map<string, CheckPickerOption[]>();
  for (const opt of props.options) {
    const key = opt.group || props.title || '';
    const list = map.get(key);
    if (list) {
      list.push(opt);
    } else {
      map.set(key, [opt]);
    }
  }
  return [...map.entries()].map(([sectionTitle, items]) => ({ title: sectionTitle, items }));
});
</script>

<template>
  <div v-if="hasGroups" class="mx-stack">
    <SettingsSection
      v-for="section in groupedSections"
      :key="section.title"
      :title="section.title || undefined"
    >
      <button
        v-for="opt in section.items"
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
    </SettingsSection>
    <SettingsSection v-if="showCancel">
      <button type="button" class="mx-cell-action" @click="emit('cancel')">
        {{ t('common.cancel') }}
      </button>
    </SettingsSection>
  </div>

  <SettingsSection v-else-if="title !== undefined" :title="title">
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
