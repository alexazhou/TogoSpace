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
import SettingsSection from '../../SettingsSection.vue';

const props = defineProps<{
  /** 编辑态传入被编辑的模型；新建传 null。 */
  initial: LlmModelConfig | null;
}>();

const emit = defineEmits<{
  save: [model: LlmModelConfig];
  cancel: [];
}>();

const { t } = useI18n();

const PROTOCOL_OPTIONS = [
  { value: 'openai', label: 'OpenAI' },
  { value: 'anthropic', label: 'Anthropic' },
] as const;

const protocolChoices = computed<{ value: string; label: string }[]>(() => {
  const current = form.value.protocol.trim();
  const base: { value: string; label: string }[] = PROTOCOL_OPTIONS.map((item) => ({ ...item }));
  if (current && !base.some((item) => item.value === current)) {
    base.push({ value: current, label: current });
  }
  return base;
});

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

type FormSubView = 'main' | 'protocol' | 'advanced';
const subView = ref<FormSubView>('main');
const formError = ref('');

const currentProtocolLabel = computed(() => {
  const found = protocolChoices.value.find((item) => item.value === form.value.protocol);
  return found ? found.label : form.value.protocol || 'OpenAI';
});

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

function finishAdvanced(): void {
  formError.value = '';
  try {
    parseExtraParams(form.value.extra_params);
  } catch (error) {
    formError.value = error instanceof Error ? error.message : String(error);
    return;
  }
  subView.value = 'main';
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
  <div class="mx-stack">
    <!-- 协议单选子视图 -->
    <template v-if="subView === 'protocol'">
      <SettingsSection :title="t('settings.models.protocolLabel')">
        <div class="mx-panel-block" role="radiogroup" :aria-label="t('settings.models.protocolLabel')">
          <button
            v-for="opt in protocolChoices"
            :key="opt.value"
            type="button"
            class="mx-check-option"
            :class="{ 'is-selected': form.protocol === opt.value }"
            role="radio"
            :aria-checked="form.protocol === opt.value"
            :data-test="`protocol-option-${opt.value}`"
            @click="form.protocol = opt.value; subView = 'main'"
          >
            <span class="mx-check-option__label">{{ opt.label }}</span>
            <span
              v-if="form.protocol === opt.value"
              class="mx-check-option__mark"
              aria-hidden="true"
            >✓</span>
          </button>
        </div>
      </SettingsSection>
    </template>

    <!-- 高级选项独立子菜单 -->
    <template v-else-if="subView === 'advanced'">
      <SettingsSection :title="t('settings.models.contextConfigTitle')">
        <div class="mx-panel-block">
          <label class="mx-kv-row">
            <span class="mx-kv-row__label">{{ t('settings.models.contextWindowTokens') }}</span>
            <input v-model.number="form.context_window_tokens" class="mx-kv-row__input" type="number" inputmode="numeric" placeholder="-" />
          </label>
          <label class="mx-kv-row">
            <span class="mx-kv-row__label">{{ t('settings.models.reserveOutputTokens') }}</span>
            <input v-model.number="form.reserve_output_tokens" class="mx-kv-row__input" type="number" inputmode="numeric" placeholder="-" />
          </label>
          <label class="mx-kv-row">
            <span class="mx-kv-row__label">{{ t('settings.models.compactTriggerRatio') }}</span>
            <input v-model.number="form.compact_trigger_ratio" class="mx-kv-row__input" type="number" step="0.01" inputmode="decimal" placeholder="-" />
          </label>
          <label class="mx-kv-row">
            <span class="mx-kv-row__label">{{ t('settings.models.compactSummaryMaxTokens') }}</span>
            <input v-model.number="form.compact_summary_max_tokens" class="mx-kv-row__input" type="number" inputmode="numeric" placeholder="-" />
          </label>
        </div>
      </SettingsSection>

      <SettingsSection title="Extra Headers">
        <div class="mx-panel-block">
          <div v-for="(row, index) in headerRows" :key="index" class="mx-kv-row">
            <input v-model="row.key" class="mx-kv-row__input mx-kv-row__input--left" type="text" placeholder="Header" />
            <input v-model="row.value" class="mx-kv-row__input" type="text" placeholder="Value" />
            <button type="button" class="mx-inline-link--danger" @click="removeHeaderRow(index)">
              {{ t('common.delete') }}
            </button>
          </div>
          <button type="button" class="mx-cell-action mx-cell-action--primary" @click="addHeaderRow">
            {{ t('settings.models.addHeader') }}
          </button>
        </div>
      </SettingsSection>

      <SettingsSection :title="t('settings.models.extraParams')">
        <div class="mx-panel-block">
          <div class="mx-kv-textarea-wrap">
            <textarea
              v-model="form.extra_params"
              class="mx-kv-textarea"
              rows="5"
              spellcheck="false"
              placeholder="{ }"
            />
          </div>
        </div>
      </SettingsSection>

      <p v-if="formError" class="mx-inline-error">{{ formError }}</p>

      <SettingsSection>
        <div class="mx-panel-block">
          <button type="button" class="mx-cell-action mx-cell-action--primary" data-test="advanced-done" @click="finishAdvanced">
            {{ t('common.confirm') }}
          </button>
        </div>
      </SettingsSection>
    </template>

    <template v-else>
      <SettingsSection>
        <div class="mx-panel-block">
          <label class="mx-kv-row">
            <span class="mx-kv-row__label">{{ t('settings.models.modelNameLabel') }}</span>
            <input
              v-model="form.name"
              class="mx-kv-row__input"
              data-test="model-name"
              type="text"
              placeholder="gpt-4o-mini"
            />
          </label>

          <button
            type="button"
            class="mx-kv-row mx-kv-row--link"
            data-test="model-protocol-row"
            @click="subView = 'protocol'"
          >
            <span class="mx-kv-row__label">{{ t('settings.models.protocolLabel') }}</span>
            <span class="mx-kv-row__right">
              <span class="mx-kv-row__value">{{ currentProtocolLabel }}</span>
              <span class="mx-kv-row__chevron" aria-hidden="true">›</span>
            </span>
          </button>
        </div>
      </SettingsSection>

      <SettingsSection :title="t('settings.models.inputLabel')">
        <div class="mx-panel-block">
          <button
            v-for="opt in INPUT_TYPES"
            :key="opt.value"
            type="button"
            class="mx-check-option"
            :class="{ 'is-selected': form.input.includes(opt.value), 'is-locked': opt.value === 'text' }"
            :aria-pressed="form.input.includes(opt.value)"
            :disabled="opt.value === 'text'"
            @click="toggleInput(opt.value)"
          >
            <span class="mx-check-option__label">{{ opt.label }}</span>
            <span
              v-if="form.input.includes(opt.value)"
              class="mx-check-option__mark"
              aria-hidden="true"
            >✓</span>
          </button>
        </div>
      </SettingsSection>

      <SettingsSection>
        <div class="mx-panel-block">
          <button
            type="button"
            class="mx-kv-row mx-kv-row--link"
            data-test="open-advanced"
            @click="subView = 'advanced'"
          >
            <span class="mx-kv-row__label">{{ t('settings.models.advancedFields') }}</span>
            <span class="mx-kv-row__right">
              <span class="mx-kv-row__chevron" aria-hidden="true">›</span>
            </span>
          </button>
        </div>
      </SettingsSection>

      <p v-if="formError" class="mx-inline-error">{{ formError }}</p>

      <!-- 独立操作段落（iOS Table View 无框动作行） -->
      <SettingsSection :hint="!isCreating ? t('settings.models.unexposedKeptHint') : undefined">
        <div class="mx-panel-block">
          <button type="button" class="mx-cell-action mx-cell-action--primary" data-test="model-save" :disabled="!canSave" @click="handleSave">
            {{ t('common.save') }}
          </button>
          <button type="button" class="mx-cell-action" @click="emit('cancel')">
            {{ t('common.cancel') }}
          </button>
        </div>
      </SettingsSection>
    </template>
  </div>
</template>

<style scoped>
.mx-stack {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.mx-kv-row {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  min-height: 48px;
  padding: 12px 14px;
  border: 0;
  border-top: 1px solid var(--border-subtle);
  background: transparent;
  color: var(--text-primary);
  font-family: inherit;
  font-size: 0.94rem;
  text-align: left;
  box-sizing: border-box;
  -webkit-tap-highlight-color: transparent;
}

.mx-kv-row:first-child {
  border-top: 0;
}

.mx-kv-row--link {
  cursor: pointer;
}

.mx-kv-row--link:active {
  background: var(--surface-panel-muted);
}

.mx-kv-row__label {
  flex: 0 0 auto;
  color: var(--text-primary);
  font-size: 0.94rem;
  font-weight: 400;
}

.mx-kv-row__input {
  flex: 1 1 auto;
  min-width: 0;
  border: 0;
  outline: none;
  background: transparent;
  color: var(--text-secondary);
  font-family: inherit;
  /* 1rem = 16px：iOS Safari 在输入框字号 < 16px 时聚焦会整页放大（与基类 .mx-input 同一口径） */
  font-size: 1rem;
  text-align: right;
  padding: 0;
}

.mx-kv-row__input:focus {
  color: var(--text-primary);
}

.mx-kv-row__right {
  flex: 1 1 auto;
  min-width: 0;
  display: inline-flex;
  align-items: center;
  justify-content: flex-end;
  gap: 6px;
}

.mx-kv-row__value {
  color: var(--text-secondary);
  font-size: 0.94rem;
}

.mx-kv-row__chevron {
  flex: 0 0 auto;
  color: var(--text-tertiary);
  font-size: 1.2rem;
  line-height: 1;
}

.mx-check-option {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  min-height: 46px;
  padding: 11px 14px;
  border: 0;
  border-top: 1px solid var(--border-subtle);
  background: transparent;
  color: var(--text-primary);
  font-family: inherit;
  font-size: 0.94rem;
  text-align: left;
  cursor: pointer;
  -webkit-tap-highlight-color: transparent;
}

.mx-check-option:first-child {
  border-top: 0;
}

.mx-check-option:active:not(:disabled) {
  background: var(--surface-panel-muted);
}

.mx-check-option.is-locked {
  cursor: default;
}

.mx-check-option__mark {
  color: var(--state-info);
  font-size: 1rem;
  font-weight: 700;
}

.mx-check-option.is-locked .mx-check-option__mark {
  opacity: 0.7;
}

.mx-menu-expand {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  min-height: 48px;
  padding: 12px 14px;
  border: 0;
  background: transparent;
  color: var(--text-secondary);
  font-family: inherit;
  font-size: 0.9rem;
  font-weight: 500;
  cursor: pointer;
  -webkit-tap-highlight-color: transparent;
}

.mx-menu-expand:active {
  background: var(--surface-panel-muted);
}

.mx-menu-expand__arrow {
  font-size: 1rem;
  color: var(--text-tertiary);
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
