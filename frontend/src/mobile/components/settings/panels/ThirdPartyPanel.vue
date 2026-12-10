<script setup lang="ts">
/**
 * 设置面板 ·「三方服务」(#512，对齐 PC `ThirdPartyServicesSection.vue` 899 行)。
 *
 * PC 是「列表页 + 详情页」两级（由外层 breadcrumb 状态驱动 `detailService`），手机端改成
 * 面板内的 `view` 状态机：`list` ⇄ `detail`。字段与动作逐个对齐：
 *
 * - 列表：默认搜索服务下拉 + 两个服务行（名称 / 说明 / 「联网搜索」能力标签 / 启用开关 / 配置）
 * - 详情：启用开关、能力标签、API Key（显隐）、测试能力（Query + 结果）、重置修改、保存配置
 *
 * ## 三处容易做错、必须照 PC 抄的行为
 * 1. **列表页与详情页的启用开关都是「确认后立即保存」**，不是「改本地等保存按钮」。
 *    只有 API Key 的编辑和默认服务下拉是 dirty 等保存。
 * 2. 开启服务前若无 API Key，PC 是「报错 + 顺带把用户送到详情页」，不静默失败。
 * 3. 保存提交的是**整份** `third_party_services`（默认服务 + 两个服务的 enabled/api_key），
 *    不是只提交当前详情页那一个服务。
 *
 * 形态差异（393px 导致）：确认对话框 → 内联二次确认；测试弹窗 → 详情页内的内联测试区。
 */
