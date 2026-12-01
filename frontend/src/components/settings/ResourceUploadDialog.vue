<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { uploadResource } from '../../api/resources';
import ModalDialog from '../ui/ModalDialog.vue';
import { formatBytes } from './resourcePreview';
import { buildResourcePath, MAX_RESOURCE_SIZE_MB, validateSelectedFiles } from './resourceUploadRules';

const props = defineProps<{
  open: boolean;
  teamId: number | null;
}>();

const emit = defineEmits<{
  close: [];
  uploaded: [];
}>();

const { t } = useI18n();

const files = ref<File[]>([]);
const resourcePath = ref('');
const description = ref('');
const isDragActive = ref(false);
const isUploading = ref(false);
const currentIndex = ref(0);
const successCount = ref(0);
const failures = ref<Array<{ fileName: string; message: string }>>([]);
const fileInputRef = ref<HTMLInputElement | null>(null);

const maxSizeLabel = `${MAX_RESOURCE_SIZE_MB} MB`;

const issues = computed(() => validateSelectedFiles(files.value));
const blockingIssue = computed(() => issues.value.find((issue) => issue.code === 'too-large') ?? null);

const canUpload = computed(() => Boolean(
  props.teamId !== null
  && files.value.length > 0
  && !isUploading.value
  && !blockingIssue.value,
));

function issueMessage(issue: { code: 'empty' | 'too-large'; detail: string }): string {
  return issue.code === 'empty'
    ? t('settings.resources.uploadEmptyFile', { name: issue.detail })
    : t('settings.resources.uploadTooLarge', { name: issue.detail, max: maxSizeLabel });
}

function resetState(): void {
  files.value = [];
  resourcePath.value = '';
  description.value = '';
  isDragActive.value = false;
  isUploading.value = false;
  currentIndex.value = 0;
  successCount.value = 0;
  failures.value = [];
}

function addFiles(incoming: File[]): void {
  const existing = new Set(files.value.map((file) => `${file.name}:${file.size}`));
  for (const file of incoming) {
    if (!existing.has(`${file.name}:${file.size}`)) {
      files.value.push(file);
      existing.add(`${file.name}:${file.size}`);
    }
  }
}

function handleInputChange(event: Event): void {
  const input = event.target as HTMLInputElement;
  addFiles(Array.from(input.files ?? []));
  // 允许重复选同一个文件（清空 value 才能再次触发 change）
  input.value = '';
}

function handleDrop(event: DragEvent): void {
  isDragActive.value = false;
  const dropped = Array.from(event.dataTransfer?.files ?? []);
  if (dropped.length) {
    addFiles(dropped);
  }
}

function removeFile(index: number): void {
  files.value.splice(index, 1);
}

function openFilePicker(): void {
  fileInputRef.value?.click();
}

async function startUpload(): Promise<void> {
  const teamId = props.teamId;
  if (teamId === null || isUploading.value || !files.value.length) {
    return;
  }

  const multiple = files.value.length > 1;
  const emptyIssues = issues.value.filter((issue) => issue.code === 'empty');
  for (const issue of emptyIssues) {
    failures.value.push({ fileName: issue.fileName, message: issueMessage(issue) });
  }

  const uploadable = files.value.filter((file) => file.size > 0);
  isUploading.value = true;
  currentIndex.value = 0;

  for (const [index, file] of uploadable.entries()) {
    currentIndex.value = index + 1;
    try {
      await uploadResource(teamId, {
        file,
        resourcePath: buildResourcePath(resourcePath.value, file.name, multiple),
        description: description.value,
      });
      successCount.value += 1;
    } catch (error) {
      failures.value.push({
        fileName: file.name,
        message: error instanceof Error && error.message
          ? error.message
          : t('settings.resources.uploadFailed'),
      });
    }
  }

  isUploading.value = false;
  if (successCount.value > 0) {
    emit('uploaded');
  }
}

function handleClose(): void {
  if (isUploading.value) {
    return;
  }
  emit('close');
}

watch(
  () => props.open,
  (open) => {
    if (open) {
      resetState();
    }
  },
);
</script>

