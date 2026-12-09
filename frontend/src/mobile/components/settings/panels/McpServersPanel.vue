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
import { computed, onMounted, ref } from 'vue';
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
      <SettingsSection :title="isCreating ? t('settings.mcpServers.mcpServersFormEyebrowCreate') : t('settings.mcpServers.mcpServersName')">
        <div class="mx-panel-block">
          <label class="mx-field">
            <span class="mx-field__label">{{ t('settings.mcpServers.mcpServersName') }}</span>
            <input
              v-model="form.name"
              class="mx-input"
              data-test="form-name"
              type="text"
              spellcheck="false"
              :readonly="!isCreating"
            />
          </label>

          <label class="mx-field">
            <span class="mx-field__label">{{ t('settings.mcpServers.mcpServersKind') }}</span>
            <select v-model="form.kind" class="mx-select" data-test="form-kind" @change="onKindChange">
              <option v-for="choice in KIND_CHOICES" :key="choice.value" :value="choice.value">
                {{ choice.label }}
              </option>
            </select>
          </label>

          <label v-if="isMcpKind" class="mx-field">
            <span class="mx-field__label">{{ t('settings.mcpServers.mcpServersProtocol') }}</span>
            <select v-model="form.protocol" class="mx-select" data-test="form-protocol">
              <option v-for="choice in PROTOCOL_CHOICES" :key="choice.value" :value="choice.value">
                {{ choice.label }}
              </option>
            </select>
          </label>

          <label class="mx-field">
            <span class="mx-field__label">{{ t('settings.mcpServers.mcpServersTarget') }}</span>
            <input v-model="form.target" class="mx-input" data-test="form-target" type="text" spellcheck="false" />
            <!-- PC 是 hover 的 InfoTooltip；手机没有 hover，改成常显说明 -->
            <span class="mx-panel-line__note">{{ targetHint }}</span>
          </label>

          <label class="mx-field">
            <span class="mx-field__label">{{ t('settings.mcpServers.mcpServersNoteLabel') }}</span>
            <input v-model="form.note" class="mx-input" type="text" />
          </label>
        </div>
      </SettingsSection>

      <SettingsSection :title="credentialLayer === 'env' ? t('settings.mcpServers.mcpServersEnvTitle') : t('settings.mcpServers.mcpServersCredentials')">
        <div class="mx-panel-block">
          <div v-for="(row, index) in credentialLayer === 'env' ? env : headers" :key="index" class="mx-inline-row">
            <input
              v-model="row.key"
              class="mx-input"
              type="text"
              :placeholder="credentialLayer === 'env' ? t('settings.mcpServers.mcpServersEnvKeyLabel') : t('settings.mcpServers.mcpServersHeaderKeyLabel')"
            />
            <input
              v-model="row.value"
              class="mx-input"
              type="text"
              :placeholder="t('settings.mcpServers.mcpServersValueLabel')"
            />
            <button type="button" class="mx-btn mx-btn--danger" @click="removeRow(credentialLayer, index)">
              {{ t('common.delete') }}
            </button>
          </div>
          <p v-if="!(credentialLayer === 'env' ? env : headers).length" class="mx-panel-line__note">
            {{ t('settings.mcpServers.mcpServersCredentialsEmpty') }}
          </p>
          <div class="mx-panel-actions">
            <button type="button" class="mx-btn" data-test="add-credential" @click="addRow(credentialLayer)">
              {{ t('settings.mcpServers.mcpServersCredentialsAdd') }}
            </button>
          </div>
        </div>
      </SettingsSection>

      <SettingsSection :title="t('settings.mcpServers.mcpServersActions')">
        <div class="mx-panel-block">
          <div class="mx-panel-actions">
            <button type="button" class="mx-btn" @click="backToList()">
              {{ t('settings.mcpServers.mcpServersCancel') }}
            </button>
            <button
              type="button"
              class="mx-btn mx-btn--primary"
              data-test="form-save"
              :disabled="!canSave || isSubmitting"
              @click="handleSave()"
            >
              {{ t('settings.mcpServers.mcpServersSave') }}
            </button>
          </div>
        </div>
      </SettingsSection>
    </template>

    <!-- ═══ 列表 ═══ -->
    <template v-else>
      <SettingsSection :title="t('settings.mcpServers.mcpServersTitle')">
        <div class="mx-panel-block">
          <p v-if="isLoading" class="mx-skeleton">{{ t('settings.thirdParty.loading') }}</p>

          <template v-else-if="loadFailed">
            <p class="mx-inline-error">{{ t('settings.mcpServers.mcpServersLoadFailed') }}</p>
            <div class="mx-panel-actions">
              <button type="button" class="mx-btn" @click="load">{{ t('settings.feedback.retry') }}</button>
            </div>
          </template>

          <p v-else-if="!servers.length" class="mx-empty">{{ t('settings.mcpServers.mcpServersEmpty') }}</p>

          <template v-else>
            <div v-for="entry in servers" :key="entry.name" class="mx-panel-block">
              <div class="mx-panel-line">
                <div class="mx-panel-line__text">
                  <span class="mx-panel-line__label">{{ entry.name }}</span>
                  <span class="mx-panel-line__note">{{ kindLabel(entry) }}</span>
                  <span class="mx-panel-line__note">{{ entry.target }}</span>
                  <pre
                    v-if="(showFullCredentials ? fullCredentials(entry) : maskedCredentials(entry)) !== '—'"
                    class="mx-pre"
                  >{{ showFullCredentials ? fullCredentials(entry) : maskedCredentials(entry) }}</pre>
                </div>
                <SettingsToggle
                  :model-value="entry.enable"
                  :label="entry.name"
                  :data-test="`enable-toggle-${entry.name}`"
                  @update:model-value="toggleEnabled(entry, $event)"
                />
              </div>
              <div class="mx-inline-actions">
                <button type="button" class="mx-btn" :data-test="`edit-${entry.name}`" @click="openEdit(entry)">
                  {{ t('settings.mcpServers.mcpServersEdit') }}
                </button>
                <template v-if="pendingDeleteName === entry.name">
                  <button type="button" class="mx-btn mx-btn--danger" data-test="delete-confirm" @click="confirmDelete()">
                    {{ t('common.confirm') }}
                  </button>
                  <button type="button" class="mx-btn" @click="pendingDeleteName = null">{{ t('common.cancel') }}</button>
                </template>
                <button v-else type="button" class="mx-btn mx-btn--danger" :data-test="`delete-${entry.name}`" @click="pendingDeleteName = entry.name">
                  {{ t('settings.mcpServers.mcpServersDelete') }}
                </button>
              </div>
              <!-- 删除确认要把「删哪个」写出来，不靠记忆 -->
              <p v-if="pendingDeleteName === entry.name" class="mx-inline-error">
                {{ t('settings.mcpServers.mcpServersDeleteConfirm', { name: entry.name }) }}
              </p>
            </div>
          </template>

          <label class="mx-check-row">
            <input v-model="showFullCredentials" type="checkbox" data-test="show-full-credentials" />
            {{ t('settings.mcpServers.mcpServersShowCredentials') }}
          </label>

          <div class="mx-panel-actions">
            <button type="button" class="mx-btn mx-btn--primary" data-test="add-server" @click="openCreate()">
              {{ t('settings.mcpServers.mcpServersAdd') }}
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
