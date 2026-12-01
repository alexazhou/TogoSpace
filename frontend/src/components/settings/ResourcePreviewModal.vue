<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import type { ResourceItem } from '../../api/resources';
import { fetchResourceContent } from '../../api/resources';
import ModalDialog from '../ui/ModalDialog.vue';
import { formatBytes, isSourceOnlyKind, resolveEffectiveKind, resolvePreviewKind, type ResourcePreviewKind } from './resourcePreview';

const props = defineProps<{
  open: boolean;
  teamId: number | null;
  resource: ResourceItem | null;
}>();

const emit = defineEmits<{
  close: [];
}>();

const { t } = useI18n();

/** 文本预览上限：超过只读前 512 KiB，避免一次把几十 MB 文本灌进 DOM 卡死主线程。 */
const MAX_TEXT_PREVIEW_BYTES = 512 * 1024;

const isLoading = ref(false);
const errorMessage = ref('');
const kind = ref<ResourcePreviewKind>('download');
const textContent = ref('');
const textTruncated = ref(false);
const objectUrl = ref('');
const loadedSize = ref(0);
const contentType = ref('');
const serverFileName = ref('');

/** 所有 `ObjectURL` 的唯一出口：创建时登记，释放后置空，便于「关闭必释放」自证。 */
function releaseObjectUrl(): void {
  if (objectUrl.value) {
    URL.revokeObjectURL(objectUrl.value);
    objectUrl.value = '';
  }
}

const fileName = computed(() => {
  const fallback = (props.resource?.resource_path ?? '').split('/').pop() ?? '';
  return serverFileName.value || fallback;
});

const sourceOnlyHint = computed(() => {
  const resource = props.resource;
  if (!resource) {
    return false;
  }
  return isSourceOnlyKind(contentType.value || resource.mime_type, resource.resource_path);
});

const sizeLabel = computed(() => formatBytes(loadedSize.value || props.resource?.size_bytes || 0));

function resetState(): void {
  releaseObjectUrl();
  textContent.value = '';
  textTruncated.value = false;
  errorMessage.value = '';
  loadedSize.value = 0;
  contentType.value = '';
  serverFileName.value = '';
}

async function loadContent(): Promise<void> {
  const resource = props.resource;
  const teamId = props.teamId;

  resetState();
  if (!resource || teamId === null) {
    return;
  }

  kind.value = resolvePreviewKind(resource.mime_type, resource.resource_path);
  if (kind.value === 'download') {
    // 不可预览类型不预拉内容：用户点「下载」时才取流，避免白拉一次几十 MB。
    return;
  }

  isLoading.value = true;
  try {
    const content = await fetchResourceContent(teamId, resource.id);
    contentType.value = content.contentType || resource.mime_type;
    serverFileName.value = content.fileName;
    loadedSize.value = content.blob.size;

    // 初判只依赖元数据，回包类型才是 blob 的真实类型：pdf 必须是回包自证的 application/pdf，
    // 否则降级（详见 resolveEffectiveKind 的注释——`<iframe>` + blob 同源 = 可执行面）。
    kind.value = resolveEffectiveKind(kind.value, content.contentType);

    if (kind.value === 'text') {
      const slice = content.blob.size > MAX_TEXT_PREVIEW_BYTES
        ? content.blob.slice(0, MAX_TEXT_PREVIEW_BYTES)
        : content.blob;
      textContent.value = await slice.text();
      textTruncated.value = content.blob.size > MAX_TEXT_PREVIEW_BYTES;
      return;
    }

    // image / pdf：同一个 Blob 的 ObjectURL，关闭时由 releaseObjectUrl 释放。
    objectUrl.value = URL.createObjectURL(content.blob);
  } catch (error) {
    errorMessage.value = error instanceof Error && error.message
      ? error.message
      : t('settings.resources.previewFailed');
  } finally {
    isLoading.value = false;
  }
}

/** 下载走同一个鉴权 blob 通道；`<a>` 只指向 `blob:` URL（token 已由 requestBlob 应用），绝不指向后端地址。 */
async function downloadResource(): Promise<void> {
  const resource = props.resource;
  const teamId = props.teamId;
  if (!resource || teamId === null) {
    return;
  }

  try {
    const content = await fetchResourceContent(teamId, resource.id);
    const url = URL.createObjectURL(content.blob);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = content.fileName || fileName.value;
    anchor.style.display = 'none';
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    // 桌面壳是 WebKit：下载交接是异步的，同步 revoke 有把下载取消掉的风险（Chromium 上无感）。
    setTimeout(() => URL.revokeObjectURL(url), 0);
  } catch (error) {
    errorMessage.value = error instanceof Error && error.message
      ? error.message
      : t('settings.resources.downloadFailed');
  }
}

function handleClose(): void {
  releaseObjectUrl();
  emit('close');
}

function handleKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape' && props.open) {
    handleClose();
  }
}

watch(
  () => [props.open, props.resource?.id, props.teamId] as const,
  ([open]) => {
    if (open) {
      void loadContent();
    } else {
      resetState();
    }
  },
  { immediate: true },
);

