<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { getAgentsByTeamId } from '../../api/agents';
import { getTeams } from '../../api/teams';
import { deleteResource, listResources, type ResourceItem } from '../../api/resources';
import { showGlobalSuccessToast } from '../../appUiState';
import type { AgentInfo, TeamSummary } from '../../types';
import ConfirmDialog from '../ui/ConfirmDialog.vue';
import SettingsBreadcrumb from './SettingsBreadcrumb.vue';
import ResourcePreviewModal from './ResourcePreviewModal.vue';
import ResourceUploadDialog from './ResourceUploadDialog.vue';
import { formatBytes } from './resourcePreview';
import type { SettingsBreadcrumbItem } from './types';

defineProps<{
  breadcrumbItems: SettingsBreadcrumbItem[];
}>();

const emit = defineEmits<{
  navigateBreadcrumb: [key: string];
}>();

const { t } = useI18n();

const PAGE_SIZE = 50;
const FILTER_DEBOUNCE_MS = 300;

const MIME_FILTERS = [
  { value: '', labelKey: 'settings.resources.mimeAll' },
  { value: 'image/', labelKey: 'settings.resources.mimeImage' },
  { value: 'text/', labelKey: 'settings.resources.mimeText' },
  { value: 'application/pdf', labelKey: 'settings.resources.mimePdf' },
] as const;

const teams = ref<TeamSummary[]>([]);
const selectedTeamId = ref<number | null>(null);
const agents = ref<AgentInfo[]>([]);

const items = ref<ResourceItem[]>([]);
const total = ref<number | null>(null);
const hasMore = ref(false);
const isLoading = ref(false);
const errorMessage = ref('');

const prefixFilter = ref('');
const mimeFilter = ref('');
const creatorFilter = ref('');
const keywordFilter = ref('');

const uploadOpen = ref(false);
const previewTarget = ref<ResourceItem | null>(null);
const deleteTarget = ref<ResourceItem | null>(null);

let filterTimer: ReturnType<typeof setTimeout> | null = null;

const agentNamesById = computed(() => {
  const map = new Map<number, string>();
  for (const agent of agents.value) {
    if (typeof agent.id === 'number') {
      map.set(agent.id, agent.name);
    }
  }
  return map;
});

const creatorOptions = computed(() => [
  { value: '', label: t('settings.resources.creatorAll') },
  { value: '-1', label: t('settings.resources.creatorOperator') },
  ...agents.value
    .filter((agent) => typeof agent.id === 'number')
    .map((agent) => ({ value: String(agent.id), label: agent.name })),
]);

const totalLabel = computed(() => (
  total.value === null
    ? t('settings.resources.loadedCount', { count: items.value.length })
    : t('settings.resources.totalCount', { count: total.value })
));

function creatorLabel(creatorId: number): string {
  if (creatorId === -1) {
    return t('settings.resources.creatorOperator');
  }
  return agentNamesById.value.get(creatorId) ?? t('settings.resources.creatorUnknown', { id: creatorId });
}

function formatTimestamp(value: string): string {
  if (!value) {
    return '-';
  }
  return value.replace('T', ' ').slice(0, 19);
}

function fileNameOf(resourcePath: string): string {
  return resourcePath.split('/').pop() ?? resourcePath;
}

function describeError(error: unknown): string {
  if (error instanceof Error && error.message) {
    return error.message;
  }
  return t('settings.resources.loadFailed');
}

async function loadTeams(): Promise<void> {
  try {
    const list = await getTeams();
    teams.value = list;
    if (selectedTeamId.value === null && list.length) {
      selectedTeamId.value = list[0].id;
    }
  } catch (error) {
    errorMessage.value = describeError(error);
  }
}

async function loadAgents(teamId: number): Promise<void> {
  try {
    agents.value = await getAgentsByTeamId(teamId);
  } catch {
    // 来源列只是展示优化：拉不到成员列表时降级成「#ID」，不影响资源功能。
    agents.value = [];
  }
}

async function loadResources(options: { append?: boolean } = {}): Promise<void> {
  const teamId = selectedTeamId.value;
  if (teamId === null) {
    items.value = [];
    total.value = null;
    hasMore.value = false;
    return;
  }

  const append = options.append === true;
  const offset = append ? items.value.length : 0;
  isLoading.value = true;
  errorMessage.value = '';

  try {
    const result = await listResources(teamId, {
      prefix: prefixFilter.value.trim() || undefined,
      mimeType: mimeFilter.value || undefined,
      creatorId: creatorFilter.value === '' ? null : Number(creatorFilter.value),
      keyword: keywordFilter.value.trim() || undefined,
      limit: PAGE_SIZE,
      offset,
    });
    items.value = append ? [...items.value, ...result.items] : result.items;
    total.value = result.total;
    hasMore.value = result.hasMore;
  } catch (error) {
    if (!append) {
      items.value = [];
    }
    errorMessage.value = describeError(error);
  } finally {
    isLoading.value = false;
  }
}

function scheduleReload(): void {
  if (filterTimer) {
    clearTimeout(filterTimer);
  }
  filterTimer = setTimeout(() => {
    filterTimer = null;
    void loadResources();
  }, FILTER_DEBOUNCE_MS);
}