<template>
  <ModalDialog
    :open="open"
    :z-index="140"
    :width="620"
    :title="t('settings.resources.uploadTitle')"
    :close-label="t('common.close')"
    @close="handleClose"
  >
    <div class="resource-upload">
      <div
        class="resource-upload__dropzone"
        :class="{ 'resource-upload__dropzone--active': isDragActive }"
        role="button"
        tabindex="0"
        @click="openFilePicker"
        @keydown.enter.prevent="openFilePicker"
        @keydown.space.prevent="openFilePicker"
        @dragover.prevent="isDragActive = true"
        @dragleave.prevent="isDragActive = false"
        @drop.prevent="handleDrop"
      >
        <span class="resource-upload__dropzone-title">{{ t('settings.resources.uploadDropTitle') }}</span>
        <span class="resource-upload__dropzone-hint">
          {{ t('settings.resources.uploadDropHint', { max: maxSizeLabel }) }}
        </span>
        <input
          ref="fileInputRef"
          type="file"
          multiple
          class="resource-upload__input"
          @change="handleInputChange"
        />
      </div>

      <ul v-if="files.length" class="resource-upload__files">
        <li v-for="(file, index) in files" :key="`${file.name}:${file.size}`" class="resource-upload__file">
          <span class="resource-upload__file-name" :title="file.name">{{ file.name }}</span>
          <span class="resource-upload__file-size">{{ formatBytes(file.size) }}</span>
          <button
            type="button"
            class="ghost-button resource-upload__file-remove"
            :disabled="isUploading"
            @click="removeFile(index)"
          >
            {{ t('common.remove') }}
          </button>
        </li>
      </ul>

      <p v-for="issue in issues" :key="`${issue.code}:${issue.fileName}`" class="resource-upload__issue">
        {{ issueMessage(issue) }}
      </p>

      <label class="resource-upload__field">
        <span class="resource-upload__label">{{ t('settings.resources.uploadPathLabel') }}</span>
        <input
          v-model="resourcePath"
          type="text"
          class="resource-upload__text-input"
          :placeholder="t('settings.resources.uploadPathPlaceholder')"
          :disabled="isUploading"
        />
        <small class="resource-upload__help">{{ t('settings.resources.uploadPathHelp') }}</small>
      </label>

      <label class="resource-upload__field">
        <span class="resource-upload__label">{{ t('settings.resources.uploadDescriptionLabel') }}</span>
        <input
          v-model="description"
          type="text"
          class="resource-upload__text-input"
          :placeholder="t('settings.resources.uploadDescriptionPlaceholder')"
          :disabled="isUploading"
        />
      </label>

      <p v-if="isUploading" class="resource-upload__progress">
        {{ t('settings.resources.uploading', { current: currentIndex, total: files.length }) }}
      </p>

      <p v-else-if="successCount || failures.length" class="resource-upload__summary">
        {{ t('settings.resources.uploadSummary', { success: successCount, failed: failures.length }) }}
      </p>

      <ul v-if="failures.length" class="resource-upload__failures">
        <li v-for="failure in failures" :key="failure.fileName + failure.message">
          <strong>{{ failure.fileName }}</strong>：{{ failure.message }}
        </li>
      </ul>
    </div>

    <template #footer>
      <button type="button" class="ghost-button" :disabled="isUploading" @click="handleClose">
        {{ t('common.cancel') }}
      </button>
      <button type="button" class="primary-button" :disabled="!canUpload" @click="startUpload">
        {{ isUploading ? t('settings.resources.uploadingShort') : t('settings.resources.upload') }}
      </button>
    </template>
  </ModalDialog>
</template>

<style scoped>
.resource-upload {
  display: grid;
  gap: 12px;
}

.resource-upload__dropzone {
  display: grid;
  gap: 4px;
  place-items: center;
  padding: 22px 16px;
  border: 1px dashed var(--border-strong, var(--border-default));
  border-radius: 12px;
  background: var(--surface-subtle, transparent);
  cursor: pointer;
  transition: border-color 120ms ease, background 120ms ease;
}

.resource-upload__dropzone:hover,
.resource-upload__dropzone--active {
  border-color: var(--accent, #6aa9ff);
  background: color-mix(in srgb, var(--accent, #6aa9ff) 10%, transparent);
}

.resource-upload__dropzone-title {
  color: var(--text-strong);
  font-size: 0.94rem;
}

.resource-upload__dropzone-hint {
  color: var(--muted);
  font-size: 0.82rem;
}

.resource-upload__input {
  display: none;
}

.resource-upload__files {
  margin: 0;
  padding: 0;
  list-style: none;
  display: grid;
  gap: 6px;
  max-height: 180px;
  overflow: auto;
}

.resource-upload__file {
  display: grid;
  grid-template-columns: 1fr auto auto;
  align-items: center;
  gap: 10px;
  padding: 6px 10px;
  border: 1px solid var(--divider);
  border-radius: 10px;
}

.resource-upload__file-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--text-primary);
  font-size: 0.86rem;
}

.resource-upload__file-size {
  color: var(--muted);
  font-size: 0.8rem;
}

.resource-upload__file-remove {
  font-size: 0.8rem;
}

.resource-upload__issue {
  margin: 0;
  color: var(--state-danger, #ff6b6b);
  font-size: 0.82rem;
}

.resource-upload__field {
  display: grid;
  gap: 4px;
}

.resource-upload__label {
  color: var(--muted);
  font-size: 0.82rem;
}

.resource-upload__text-input {
  padding: 8px 10px;
  border: 1px solid var(--border-default);
  border-radius: 10px;
  background: var(--surface-input, var(--surface-subtle, transparent));
  color: var(--text-primary);
  font-size: 0.88rem;
}

.resource-upload__text-input:focus {
  outline: none;
  border-color: var(--accent, #6aa9ff);
}

.resource-upload__help {
  color: var(--muted);
  font-size: 0.76rem;
}

.resource-upload__progress,
.resource-upload__summary {
  margin: 0;
  color: var(--muted);
  font-size: 0.84rem;
}

.resource-upload__failures {
  margin: 0;
  padding-left: 18px;
  color: var(--state-danger, #ff6b6b);
  font-size: 0.82rem;
}
</style>
