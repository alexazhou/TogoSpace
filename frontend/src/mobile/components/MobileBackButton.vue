<script setup lang="ts">
import { useI18n } from 'vue-i18n';

withDefaults(
  defineProps<{
    ariaLabel?: string;
    size?: number;
  }>(),
  {
    ariaLabel: undefined,
    size: 22,
  },
);

const emit = defineEmits<{
  click: [];
}>();

const { t } = useI18n();
</script>

<template>
  <button
    type="button"
    class="mx-back"
    :aria-label="ariaLabel || t('common.back')"
    @click="emit('click')"
  >
    <svg viewBox="0 0 24 24" :width="size" :height="size" aria-hidden="true">
      <path
        d="M14.5 5.5 8 12l6.5 6.5"
        fill="none"
        stroke="currentColor"
        stroke-width="1.9"
        stroke-linecap="round"
        stroke-linejoin="round"
      />
    </svg>
    <slot />
  </button>
</template>