function clearFilters(): void {
  prefixFilter.value = '';
  mimeFilter.value = '';
  creatorFilter.value = '';
  keywordFilter.value = '';
  void loadResources();
}

function openPreview(resource: ResourceItem): void {
  previewTarget.value = resource;
}

function closePreview(): void {
  previewTarget.value = null;
}

function requestDelete(resource: ResourceItem): void {
  deleteTarget.value = resource;
}

function cancelDelete(): void {
  deleteTarget.value = null;
}

async function confirmDelete(): Promise<void> {
  const teamId = selectedTeamId.value;
  const target = deleteTarget.value;
  deleteTarget.value = null;
  if (teamId === null || !target) {
    return;
  }

  try {
    await deleteResource(teamId, target.id);
    showGlobalSuccessToast(t('settings.resources.deleteSuccess'));
    await loadResources();
  } catch (error) {
    errorMessage.value = describeError(error);
  }
}

async function copyResourceId(resource: ResourceItem): Promise<void> {
  try {
    await navigator.clipboard.writeText(String(resource.id));
    showGlobalSuccessToast(t('settings.resources.copyIdSuccess', { id: resource.id }));
  } catch {
    errorMessage.value = t('settings.resources.copyIdFailed');
  }
}

function handleUploaded(): void {
  void loadResources();
}

watch(selectedTeamId, (teamId) => {
  if (teamId === null) {
    return;
  }
  void loadAgents(teamId);
  void loadResources();
});

watch([prefixFilter, mimeFilter, creatorFilter, keywordFilter], () => {
  scheduleReload();
});

onMounted(() => {
  void loadTeams();
});

onBeforeUnmount(() => {
  if (filterTimer) {
    clearTimeout(filterTimer);
  }
});
</script>

<template>
  <section id="resources" class="config-section">
    <SettingsBreadcrumb :items="breadcrumbItems" @navigate="emit('navigateBreadcrumb', $event)" />

    <div class="resources-toolbar">
      <div class="resources-toolbar__left">
        <label class="resources-field">
          <span class="resources-field__label">{{ t('settings.resources.teamLabel') }}</span>
          <select v-model="selectedTeamId" class="resources-select">
            <option v-for="team in teams" :key="team.id" :value="team.id">{{ team.name }}</option>
          </select>
        </label>
        <span class="resources-count">{{ totalLabel }}</span>
      </div>

      <div class="resources-toolbar__right">
        <button type="button" class="ghost-button" :disabled="isLoading" @click="loadResources()">
          {{ t('common.refresh') }}
        </button>
        <button type="button" class="primary-button" @click="uploadOpen = true">
          {{ t('settings.resources.upload') }}
        </button>
      </div>
    </div>

    <div class="resources-filters">
      <label class="resources-field">
        <span class="resources-field__label">{{ t('settings.resources.filterPrefix') }}</span>
        <input
          v-model="prefixFilter"
          type="text"
          class="resources-input"
          :placeholder="t('settings.resources.filterPrefixPlaceholder')"
        />
      </label>

      <label class="resources-field">
        <span class="resources-field__label">{{ t('settings.resources.filterMime') }}</span>
        <select v-model="mimeFilter" class="resources-select">
          <option v-for="option in MIME_FILTERS" :key="option.value" :value="option.value">
            {{ t(option.labelKey) }}
          </option>
        </select>
      </label>

      <label class="resources-field">
        <span class="resources-field__label">{{ t('settings.resources.filterCreator') }}</span>
        <select v-model="creatorFilter" class="resources-select">
          <option v-for="option in creatorOptions" :key="option.value" :value="option.value">
            {{ option.label }}
          </option>
        </select>
      </label>

      <label class="resources-field resources-field--grow">
        <span class="resources-field__label">{{ t('settings.resources.filterKeyword') }}</span>
        <input
          v-model="keywordFilter"
          type="search"
          class="resources-input"
          :placeholder="t('settings.resources.filterKeywordPlaceholder')"
        />
      </label>

      <button type="button" class="ghost-button" @click="clearFilters">
        {{ t('settings.resources.clearFilters') }}
      </button>
    </div>

    <p v-if="errorMessage" class="resources-error">{{ errorMessage }}</p>

    <p v-if="isLoading && !items.length" class="resources-empty">{{ t('common.loading') }}</p>

    <p v-else-if="!items.length && !errorMessage" class="resources-empty">
      {{ t('settings.resources.empty') }}
    </p>

    <div v-else-if="items.length" class="ui-table-wrap">
      <table class="ui-table resources-table">
        <thead>
          <tr>
            <th class="resources-cell-id">{{ t('settings.resources.table.id') }}</th>
            <th>{{ t('settings.resources.table.path') }}</th>
            <th class="resources-cell-mime">{{ t('settings.resources.table.mime') }}</th>
            <th class="resources-cell-size">{{ t('settings.resources.table.size') }}</th>
            <th class="resources-cell-creator">{{ t('settings.resources.table.creator') }}</th>
            <th class="resources-cell-time">{{ t('settings.resources.table.createdAt') }}</th>
            <th class="resources-cell-actions">{{ t('settings.resources.table.actions') }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="resource in items" :key="resource.id">
            <td class="resources-cell-id">
              <button
                type="button"
                class="resources-id"
                :title="t('settings.resources.copyId')"
                @click="copyResourceId(resource)"
              >
                #{{ resource.id }}
              </button>
            </td>
            <td class="resources-cell-path" :title="resource.description || resource.resource_path">
              <span class="resources-path">{{ resource.resource_path }}</span>
              <small v-if="resource.description" class="resources-desc">{{ resource.description }}</small>
            </td>
            <td class="resources-cell-mime">
              <span class="resources-mime">{{ resource.mime_type }}</span>
            </td>
            <td class="resources-cell-size">{{ formatBytes(resource.size_bytes) }}</td>
            <td class="resources-cell-creator">{{ creatorLabel(resource.creator_id) }}</td>
            <td class="resources-cell-time">{{ formatTimestamp(resource.created_at) }}</td>
            <td class="resources-cell-actions">
              <button type="button" class="ghost-button" @click="openPreview(resource)">
                {{ t('settings.resources.preview') }}
              </button>
              <button type="button" class="ghost-button" @click="requestDelete(resource)">
                {{ t('common.delete') }}
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <div v-if="hasMore" class="resources-more">
      <button type="button" class="ghost-button" :disabled="isLoading" @click="loadResources({ append: true })">
        {{ isLoading ? t('common.loading') : t('settings.resources.loadMore') }}
      </button>
    </div>

    <ResourceUploadDialog
      :open="uploadOpen"
      :team-id="selectedTeamId"
      @close="uploadOpen = false"
      @uploaded="handleUploaded"
    />

    <ResourcePreviewModal
      :open="previewTarget !== null"
      :team-id="selectedTeamId"
      :resource="previewTarget"
      @close="closePreview"
    />

    <ConfirmDialog
      :open="deleteTarget !== null"
      :title="t('settings.resources.deleteTitle')"
      :message="t('settings.resources.deleteMessage', {
        path: deleteTarget ? fileNameOf(deleteTarget.resource_path) : '',
      })"
      :confirm-label="t('common.delete')"
      :cancel-label="t('common.cancel')"
      danger
      @close="cancelDelete"
      @confirm="confirmDelete"
    />
  </section>
