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
import { computed, onMounted, ref } from 'vue';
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

const emit = defineEmits<{
  notify: [message: string, tone?: 'error'];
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

const view = ref<{ kind: 'list' } | { kind: 'detail'; service: ThirdPartySearchService }>({ kind: 'list' });
const showApiKey = ref(false);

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
      <div class="mx-panel-actions">
        <button type="button" class="mx-btn" @click="load">{{ t('settings.feedback.retry') }}</button>
      </div>
    </template>

    <!-- ═══ 服务详情 ═══ -->
    <template v-else-if="view.kind === 'detail'">
      <SettingsSection :title="serviceLabel(view.service)">
        <div class="mx-panel-block">
          <p class="mx-panel-line__note">{{ serviceSubtitle(view.service) }}</p>

          <div class="mx-panel-line">
            <div class="mx-panel-line__text">
              <span class="mx-panel-line__label">{{ t('settings.thirdParty.enableService') }}</span>
            </div>
            <template v-if="pendingToggle && pendingToggle.service === view.service">
              <div class="mx-panel-actions">
                <button type="button" class="mx-btn mx-btn--primary" data-test="toggle-confirm" :disabled="isSaving" @click="confirmToggle()">
                  {{ pendingToggle.next ? t('settings.thirdParty.enableConfirmMessage') : t('settings.thirdParty.disableConfirmMessage') }}
                </button>
                <button type="button" class="mx-btn" @click="pendingToggle = null">{{ t('common.cancel') }}</button>
              </div>
            </template>
            <button
              v-else
              type="button"
              class="mx-chip"
              :class="{ 'is-on': serviceForms[view.service].enabled }"
              role="switch"
              data-test="detail-enable-toggle"
              :aria-checked="serviceForms[view.service].enabled"
              @click="requestToggle(view.service, !serviceForms[view.service].enabled)"
            >
              {{ serviceForms[view.service].enabled ? t('settings.thirdParty.enabled') : t('settings.thirdParty.disabled') }}
            </button>
          </div>

          <div class="mx-chip-row">
            <span class="mx-chip">{{ t('settings.thirdParty.searchCapability') }}</span>
            <span v-if="view.service === 'xiaomi_mimo'" class="mx-chip">mimo-v2.5</span>
          </div>
        </div>
      </SettingsSection>

      <SettingsSection :title="t('settings.thirdParty.serviceConfigTitle')">
        <div class="mx-panel-block">
          <label class="mx-field">
            <span class="mx-field__label">{{ t('settings.thirdParty.apiKey') }}</span>
            <span class="mx-secret">
              <input
                v-model="serviceForms[view.service].api_key"
                class="mx-input"
                data-test="api-key-input"
                :type="showApiKey ? 'text' : 'password'"
                autocomplete="off"
                :placeholder="apiKeyPlaceholder(view.service)"
              />
              <button type="button" class="mx-btn mx-btn--ghost" @click="showApiKey = !showApiKey">
                {{ showApiKey ? t('settings.thirdParty.hideKey') : t('settings.thirdParty.showKey') }}
              </button>
            </span>
          </label>
        </div>
      </SettingsSection>

      <!-- 测试能力（PC 的 ModelTestDialog 同款入口，这里内联） -->
      <SettingsSection :title="t('settings.thirdParty.testDialogTitle')">
        <div class="mx-panel-block">
          <label class="mx-field">
            <span class="mx-field__label">{{ t('settings.thirdParty.testQuery') }}</span>
            <input
              v-model="testQuery"
              class="mx-input"
              data-test="test-query"
              :placeholder="t('settings.thirdParty.testQueryPlaceholder')"
            />
          </label>
          <div class="mx-panel-actions">
            <button type="button" class="mx-btn" data-test="test-run" :disabled="isTesting" @click="runTest()">
              {{ isTesting ? t('settings.thirdParty.testing') : t('settings.thirdParty.testButton') }}
            </button>
          </div>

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

      <SettingsSection :title="t('settings.thirdParty.listTitle')">
        <div class="mx-panel-block">
          <div class="mx-panel-actions">
            <button type="button" class="mx-btn" @click="backToList()">
              {{ t('settings.thirdParty.backToList') }}
            </button>
            <button v-if="isDirty" type="button" class="mx-btn" data-test="reset-changes" :disabled="isSaving" @click="resetChanges()">
              {{ t('settings.thirdParty.resetChanges') }}
            </button>
            <template v-if="!saveConfirming">
              <button type="button" class="mx-btn mx-btn--primary" data-test="save-button" :disabled="isSaving || !isDirty" @click="saveConfirming = true">
                {{ isSaving ? t('settings.thirdParty.saving') : t('settings.thirdParty.saveButton') }}
              </button>
            </template>
            <template v-else>
              <button type="button" class="mx-btn mx-btn--primary" data-test="save-confirm" :disabled="isSaving" @click="confirmSave()">
                {{ t('common.confirm') }}
              </button>
              <button type="button" class="mx-btn" @click="saveConfirming = false">{{ t('common.cancel') }}</button>
            </template>
          </div>
          <p v-if="saveConfirming" class="mx-panel-line__note">{{ t('settings.thirdParty.saveConfirmMessage') }}</p>
        </div>
      </SettingsSection>
    </template>

    <!-- ═══ 服务列表 ═══ -->
    <template v-else>
      <SettingsSection :title="t('settings.thirdParty.listTitle')">
        <div class="mx-panel-block">
          <p class="mx-panel-line__note">{{ t('settings.thirdParty.listSubtitle') }}</p>
          <label class="mx-field">
            <span class="mx-field__label">{{ t('settings.thirdParty.defaultSearchService') }}</span>
            <select v-model="defaultSearchService" class="mx-select" data-test="default-service">
              <option value="deepseek">{{ serviceLabel('deepseek') }}</option>
              <option value="xiaomi_mimo">{{ serviceLabel('xiaomi_mimo') }}</option>
            </select>
          </label>
          <div class="mx-panel-actions">
            <template v-if="!saveConfirming">
              <button type="button" class="mx-btn mx-btn--primary" data-test="save-button" :disabled="isSaving || !isDirty" @click="saveConfirming = true">
                {{ isSaving ? t('settings.thirdParty.saving') : t('settings.thirdParty.saveButton') }}
              </button>
            </template>
            <template v-else>
              <button type="button" class="mx-btn mx-btn--primary" data-test="save-confirm" :disabled="isSaving" @click="confirmSave()">
                {{ t('common.confirm') }}
              </button>
              <button type="button" class="mx-btn" @click="saveConfirming = false">{{ t('common.cancel') }}</button>
            </template>
          </div>
          <p v-if="saveConfirming" class="mx-panel-line__note">{{ t('settings.thirdParty.saveConfirmMessage') }}</p>
        </div>
      </SettingsSection>

      <SettingsSection :title="t('settings.thirdParty.searchCapability')">
        <div
          v-for="service in SERVICE_NAMES"
          :key="service"
          class="mx-panel-line mx-panel-line--stack"
        >
          <div class="mx-panel-line__text">
            <span class="mx-panel-line__label">{{ serviceLabel(service) }}</span>
            <span class="mx-panel-line__note">{{ serviceSubtitle(service) }}</span>
          </div>
          <div class="mx-panel-actions">
            <template v-if="pendingToggle && pendingToggle.service === service">
              <button type="button" class="mx-btn mx-btn--primary" data-test="toggle-confirm" :disabled="isSaving" @click="confirmToggle()">
                {{ pendingToggle.next ? t('settings.thirdParty.enableConfirmMessage') : t('settings.thirdParty.disableConfirmMessage') }}
              </button>
              <button type="button" class="mx-btn" @click="pendingToggle = null">{{ t('common.cancel') }}</button>
            </template>
            <button
              v-else
              type="button"
              class="mx-chip"
              :class="{ 'is-on': serviceForms[service].enabled }"
              role="switch"
              :data-test="`enable-toggle-${service}`"
              :aria-checked="serviceForms[service].enabled"
              @click="requestToggle(service, !serviceForms[service].enabled)"
            >
              {{ serviceForms[service].enabled ? t('settings.thirdParty.enabled') : t('settings.thirdParty.disabled') }}
            </button>
            <button type="button" class="mx-btn" :data-test="`configure-${service}`" @click="openService(service)">
              {{ t('settings.thirdParty.configure') }}
            </button>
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

.mx-secret {
  display: flex;
  gap: 8px;
  align-items: center;
}

.mx-secret .mx-input {
  flex: 1 1 auto;
  min-width: 0;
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
