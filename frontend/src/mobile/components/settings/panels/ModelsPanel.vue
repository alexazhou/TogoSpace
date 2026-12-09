<script setup lang="ts">
/**
 * 设置面板 ·「模型服务」（#512，对齐 PC `ModelsSettingsSection.vue` + 三个对话框）。
 *
 * PC 这一屏是 2727 行、三层结构：默认模型槽位 / 上下文配置 / 服务商表格，点「模型」进
 * `ProviderModelsTable`，编辑服务商与模型各开一个模态（`ProviderEditorDialog` /
 * `ModelEditorDialog`），测试再开一个 `ModelTestDialog`。
 *
 * 手机端保留**同一份数据与同一套动作**，只改形态：
 * - 表格 → 竖排列表（393px 放不下 5 列表格）；
 * - 模态 → 面板内的一层视图（`view` 状态机），返回只有一条路径；
 * - 测试结果 → 内联结果块（不再叠一层浮层）。
 *
 * ## 提交语义：**整份配置整体提交**（与 PC 完全一致）
 * 所有编辑都改本地 `config` 深拷贝，点保存时 `saveLlmConfig(config.value)` 一次提交整份
 * `{llm_providers, default_models, context_config}`。所以：
 * - `dirty` 判据是「当前 config 的 JSON ≠ 加载时的 JSON」（PC 同）；
 * - 「放弃改动」= 用加载时的快照覆盖回去（PC 的 `resetChanges`）；
 * - 增删服务商/模型**都不落库**，只改本地，必须再点保存（PC 的 toast 原文就是
 *   「已从列表移除，保存配置后生效」，这里沿用同一句话）。
 *
 * ## 一处必须比 PC 更小心的边界
 * 删掉某个服务商后，`default_models` 里可能还指着它。PC 不做校验（保存时后端会兜）。
 * 手机端也**不擅自清空**用户的槽位（那会静默改数据），只在对应槽位旁标一句提示。
 */
