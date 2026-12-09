<script setup lang="ts">
/**
 * 设置面板 ·「MCP 服务」(#512，对齐 PC `McpServersSection.vue` + `McpServerEditorDialog.vue`
 * + `McpCredentialSection.vue`)。
 *
 * 与「模型服务」最大的结构差异：**MCP 是即时保存**（增删改/启停各自单独打接口），
 * 没有「整份配置 + 保存按钮」那一层。所以这里不做 dirty/保存条，每个动作用完即落库并重新拉列表。
 *
 * 对齐要点：
 * - 列表列：名称 / 类型（kind 的说明标签，不裸显 `mcp`/`openapi`）/ 连接目标 / 凭证（默认掩码，
 *   勾「显示完整凭证值」看原文）/ 启停（即时生效）/ 编辑 / 删除（确认后删）
 * - 编辑器：名称（编辑态只读）/ 类型 / 传输方式（仅 kind=mcp）/ 连接目标（说明随类型与传输变化）
 *   / 备注 / 凭证层（`stdio` → 环境变量 env，其余 → 请求头 headers）
 * - 新建 `overwrite:false`（重名由后端拒绝），编辑 `overwrite:true`
 * - 掩码口径与后端 `mask_config_value` 一致：首个空格/冒号前 token（≤8 字符）+ `***`
 *
 * 形态差异：编辑器模态 → 面板内一层表单视图；确认框 → 内联二次确认；`InfoTooltip` → 常显说明小字
 * （手机没有 hover）。
 */
