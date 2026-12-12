<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';

/**
 * 图片灯箱（#527，设计 §3.3）。
 *
 * 交互契约（都有组件测试）：
 * - `Esc` 关闭；点击遮罩关闭；点击图片本身不关闭（避免误触）；
 * - 多图时 `←` / `→` 与左右按钮切换，首尾**不循环**（到边界按钮禁用，位置可预期）；
 * - 下载走已就绪的 `blob:` 地址（鉴权由上游 `fetchResourceContent` 完成），
 *   文件名取附件 `filename`，缺省 `image`。
 *
 * 组件不自己拉内容：`images` 由父组件从 `useResourceImageUrl` 的缓存里取，
 * 这里只管展示与交互，避免灯箱和消息流各拉一份。
 */
const props = defineProps<{
  /** 已就绪的图片（`url` 是 `blob:` 地址）。 */
  images: Array<{ url: string; filename: string }>;
  /** 打开时的起始下标。 */
  startIndex?: number;
}>();

const emit = defineEmits<{
  close: [];
}>();

const { t } = useI18n();
const activeIndex = ref(props.startIndex ?? 0);

const activeImage = computed(() => props.images[activeIndex.value] ?? null);
const canPrev = computed(() => activeIndex.value > 0);
const canNext = computed(() => activeIndex.value < props.images.length - 1);

function close(): void {
  emit('close');
}

function prev(): void {
  if (canPrev.value) {
    activeIndex.value -= 1;
  }
}

function next(): void {
  if (canNext.value) {
    activeIndex.value += 1;
  }
}

function handleKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape') {
    event.preventDefault();
    close();
    return;
  }
  if (event.key === 'ArrowLeft') {
    event.preventDefault();
    prev();
    return;
  }
  if (event.key === 'ArrowRight') {
    event.preventDefault();
    next();
  }
}

function handleOverlayClick(event: MouseEvent): void {
  // 只有点在遮罩（当前 target 就是遮罩本身）才关闭；点图片/按钮不关。
  if (event.target === event.currentTarget) {
    close();
  }
}

function download(): void {
  const image = activeImage.value;
  if (!image) {
    return;
  }
  const anchor = document.createElement('a');
  anchor.href = image.url;
  anchor.download = image.filename || 'image';
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
}

watch(() => props.startIndex, (value) => {
  activeIndex.value = value ?? 0;
});

onMounted(() => {
  window.addEventListener('keydown', handleKeydown);
});

onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleKeydown);
});
</script>

<template>
  <div
    v-if="activeImage"
    class="chat-image-lightbox"
    role="dialog"
    aria-modal="true"
    :aria-label="t('chat.imagePreview')"
    data-testid="chat-image-lightbox"
    @click="handleOverlayClick"
  >
    <div class="chat-image-lightbox__toolbar">
      <span class="chat-image-lightbox__counter">{{ activeIndex + 1 }} / {{ props.images.length }}</span>
      <button type="button" class="chat-image-lightbox__action" @click="download">
        {{ t('chat.imageDownload') }}
      </button>
      <button
        type="button"
        class="chat-image-lightbox__action chat-image-lightbox__close"
        :aria-label="t('chat.imageClose')"
        @click="close"
      >
        ×
      </button>
    </div>

    <button
      v-if="props.images.length > 1"
      type="button"
      class="chat-image-lightbox__nav is-prev"
      :disabled="!canPrev"
      :aria-label="t('chat.imagePrev')"
      @click.stop="prev"
    >
      ‹
    </button>

    <img class="chat-image-lightbox__image" :src="activeImage.url" :alt="activeImage.filename" />

    <button
      v-if="props.images.length > 1"
      type="button"
      class="chat-image-lightbox__nav is-next"
      :disabled="!canNext"
      :aria-label="t('chat.imageNext')"
      @click.stop="next"
    >
      ›
    </button>
  </div>
</template>

<style scoped>
.chat-image-lightbox {
  position: fixed;
  inset: 0;
  /* 必须低于 App.vue 的 `.titlebar-drag-region`（z-index: 200），否则顶部 28px 拖不动（#319 规则）。 */
  z-index: 120;
  display: flex;
  align-items: center;
  justify-content: center;
  background: color-mix(in srgb, #000 82%, transparent);
}

.chat-image-lightbox__toolbar {
  position: absolute;
  /* 下移出顶部 28px 拖动带：落进带内的按钮会被拖动带吃掉点击（#319 既有约束）。 */
  top: 40px;
  right: 16px;
  display: flex;
  align-items: center;
  gap: 8px;
  color: #f5f5f5;
}

.chat-image-lightbox__counter {
  font-size: 0.78rem;
  opacity: 0.8;
}

.chat-image-lightbox__action {
  border: 1px solid color-mix(in srgb, #fff 32%, transparent);
  border-radius: 6px;
  padding: 4px 10px;
  background: color-mix(in srgb, #000 35%, transparent);
  color: #fff;
  font-size: 0.76rem;
  cursor: pointer;
}

.chat-image-lightbox__close {
  width: 28px;
  padding: 4px 0;
  font-size: 1rem;
  line-height: 1;
}

.chat-image-lightbox__image {
  max-width: min(92vw, 1400px);
  max-height: 86vh;
  object-fit: contain;
  border-radius: 6px;
  box-shadow: 0 12px 40px color-mix(in srgb, #000 55%, transparent);
}

.chat-image-lightbox__nav {
  position: absolute;
  top: 50%;
  transform: translateY(-50%);
  width: 40px;
  height: 64px;
  border: none;
  border-radius: 8px;
  background: color-mix(in srgb, #000 40%, transparent);
  color: #fff;
  font-size: 1.8rem;
  line-height: 1;
  cursor: pointer;
}

.chat-image-lightbox__nav:disabled {
  opacity: 0.25;
  cursor: not-allowed;
}

.chat-image-lightbox__nav.is-prev {
  left: 20px;
}

.chat-image-lightbox__nav.is-next {
  right: 20px;
}
</style>
