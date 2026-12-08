<script setup lang="ts">
/**
 * 设置面板 ·「模型服务」→ 模型编辑表单（#512，对齐 PC `ModelEditorDialog.vue`）。
 *
 * 与 PC 逐项同构的字段：`name`（必填）/ `protocol`（必填，自由填）/ `input`（多选，
 * `text` 恒真不可取消）/ `context_config` 四项 / `extra_headers` / `extra_params`（JSON）。
 *
 * 三处必须小心的语义（都照 PC 抄，别自己发明）：
 * 1. **未暴露字段原样带回**：`enabled` / `temperature` / `thinking_default` 编辑器不暴露，
 *    但保存时必须留着 —— 所以提交对象先 `...initial` 再覆盖表单字段
 *    （PC 的 `...(editingModel.value ?? {})`）。
 * 2. `input` 提交前 `Set` 去重并**强制补 `text`**（PC 同）。
 * 3. `extra_params` 是 JSON 文本，非法 JSON 要**拦住并提示**，不能静默存空。
 *
 * 形态差异：PC 把 context / headers / extraParams 各做成一个内嵌子块（各自带模态），
 * 手机端全部内联进同一个表单，`context` 与 `extra` 收进「高级」折叠区 —— 393px 上
 * 三层嵌套浮层不可用，字段集合保持一致。
 */
