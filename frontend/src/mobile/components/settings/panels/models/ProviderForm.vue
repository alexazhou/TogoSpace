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
type SubView = 'main' | 'type' | { kind: 'urlProto'; index: number };
const subView = ref<SubView>('main');

const selectedTypeLabel = computed(
  () => typeOptions.value.find((o) => o.value === form.value.type)?.label || form.value.type,
);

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
  <!-- 子菜单：服务类型选择 -->
  <div v-if="subView === 'type'" class="mx-panel-block">
    <button
      v-for="opt in typeOptions"
      :key="opt.value"
      type="button"
      class="mx-menu-row mx-provider-pick-row"
      @click="form.type = opt.value; subView = 'main'"
    >
      <span class="mx-menu-row__main">
        <span class="mx-menu-row__label">{{ opt.label }}</span>
      </span>
      <span class="mx-menu-row__right">
        <span v-if="form.type === opt.value" class="mx-provider-check">✓</span>
      </span>
    </button>
    <button type="button" class="mx-cell-action" @click="subView = 'main'">{{ t('common.cancel') }}</button>
  </div>

  <!-- 子菜单：Base URL 协议选择 -->
  <div v-else-if="typeof subView === 'object' && subView.kind === 'urlProto'" class="mx-panel-block">
    <button
      v-for="proto in URL_PROTOCOLS"
      :key="proto"
      type="button"
      class="mx-menu-row mx-provider-pick-row"
      @click="urlsForm[subView.index].type = proto; subView = 'main'"
    >
      <span class="mx-menu-row__main">
        <span class="mx-menu-row__label">{{ proto }}</span>
      </span>
      <span class="mx-menu-row__right">
        <span v-if="urlsForm[subView.index]?.type === proto" class="mx-provider-check">✓</span>
      </span>
    </button>
    <button type="button" class="mx-cell-action" @click="subView = 'main'">{{ t('common.cancel') }}</button>
  </div>

  <!-- 主表单：iOS Key-Value 列表 -->
  <div v-else class="mx-panel-block">
    <div class="mx-kv-row">
      <span class="mx-kv-row__label">{{ t('settings.models.enabled') }}</span>
      <SettingsToggle
        :model-value="form.enable"
        :label="t('settings.models.enabled')"
        @update:model-value="form.enable = $event"
      />
    </div>

    <button type="button" class="mx-kv-row mx-kv-row--link" @click="subView = 'type'">
      <span class="mx-kv-row__label">{{ t('settings.models.typeLabel') }}</span>
      <span class="mx-kv-row__right">
        <span class="mx-kv-row__value">{{ selectedTypeLabel }}</span>
        <span class="mx-kv-row__chevron" aria-hidden="true">›</span>
      </span>
    </button>

    <label class="mx-kv-row">
      <span class="mx-kv-row__label">{{ t('settings.models.nameLabel') }}</span>
      <input
        v-model="form.name"
        class="mx-kv-row__input"
        data-test="provider-name"
        type="text"
        :readonly="!isCreating"
        :placeholder="t('settings.models.namePlaceholder')"
      />
    </label>

    <div class="mx-kv-row">
      <span class="mx-kv-row__label">API Key</span>
      <div class="mx-secret-kv">
        <input
          v-model="form.api_key"
          class="mx-kv-row__input"
          data-test="provider-key"
          :type="apiKeyVisible ? 'text' : 'password'"
          autocomplete="off"
          spellcheck="false"
        />
        <button
          type="button"
          class="mx-eye-btn"
          :aria-label="apiKeyVisible ? t('settings.models.hideKey') : t('settings.models.showKey')"
          @click="apiKeyVisible = !apiKeyVisible"
        >
          <svg v-if="apiKeyVisible" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19m-6.72-1.07a3 3 0 1 1-4.24-4.24"/>
            <line x1="1" y1="1" x2="23" y2="23"/>
          </svg>
          <svg v-else width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/>
            <circle cx="12" cy="12" r="3"/>
          </svg>
        </button>
      </div>
    </div>

    <div class="mx-url-group">
      <div class="mx-url-group__head">Base URLs</div>
      <div v-for="(row, index) in urlsForm" :key="index" class="mx-url-entry">
        <button type="button" class="mx-kv-row mx-kv-row--link" @click="subView = { kind: 'urlProto', index }">
          <span class="mx-kv-row__label">{{ row.type }}</span>
          <span class="mx-kv-row__right">
            <span class="mx-kv-row__chevron" aria-hidden="true">›</span>
          </span>
        </button>
        <div class="mx-kv-row">
          <input
            v-model="row.url"
            class="mx-kv-row__input mx-kv-row__input--left"
            type="text"
            inputmode="url"
            :placeholder="presetUrls[row.type] || 'https://'"
          />
          <button type="button" class="mx-inline-link--danger" @click="removeUrlRow(index)">
            {{ t('common.delete') }}
          </button>
        </div>
      </div>
      <button type="button" class="mx-text-action-row" data-test="add-url" @click="addUrlRow">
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
.mx-provider-pick-row {
  padding-right: 14px;
}

.mx-provider-check {
  color: var(--state-info);
  font-size: 1rem;
  font-weight: 600;
}

.mx-secret-kv {
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 8px;
}

.mx-eye-btn {
  flex: 0 0 auto;
  border: 0;
  background: transparent;
  color: var(--text-secondary);
  padding: 4px;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
}

.mx-url-group {
  border-top: 1px solid var(--border-subtle);
}

.mx-url-group__head {
  padding: 10px 14px 4px;
  color: var(--text-secondary);
  font-size: 0.78rem;
  font-weight: 600;
}

.mx-url-entry {
  border-top: 1px solid var(--border-subtle);
}

.mx-kv-row__input--left {
  text-align: left;
}

.mx-inline-link--danger {
  flex: 0 0 auto;
  border: 0;
  background: transparent;
  color: var(--state-danger);
  font-family: inherit;
  font-size: 0.86rem;
  font-weight: 500;
  cursor: pointer;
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
