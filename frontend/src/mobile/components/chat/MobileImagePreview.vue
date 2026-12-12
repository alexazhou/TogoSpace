<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';

/**
 * 手机端全屏图片预览（#528 T6，设计 §3.3）。
 *
 * 与 PC 的 `ImageLightbox` 共用「已就绪图片数组」这一契约（`{ url, filename }`），
 * 但交互按触摸屏重写：
 * - **横向滑动**切图（阈值 48px，首尾不循环——边界可预期）；
 * - **点击**任意处关闭（工具栏按钮除外），**下拉超过 88px** 关闭（与系统相册一致）；
 * - 底部圆点指示当前位置，点圆点可直接跳转；
 * - 保存走已就绪的 `blob:` 地址（鉴权由上游 `fetchResourceContent` 完成）；
 * - 横屏安全区：左右用 `--mx-safe-left/--mx-safe-right`、上下用 `env(safe-area-inset-*)`，
 *   刘海屏横屏时图片与工具栏不被切掉。
 *
 * 组件不自己拉内容：`images` 由父组件从 `useResourceImageUrl` 缓存里取，
 * 与 `ChatImageGrid` 的 `@open(index, images)` 事件直接对接。
 */
const props = defineProps<{
  /** 已就绪的图片（`url` 是 `blob:` 地址）。 */
  images: Array<{ url: string; filename: string }>;
  /** 打开时的起始下标。 */
  startIndex?: number;
}>();

const emit = defineEmits<{ close: [] }>();

const { t } = useI18n();
const activeIndex = ref(props.startIndex ?? 0);

const activeImage = computed(() => props.images[activeIndex.value] ?? null);
const canPrev = computed(() => activeIndex.value > 0);
const canNext = computed(() => activeIndex.value < props.images.length - 1);

/** 横向滑动多少像素切图。小于这个值是「手抖」，不能当翻页。 */
const SWIPE_THRESHOLD = 48;
/** 竖直下拉多少像素关闭。 */
const PULL_CLOSE_THRESHOLD = 88;

let startX = 0;
let startY = 0;
let tracking = false;

function close(): void {
  emit('close');
}

function goTo(index: number): void {
  if (index >= 0 && index < props.images.length) {
    activeIndex.value = index;
  }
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

function firstTouch(event: TouchEvent): Touch | null {
  return event.touches?.[0] ?? event.changedTouches?.[0] ?? null;
}

function onTouchStart(event: TouchEvent): void {
  const touch = firstTouch(event);
  if (!touch) {
    return;
  }
  startX = touch.clientX;
  startY = touch.clientY;
  tracking = true;
}

function onTouchEnd(event: TouchEvent): void {
  if (!tracking) {
    return;
  }
  tracking = false;
  const touch = firstTouch(event);
  if (!touch) {
    return;
  }
  const deltaX = touch.clientX - startX;
  const deltaY = touch.clientY - startY;

  if (deltaY > PULL_CLOSE_THRESHOLD && Math.abs(deltaY) > Math.abs(deltaX)) {
    close();
    return;
  }
  if (Math.abs(deltaX) <= SWIPE_THRESHOLD || Math.abs(deltaX) <= Math.abs(deltaY)) {
    return;
  }
  if (deltaX < 0) {
    next();
  } else {
    prev();
  }
}

function onTouchCancel(): void {
  tracking = false;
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

function handleKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape') {
    event.preventDefault();
    close();
  }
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
    class="mx-image-preview"
    role="dialog"
    aria-modal="true"
    :aria-label="t('chat.imagePreview')"
    data-testid="mobile-image-preview"
    @click="close"
    @touchstart.passive="onTouchStart"
    @touchend.passive="onTouchEnd"
    @touchcancel="onTouchCancel"
  >
    <div class="mx-image-preview__toolbar" @click.stop>
      <span class="mx-image-preview__counter">{{ activeIndex + 1 }} / {{ props.images.length }}</span>
      <button type="button" class="mx-image-preview__action" @click.stop="download">
        {{ t('chat.imageDownload') }}
      </button>
      <button
        type="button"
        class="mx-image-preview__action mx-image-preview__close"
        :aria-label="t('chat.imageClose')"
        @click.stop="close"
      >
        ×
      </button>
    </div>

    <img
      class="mx-image-preview__image"
      :src="activeImage.url"
      :alt="activeImage.filename"
      data-testid="mobile-image-preview-image"
    />

    <div v-if="props.images.length > 1" class="mx-image-preview__dots" @click.stop>
      <button
        v-for="(image, index) in props.images"
        :key="image.url"
        type="button"
        class="mx-image-preview__dot"
        :class="{ 'is-active': index === activeIndex }"
        :aria-label="`${index + 1} / ${props.images.length}`"
        :data-testid="`mobile-image-dot-${index}`"
        @click.stop="goTo(index)"
      />
    </div>
  </div>
</template>

<style scoped>
.mx-image-preview {
  position: fixed;
  inset: 0;
  /* 手机端最高层是 60（抽屉 / 资源预览），取 90 覆盖它们；
   * 上限受 #319 静态判据约束：任何 `fixed; inset: 0` 遮罩必须低于顶部拖动带（200）
   * ——判据扫的是全仓 `src/**`，不会因为「手机端没有桌面拖动带」而豁免。 */
  z-index: 90;
  display: flex;
  align-items: center;
  justify-content: center;
  background: color-mix(in srgb, #000 88%, transparent);
  /* 横屏刘海安全区：左右必须让开，否则图片与圆点被切掉一角。 */
  padding:
    env(safe-area-inset-top, 0px)
    var(--mx-safe-right, 0px)
    env(safe-area-inset-bottom, 0px)
    var(--mx-safe-left, 0px);
}

.mx-image-preview__toolbar {
  position: absolute;
  top: calc(8px + env(safe-area-inset-top, 0px));
  right: calc(12px + var(--mx-safe-right, 0px));
  display: flex;
  align-items: center;
  gap: 10px;
  color: #f5f5f5;
}

.mx-image-preview__counter {
  font-size: 0.8rem;
  opacity: 0.85;
}

.mx-image-preview__action {
  min-width: 44px;
  min-height: 44px;
  padding: 6px 12px;
  border: 1px solid color-mix(in srgb, #fff 32%, transparent);
  border-radius: 10px;
  background: color-mix(in srgb, #000 35%, transparent);
  color: #fff;
  font-size: 0.8rem;
  -webkit-tap-highlight-color: transparent;
}

.mx-image-preview__close {
  width: 44px;
  padding: 6px 0;
  font-size: 1.2rem;
  line-height: 1;
}

.mx-image-preview__image {
  max-width: 100%;
  max-height: 100%;
  object-fit: contain;
}

.mx-image-preview__dots {
  position: absolute;
  bottom: calc(16px + env(safe-area-inset-bottom, 0px));
  left: 0;
  right: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
}

/* 圆点视觉 8px，命中区用伪元素撑到 44×44（同 #523 口径）。 */
.mx-image-preview__dot {
  position: relative;
  width: 8px;
  height: 8px;
  padding: 0;
  border: 0;
  border-radius: 50%;
  background: color-mix(in srgb, #fff 42%, transparent);
  -webkit-tap-highlight-color: transparent;
}

.mx-image-preview__dot::after {
  content: '';
  position: absolute;
  top: 50%;
  left: 50%;
  width: 44px;
  height: 44px;
  transform: translate(-50%, -50%);
}

.mx-image-preview__dot.is-active {
  background: #fff;
}
</style>