import { computed, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import type { LlmModelConfig } from '../../../../../types';

const props = defineProps<{
  /** 编辑态传入被编辑的模型；新建传 null。 */
  initial: LlmModelConfig | null;
}>();

const emit = defineEmits<{
  save: [model: LlmModelConfig];
  cancel: [];
}>();

const { t } = useI18n();

const INPUT_TYPES = [
  { value: 'text', label: t('settings.models.modalities.text') },
  { value: 'image', label: t('settings.models.modalities.image') },
  { value: 'audio', label: t('settings.models.modalities.audio') },
  { value: 'video', label: t('settings.models.modalities.video') },
];

const isCreating = computed(() => props.initial === null);

/** 数字字段用 `number | string | null`：`type=number` 清空时 v-model 会给空串。 */
type NumberInput = number | string | null;

const form = ref<{
  name: string;
  protocol: string;
  input: string[];
  context_window_tokens: NumberInput;
  reserve_output_tokens: NumberInput;
  compact_trigger_ratio: NumberInput;
  compact_summary_max_tokens: NumberInput;
  extra_headers: Record<string, string>;
  extra_params: string;
}>({
  name: props.initial?.name ?? '',
  protocol: props.initial?.protocol ?? 'openai',
  input: props.initial?.input?.length ? [...props.initial.input] : ['text'],
  context_window_tokens: props.initial?.context_config?.context_window_tokens ?? null,
  reserve_output_tokens: props.initial?.context_config?.reserve_output_tokens ?? null,
  compact_trigger_ratio: props.initial?.context_config?.compact_trigger_ratio ?? null,
  compact_summary_max_tokens: props.initial?.context_config?.compact_summary_max_tokens ?? null,
  extra_headers: { ...(props.initial?.extra_headers ?? {}) } as Record<string, string>,
  extra_params: props.initial?.extra_params && Object.keys(props.initial.extra_params).length
    ? JSON.stringify(props.initial.extra_params, null, 2)
    : '',
});

/** headers 的行编辑副本；空 key 的行保存时丢弃。 */
const headerRows = ref<{ key: string; value: string }[]>(
  Object.entries(props.initial?.extra_headers ?? {}).map(([key, value]) => ({
    key,
    value: String(value),
  })),
);

const advancedOpen = ref(false);
const formError = ref('');

const canSave = computed(
  () => form.value.name.trim().length > 0 && form.value.protocol.trim().length > 0,
);

/** `text` 是基线能力，PC 也不允许取消。 */
function toggleInput(type: string): void {
  if (type === 'text') {
    return;
  }
  const index = form.value.input.indexOf(type);
  if (index >= 0) {
    form.value.input.splice(index, 1);
  } else {
    form.value.input.push(type);
  }
}

function addHeaderRow(): void {
  headerRows.value.push({ key: '', value: '' });
}

function removeHeaderRow(index: number): void {
  headerRows.value.splice(index, 1);
}

/** 空串 → null（PC 的清空语义），非法数字也按 null 处理并提示。 */
function toNumber(raw: string): number | null {
  const text = String(raw ?? '').trim();
  if (!text) {
    return null;
  }
  const value = Number(text);
  return Number.isFinite(value) ? value : null;
}

function parseExtraParams(text: string): Record<string, unknown> {
  const trimmed = text.trim();
  if (!trimmed) {
    return {};
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(trimmed);
  } catch {
    // 不把 `JSON.parse` 的英文原文抛给用户（PC 也是统一换成这句话）
    throw new Error(t('settings.models.extraParamsInvalid'));
  }
  if (!parsed || Array.isArray(parsed) || typeof parsed !== 'object') {
    throw new Error(t('settings.models.extraParamsInvalid'));
  }
  return parsed as Record<string, unknown>;
}

function handleSave(): void {
  if (!canSave.value) {
    return;
  }
  formError.value = '';
  try {
    const headers: Record<string, string> = {};
    for (const row of headerRows.value) {
      if (row.key.trim()) {
        headers[row.key.trim()] = row.value;
      }
    }
    const model: LlmModelConfig = {
      // 保留编辑器没暴露的字段（enabled / temperature / thinking_default …）
      ...(props.initial ?? {}),
      name: form.value.name.trim(),
      protocol: form.value.protocol.trim(),
      input: Array.from(new Set([...form.value.input, 'text'])),
      context_config: {
        context_window_tokens: toNumber(String(form.value.context_window_tokens ?? '')),
        reserve_output_tokens: toNumber(String(form.value.reserve_output_tokens ?? '')),
        compact_trigger_ratio: toNumber(String(form.value.compact_trigger_ratio ?? '')),
        compact_summary_max_tokens: toNumber(String(form.value.compact_summary_max_tokens ?? '')),
      },
      extra_headers: headers,
      extra_params: parseExtraParams(form.value.extra_params),
    };
    emit('save', model);
  } catch (error) {
    formError.value = error instanceof Error && error.message
      ? error.message
      : t('settings.models.extraParamsInvalid');
  }
}
</script>

<template>
  <div class="mx-panel-block">
    <label class="mx-field">
      <span class="mx-field__label">{{ t('settings.models.modelNameLabel') }}</span>
      <input v-model="form.name" class="mx-input" data-test="model-name" type="text" placeholder="e.g. gpt-4o-mini" />
    </label>

    <label class="mx-field">
      <span class="mx-field__label">{{ t('settings.models.protocolLabel') }}</span>
      <input v-model="form.protocol" class="mx-input" type="text" placeholder="openai" />
    </label>

    <div class="mx-field">
      <span class="mx-field__label">{{ t('settings.models.inputLabel') }}</span>
      <div class="mx-chip-row">
        <button
          v-for="opt in INPUT_TYPES"
          :key="opt.value"
          type="button"
          class="mx-chip"
          :class="{ 'is-on': form.input.includes(opt.value), 'is-locked': opt.value === 'text' }"
          :aria-pressed="form.input.includes(opt.value)"
          :disabled="opt.value === 'text'"
          @click="toggleInput(opt.value)"
        >
          {{ opt.label }}
        </button>
      </div>
    </div>

    <button type="button" class="mx-btn mx-btn--ghost mx-advanced-toggle" @click="advancedOpen = !advancedOpen">
      {{ advancedOpen ? t('common.collapse') : t('common.expand') }}
      · {{ t('settings.models.advancedFields') }}
    </button>

    <template v-if="advancedOpen">
      <label class="mx-field">
        <span class="mx-field__label">{{ t('settings.models.contextWindowTokens') }}</span>
        <input v-model.number="form.context_window_tokens" class="mx-input" type="number" inputmode="numeric" />
      </label>
      <label class="mx-field">
        <span class="mx-field__label">{{ t('settings.models.reserveOutputTokens') }}</span>
        <input v-model.number="form.reserve_output_tokens" class="mx-input" type="number" inputmode="numeric" />
      </label>
      <label class="mx-field">
        <span class="mx-field__label">{{ t('settings.models.compactTriggerRatio') }}</span>
        <input v-model.number="form.compact_trigger_ratio" class="mx-input" type="number" step="0.01" inputmode="decimal" />
      </label>
      <label class="mx-field">
        <span class="mx-field__label">{{ t('settings.models.compactSummaryMaxTokens') }}</span>
        <input v-model.number="form.compact_summary_max_tokens" class="mx-input" type="number" inputmode="numeric" />
      </label>

      <div class="mx-field">
        <span class="mx-field__label">Extra Headers</span>
        <div v-for="(row, index) in headerRows" :key="index" class="mx-inline-row">
          <input v-model="row.key" class="mx-input" type="text" placeholder="Header" />
          <input v-model="row.value" class="mx-input" type="text" placeholder="Value" />
          <button type="button" class="mx-btn mx-btn--danger" @click="removeHeaderRow(index)">
            {{ t('common.delete') }}
          </button>
        </div>
        <button type="button" class="mx-btn" @click="addHeaderRow">
          {{ t('settings.models.addHeader') }}
        </button>
      </div>

      <label class="mx-field">
        <span class="mx-field__label">{{ t('settings.models.extraParams') }}</span>
        <textarea
          v-model="form.extra_params"
          class="mx-textarea"
          rows="5"
          spellcheck="false"
          placeholder="{ }"
        />
      </label>
    </template>

    <p v-if="formError" class="mx-inline-error">{{ formError }}</p>

    <div class="mx-panel-actions">
      <button type="button" class="mx-btn" @click="emit('cancel')">
        {{ t('common.cancel') }}
      </button>
      <button type="button" class="mx-btn mx-btn--primary" data-test="model-save" :disabled="!canSave" @click="handleSave">
        {{ t('common.save') }}
      </button>
    </div>
    <p v-if="!isCreating" class="mx-panel-line__note">
      {{ t('settings.models.unexposedKeptHint') }}
    </p>
  </div>
</template>

<style scoped>
.mx-advanced-toggle {
  align-self: flex-start;
}

.mx-inline-row {
  display: flex;
  gap: 8px;
  align-items: center;
  margin-bottom: 8px;
}

.mx-inline-row .mx-input {
  flex: 1 1 auto;
  min-width: 0;
}

.mx-chip.is-locked {
  opacity: 0.65;
}
</style>