import { computed, nextTick, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import {
  getFrontendConfig,
  getLlmConfig,
  getProviderPresets,
  saveLlmConfig,
  testLlmProvider,
} from '../../../../api';
import type {
  DefaultModelSlots,
  FrontendConfig,
  LlmConfigPayload,
  LlmModelConfig,
  LlmProviderConfig,
  LlmTestResult,
} from '../../../../types';
import SettingsSection from '../SettingsSection.vue';
import SettingsToggle from '../SettingsToggle.vue';
import ProviderForm from './models/ProviderForm.vue';
import ModelForm from './models/ModelForm.vue';

const emit = defineEmits<{
  notify: [message: string, tone?: 'error'];
  subpageTitle: [title: string];
}>();

const { t } = useI18n();

/** 面板内视图（手机端原生多级菜单状态机）。 */
type View =
  | { kind: 'root' }
  | { kind: 'slotPicker'; slotKey: keyof DefaultModelSlots; label: string }
  | { kind: 'context' }
  | { kind: 'provider'; index: number }
  | { kind: 'providerTypePicker'; index: number }
  | { kind: 'providerTest'; index: number }
  | { kind: 'providerForm'; index: number | null }
  | { kind: 'modelForm'; providerIndex: number; modelIndex: number | null };

const config = ref<LlmConfigPayload | null>(null);
const frontendConfig = ref<FrontendConfig | null>(null);
const presets = ref<Record<string, { label: string; [key: string]: string }>>({});
const snapshot = ref('');
const isLoading = ref(false);
const isSaving = ref(false);
const loadError = ref('');

const view = ref<View>({ kind: 'root' });
const saveConfirming = ref(false);

/** 待确认删除的对象；内联二次确认，不开模态。 */
const pendingDelete = ref<
  { kind: 'provider'; providerIndex: number } | { kind: 'model'; providerIndex: number; modelIndex: number } | null
>(null);

const testModelIndex = ref(0);
const testRunning = ref(false);
const testResult = ref<LlmTestResult | null>(null);

const providers = computed<LlmProviderConfig[]>(() => config.value?.llm_providers ?? []);

const isDirty = computed(() => {
  if (!config.value) {
    return false;
  }
  return JSON.stringify(config.value) !== snapshot.value;
});

/** 可用于默认模型槽位的服务商（PC 同：启用且至少有一个模型）。 */
const selectableProviders = computed(() => providers.value.filter((p) => p.enable && p.models.length > 0));

/** 槽位顺序与 PC `DefaultModelsSection.modelSlots` 一致。 */
const MODEL_SLOTS = computed(() => [
  { key: 'primary' as const, label: t('settings.models.primaryModel') },
  { key: 'lite' as const, label: t('settings.models.lightweightModel') },
  { key: 'advanced' as const, label: t('settings.models.advancedModel') },
  { key: 'vision' as const, label: t('settings.models.visionModel') },
]);

const contextFields = computed(() => [
  { key: 'context_window_tokens' as const, label: t('settings.models.contextWindowTokens') },
  { key: 'reserve_output_tokens' as const, label: t('settings.models.reserveOutputTokens') },
  { key: 'compact_trigger_ratio' as const, label: t('settings.models.compactTriggerRatio') },
  { key: 'compact_summary_max_tokens' as const, label: t('settings.models.compactSummaryMaxTokens') },
]);

function reasonOf(error: unknown): string {
  return error instanceof Error && error.message ? error.message : String(error);
}

async function load(): Promise<void> {
  isLoading.value = true;
  loadError.value = '';
  try {
    const [llmConfig, fc, providerPresets] = await Promise.all([
      getLlmConfig(),
      getFrontendConfig(),
      getProviderPresets(),
    ]);
    presets.value = providerPresets ?? {};
    frontendConfig.value = fc;
    // context_config 缺失时补后端默认值 —— **补完再取快照**，否则一进页面就是脏的（PC 同）
    const next: LlmConfigPayload = { ...llmConfig };
    if (!next.context_config) {
      next.context_config = { ...(fc?.context_config_defaults ?? {}) };
    }
    config.value = next;
    snapshot.value = JSON.stringify(next);
  } catch (error) {
    console.error('[mobile][settings] load llm config failed', error);
    loadError.value = reasonOf(error);
  } finally {
    isLoading.value = false;
  }
}

function discardChanges(): void {
  if (!snapshot.value) {
    return;
  }
  config.value = JSON.parse(snapshot.value) as LlmConfigPayload;
  saveConfirming.value = false;
  testResult.value = null;
}

async function confirmSave(): Promise<void> {
  saveConfirming.value = false;
  if (!config.value || isSaving.value) {
    return;
  }
  isSaving.value = true;
  try {
    await saveLlmConfig(config.value);
    snapshot.value = JSON.stringify(config.value);
    emit('notify', t('settings.models.saveSuccess'));
  } catch (error) {
    console.error('[mobile][settings] save llm config failed', error);
    emit('notify', t('settings.feedback.actionFailed', { reason: reasonOf(error) }), 'error');
  } finally {
    isSaving.value = false;
  }
}

/** 槽位值形如 `模型名@服务商名`（PC `ModelSelect` 同）。 */
function slotValue(value: string | null): string {
  return value ?? '';
}

function setSlot(key: keyof DefaultModelSlots, value: string): void {
  if (!config.value) {
    return;
  }
  config.value.default_models = { ...config.value.default_models, [key]: value };
}

/** 已选值所属的服务商当前是否可选；不可选时补一条标注，避免下拉看着像「空」。 */
function slotIsOrphan(value: string | null): boolean {
  if (!value) {
    return false;
  }
  const at = value.indexOf('@');
  const providerName = at === -1 ? '' : value.slice(at + 1);
  return !selectableProviders.value.some((p) => p.name === providerName);
}

// ── 上下文配置 ──
function setContextNumber(
  key: 'context_window_tokens' | 'reserve_output_tokens' | 'compact_trigger_ratio' | 'compact_summary_max_tokens',
  raw: string,
): void {
  if (!config.value) {
    return;
  }
  const text = String(raw ?? '').trim();
  const value = text ? Number(text) : null;
  config.value.context_config = {
    ...config.value.context_config,
    [key]: value !== null && Number.isFinite(value) ? value : null,
  };
}

function resetContextToDefaults(): void {
  if (!config.value) {
    return;
  }
  const defaults = frontendConfig.value?.context_config_defaults;
  if (!defaults) {
    return;
  }
  config.value.context_config = { ...defaults };
}

// ── 视图流转 ──
function openProvider(index: number): void {
  view.value = { kind: 'provider', index };
  testModelIndex.value = 0;
  testResult.value = null;
}

function openProviderForm(index: number | null): void {
  view.value = { kind: 'providerForm', index };
}

function openModelForm(providerIndex: number, modelIndex: number | null): void {
  view.value = { kind: 'modelForm', providerIndex, modelIndex };
}

function backToRoot(): void {
  view.value = { kind: 'root' };
  pendingDelete.value = null;
  testResult.value = null;
}

function backToProvider(providerIndex: number): void {
  view.value = { kind: 'provider', index: providerIndex };
  testResult.value = null;
}

// ── provider 增删改 ──
function saveProvider(provider: LlmProviderConfig): void {
  if (!config.value) {
    return;
  }
  const current = view.value;
  if (current.kind !== 'providerForm') {
    return;
  }
  if (current.index !== null) {
    // 编辑：名字/类型/密钥/URL 由表单说了算，**模型列表原样保留**（PC 同）
    const target = config.value.llm_providers[current.index];
    if (!target) {
      backToRoot();
      return;
    }
    config.value.llm_providers[current.index] = { ...provider, models: target.models };
    backToProvider(current.index);
  } else {
    config.value.llm_providers.push(provider);
    backToRoot();
  }
}

function askDeleteProvider(index: number): void {
  pendingDelete.value = { kind: 'provider', providerIndex: index };
}

function askDeleteModel(providerIndex: number, modelIndex: number): void {
  pendingDelete.value = { kind: 'model', providerIndex, modelIndex };
}

function cancelDelete(): void {
  pendingDelete.value = null;
}

function confirmDelete(): void {
  const pending = pendingDelete.value;
  if (!config.value || !pending) {
    return;
  }
  if (pending.kind === 'provider') {
    config.value.llm_providers.splice(pending.providerIndex, 1);
    pendingDelete.value = null;
    backToRoot();
  } else {
    config.value.llm_providers[pending.providerIndex]?.models.splice(pending.modelIndex, 1);
    pendingDelete.value = null;
    testResult.value = null;
    testModelIndex.value = 0;
  }
  // 与 PC 同一句话：只是从本地列表移除，保存后才生效
  emit('notify', t('settings.models.deletePending'));
}

// ── 模型增删改 ──
function saveModel(model: LlmModelConfig): void {
  if (!config.value) {
    return;
  }
  const current = view.value;
  if (current.kind !== 'modelForm') {
    return;
  }
  const provider = config.value.llm_providers[current.providerIndex];
  if (!provider) {
    backToRoot();
    return;
  }
  if (current.modelIndex !== null) {
    provider.models[current.modelIndex] = model;
  } else {
    provider.models.push(model);
  }
  backToProvider(current.providerIndex);
}

// ── 连通性测试 ──
const currentProviderForTest = computed<LlmProviderConfig | null>(() => {
  const current = view.value;
  if (current.kind !== 'provider' && current.kind !== 'providerTest') {
    return null;
  }
  return providers.value[current.index] ?? null;
});

function openProviderTest(index: number): void {
  testModelIndex.value = 0;
  testResult.value = null;
  view.value = { kind: 'providerTest', index };
}

async function runTest(): Promise<void> {
  const provider = currentProviderForTest.value;
  if (!provider || testRunning.value) {
    return;
  }
  const model = provider.models[testModelIndex.value];
  if (!model) {
    return;
  }
  testRunning.value = true;
  testResult.value = null;
  try {
    testResult.value = await testLlmProvider({
      provider,
      model,
      protocol: model.protocol || 'openai',
    });
  } catch (error) {
    console.error('[mobile][settings] test llm provider failed', error);
    testResult.value = { status: 'error', message: reasonOf(error) };
  } finally {
    testRunning.value = false;
  }
}

function onTestModelChange(event: Event): void {
  testModelIndex.value = Number((event.target as HTMLSelectElement).value) || 0;
  testResult.value = null;
}

function openSlotPicker(slotKey: keyof DefaultModelSlots, label: string): void {
  view.value = { kind: 'slotPicker', slotKey, label };
}

function pickSlotModel(slotKey: keyof DefaultModelSlots, value: string): void {
  setSlot(slotKey, value);
  view.value = { kind: 'root' };
}

function openContext(): void {
  view.value = { kind: 'context' };
}

function slotDisplayText(raw: string | null | undefined): string {
  const value = slotValue(raw ?? null);
  return value || t('common.notConfigured');
}

const currentSubpageTitle = computed(() => {
  const current = view.value;
  if (current.kind === 'root') {
    return '';
  }
  if (current.kind === 'slotPicker') {
    return current.label;
  }
  if (current.kind === 'context') {
    return t('settings.models.contextConfigTitle');
  }
  if (current.kind === 'provider') {
    return providers.value[current.index]?.name ?? t('settings.models.detailFallback');
  }
  if (current.kind === 'providerTypePicker') {
    return t('settings.models.typeLabel');
  }
  if (current.kind === 'providerTest') {
    const name = providers.value[current.index]?.name ?? '';
    return name ? `${name} · ${t('settings.models.testBtn')}` : t('settings.models.testBtn');
  }
  if (current.kind === 'providerForm') {
    return current.index === null ? t('settings.models.newProviderTitle') : t('settings.models.detailFallback');
  }
  return current.modelIndex === null ? t('settings.models.newModelTitle') : t('settings.models.modelNameLabel');
});

watch(currentSubpageTitle, (title) => {
  emit('subpageTitle', title);
}, { immediate: true });

watch(view, async () => {
  await nextTick();
  const scrollBody = document.querySelector('.mx-page__body');
  if (scrollBody && typeof scrollBody.scrollTo === 'function') {
    scrollBody.scrollTo({ top: 0 });
  }
});

function handleBack(): boolean {
  const current = view.value;
  if (current.kind === 'root') {
    return false;
  }
  if (current.kind === 'providerTest' || current.kind === 'providerTypePicker' || current.kind === 'modelForm') {
    const idx = current.kind === 'modelForm' ? current.providerIndex : current.index;
    backToProvider(idx);
    return true;
  }
  if (current.kind === 'providerForm' && current.index !== null) {
    backToProvider(current.index);
    return true;
  }
  backToRoot();
  return true;
}

const providerTypeOptions = computed(() => {
  const list = Object.entries(presets.value).map(([value, preset]) => ({
    value,
    label: preset.label || value,
  }));
  if (!list.some((item) => item.value === 'other')) {
    list.push({ value: 'other', label: t('settings.models.typeOther') });
  }
  return list;
});

function providerTypeLabel(type: string): string {
  const found = providerTypeOptions.value.find((opt) => opt.value === type);
  return found ? found.label : type || t('settings.models.typeOther');
}

function toggleProviderEnable(index: number, next: boolean): void {
  const target = config.value?.llm_providers[index];
  if (!target) {
    return;
  }
  target.enable = next;
}

function openProviderTypePicker(index: number): void {
  view.value = { kind: 'providerTypePicker', index };
}

function pickProviderType(index: number, type: string): void {
  const target = config.value?.llm_providers[index];
  if (target) {
    target.type = type;
  }
  backToProvider(index);
}

function defineMaskedKey(key: string | undefined): string {
  const raw = (key ?? '').trim();
  if (!raw) {
    return t('common.notConfigured');
  }
  if (raw.length <= 6) {
    return '••••••';
  }
  return `${raw.slice(0, 3)}••••${raw.slice(-3)}`;
}

defineExpose({ handleBack });

onMounted(() => {
  void load();
});
</script>

<template>
  <div class="mx-stack">
    <p v-if="isLoading" class="mx-skeleton">{{ t('settings.models.loading') }}</p>

    <template v-else-if="loadError">
      <p class="mx-inline-error">{{ t('settings.models.loadFailed') }}</p>
      <div class="mx-panel-actions">
        <button type="button" class="mx-btn" @click="load">{{ t('settings.feedback.retry') }}</button>
      </div>
    </template>

    <template v-else-if="config">
      <!-- ═══ 新建 / 编辑服务商 ═══ -->
      <template v-if="view.kind === 'providerForm'">
        <SettingsSection
          :title="view.index === null ? t('settings.models.newProviderTitle') : t('settings.models.detailFallback')"
        >
          <ProviderForm
            :presets="presets"
            :initial="view.index === null ? null : providers[view.index] ?? null"
            @save="saveProvider"
            @cancel="view.index === null ? backToRoot() : backToProvider(view.index)"
          />
        </SettingsSection>
      </template>

      <!-- ═══ 新建 / 编辑模型 ═══ -->
      <template v-else-if="view.kind === 'modelForm'">
        <ModelForm
          :initial="view.modelIndex === null ? null : providers[view.providerIndex]?.models[view.modelIndex] ?? null"
          @save="saveModel"
          @cancel="backToProvider(view.providerIndex)"
        />
      </template>

      <!-- ═══ 默认模型选择器（手机端原生单选列表） ═══ -->
      <template v-else-if="view.kind === 'slotPicker'">
        <SettingsSection :title="view.label">
          <div class="mx-panel-block">
            <button
              type="button"
              class="mx-picker-row"
              :class="{ 'is-selected': slotValue(config.default_models?.[view.slotKey] ?? null) === '' }"
              data-test="slot-option-empty"
              @click="pickSlotModel(view.slotKey, '')"
            >
              <span class="mx-picker-row__text">{{ t('common.notConfigured') }}</span>
              <span v-if="slotValue(config.default_models?.[view.slotKey] ?? null) === ''" class="mx-picker-row__check" aria-hidden="true">✓</span>
            </button>

            <button
              v-if="slotIsOrphan(config.default_models?.[view.slotKey] ?? null)"
              type="button"
              class="mx-picker-row is-selected"
              @click="backToRoot()"
            >
              <span class="mx-picker-row__text">
                {{ config.default_models?.[view.slotKey] }} · {{ t('settings.models.disabled') }}
              </span>
              <span class="mx-picker-row__check" aria-hidden="true">✓</span>
            </button>
          </div>
        </SettingsSection>

        <SettingsSection
          v-for="provider in selectableProviders"
          :key="provider.name"
          :title="provider.name"
        >
          <div class="mx-panel-block">
            <button
              v-for="model in provider.models"
              :key="`${provider.name}-${model.name}`"
              type="button"
              class="mx-picker-row"
              :class="{ 'is-selected': slotValue(config.default_models?.[view.slotKey] ?? null) === `${model.name}@${provider.name}` }"
              :data-test="`slot-option-${model.name}@${provider.name}`"
              @click="pickSlotModel(view.slotKey, `${model.name}@${provider.name}`)"
            >
              <span class="mx-picker-row__text">
                <span class="mx-picker-row__title">{{ model.name }}</span>
                <span class="mx-picker-row__sub">{{ model.protocol || 'openai' }} · {{ (model.input && model.input.length ? model.input : ['text']).join(' / ') }}</span>
              </span>
              <span
                v-if="slotValue(config.default_models?.[view.slotKey] ?? null) === `${model.name}@${provider.name}`"
                class="mx-picker-row__check"
                aria-hidden="true"
              >✓</span>
            </button>
          </div>
        </SettingsSection>
      </template>

      <!-- ═══ 上下文配置二级页 ═══ -->
      <template v-else-if="view.kind === 'context'">
        <SettingsSection :title="t('settings.models.contextConfigTitle')">
          <div class="mx-panel-block">
            <label v-for="field in contextFields" :key="field.key" class="mx-field">
              <span class="mx-field__label">{{ field.label }}</span>
              <input
                class="mx-input"
                type="number"
                inputmode="decimal"
                :data-test="`context-${field.key}`"
                :value="config.context_config?.[field.key] ?? ''"
                @change="setContextNumber(field.key, ($event.target as HTMLInputElement).value)"
              />
            </label>
            <div class="mx-panel-actions">
              <button type="button" class="mx-btn" :disabled="!frontendConfig" @click="resetContextToDefaults()">
                {{ t('settings.models.contextReset') }}
              </button>
            </div>
          </div>
        </SettingsSection>
      </template>

      <!-- ═══ 服务商可用性测试专门子菜单 ═══ -->
      <template v-else-if="view.kind === 'providerTest'">
        <template v-if="providers[view.index]">
          <SettingsSection :title="`${providers[view.index].name} · ${t('settings.models.testBtn')}`">
            <div class="mx-panel-block">
              <div v-if="!providers[view.index].models.length" class="mx-empty">
                {{ t('settings.models.table.emptyModels') }}
              </div>
              <template v-else>
                <button
                  v-for="(model, mIndex) in providers[view.index].models"
                  :key="mIndex"
                  type="button"
                  class="mx-picker-row"
                  :class="{ 'is-selected': testModelIndex === mIndex }"
                  :data-test="`test-model-option-${mIndex}`"
                  @click="testModelIndex = mIndex; testResult = null"
                >
                  <span class="mx-picker-row__text">
                    <span class="mx-picker-row__title">{{ model.name }}</span>
                    <span class="mx-picker-row__sub">{{ model.protocol || 'openai' }} · {{ (model.input && model.input.length ? model.input : ['text']).join(' / ') }}</span>
                  </span>
                  <span v-if="testModelIndex === mIndex" class="mx-picker-row__check" aria-hidden="true">✓</span>
                </button>
              </template>
            </div>
          </SettingsSection>

          <SettingsSection v-if="providers[view.index].models.length" :title="t('settings.models.testBtn')">
            <div class="mx-panel-block">
              <div class="mx-panel-actions">
                <button type="button" class="mx-btn mx-btn--primary" data-test="run-test-btn" :disabled="testRunning" @click="runTest()">
                  {{ testRunning ? t('settings.models.testing') : t('settings.models.testBtn') }}
                </button>
              </div>
              <div v-if="testResult" class="mx-panel-line mx-panel-line--stack">
                <span :class="testResult.status === 'ok' ? 'mx-test-ok' : 'mx-inline-error'">
                  {{ testResult.status === 'ok' ? t('settings.models.testOk') : t('settings.models.testFailed') }}
                  — {{ testResult.message }}
                </span>
                <p v-if="testResult.detail" class="mx-panel-line__note">{{ testResult.detail }}</p>
              </div>
            </div>
          </SettingsSection>
        </template>
      </template>

      <!-- ═══ 服务商类型选择专门子菜单 ═══ -->
      <template v-else-if="view.kind === 'providerTypePicker'">
        <template v-if="providers[view.index]">
          <SettingsSection :title="t('settings.models.typeLabel')">
            <div class="mx-panel-block">
              <button
                v-for="opt in providerTypeOptions"
                :key="opt.value"
                type="button"
                class="mx-picker-row"
                :class="{ 'is-selected': providers[view.index].type === opt.value }"
                :data-test="`provider-type-option-${opt.value}`"
                @click="pickProviderType(view.index, opt.value)"
              >
                <span class="mx-picker-row__text">
                  <span class="mx-picker-row__title">{{ opt.label }}</span>
                </span>
                <span
                  v-if="providers[view.index].type === opt.value"
                  class="mx-picker-row__check"
                  aria-hidden="true"
                >✓</span>
              </button>
            </div>
          </SettingsSection>
        </template>
      </template>

      <!-- ═══ 服务商详情：开关与基础配置 + 模型列表 + 测试入口 + 底部独立删除区 ═══ -->
      <template v-else-if="view.kind === 'provider'">
        <template v-if="providers[view.index]">
          <SettingsSection :title="providers[view.index].name">
            <div class="mx-panel-block">
              <div class="mx-panel-line">
                <div class="mx-panel-line__text">
                  <span class="mx-panel-line__label">{{ t('settings.models.enabled') }}</span>
                </div>
                <SettingsToggle
                  :model-value="providers[view.index].enable"
                  :label="t('settings.models.enabled')"
                  :data-test="`provider-enable-${view.index}`"
                  @update:model-value="toggleProviderEnable(view.index, $event)"
                />
              </div>

              <button
                type="button"
                class="mx-menu-row"
                :data-test="`provider-type-${view.index}`"
                @click="openProviderTypePicker(view.index)"
              >
                <span class="mx-menu-row__label">{{ t('settings.models.typeLabel') }}</span>
                <span class="mx-menu-row__right">
                  <span class="mx-menu-row__value">{{ providerTypeLabel(providers[view.index].type) }}</span>
                  <span class="mx-menu-row__chevron" aria-hidden="true">›</span>
                </span>
              </button>

              <button
                type="button"
                class="mx-menu-row"
                :data-test="`provider-edit-${view.index}`"
                @click="openProviderForm(view.index)"
              >
                <span class="mx-menu-row__label">{{ t('common.edit') }}</span>
                <span class="mx-menu-row__right">
                  <span class="mx-menu-row__value">{{ defineMaskedKey(providers[view.index].api_key) }}</span>
                  <span class="mx-menu-row__chevron" aria-hidden="true">›</span>
                </span>
              </button>
            </div>
          </SettingsSection>

          <SettingsSection :title="t('settings.models.table.modelCount')">
            <div v-if="!providers[view.index].models.length" class="mx-empty">
              {{ t('settings.models.table.emptyModels') }}
            </div>
            <div
              v-for="(model, mIndex) in providers[view.index].models"
              :key="mIndex"
              class="mx-panel-block"
            >
              <div class="mx-panel-line">
                <div class="mx-panel-line__text">
                  <span class="mx-panel-line__label">{{ model.name }}</span>
                  <span class="mx-panel-line__note">
                    {{ model.protocol || 'openai' }} ·
                    {{ (model.input && model.input.length ? model.input : ['text']).join(' / ') }}
                  </span>
                </div>
                <div class="mx-row-btns">
                  <button type="button" class="mx-btn mx-btn--compact" :data-test="`model-edit-${mIndex}`" @click="openModelForm(view.index, mIndex)">
                    {{ t('common.edit') }}
                  </button>
                  <template v-if="pendingDelete && pendingDelete.kind === 'model' && pendingDelete.providerIndex === view.index && pendingDelete.modelIndex === mIndex">
                    <button type="button" class="mx-btn mx-btn--compact mx-btn--danger" @click="confirmDelete()">
                      {{ t('common.confirm') }}
                    </button>
                    <button type="button" class="mx-btn mx-btn--compact" @click="cancelDelete()">{{ t('common.cancel') }}</button>
                  </template>
                  <button v-else type="button" class="mx-btn mx-btn--compact mx-btn--danger" @click="askDeleteModel(view.index, mIndex)">
                    {{ t('common.delete') }}
                  </button>
                </div>
              </div>
            </div>
            <button type="button" class="mx-text-action-row" data-test="add-model" @click="openModelForm(view.index, null)">
              {{ t('settings.models.newModelTitle') }}
            </button>
          </SettingsSection>

          <SettingsSection :title="t('settings.models.testBtn')">
            <div class="mx-panel-block">
              <button
                type="button"
                class="mx-menu-row"
                data-test="open-provider-test"
                @click="openProviderTest(view.index)"
              >
                <span class="mx-menu-row__label">{{ t('settings.models.testBtn') }}</span>
                <span class="mx-menu-row__right">
                  <span class="mx-menu-row__value">
                    {{ providers[view.index].models.length ? `${providers[view.index].models.length}` : t('settings.models.table.emptyModels') }}
                  </span>
                  <span class="mx-menu-row__chevron" aria-hidden="true">›</span>
                </span>
              </button>
            </div>
          </SettingsSection>

          <!-- 危险操作：独立放在页面最底部 -->
          <SettingsSection>
            <div class="mx-panel-block">
              <template v-if="pendingDelete && pendingDelete.kind === 'provider' && pendingDelete.providerIndex === view.index">
                <p class="mx-panel-note">{{ t('settings.models.deleteConfirmMsg', { name: providers[view.index].name }) }}</p>
                <div class="mx-inline-actions">
                  <button type="button" class="mx-btn" @click="cancelDelete()">{{ t('common.cancel') }}</button>
                  <button type="button" class="mx-btn mx-btn--danger" data-test="provider-del-confirm" @click="confirmDelete()">
                    {{ t('common.confirm') }}
                  </button>
                </div>
              </template>
              <button
                v-else
                type="button"
                class="mx-danger-row"
                :data-test="`provider-del-${view.index}`"
                @click="askDeleteProvider(view.index)"
              >
                {{ t('common.delete') }}
              </button>
            </div>
          </SettingsSection>
        </template>
        <p v-else class="mx-empty">{{ t('settings.models.table.emptyProviders') }}</p>
      </template>

      <!-- ═══ 根视图：手机端原生分组菜单 ═══ -->
      <template v-else>
        <!-- 默认模型槽位（菜单行 → 点进选择器） -->
        <SettingsSection :title="t('settings.models.defaultModelsTitle')">
          <div class="mx-panel-block">
            <button
              v-for="slot in MODEL_SLOTS"
              :key="slot.key"
              type="button"
              class="mx-menu-row"
              :data-test="`slot-${slot.key}`"
              @click="openSlotPicker(slot.key, slot.label)"
            >
              <span class="mx-menu-row__label">{{ slot.label }}</span>
              <span class="mx-menu-row__right">
                <span class="mx-menu-row__value">
                  {{ slotDisplayText(config.default_models?.[slot.key] ?? null) }}
                  <span v-if="slotIsOrphan(config.default_models?.[slot.key] ?? null)" class="mx-orphan-tag">
                    · {{ t('settings.models.disabled') }}
                  </span>
                </span>
                <span class="mx-menu-row__chevron" aria-hidden="true">›</span>
              </span>
            </button>
          </div>
        </SettingsSection>

        <!-- 服务商列表（整行可点击进入详情） -->
        <SettingsSection :title="t('settings.models.providersTitle')">
          <div class="mx-panel-block">
            <div v-if="!providers.length" class="mx-empty">{{ t('settings.models.table.emptyProviders') }}</div>
            <button
              v-for="(provider, pIndex) in providers"
              :key="pIndex"
              type="button"
              class="mx-menu-row"
              :data-test="`provider-open-${pIndex}`"
              @click="openProvider(pIndex)"
            >
              <span class="mx-menu-row__main">
                <span class="mx-menu-row__label">{{ provider.name }}</span>
                <span class="mx-menu-row__sub">
                  {{ provider.type }} · {{ t('settings.models.table.modelCount') }} {{ provider.models.length }}
                </span>
              </span>
              <span class="mx-menu-row__right">
                <span class="mx-menu-row__badge" :class="{ 'is-enabled': provider.enable }">
                  {{ provider.enable ? t('settings.models.enabled') : t('settings.models.disabled') }}
                </span>
                <span class="mx-menu-row__chevron" aria-hidden="true">›</span>
              </span>
            </button>
            <button type="button" class="mx-text-action-row" data-test="add-provider" @click="openProviderForm(null)">
              {{ t('settings.models.addProvider') }}
            </button>
          </div>
        </SettingsSection>

        <!-- 上下文配置入口（收进二级菜单） -->
        <SettingsSection :title="t('settings.models.contextConfigTitle')">
          <div class="mx-panel-block">
            <button type="button" class="mx-menu-row" data-test="open-context" @click="openContext()">
              <span class="mx-menu-row__label">{{ t('settings.models.contextConfigTitle') }}</span>
              <span class="mx-menu-row__right">
                <span class="mx-menu-row__value">{{ config.context_config?.context_window_tokens ?? '-' }}</span>
                <span class="mx-menu-row__chevron" aria-hidden="true">›</span>
              </span>
            </button>
          </div>
        </SettingsSection>
      </template>

      <!-- 保存条：整份配置提交，二次确认内联。**所有视图都挂**：
           在 provider/model 的表单里改完也要能存，不能逼用户先退回首页。 -->
      <SettingsSection v-if="isDirty" :title="t('settings.models.unsavedTitle')">
        <div class="mx-panel-block">
          <p class="mx-panel-note">{{ t('settings.models.unsavedHint') }}</p>
          <div class="mx-inline-actions">
            <button type="button" class="mx-btn" data-test="discard-button" :disabled="isSaving" @click="discardChanges()">
              {{ t('settings.models.discard') }}
            </button>
            <template v-if="!saveConfirming">
              <button type="button" class="mx-btn mx-btn--primary" data-test="save-button" :disabled="isSaving" @click="saveConfirming = true">
                {{ t('common.save') }}
              </button>
            </template>
            <template v-else>
              <button type="button" class="mx-btn mx-btn--primary" data-test="save-confirm" :disabled="isSaving" @click="confirmSave()">
                {{ isSaving ? t('settings.models.saving') : t('common.confirm') }}
              </button>
              <button type="button" class="mx-btn" @click="saveConfirming = false">{{ t('common.cancel') }}</button>
            </template>
          </div>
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

.mx-test-ok {
  color: var(--text-primary);
  font-size: 0.86rem;
}

.mx-menu-row,
.mx-picker-row {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  min-height: 50px;
  padding: 12px 14px;
  border: 0;
  border-top: 1px solid var(--border-subtle);
  background: transparent;
  color: var(--text-primary);
  font-family: inherit;
  text-align: left;
  cursor: pointer;
  -webkit-tap-highlight-color: transparent;
}

.mx-menu-row:first-child,
.mx-picker-row:first-child {
  border-top: 0;
}

.mx-menu-row:active,
.mx-picker-row:active {
  background: var(--surface-panel-muted);
}

.mx-menu-row__main,
.mx-picker-row__text {
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.mx-menu-row__label,
.mx-picker-row__title {
  color: var(--text-primary);
  font-size: 0.94rem;
  font-weight: 500;
}

.mx-menu-row__sub,
.mx-picker-row__sub {
  color: var(--text-tertiary);
  font-size: 0.78rem;
}

.mx-menu-row__right {
  flex: 0 1 auto;
  min-width: 0;
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.mx-menu-row__value {
  max-width: 190px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--text-secondary);
  font-size: 0.84rem;
}

.mx-orphan-tag {
  color: var(--state-warning);
  font-weight: 500;
}

.mx-menu-row__badge {
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--surface-panel-muted);
  color: var(--text-tertiary);
  font-size: 0.74rem;
  white-space: nowrap;
}

.mx-menu-row__badge.is-enabled {
  background: color-mix(in srgb, var(--state-success) 18%, var(--surface-panel));
  color: var(--state-success);
}

.mx-menu-row__chevron {
  flex: 0 0 auto;
  color: var(--text-tertiary);
  font-size: 1.2rem;
  line-height: 1;
}

.mx-picker-row.is-selected {
  background: color-mix(in srgb, var(--interactive-selected) 35%, transparent);
}

.mx-picker-row__check {
  flex: 0 0 auto;
  color: var(--state-info);
  font-size: 1rem;
  font-weight: 700;
}

.mx-row-btns {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.mx-danger-row {
  width: 100%;
  min-height: 48px;
  padding: 12px 14px;
  border: 0;
  background: transparent;
  color: var(--state-danger);
  font-family: inherit;
  font-size: 0.94rem;
  font-weight: 600;
  text-align: center;
  cursor: pointer;
  -webkit-tap-highlight-color: transparent;
}

.mx-danger-row:active {
  background: color-mix(in srgb, var(--state-danger) 12%, transparent);
}

.mx-text-action-row {
  width: 100%;
  min-height: 48px;
  padding: 12px 14px;
  border: 0;
  border-top: 1px solid var(--border-subtle);
  background: transparent;
  color: var(--state-info);
  font-family: inherit;
  font-size: 0.94rem;
  font-weight: 500;
  text-align: center;
  cursor: pointer;
  -webkit-tap-highlight-color: transparent;
}

.mx-text-action-row:first-child {
  border-top: 0;
}

.mx-text-action-row:active {
  background: var(--surface-panel-muted);
}
</style>