import { computed, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import {
  getThirdPartyServicesConfig,
  saveThirdPartyServicesConfig,
  testDeepSeekSearchService,
  testXiaomiMimoSearchService,
} from '../../../../api';
import type {
  ThirdPartySearchResult,
  ThirdPartySearchService,
  ThirdPartyServicesConfigPayload,
} from '../../../../types';
import SettingsSection from '../SettingsSection.vue';
import SettingsToggle from '../SettingsToggle.vue';

const emit = defineEmits<{
  notify: [message: string, tone?: 'error'];
  subpageTitle: [title: string];
}>();

const { t } = useI18n();

type ServiceForm = { enabled: boolean; api_key: string };

const SERVICE_NAMES: ThirdPartySearchService[] = ['deepseek', 'xiaomi_mimo'];

const isLoading = ref(false);
const isSaving = ref(false);
const loadError = ref('');
const snapshot = ref('');

const defaultSearchService = ref<ThirdPartySearchService>('deepseek');
const serviceForms = ref<Record<ThirdPartySearchService, ServiceForm>>({
  deepseek: { enabled: false, api_key: '' },
  xiaomi_mimo: { enabled: false, api_key: '' },
});

const view = ref<{ kind: 'list' } | { kind: 'defaultPicker' } | { kind: 'detail'; service: ThirdPartySearchService }>({ kind: 'list' });
const showApiKey = ref(false);

const currentSubpageTitle = computed(() => {
  if (view.value.kind === 'defaultPicker') {
    return t('settings.thirdParty.defaultSearchService');
  }
  if (view.value.kind === 'detail') {
    return serviceLabel(view.value.service);
  }
  return '';
});

watch(currentSubpageTitle, (title) => {
  emit('subpageTitle', title);
}, { immediate: true });

function handleBack(): boolean {
  if (view.value.kind === 'list') {
    return false;
  }
  backToList();
  return true;
}

defineExpose({ handleBack });

/** 启用开关的内联二次确认（同一时刻只有一个）。 */
const pendingToggle = ref<{ service: ThirdPartySearchService; next: boolean } | null>(null);
const saveConfirming = ref(false);

const testQuery = ref('');
const isTesting = ref(false);
const testResult = ref<ThirdPartySearchResult | null>(null);

function serviceLabel(service: ThirdPartySearchService): string {
  return service === 'deepseek' ? t('settings.thirdParty.deepseekTitle') : t('settings.thirdParty.mimoTitle');
}

function serviceSubtitle(service: ThirdPartySearchService): string {
  return service === 'deepseek' ? t('settings.thirdParty.deepseekSubtitle') : t('settings.thirdParty.mimoSubtitle');
}

function apiKeyPlaceholder(service: ThirdPartySearchService): string {
  return service === 'deepseek'
    ? t('settings.thirdParty.deepseekApiKeyPlaceholder')
    : t('settings.thirdParty.mimoApiKeyPlaceholder');
}

function toPayload(): ThirdPartyServicesConfigPayload {
  return {
    third_party_services: {
      default_service: { search: defaultSearchService.value },
      deepseek: { ...serviceForms.value.deepseek },
      xiaomi_mimo: { ...serviceForms.value.xiaomi_mimo },
    },
  };
}

const isDirty = computed(() => JSON.stringify(toPayload()) !== snapshot.value);

function reasonOf(error: unknown): string {
  return error instanceof Error && error.message ? error.message : String(error);
}

async function load(): Promise<void> {
  isLoading.value = true;
  loadError.value = '';
  try {
    const config = await getThirdPartyServicesConfig();
    const services = config.third_party_services;
    defaultSearchService.value = services.default_service.search;
    serviceForms.value = {
      deepseek: { enabled: Boolean(services.deepseek.enabled), api_key: services.deepseek.api_key || '' },
      xiaomi_mimo: { enabled: Boolean(services.xiaomi_mimo.enabled), api_key: services.xiaomi_mimo.api_key || '' },
    };
    snapshot.value = JSON.stringify(toPayload());
  } catch (error) {
    console.error('[mobile][settings] load third party services failed', error);
    loadError.value = t('settings.thirdParty.loadFailed');
  } finally {
    isLoading.value = false;
  }
}

function resetChanges(): void {
  if (!snapshot.value) {
    return;
  }
  const snapshotPayload = JSON.parse(snapshot.value) as ThirdPartyServicesConfigPayload;
  const services = snapshotPayload.third_party_services;
  defaultSearchService.value = services.default_service.search;
  serviceForms.value = {
    deepseek: { ...services.deepseek },
    xiaomi_mimo: { ...services.xiaomi_mimo },
  };
}

async function saveConfig(): Promise<void> {
  if (isSaving.value) {
    return;
  }
  isSaving.value = true;
  try {
    await saveThirdPartyServicesConfig(toPayload());
    snapshot.value = JSON.stringify(toPayload());
    emit('notify', t('settings.thirdParty.saveSuccess'));
  } catch (error) {
    console.error('[mobile][settings] save third party services failed', error);
    emit('notify', t('settings.feedback.actionFailed', { reason: reasonOf(error) }), 'error');
  } finally {
    isSaving.value = false;
  }
}

function confirmSave(): void {
  saveConfirming.value = false;
  void saveConfig();
}

function openService(service: ThirdPartySearchService): void {
  view.value = { kind: 'detail', service };
  showApiKey.value = false;
  testResult.value = null;
  testQuery.value = defaultTestQuery();
}

function backToList(): void {
  view.value = { kind: 'list' };
  pendingToggle.value = null;
  testResult.value = null;
}

/** PC 的默认 Query 是「今天 YYYY-MM-DD 天气怎么样」，照抄。 */
function defaultTestQuery(): string {
  const now = new Date();
  const dateStr = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`;
  return `今天 ${dateStr} 天气怎么样`;
}

/**
 * 启用开关：先看有没有 API Key（没有就报错并把用户送到详情页 —— PC 同），
 * 再弹二次确认，确认后**立即保存**（不是等保存按钮）。
 */
function requestToggle(service: ThirdPartySearchService, next: boolean): void {
  if (next && !serviceForms.value[service].api_key) {
    emit('notify', t('settings.thirdParty.apiKeyRequired'), 'error');
    if (view.value.kind !== 'detail' || view.value.service !== service) {
      openService(service);
    }
    return;
  }
  pendingToggle.value = { service, next };
}

async function confirmToggle(): Promise<void> {
  const pending = pendingToggle.value;
  pendingToggle.value = null;
  if (!pending) {
    return;
  }
  serviceForms.value[pending.service].enabled = pending.next;
  await saveConfig();
}

async function runTest(): Promise<void> {
  if (view.value.kind !== 'detail') {
    return;
  }
  const query = testQuery.value.trim();
  if (!query || isTesting.value) {
    return;
  }
  const service = view.value.service;
  const form = serviceForms.value[service];
  isTesting.value = true;
  testResult.value = null;
  try {
    const payload = { enabled: form.enabled, api_key: form.api_key, query };
    testResult.value = service === 'deepseek'
      ? await testDeepSeekSearchService(payload)
      : await testXiaomiMimoSearchService(payload);
  } catch (error) {
    console.error('[mobile][settings] test third party service failed', error);
    testResult.value = { success: false, service, error_message: reasonOf(error) };
  } finally {
    isTesting.value = false;
  }
}

/** 手机端浏览器里新标签页打开来源链接（与 AdvancedPanel 一致）。 */
function openSource(url: string): void {
  if (!url) {
    return;
  }
  window.open(url, '_blank', 'noopener,noreferrer');
}

onMounted(() => {
  void load();
});
</script>

<template>
  <div class="mx-stack">
    <p v-if="isLoading" class="mx-skeleton">{{ t('settings.thirdParty.loading') }}</p>

    <template v-else-if="loadError">
      <p class="mx-inline-error">{{ loadError }}</p>
      <button type="button" class="mx-cell-action mx-cell-action--primary" @click="load">{{ t('settings.feedback.retry') }}</button>
    </template>

    <!-- ═══ 服务详情 ═══ -->
    <template v-else-if="view.kind === 'detail'">
      <SettingsSection :title="serviceLabel(view.service)">
        <div class="mx-panel-block">
          <p class="mx-panel-note">{{ serviceSubtitle(view.service) }}</p>

          <div class="mx-panel-line">
            <div class="mx-panel-line__text">
              <span class="mx-panel-line__label">{{ t('settings.thirdParty.enableService') }}</span>
            </div>
            <SettingsToggle
              :model-value="serviceForms[view.service].enabled"
              :label="t('settings.thirdParty.enableService')"
              :disabled="isSaving"
              data-test="detail-enable-toggle"
              @update:model-value="requestToggle(view.service, $event)"
            />
          </div>
          <div v-if="pendingToggle && pendingToggle.service === view.service" class="mx-confirm">
            <button type="button" class="mx-cell-action mx-cell-action--primary" data-test="toggle-confirm" :disabled="isSaving" @click="confirmToggle()">
              {{ pendingToggle.next ? t('settings.thirdParty.enableConfirmMessage') : t('settings.thirdParty.disableConfirmMessage') }}
            </button>
            <button type="button" class="mx-cell-action" @click="pendingToggle = null">{{ t('common.cancel') }}</button>
          </div>

          <div class="mx-chip-row">
            <span class="mx-chip">{{ t('settings.thirdParty.searchCapability') }}</span>
            <span v-if="view.service === 'xiaomi_mimo'" class="mx-chip">mimo-v2.5</span>
          </div>
        </div>
      </SettingsSection>

      <SettingsSection :title="t('settings.thirdParty.serviceConfigTitle')">
        <div class="mx-panel-block">
          <label class="mx-kv-row">
            <span class="mx-kv-row__label">{{ t('settings.thirdParty.apiKey') }}</span>
            <input
              v-model="serviceForms[view.service].api_key"
              class="mx-kv-row__input"
              data-test="api-key-input"
              :type="showApiKey ? 'text' : 'password'"
              autocomplete="off"
              :placeholder="apiKeyPlaceholder(view.service)"
            />
            <button
              type="button"
              class="mx-eye-btn"
              :aria-label="showApiKey ? t('settings.thirdParty.hideKey') : t('settings.thirdParty.showKey')"
              :title="showApiKey ? t('settings.thirdParty.hideKey') : t('settings.thirdParty.showKey')"
              @click="showApiKey = !showApiKey"
            >
              <svg v-if="showApiKey" viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
                <path d="M2 12s3.8-6.5 10-6.5S22 12 22 12s-3.8 6.5-10 6.5S2 12 2 12Z" fill="none" stroke="currentColor" stroke-width="1.7" />
                <circle cx="12" cy="12" r="3" fill="none" stroke="currentColor" stroke-width="1.7" />
              </svg>
              <svg v-else viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
                <path d="M3 3l18 18" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" />
                <path d="M10.6 5.6A10.7 10.7 0 0 1 12 5.5c6.2 0 10 6.5 10 6.5a17.6 17.6 0 0 1-3.3 4.1M6.6 6.7C3.8 8.7 2 12 2 12s3.8 6.5 10 6.5c1.7 0 3.3-.4 4.7-1" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" />
              </svg>
            </button>
          </label>
        </div>
      </SettingsSection>

      <!-- 测试能力（PC 的 ModelTestDialog 同款入口，这里内联） -->
      <SettingsSection :title="t('settings.thirdParty.testDialogTitle')">
        <div class="mx-panel-block">
          <label class="mx-kv-row">
            <span class="mx-kv-row__label">{{ t('settings.thirdParty.testQuery') }}</span>
            <input
              v-model="testQuery"
              class="mx-kv-row__input"
              data-test="test-query"
              :placeholder="t('settings.thirdParty.testQueryPlaceholder')"
            />
          </label>
          <button type="button" class="mx-cell-action mx-cell-action--primary" data-test="test-run" :disabled="isTesting" @click="runTest()">
            {{ isTesting ? t('settings.thirdParty.testing') : t('settings.thirdParty.testButton') }}
          </button>

          <div v-if="testResult" class="mx-panel-line mx-panel-line--stack" data-test="test-result">
            <span :class="testResult.success ? 'mx-test-ok' : 'mx-inline-error'">
              {{ testResult.success ? t('settings.thirdParty.testSuccess') : t('settings.thirdParty.testFailed') }}
              <template v-if="testResult.duration_ms"> · {{ testResult.duration_ms }} ms</template>
            </span>
            <pre v-if="testResult.content" class="mx-pre">{{ testResult.content }}</pre>
            <ul v-if="testResult.success && testResult.sources?.length" class="mx-source-list">
              <li v-for="(source, index) in testResult.sources" :key="`${source.url}-${index}`">
                <a :href="source.url" target="_blank" rel="noreferrer" @click.prevent="openSource(source.url)">
                  {{ source.title || source.url }}
                </a>
              </li>
            </ul>
            <p v-if="!testResult.success && testResult.error_message" class="mx-inline-error">
              {{ testResult.error_message }}
            </p>
          </div>
        </div>
      </SettingsSection>

      <SettingsSection v-if="isDirty">
        <div class="mx-panel-block">
          <template v-if="!saveConfirming">
            <button type="button" class="mx-cell-action mx-cell-action--primary" data-test="save-button" :disabled="isSaving" @click="saveConfirming = true">
              {{ isSaving ? t('settings.thirdParty.saving') : t('settings.thirdParty.saveButton') }}
            </button>
          </template>
          <template v-else>
            <p class="mx-panel-note">{{ t('settings.thirdParty.saveConfirmMessage') }}</p>
            <button type="button" class="mx-cell-action mx-cell-action--primary" data-test="save-confirm" :disabled="isSaving" @click="confirmSave()">
              {{ t('common.confirm') }}
            </button>
            <button type="button" class="mx-cell-action" @click="saveConfirming = false">{{ t('common.cancel') }}</button>
          </template>
          <button type="button" class="mx-cell-action" data-test="reset-changes" :disabled="isSaving" @click="resetChanges()">
            {{ t('settings.thirdParty.resetChanges') }}
          </button>
        </div>
      </SettingsSection>
    </template>

    <!-- ═══ 默认搜索服务单选子菜单 ═══ -->
    <template v-else-if="view.kind === 'defaultPicker'">
      <SettingsSection :title="t('settings.thirdParty.defaultSearchService')">
        <div class="mx-panel-block" role="radiogroup">
          <button
            v-for="service in SERVICE_NAMES"
            :key="service"
            type="button"
            class="mx-menu-row"
            role="radio"
            :aria-checked="defaultSearchService === service"
            :data-test="`default-service-option-${service}`"
            @click="defaultSearchService = service; view = { kind: 'list' }"
          >
            <span class="mx-menu-row__label">{{ serviceLabel(service) }}</span>
            <span v-if="defaultSearchService === service" class="mx-picker-check" aria-hidden="true">✓</span>
          </button>
        </div>
      </SettingsSection>
    </template>

    <!-- ═══ 服务列表 ═══ -->
    <template v-else>
      <SettingsSection :hint="t('settings.thirdParty.listSubtitle')">
        <div class="mx-panel-block">
          <button
            type="button"
            class="mx-menu-row"
            data-test="default-service"
            @click="view = { kind: 'defaultPicker' }"
          >
            <span class="mx-menu-row__label">{{ t('settings.thirdParty.defaultSearchService') }}</span>
            <span class="mx-menu-row__right">
              <span class="mx-menu-row__value">{{ serviceLabel(defaultSearchService) }}</span>
              <span class="mx-menu-row__chevron" aria-hidden="true">›</span>
            </span>
          </button>
        </div>
      </SettingsSection>

      <SettingsSection :title="t('settings.thirdParty.servicesTitle')">
        <div class="mx-panel-block">
          <button
            v-for="service in SERVICE_NAMES"
            :key="service"
            type="button"
            class="mx-menu-row"
            :data-test="`configure-${service}`"
            @click="openService(service)"
          >
            <span class="mx-menu-row__main">
              <span class="mx-menu-row__label">{{ serviceLabel(service) }}</span>
              <span class="mx-menu-row__sub">{{ serviceSubtitle(service) }}</span>
            </span>
            <span class="mx-menu-row__right">
              <span class="mx-menu-row__value">
                {{ serviceForms[service].enabled ? t('settings.thirdParty.enabled') : t('settings.thirdParty.disabled') }}
              </span>
              <span class="mx-menu-row__chevron" aria-hidden="true">›</span>
            </span>
          </button>
        </div>
      </SettingsSection>

      <SettingsSection v-if="isDirty">
        <div class="mx-panel-block">
          <template v-if="!saveConfirming">
            <button type="button" class="mx-cell-action mx-cell-action--primary" data-test="save-button" :disabled="isSaving" @click="saveConfirming = true">
              {{ isSaving ? t('settings.thirdParty.saving') : t('settings.thirdParty.saveButton') }}
            </button>
          </template>
          <template v-else>
            <p class="mx-panel-note">{{ t('settings.thirdParty.saveConfirmMessage') }}</p>
            <button type="button" class="mx-cell-action mx-cell-action--primary" data-test="save-confirm" :disabled="isSaving" @click="confirmSave()">
              {{ t('common.confirm') }}
            </button>
            <button type="button" class="mx-cell-action" @click="saveConfirming = false">{{ t('common.cancel') }}</button>
          </template>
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

.mx-secret {
  display: flex;
  gap: 8px;
  align-items: center;
}

.mx-secret .mx-input {
  flex: 1 1 auto;
  min-width: 0;
}

.mx-picker-check {
  color: var(--state-info);
  font-size: 1rem;
  font-weight: 700;
}

.mx-kv-row {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  min-height: 48px;
  padding: 12px 14px;
  border: 0;
  border-top: 1px solid var(--border-subtle);
  background: transparent;
  color: var(--text-primary);
  font-family: inherit;
  font-size: 0.94rem;
  box-sizing: border-box;
}

.mx-kv-row:first-child {
  border-top: 0;
}

.mx-kv-row__label {
  flex: 0 0 auto;
  color: var(--text-primary);
  font-size: 0.94rem;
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

.mx-eye-btn {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  padding: 0;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: var(--text-tertiary);
  cursor: pointer;
  -webkit-tap-highlight-color: transparent;
}

.mx-eye-btn:active {
  background: var(--surface-panel-muted);
  color: var(--text-primary);
}

.mx-pre {
  margin: 0;
  padding: 10px 12px;
  border-radius: 10px;
  background: var(--surface-panel-muted);
  font-size: 0.78rem;
  white-space: pre-wrap;
  word-break: break-word;
  max-height: 220px;
  overflow: auto;
}

.mx-source-list {
  margin: 0;
  padding-left: 18px;
  font-size: 0.8rem;
}

.mx-source-list a {
  color: inherit;
  text-decoration: underline;
}
</style>
