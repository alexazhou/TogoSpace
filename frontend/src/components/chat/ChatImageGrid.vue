<script setup lang="ts">
import { onBeforeUnmount, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import type { MessageAttachment } from '../../types';
import { useResourceImageUrl } from '../../composables/useResourceImageUrl';

/**
 * 消息气泡内的图片网格（#527，设计 §3.3）。
 *
 * - 单图：按原图比例限宽限高（`max-width/max-height` + `object-fit: contain`）；
 * - 多图：紧凑自适应网格（2 列；≥3 张时 3 列由 CSS 决定），气泡宽度保持稳定；
 * - 资源被物理删除 / 加载失败：显示占位与提示，**不抛错、不影响同条消息的文字**；
 * - 点击任意一张 → 抛 `open` 事件，由父组件打开灯箱（本组件不持有模态状态）。
 */
const props = defineProps<{
  attachments: MessageAttachment[];
  /** 当前团队 ID；为 `null` 时不发起内容请求（团队未就绪）。 */
  teamId: number | null;
}>();

const emit = defineEmits<{
  open: [index: number, images: Array<{ url: string; filename: string }>];
}>();

const { t } = useI18n();

const { resolve, ensure, retry, dispose } = useResourceImageUrl(() => props.teamId);

function loadAll(): void {
  for (const attachment of props.attachments) {
    ensure(attachment.resource_id);
  }
}

watch(
  () => [props.teamId, props.attachments.map((item) => item.resource_id).join(',')],
  () => loadAll(),
  { immediate: true },
);

onBeforeUnmount(() => dispose());

function handleOpen(index: number): void {
  // 只把**已就绪**的图交给灯箱：灯箱里出现一张永远转圈的图，比少一张更糟。
  const perAttachment = props.attachments.map((attachment) => {
    const entry = resolve(attachment.resource_id);
    return entry?.status === 'ready' && entry.url
      ? { url: entry.url, filename: attachment.filename }
      : null;
  });
  const clicked = perAttachment[index];
  if (!clicked) {
    return;
  }
  const ready = perAttachment.filter(
    (item): item is { url: string; filename: string } => item !== null,
  );
  const targetIndex = ready.findIndex((item) => item.url === clicked.url);
  emit('open', targetIndex >= 0 ? targetIndex : 0, ready);
}
</script>

<template>
  <div class="chat-image-grid" :class="{ 'is-single': props.attachments.length === 1 }">
    <div
      v-for="(attachment, index) in props.attachments"
      :key="attachment.resource_id"
      class="chat-image-grid__cell"
    >
      <img
        v-if="resolve(attachment.resource_id)?.status === 'ready' && resolve(attachment.resource_id)?.url"
        class="chat-image-grid__image"
        :src="resolve(attachment.resource_id)?.url ?? ''"
        :alt="attachment.filename || t('chat.imageAlt')"
        loading="lazy"
        @click="handleOpen(index)"
      />
      <div
        v-else-if="resolve(attachment.resource_id)?.status === 'error'"
        class="chat-image-grid__placeholder"
        :title="t('chat.imageLoadFailed')"
        @click="retry(attachment.resource_id)"
      >
        <span>{{ t('chat.imageLoadFailed') }}</span>
        <small>{{ t('chat.imageRetry') }}</small>
      </div>
      <div v-else class="chat-image-grid__placeholder is-loading">
        <span>{{ t('chat.imageLoading') }}</span>
      </div>
    </div>
  </div>
</template>

<style scoped>
.chat-image-grid {
  display: grid;
  gap: 4px;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  max-width: 320px;
}

.chat-image-grid.is-single {
  grid-template-columns: minmax(0, 1fr);
}

.chat-image-grid__cell {
  position: relative;
  overflow: hidden;
  border-radius: 8px;
  background: color-mix(in srgb, var(--surface-input) 88%, transparent);
  aspect-ratio: 1 / 1;
}

.chat-image-grid.is-single .chat-image-grid__cell {
  aspect-ratio: auto;
}

.chat-image-grid__image {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: cover;
  cursor: zoom-in;
}

.chat-image-grid.is-single .chat-image-grid__image {
  max-width: min(320px, 100%);
  max-height: 320px;
  width: auto;
  height: auto;
  object-fit: contain;
}

.chat-image-grid__placeholder {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 2px;
  width: 100%;
  height: 100%;
  min-height: 72px;
  padding: 8px;
  box-sizing: border-box;
  font-size: 0.68rem;
  color: var(--text-tertiary);
  border: 1px dashed var(--border-subtle);
  border-radius: 8px;
  cursor: pointer;
  text-align: center;
}

.chat-image-grid__placeholder.is-loading {
  cursor: default;
}

:global(html.bp-compact) .chat-image-grid {
  max-width: 260px;
}
</style>