import { computed, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import {
  deleteMcpServer,
  listMcpServers,
  saveMcpServer,
  setMcpServerEnabled,
  type McpServerEntry,
} from '../../../../api';
import SettingsSection from '../SettingsSection.vue';
import SettingsToggle from '../SettingsToggle.vue';

const emit = defineEmits<{
  notify: [message: string, tone?: 'error'];
  subpageTitle: [title: string];
}>();

const { t } = useI18n();

const KIND_CHOICES = computed(() => [
  { value: 'mcp', label: t('settings.mcpServers.mcpServersKindMcp') },
  { value: 'openapi', label: t('settings.mcpServers.mcpServersKindOpenapi') },
  { value: 'graphql', label: t('settings.mcpServers.mcpServersKindGraphql') },
]);

const PROTOCOL_CHOICES = computed(() => [
  { value: 'streamable_http', label: t('settings.mcpServers.mcpServersProtocolStreamable') },
  { value: 'sse', label: t('settings.mcpServers.mcpServersProtocolSse') },
  { value: 'stdio', label: t('settings.mcpServers.mcpServersProtocolStdio') },
]);

const servers = ref<McpServerEntry[]>([]);
const isLoading = ref(false);
const loadFailed = ref(false);
const isSubmitting = ref(false);
const showFullCredentials = ref(false);
const pendingDeleteName = ref<string | null>(null);

const view = ref<{ kind: 'list' } | { kind: 'form'; entry: McpServerEntry | null }>({ kind: 'list' });
const formSubView = ref<'main' | 'kind' | 'protocol'>('main');

const currentSubpageTitle = computed(() => {
  if (view.value.kind !== 'form') {
    return '';
  }
  if (formSubView.value === 'kind') {
    return t('settings.mcpServers.mcpServersKind');
  }
  if (formSubView.value === 'protocol') {
    return t('settings.mcpServers.mcpServersProtocol');
  }
  return view.value.entry ? view.value.entry.name : t('settings.mcpServers.mcpServersAdd');
});

watch(currentSubpageTitle, (title) => {
  emit('subpageTitle', title);
}, { immediate: true });

function handleBack(): boolean {
  if (view.value.kind === 'list') {
    return false;
  }
  if (formSubView.value !== 'main') {
    formSubView.value = 'main';
    return true;
  }
  view.value = { kind: 'list' };
  pendingDeleteName.value = null;
  return true;
}

const currentKindLabel = computed(() => {
  const found = KIND_CHOICES.value.find((item) => item.value === form.value.kind);
  return found ? found.label : form.value.kind;
});

const currentProtocolLabel = computed(() => {
  const found = PROTOCOL_CHOICES.value.find((item) => item.value === form.value.protocol);
  return found ? found.label : form.value.protocol;
});

function selectKind(nextKind: string): void {
  form.value.kind = nextKind;
  onKindChange();
  formSubView.value = 'main';
}

function selectProtocol(nextProtocol: string): void {
  form.value.protocol = nextProtocol;
  formSubView.value = 'main';
}

defineExpose({ handleBack });

const form = ref({
  name: '',
  kind: 'mcp',
  protocol: 'streamable_http',
  target: '',
  note: '',
});
const headers = ref<{ key: string; value: string }[]>([]);
const env = ref<{ key: string; value: string }[]>([]);

const isCreating = computed(() => view.value.kind === 'form' && view.value.entry === null);
const isMcpKind = computed(() => form.value.kind === 'mcp');
/** 凭证层随传输走：stdio 是子进程环境变量，其余是 HTTP 头（PC 同）。 */
const credentialLayer = computed<'headers' | 'env'>(() =>
  isMcpKind.value && form.value.protocol === 'stdio' ? 'env' : 'headers',
);

const canSave = computed(() => form.value.name.trim().length > 0 && form.value.target.trim().length > 0);

const targetHint = computed(() => {
  if (form.value.kind === 'openapi') {
    return t('settings.mcpServers.mcpServersTargetHintOpenapi');
  }
  if (form.value.kind === 'graphql') {
    return t('settings.mcpServers.mcpServersTargetHintGraphql');
  }
  return form.value.protocol === 'stdio'
    ? t('settings.mcpServers.mcpServersTargetHintMcpStdio')
    : t('settings.mcpServers.mcpServersTargetHintMcpHttp');
});

function reasonOf(error: unknown): string {
  return error instanceof Error && error.message ? error.message : String(error);
}

/** 与后端 `mask_config_value` 同口径。 */
function maskValue(value: string): string {
  if (!value) {
    return '***';
  }
  const token = value.split(/[\s:]/, 1)[0] || '';
  const prefix = token.slice(0, 8);
  if (value.length <= prefix.length) {
    return '***';
  }
  return `${prefix}***`;
}

function maskedCredentials(entry: McpServerEntry): string {
  const creds = entry.config;
  if (!creds || Object.keys(creds).length === 0) {
    return '—';
  }
  const masked: Record<string, Record<string, string>> = {};
  for (const [layer, values] of Object.entries(creds)) {
    masked[layer] = Object.fromEntries(
      Object.entries(values ?? {}).map(([key, value]) => [key, maskValue(String(value))]),
    );
  }
  return JSON.stringify(masked);
}

function fullCredentials(entry: McpServerEntry): string {
  const creds = entry.config;
  if (!creds || Object.keys(creds).length === 0) {
    return '—';
  }
  return JSON.stringify(creds, null, 2);
}

/** kind/protocol 不裸显（Operator 要求）：一律给说明标签。 */
function kindLabel(entry: McpServerEntry): string {
  const kindText = entry.kind === 'mcp'
    ? t('settings.mcpServers.mcpServersKindMcp')
    : entry.kind === 'openapi'
      ? t('settings.mcpServers.mcpServersKindOpenapi')
      : entry.kind === 'graphql'
        ? t('settings.mcpServers.mcpServersKindGraphql')
        : entry.kind;
  if (entry.kind !== 'mcp' || !entry.protocol) {
    return kindText;
  }
  const protocolText = entry.protocol === 'stdio'
    ? t('settings.mcpServers.mcpServersProtocolStdio')
    : entry.protocol === 'sse'
      ? t('settings.mcpServers.mcpServersProtocolSse')
      : entry.protocol === 'streamable_http'
        ? t('settings.mcpServers.mcpServersProtocolStreamable')
        : entry.protocol;
  return `${kindText} · ${protocolText}`;
}

async function load(): Promise<void> {
  isLoading.value = true;
  loadFailed.value = false;
  try {
    servers.value = await listMcpServers();
  } catch (error) {
    console.error('[mobile][settings] list mcp servers failed', error);
    loadFailed.value = true;
  } finally {
    isLoading.value = false;
  }
}

function openCreate(): void {
  form.value = { name: '', kind: 'mcp', protocol: 'streamable_http', target: '', note: '' };
  headers.value = [];
  env.value = [];
  view.value = { kind: 'form', entry: null };
}

function openEdit(entry: McpServerEntry): void {
  form.value = {
    name: entry.name,
    kind: entry.kind,
    protocol: entry.protocol ?? 'streamable_http',
    target: entry.target,
    note: entry.note,
  };
  headers.value = Object.entries(entry.config?.headers ?? {}).map(([key, value]) => ({ key, value: String(value) }));
  env.value = Object.entries(entry.config?.env ?? {}).map(([key, value]) => ({ key, value: String(value) }));
  view.value = { kind: 'form', entry };
}

function backToList(): void {
  view.value = { kind: 'list' };
}

/** PC 的 watch：kind 切到非 mcp 时 protocol 不再有意义，一并清掉 env 层。 */
function onKindChange(): void {
  if (!isMcpKind.value) {
    env.value = [];
  }
}

function rowsToRecord(rows: { key: string; value: string }[]): Record<string, string> {
  const out: Record<string, string> = {};
  for (const row of rows) {
    const key = row.key.trim();
    const value = row.value.trim();
    if (key && value) {
      out[key] = value;
    }
  }
  return out;
}

function addRow(layer: 'headers' | 'env'): void {
  const target = layer === 'env' ? env : headers;
  target.value.push({ key: '', value: '' });
}

function removeRow(layer: 'headers' | 'env', index: number): void {
  const target = layer === 'env' ? env : headers;
  target.value.splice(index, 1);
}

async function handleSave(): Promise<void> {
  if (!canSave.value || isSubmitting.value || view.value.kind !== 'form') {
    return;
  }
  const headerRecord = rowsToRecord(headers.value);
  const envRecord = rowsToRecord(env.value);
  const config: Record<string, Record<string, string>> = {};
  if (Object.keys(headerRecord).length > 0) {
    config.headers = headerRecord;
  }
  if (Object.keys(envRecord).length > 0) {
    config.env = envRecord;
  }
  isSubmitting.value = true;
  try {
    await saveMcpServer({
      name: form.value.name.trim(),
      kind: form.value.kind,
      protocol: isMcpKind.value ? form.value.protocol : null,
      target: form.value.target.trim(),
      note: form.value.note,
      config: Object.keys(config).length > 0 ? config : null,
      // 新建不允许覆盖已有登记（重名由后端拒绝）；改已有记录必须覆盖
      overwrite: !isCreating.value,
    });
    emit('notify', t('settings.mcpServers.mcpServersSaved'));
    backToList();
    await load();
  } catch (error) {
    console.error('[mobile][settings] save mcp server failed', error);
    emit('notify', t('settings.feedback.actionFailed', { reason: reasonOf(error) }), 'error');
  } finally {
    isSubmitting.value = false;
  }
}

async function toggleEnabled(entry: McpServerEntry, next: boolean): Promise<void> {
  try {
    await setMcpServerEnabled(entry.name, next);
    emit('notify', t('settings.mcpServers.mcpServersEnabledToggled'));
    await load();
  } catch (error) {
    console.error('[mobile][settings] toggle mcp server failed', error);
    emit('notify', t('settings.feedback.actionFailed', { reason: reasonOf(error) }), 'error');
  }
}

async function confirmDelete(): Promise<void> {
  const name = pendingDeleteName.value;
  pendingDeleteName.value = null;
  if (!name) {
    return;
  }
  try {
    await deleteMcpServer(name);
    emit('notify', t('settings.mcpServers.mcpServersDeleted'));
    formSubView.value = 'main';
    view.value = { kind: 'list' };
    await load();
  } catch (error) {
    console.error('[mobile][settings] delete mcp server failed', error);
    emit('notify', t('settings.feedback.actionFailed', { reason: reasonOf(error) }), 'error');
  }
}

onMounted(() => {
  void load();
});
</script>

<template>
  <div class="mx-stack">
    <!-- ═══ 新增 / 编辑表单 ═══ -->
    <template v-if="view.kind === 'form'">
      <!-- 类型单选子菜单 -->
      <template v-if="formSubView === 'kind'">
        <SettingsSection :title="t('settings.mcpServers.mcpServersKind')">
          <div class="mx-panel-block" role="radiogroup">
            <button
              v-for="choice in KIND_CHOICES"
              :key="choice.value"
              type="button"
              class="mx-menu-row"
              role="radio"
              :aria-checked="form.kind === choice.value"
              :data-test="`kind-option-${choice.value}`"
              @click="selectKind(choice.value)"
            >
              <span class="mx-menu-row__label">{{ choice.label }}</span>
              <span v-if="form.kind === choice.value" class="mx-picker-check" aria-hidden="true">✓</span>
            </button>
          </div>
        </SettingsSection>
      </template>

      <!-- 传输方式单选子菜单 -->
      <template v-else-if="formSubView === 'protocol'">
        <SettingsSection :title="t('settings.mcpServers.mcpServersProtocol')">
          <div class="mx-panel-block" role="radiogroup">
            <button
              v-for="choice in PROTOCOL_CHOICES"
              :key="choice.value"
              type="button"
              class="mx-menu-row"
              role="radio"
              :aria-checked="form.protocol === choice.value"
              :data-test="`protocol-option-${choice.value}`"
              @click="selectProtocol(choice.value)"
            >
              <span class="mx-menu-row__label">{{ choice.label }}</span>
              <span v-if="form.protocol === choice.value" class="mx-picker-check" aria-hidden="true">✓</span>
            </button>
          </div>
        </SettingsSection>
      </template>

      <template v-else>
      <SettingsSection :hint="targetHint">
        <div class="mx-panel-block">
          <label class="mx-kv-row">
            <span class="mx-kv-row__label">{{ t('settings.mcpServers.mcpServersName') }}</span>
            <input
              v-model="form.name"
              class="mx-kv-row__input"
              data-test="form-name"
              type="text"
              spellcheck="false"
              :readonly="!isCreating"
            />
          </label>

          <button
            type="button"
            class="mx-kv-row mx-kv-row--link"
            data-test="form-kind"
            @click="formSubView = 'kind'"
          >
            <span class="mx-kv-row__label">{{ t('settings.mcpServers.mcpServersKind') }}</span>
            <span class="mx-kv-row__right">
              <span class="mx-kv-row__value">{{ currentKindLabel }}</span>
              <span class="mx-kv-row__chevron" aria-hidden="true">›</span>
            </span>
          </button>

          <button
            v-if="isMcpKind"
            type="button"
            class="mx-kv-row mx-kv-row--link"
            data-test="form-protocol"
            @click="formSubView = 'protocol'"
          >
            <span class="mx-kv-row__label">{{ t('settings.mcpServers.mcpServersProtocol') }}</span>
            <span class="mx-kv-row__right">
              <span class="mx-kv-row__value">{{ currentProtocolLabel }}</span>
              <span class="mx-kv-row__chevron" aria-hidden="true">›</span>
            </span>
          </button>

          <label class="mx-kv-row">
            <span class="mx-kv-row__label">{{ t('settings.mcpServers.mcpServersTarget') }}</span>
            <input v-model="form.target" class="mx-kv-row__input" data-test="form-target" type="text" spellcheck="false" />
          </label>

          <label class="mx-kv-row">
            <span class="mx-kv-row__label">{{ t('settings.mcpServers.mcpServersNoteLabel') }}</span>
            <input v-model="form.note" class="mx-kv-row__input" type="text" />
          </label>
        </div>
      </SettingsSection>

      <SettingsSection :title="credentialLayer === 'env' ? t('settings.mcpServers.mcpServersEnvTitle') : t('settings.mcpServers.mcpServersCredentials')">
        <div class="mx-panel-block">
          <div class="mx-panel-line">
            <div class="mx-panel-line__text">
              <span class="mx-panel-line__label">{{ t('settings.mcpServers.mcpServersShowCredentials') }}</span>
            </div>
            <SettingsToggle
              :model-value="showFullCredentials"
              :label="t('settings.mcpServers.mcpServersShowCredentials')"
              data-test="show-full-credentials"
              @update:model-value="showFullCredentials = $event"
            />
          </div>
          <div v-for="(row, index) in credentialLayer === 'env' ? env : headers" :key="index" class="mx-kv-row mx-mcp-cred-row">
            <input
              v-model="row.key"
              class="mx-kv-row__input mx-kv-row__input--left"
              type="text"
              :placeholder="credentialLayer === 'env' ? t('settings.mcpServers.mcpServersEnvKeyLabel') : t('settings.mcpServers.mcpServersHeaderKeyLabel')"
            />
            <input
              v-model="row.value"
              class="mx-kv-row__input"
              :type="showFullCredentials ? 'text' : 'password'"
              :placeholder="t('settings.mcpServers.mcpServersValueLabel')"
            />
            <button type="button" class="mx-inline-link--danger" @click="removeRow(credentialLayer, index)">
              {{ t('common.delete') }}
            </button>
          </div>
          <p v-if="!(credentialLayer === 'env' ? env : headers).length" class="mx-panel-note">
            {{ t('settings.mcpServers.mcpServersCredentialsEmpty') }}
          </p>
          <button type="button" class="mx-text-action-row" data-test="add-credential" @click="addRow(credentialLayer)">
            {{ t('settings.mcpServers.mcpServersCredentialsAdd') }}
          </button>
        </div>
      </SettingsSection>

      <SettingsSection>
        <div class="mx-panel-block">
          <button
            type="button"
            class="mx-cell-action mx-cell-action--primary"
            data-test="form-save"
            :disabled="!canSave || isSubmitting"
            @click="handleSave()"
          >
            {{ t('settings.mcpServers.mcpServersSave') }}
          </button>
          <button type="button" class="mx-cell-action" @click="backToList()">
            {{ t('settings.mcpServers.mcpServersCancel') }}
          </button>
        </div>
      </SettingsSection>

      <!-- 编辑态底部独立危险操作区 -->
      <SettingsSection v-if="view.kind === 'form' && view.entry !== null">
        <div class="mx-panel-block">
          <template v-if="pendingDeleteName === form.name">
            <p class="mx-panel-note">{{ t('settings.mcpServers.mcpServersDeleteConfirm', { name: form.name }) }}</p>
            <button type="button" class="mx-cell-action mx-cell-action--danger" data-test="delete-confirm" @click="confirmDelete()">
              {{ t('common.confirm') }}
            </button>
            <button type="button" class="mx-cell-action" @click="pendingDeleteName = null">{{ t('common.cancel') }}</button>
          </template>
          <button
            v-else
            type="button"
            class="mx-cell-action mx-cell-action--danger"
            :data-test="`delete-${form.name}`"
            @click="pendingDeleteName = form.name"
          >
            {{ t('settings.mcpServers.mcpServersDelete') }}
          </button>
        </div>
      </SettingsSection>
      </template>
    </template>

    <!-- ═══ 列表 ═══ -->
    <template v-else>
      <SettingsSection :title="t('settings.mcpServers.mcpServersTitle')">
        <div class="mx-panel-block">
          <p v-if="isLoading" class="mx-skeleton">{{ t('settings.thirdParty.loading') }}</p>

          <template v-else-if="loadFailed">
            <p class="mx-inline-error">{{ t('settings.mcpServers.mcpServersLoadFailed') }}</p>
            <button type="button" class="mx-cell-action mx-cell-action--primary" @click="load">{{ t('settings.feedback.retry') }}</button>
          </template>

          <p v-else-if="!servers.length" class="mx-empty">{{ t('settings.mcpServers.mcpServersEmpty') }}</p>

          <template v-else>
            <div v-for="entry in servers" :key="entry.name" class="mx-panel-block">
              <div class="mx-panel-line">
                <button
                  type="button"
                  class="mx-row-nav"
                  :data-test="`edit-${entry.name}`"
                  @click="openEdit(entry)"
                >
                  <span class="mx-panel-line__text">
                    <span class="mx-panel-line__label">{{ entry.name }}</span>
                    <span class="mx-panel-line__note">{{ kindLabel(entry) }}</span>
                    <span class="mx-panel-line__note">{{ entry.target }}</span>
                  </span>
                </button>
                <SettingsToggle
                  :model-value="entry.enable"
                  :label="entry.name"
                  :data-test="`enable-toggle-${entry.name}`"
                  @update:model-value="toggleEnabled(entry, $event)"
                />
                <button
                  type="button"
                  class="mx-chevron-btn"
                  :aria-label="entry.name"
                  @click="openEdit(entry)"
                >
                  <span class="mx-menu-row__chevron" aria-hidden="true">›</span>
                </button>
              </div>
            </div>
          </template>

          <button type="button" class="mx-text-action-row" data-test="add-server" @click="openCreate()">
            {{ t('settings.mcpServers.mcpServersAdd') }}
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

.mx-pre {
  margin: 0;
  font-family: inherit;
  font-size: 0.74rem;
  white-space: pre-wrap;
  word-break: break-all;
  color: var(--text-secondary);
}

.mx-check-row {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 14px;
  font-size: 0.82rem;
  color: var(--text-secondary);
}
</style>
