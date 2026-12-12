<script setup lang="ts">
import { computed, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import type { PendingImageItem } from '../../composables/useChatImageAttachments';
import ImageLightbox from './ImageLightbox.vue';

/**
 * 待发送图片预览条（#527，设计 §3.2.1）。
 *
 * 纯展示组件：状态（pending / uploading / uploaded / failed）由 `useChatImageAttachments`
 * 持有，这里只渲染缩略图、移除按钮、上传中态与失败重试。两端共用同一份结构与 class 前缀
 * `chat-image-strip`（手机端 T6 直接复用，不必重写一套）。
 */
const props = defineProps<{
  items: PendingImageItem[];
}>();

const emit = defineEmits<{
  remove: [localId: string];
  retry: [localId: string];
}>();

const { t } = useI18n();

/** 点击缩略图放大预览（复用消息流同一套灯箱，交互契约一致） */
const zoomIndex = ref<number | null>(null);
const zoomImages = computed(() => props.items.map((item) => ({ url: item.previewUrl, filename: item.file.name })));

function openZoom(index: number): void {
  zoomIndex.value = index;
}

function statusLabel(item: PendingImageItem): string {
  if (item.status === 'uploading') {
    return t('chat.imageUploading');
  }
  if (item.status === 'failed') {
    return t('chat.imageUploadFailed');
  }
  return '';
}
</script>

<template>
  <div v-if="props.items.length > 0" class="chat-image-strip" role="list">
    <div
      v-for="(item, index) in props.items"
      :key="item.localId"
      class="chat-image-strip__item"
      :class="`is-${item.status}`"
      role="listitem"
      :data-testid="`pending-image-${item.localId}`"
    >
      <button
        type="button"
        class="chat-image-strip__zoom"
        :title="t('chat.imagePreview')"
        :aria-label="t('chat.imagePreview')"
        @click="openZoom(index)"
      >
        <img class="chat-image-strip__thumb" :src="item.previewUrl" :alt="item.file.name" />
      </button>
      <span v-if="statusLabel(item)" class="chat-image-strip__status">{{ statusLabel(item) }}</span>
      <button
        v-if="item.status === 'failed'"
        type="button"
        class="chat-image-strip__retry"
        :title="t('chat.imageRetry')"
        @click="emit('retry', item.localId)"
      >
        {{ t('chat.imageRetry') }}
      </button>
      <button
        type="button"
        class="chat-image-strip__remove"
        :title="t('chat.imageRemove')"
        :aria-label="t('chat.imageRemove')"
        @click="emit('remove', item.localId)"
      >
        ×
      </button>
    </div>
  </div>

  <ImageLightbox
    v-if="zoomIndex !== null"
    :images="zoomImages"
    :start-index="zoomIndex"
    @close="zoomIndex = null"
  />
</template>

<style scoped>
.chat-image-strip {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  padding: 8px 12px 0;
}

.chat-image-strip__item {
  position: relative;
  width: 40px;
  height: 40px;
  border-radius: 6px;
  overflow: hidden;
  border: 1px solid var(--border-subtle);
  background: var(--surface-input);
}

/* 缩略图点击放大：按钮铺满格子，保留图片本身的点击语义 */
.chat-image-strip__zoom {
  display: block;
  width: 100%;
  height: 100%;
  padding: 0;
  border: none;
  background: transparent;
  cursor: zoom-in;
}

.chat-image-strip__item.is-failed {
  border-color: color-mix(in srgb, #ef4444 60%, var(--border-subtle));
}

.chat-image-strip__thumb {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.chat-image-strip__item.is-uploading .chat-image-strip__thumb {
  opacity: 0.45;
}

.chat-image-strip__status {
  position: absolute;
  inset: auto 0 0 0;
  padding: 1px 2px;
  font-size: 0.6rem;
  line-height: 1.2;
  text-align: center;
  color: #fff;
  background: color-mix(in srgb, #000 55%, transparent);
}

.chat-image-strip__remove {
  position: absolute;
  top: 1px;
  right: 1px;
  width: 14px;
  height: 14px;
  padding: 0;
  border: none;
  border-radius: 50%;
  font-size: 0.62rem;
  line-height: 1;
  color: #fff;
  background: color-mix(in srgb, #000 62%, transparent);
  cursor: pointer;
}

.chat-image-strip__retry {
  position: absolute;
  inset: 0;
  border: none;
  background: color-mix(in srgb, #000 45%, transparent);
  color: #fff;
  font-size: 0.62rem;
  cursor: pointer;
}

:global(html.bp-compact) .chat-image-strip__item {
  width: 48px;
  height: 48px;
}
</style>