</template>

<style scoped>
.config-section {
  padding: 12px 0 0;
}

.resources-toolbar {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}

.resources-toolbar__left,
.resources-toolbar__right {
  display: flex;
  align-items: center;
  gap: 10px;
}

.resources-count {
  color: var(--muted);
  font-size: 0.8rem;
}

.resources-filters {
  display: flex;
  align-items: flex-end;
  gap: 10px;
  flex-wrap: wrap;
  padding: 10px 12px;
  margin-bottom: 12px;
  border: 1px solid var(--divider);
  border-radius: 12px;
  background: var(--surface-subtle, transparent);
}

.resources-field {
  display: grid;
  gap: 4px;
  min-width: 140px;
}

.resources-field--grow {
  flex: 1 1 200px;
}

.resources-field__label {
  color: var(--muted);
  font-size: 0.76rem;
}

.resources-input,
.resources-select {
  padding: 6px 9px;
  border: 1px solid var(--border-default);
  border-radius: 10px;
  background: var(--surface-input, var(--surface-subtle, transparent));
  color: var(--text-primary);
  font-size: 0.84rem;
}

.resources-input:focus,
.resources-select:focus {
  outline: none;
  border-color: var(--accent, #6aa9ff);
}

.resources-error {
  margin: 0 0 10px;
  color: var(--state-danger, #ff6b6b);
  font-size: 0.84rem;
}

.resources-empty {
  margin: 0;
  padding: 24px 0;
  text-align: center;
  color: var(--muted);
}

.resources-cell-id {
  width: 76px;
}

.resources-cell-mime {
  width: 150px;
}

.resources-cell-size {
  width: 96px;
}

.resources-cell-creator {
  width: 120px;
}

.resources-cell-time {
  width: 160px;
}

.resources-cell-actions {
  width: 132px;
  text-align: right;
  white-space: nowrap;
}

.resources-cell-path {
  max-width: 420px;
}

.resources-path {
  display: block;
  font-family: var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace);
  font-size: 0.84rem;
  color: var(--text-strong);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.resources-desc {
  display: block;
  color: var(--muted);
  font-size: 0.76rem;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.resources-mime {
  color: var(--muted);
  font-size: 0.8rem;
}

.resources-id {
  padding: 2px 6px;
  border: 1px solid var(--divider);
  border-radius: 8px;
  background: transparent;
  color: var(--text-primary);
  font-family: var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace);
  font-size: 0.78rem;
  cursor: pointer;
}

.resources-id:hover {
  border-color: var(--accent, #6aa9ff);
}

.resources-more {
  display: flex;
  justify-content: center;
  margin-top: 12px;
}

@media (max-width: 780px) {
  .resources-toolbar {
    align-items: flex-start;
    flex-direction: column;
  }

  .ui-table {
    min-width: 860px;
  }
}
</style>