if (typeof window !== 'undefined') {
  window.addEventListener('keydown', handleKeydown);
}

onBeforeUnmount(() => {
  releaseObjectUrl();
  if (typeof window !== 'undefined') {
    window.removeEventListener('keydown', handleKeydown);
  }
});
</script>

<template>
  <ModalDialog
    :open="open"
    :z-index="150"
    :width="960"
    :title="t('settings.resources.previewTitle')"
    :close-label="t('common.close')"
    @close="handleClose"
  >
    <div class="resource-preview">
      <header class="resource-preview__meta">
        <p class="resource-preview__path" :title="resource?.resource_path">
          {{ resource?.resource_path }}
        </p>
        <div class="resource-preview__chips">
          <span class="resource-chip">{{ contentType || resource?.mime_type || t('common.unknown') }}</span>
          <span class="resource-chip">{{ sizeLabel }}</span>
          <span v-if="resource?.creator_id === -1" class="resource-chip">
            {{ t('settings.resources.creatorOperator') }}
          </span>
          <span v-if="sourceOnlyHint" class="resource-chip resource-chip--warn">
            {{ t('settings.resources.sourceOnlyBadge') }}
          </span>
        </div>
      </header>

      <p v-if="isLoading" class="resource-preview__state">{{ t('common.loading') }}</p>

      <p v-else-if="errorMessage" class="resource-preview__state resource-preview__state--error">
        {{ errorMessage }}
      </p>

      <template v-else>
        <div v-if="kind === 'image'" class="resource-preview__canvas">
          <img
            v-if="objectUrl"
            :src="objectUrl"
            :alt="fileName"
            class="resource-preview__image"
            @error="errorMessage = t('settings.resources.previewFailed')"
          />
        </div>

        <div v-else-if="kind === 'pdf'" class="resource-preview__canvas">
          <iframe
            v-if="objectUrl"
            :src="objectUrl"
            :title="fileName"
            class="resource-preview__pdf"
          />
        </div>

        <div v-else-if="kind === 'text'" class="resource-preview__text-wrap">
          <!-- 只做文本插值：SVG / HTML / JS 一律按源码显示，不解析、不执行。 -->
          <pre class="resource-preview__text">{{ textContent }}</pre>
          <p v-if="textTruncated" class="resource-preview__truncated">
            {{ t('settings.resources.textTruncated') }}
          </p>
        </div>

        <p v-else class="resource-preview__state">{{ t('settings.resources.noPreview') }}</p>
      </template>
    </div>

    <template #footer-leading>
      <span class="resource-preview__filename" :title="fileName">{{ fileName }}</span>
    </template>

    <template #footer>
      <button type="button" class="ghost-button" @click="handleClose">{{ t('common.close') }}</button>
      <button type="button" class="primary-button" @click="downloadResource">
        {{ t('settings.resources.download') }}
      </button>
    </template>
  </ModalDialog>
</template>

<style scoped>
.resource-preview {
  display: grid;
  gap: 12px;
  min-height: 240px;
}

.resource-preview__meta {
  display: grid;
  gap: 6px;
}

.resource-preview__path {
  margin: 0;
  font-family: var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace);
  font-size: 0.9rem;
  color: var(--text-strong);
  word-break: break-all;
}

.resource-preview__chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.resource-chip {
  padding: 2px 8px;
  border-radius: 999px;
  border: 1px solid var(--border-default);
  background: var(--surface-subtle, transparent);
  color: var(--muted);
  font-size: 0.76rem;
}

.resource-chip--warn {
  color: var(--state-warning);
  border-color: color-mix(in srgb, var(--state-warning) 40%, var(--border-default) 60%);
}

.resource-preview__state {
  margin: 0;
  padding: 32px 0;
  text-align: center;
  color: var(--muted);
}

.resource-preview__state--error {
  color: var(--state-danger, #ff6b6b);
}

.resource-preview__canvas {
  display: grid;
  place-items: center;
  min-height: 280px;
  max-height: 62vh;
  overflow: auto;
  border: 1px solid var(--divider);
  border-radius: 12px;
  background: var(--surface-subtle, transparent);
  padding: 8px;
}

.resource-preview__image {
  max-width: 100%;
  max-height: 60vh;
  object-fit: contain;
}

.resource-preview__pdf {
  width: 100%;
  height: 60vh;
  border: 0;
}

.resource-preview__text-wrap {
  display: grid;
  gap: 6px;
}

.resource-preview__text {
  margin: 0;
  max-height: 56vh;
  overflow: auto;
  padding: 12px;
  border: 1px solid var(--divider);
  border-radius: 12px;
  background: var(--surface-code, rgba(0, 0, 0, 0.18));
  font-family: var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace);
  font-size: 0.82rem;
  line-height: 1.5;
  white-space: pre-wrap;
  word-break: break-word;
  color: var(--text-primary);
}

.resource-preview__truncated {
  margin: 0;
  color: var(--muted);
  font-size: 0.8rem;
}

.resource-preview__filename {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--muted);
  font-size: 0.82rem;
}
</style>
