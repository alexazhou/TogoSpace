<script setup lang="ts">
/**
 * 设置面板 ·「模型服务」→ Provider 编辑表单（#512，对齐 PC `ProviderEditorDialog.vue`）。
 *
 * PC 是模态对话框，手机端换成**面板内的下一层视图**（与 P1 的 skills 详情同一策略：
 * 手机上「整页推进」比浮层更好按，返回路径也只有一条）。
 *
 * 字段与 PC 逐项同构：
 * - `type`：下拉，选项来自后端 `getProviderPresets()`，缺省 `other`；
 * - `name`：**编辑态只读**（PC 的 `:readonly="!isCreating"`；名字是 provider 的身份，
 *   默认模型槽位里存的是 `模型名@provider名`，改名会让已有引用失配 —— 所以 PC 也不让改）；
 * - `enable`：开关；
 * - `api_key`：密码框 + 显隐切换；
 * - `urls`：`协议 → URL` 的多行列表，可增删；空 URL 不入库（PC 同）；
 * - `models`：**本表单不碰**，由父组件在合并时保留（PC 的 `models: [] // to be merged by parent`）。
 *
 * `canSave = name.trim() && api_key.trim()`，与 PC 一致。
 */
import { computed, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import type { LlmProviderConfig } from '../../../../../types';
import SettingsToggle from '../../SettingsToggle.vue';

const props = defineProps<{
  /** `getProviderPresets()` 的返回；加载失败时为空对象，此时仍可选 `other`。 */
  presets: Record<string, { label: string; [key: string]: string }>;
  /** 编辑态传入被编辑的 provider；新建传 null。 */
  initial: LlmProviderConfig | null;
}>();

const emit = defineEmits<{
  save: [provider: LlmProviderConfig];
  cancel: [];
}>();

const { t } = useI18n();

const isCreating = computed(() => props.initial === null);

const URL_PROTOCOLS = ['openai', 'anthropic'];

/** 预设下拉选项；保证 `other` 始终存在（后端预设缺失时也不至于无值可选）。 */
const typeOptions = computed(() => {
  const list = Object.entries(props.presets).map(([value, preset]) => ({
    value,
    label: preset.label || value,
  }));
  if (!list.some((item) => item.value === 'other')) {
    list.push({ value: 'other', label: t('settings.models.typeOther') });
  }
  return list;
});

const form = ref({
  name: props.initial?.name ?? '',
  enable: props.initial?.enable ?? true,
  type: props.initial?.type ?? 'other',
  api_key: props.initial?.api_key ?? '',
});

const apiKeyVisible = ref(false);

/** 编辑态只取有值的 url 行（PC 同：`if (v) push`）。 */
const urlsForm = ref<{ type: string; url: string }[]>(
  Object.entries(props.initial?.urls ?? {})
    .filter(([, url]) => !!url)
    .map(([type, url]) => ({ type, url })),
);

const canSave = computed(
  () => form.value.name.trim().length > 0 && form.value.api_key.trim().length > 0,
);

/** 当前类型对应的预设 URL，用作输入框 placeholder 提示（不自动填充，PC 同）。 */
const presetUrls = computed<Record<string, string>>(() => {
  const preset = props.presets[form.value.type];
  if (!preset) {
    return {};
  }
  return Object.fromEntries(Object.entries(preset).filter(([key]) => key !== 'label'));
});

function addUrlRow(): void {
  urlsForm.value.push({ type: 'openai', url: '' });
}

function removeUrlRow(index: number): void {
  urlsForm.value.splice(index, 1);
}

function handleSave(): void {
  if (!canSave.value) {
    return;
  }
  const urls: Record<string, string> = {};
  for (const item of urlsForm.value) {
    if (item.url.trim()) {
      urls[item.type] = item.url.trim();
    }
  }
  emit('save', {
    name: form.value.name.trim(),
    enable: form.value.enable,
    type: form.value.type,
    api_key: form.value.api_key.trim(),
    urls,
    // 父组件用被编辑对象的 models 覆盖；新建时就是空数组
    models: [],
  });
}
</script>

<template>
  <div class="mx-panel-block">
    <div class="mx-panel-line">
      <div class="mx-panel-line__text">
        <span class="mx-panel-line__label">{{ t('settings.models.enabled') }}</span>
      </div>
      <SettingsToggle
        :model-value="form.enable"
        :label="t('settings.models.enabled')"
        @update:model-value="form.enable = $event"
      />
    </div>

    <label class="mx-field">
      <span class="mx-field__label">{{ t('settings.models.typeLabel') }}</span>
      <select v-model="form.type" class="mx-select">
        <option v-for="opt in typeOptions" :key="opt.value" :value="opt.value">
          {{ opt.label }}
        </option>
      </select>
    </label>

    <label class="mx-field">
      <span class="mx-field__label">{{ t('settings.models.nameLabel') }}</span>
      <input
        v-model="form.name"
        class="mx-input"
        data-test="provider-name"
        type="text"
        :readonly="!isCreating"
        :placeholder="t('settings.models.namePlaceholder')"
      />
    </label>

    <label class="mx-field">
      <!-- PC 的 FormField 也是硬编码 "API Key"，不另立 i18n 键 -->
      <span class="mx-field__label">API Key</span>
      <span class="mx-secret">
        <input
          v-model="form.api_key"
          class="mx-input"
          data-test="provider-key"
          :type="apiKeyVisible ? 'text' : 'password'"
          autocomplete="off"
          spellcheck="false"
        />
        <button
          type="button"
          class="mx-btn mx-btn--ghost"
          :aria-label="apiKeyVisible ? t('settings.models.hideKey') : t('settings.models.showKey')"
          @click="apiKeyVisible = !apiKeyVisible"
        >
          {{ apiKeyVisible ? t('settings.models.hideKey') : t('settings.models.showKey') }}
        </button>
      </span>
    </label>

    <div class="mx-field">
      <span class="mx-field__label">Base URLs</span>
      <!-- 与 PC 的 BaseUrlSection 同语义：一行一个「协议 → URL」，留空的行保存时丢弃 -->
      <div v-for="(row, index) in urlsForm" :key="index" class="mx-inline-row">
        <select v-model="row.type" class="mx-select mx-inline-row__type">
          <option v-for="proto in URL_PROTOCOLS" :key="proto" :value="proto">
            {{ proto }}
          </option>
        </select>
        <input
          v-model="row.url"
          class="mx-input"
          type="text"
          inputmode="url"
          :placeholder="presetUrls[row.type] || 'https://'"
        />
        <button type="button" class="mx-btn mx-btn--danger" @click="removeUrlRow(index)">
          {{ t('common.delete') }}
        </button>
      </div>
      <button type="button" class="mx-btn" data-test="add-url" @click="addUrlRow">
        {{ t('settings.models.addUrl') }}
      </button>
    </div>

    <button type="button" class="mx-cell-action mx-cell-action--primary" data-test="provider-save" :disabled="!canSave" @click="handleSave">
      {{ t('common.save') }}
    </button>
    <button type="button" class="mx-cell-action" @click="emit('cancel')">
      {{ t('common.cancel') }}
    </button>
    <p v-if="!canSave" class="mx-panel-note">
      {{ t('settings.models.providerRequireHint') }}
    </p>
  </div>
</template>

<style scoped>
.mx-secret {
  display: flex;
  gap: 8px;
  align-items: center;
}

.mx-secret .mx-input {
  flex: 1 1 auto;
  min-width: 0;
}

.mx-inline-row {
  display: flex;
  gap: 8px;
  align-items: center;
  margin-bottom: 8px;
}

.mx-inline-row__type {
  width: 104px;
  flex: 0 0 auto;
}

.mx-inline-row .mx-input {
  flex: 1 1 auto;
  min-width: 0;
}

.mx-cell-action {
  width: 100%;
  min-height: 48px;
  padding: 12px 14px;
  border: 0;
  border-top: 1px solid var(--border-subtle);
  background: transparent;
  color: var(--text-secondary);
  font-family: inherit;
  font-size: 0.94rem;
  font-weight: 500;
  text-align: center;
  cursor: pointer;
  -webkit-tap-highlight-color: transparent;
}

.mx-cell-action:first-child {
  border-top: 0;
}

.mx-cell-action:active:not(:disabled) {
  background: var(--surface-panel-muted);
}

.mx-cell-action--primary {
  color: var(--state-info);
  font-weight: 600;
}

.mx-cell-action:disabled {
  opacity: 0.45;
  cursor: default;
}
</style>
