<script setup lang="ts">
/**
 * 设置面板 ·「资源管理」(#512，对齐 PC `ResourcesSettingsSection.vue` 680 行 +
 * `ResourceUploadDialog.vue` + `ResourcePreviewModal.vue`)。
 *
 * 与 PC **能力一一对齐**：团队切换 / 四维筛选（路径前缀、类型、来源、关键词）/ 分页加载更多 /
 * 多文件上传（路径前缀规则、前端预校验、逐条结果）/ 预览（图片、PDF、文本）/ 删除（二次确认）/
 * 复制资源 ID / 计数（共 N 条 或 已加载 N 条）/ 刷新。
 *
 * 形态按手机屏重排（不搬 PC 的七列表格与弹窗）：
 * - 表格 → 竖排卡片（文件名 + 完整路径 + 说明 + 类型·大小·来源·时间）；
 * - 弹窗 → 页内分区（上传表单、预览区都在同一滚动流里，返回键不会被模态层挡住）；
 * - 拖拽区 → `<input type="file" multiple>`（手机没有拖拽语义，硬留一个「拖拽到此处」只会误导）。
 *
 * 纯规则与安全基线**全部复用 PC 模块**，不重写一套：
 * - `components/settings/resourcePreview.ts`：`resolvePreviewKind` / `resolveEffectiveKind` /
 *   `isSourceOnlyKind` / `formatBytes`。文本一律按源码 `<pre>` 展示、永不 innerHTML；
 *   PDF 必须由回包 `Content-Type` 自证，否则降级（同源 blob 进 `<iframe>` 是可执行面）。
 * - `components/settings/resourceUploadRules.ts`：`validateSelectedFiles`（空文件 / 超 50MB 预校验）、
 *   `buildResourcePath`（以 `/` 结尾按目录前缀；多文件一律按前缀）。
 *
 * 与 PC 的**一处有意差异**：PC 筛选是 300ms 防抖（每敲一个字都可能发请求）；手机端改为
 * `change`（输入框失焦 / 回车，下拉选中即触发）+ 显式「刷新」。理由：移动网络下按键级请求
 * 既费流量又让列表在打字过程中反复跳动，而 `change` 的语义足够（用户停止输入才查询）。
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import {
  deleteResource,
  fetchResourceContent,
  getAgentsByTeamId,
  listResources,
  uploadResource,
  type ResourceItem,
} from '../../../../api';
import type { AgentInfo } from '../../../../types';
import { loadTeams, preferredTeamId, setPreferredTeamId, teams as teamStoreTeams } from '../../../../teamStore';
import {
  formatBytes,
  isSourceOnlyKind,
  resolveEffectiveKind,
  resolvePreviewKind,
  type ResourcePreviewKind,
} from '../../../../components/settings/resourcePreview';
import {
  buildResourcePath,
  MAX_RESOURCE_SIZE_MB,
  validateSelectedFiles,
} from '../../../../components/settings/resourceUploadRules';
import SettingsSection from '../SettingsSection.vue';

const emit = defineEmits<{
  notify: [message: string, tone?: 'error'];
}>();

const { t } = useI18n();

/** 与 PC 同值（`ResourcesSettingsSection.PAGE_SIZE`）：一页 50 条，够手机滚很久。 */
const PAGE_SIZE = 50;
/** 文本预览上限，与 PC `ResourcePreviewModal.MAX_TEXT_PREVIEW_BYTES` 同值。 */
const MAX_TEXT_PREVIEW_BYTES = 512 * 1024;

const MIME_FILTERS = computed(() => [
  { value: '', label: t('settings.resources.mimeAll') },
  { value: 'image/', label: t('settings.resources.mimeImage') },
  { value: 'text/', label: t('settings.resources.mimeText') },
  { value: 'application/pdf', label: t('settings.resources.mimePdf') },
]);

const maxSizeLabel = `${MAX_RESOURCE_SIZE_MB} MB`;

const teams = teamStoreTeams;
const selectedTeamId = ref<number | null>(null);
const agents = ref<AgentInfo[]>([]);

const items = ref<ResourceItem[]>([]);
const total = ref<number | null>(null);
const hasMore = ref(false);
const isLoading = ref(false);
const listError = ref('');

const filtersOpen = ref(false);
const prefixFilter = ref('');
const mimeFilter = ref('');
const creatorFilter = ref('');
const keywordFilter = ref('');

const pendingDeleteId = ref<number | null>(null);

// ── 上传（多文件，逐条结果，与 PC `ResourceUploadDialog` 同语义）──
const uploadOpen = ref(false);
const uploadFiles = ref<File[]>([]);
const uploadPath = ref('');
const uploadDescription = ref('');
const uploadBusy = ref(false);
const uploadCurrent = ref(0);
const uploadTotal = ref(0);
const uploadSuccess = ref(0);
const uploadFailures = ref<Array<{ fileName: string; message: string }>>([]);

// ── 预览 ──
const previewTarget = ref<ResourceItem | null>(null);
const previewKind = ref<ResourcePreviewKind>('download');
const previewContentType = ref('');
const previewServerFileName = ref('');
const previewText = ref('');
const previewTextTruncated = ref(false);
const previewObjectUrl = ref('');
const previewLoading = ref(false);
const previewError = ref('');
const previewFailedFetch = ref(false);

const agentNamesById = computed(() => {
  const map = new Map<number, string>();
  for (const agent of agents.value) {
    if (typeof agent.id === 'number') {
      map.set(agent.id, agent.name);
    }
  }
  return map;
});

const teamSelectValue = computed(() => (selectedTeamId.value === null ? '' : String(selectedTeamId.value)));

const hasFilters = computed(
  () => Boolean(prefixFilter.value || mimeFilter.value || creatorFilter.value || keywordFilter.value),
);

const totalLabel = computed(() => (
  total.value === null
    ? t('settings.resources.loadedCount', { count: items.value.length })
    : t('settings.resources.totalCount', { count: total.value })
));

const uploadIssues = computed(() => validateSelectedFiles(uploadFiles.value));
const uploadBlockingIssue = computed(
  () => uploadIssues.value.find((issue) => issue.code === 'too-large') ?? null,
);
const canUpload = computed(() => Boolean(
  selectedTeamId.value !== null
  && uploadFiles.value.length > 0
  && !uploadBusy.value
  && !uploadBlockingIssue.value,
));

const previewFileName = computed(() => {
  const fallback = (previewTarget.value?.resource_path ?? '').split('/').pop() ?? '';
  return previewServerFileName.value || fallback;
});

const previewSourceOnly = computed(() => {
  const resource = previewTarget.value;
  if (!resource) {
    return false;
  }
  return isSourceOnlyKind(previewContentType.value || resource.mime_type, resource.resource_path);
});

function fileNameOf(resourcePath: string): string {
  return resourcePath.split('/').pop() || resourcePath;
}

function formatTimestamp(value: string): string {
  if (!value) {
    return '-';
  }
  // 与 PC 同一口径：后端给 ISO 串，展示到秒即可，不做时区换算（`replace('T',' ')` + 截 19 位）。
  return value.replace('T', ' ').slice(0, 19);
}

function creatorLabel(creatorId: number): string {
  if (creatorId === -1) {
    return t('settings.resources.creatorOperator');
  }
  return agentNamesById.value.get(creatorId) ?? t('settings.resources.creatorUnknown', { id: creatorId });
}

/**
 * 预校验问题的文案。
 *
 * 注意这里**没有照抄 PC**：PC `ResourceUploadDialog.issueMessage()` 把 `name` 传成了
 * `issue.detail`，而 `uploadTooLarge` 的模板是「「{name}」（{detail}）超过单文件上限 {max}」，
 * PC 又没传 `detail` ⇒ 超限时渲染成「「60.0 MB」（）超过单文件上限 50 MB。」（文件名丢了、
 * 括号空着）。手机端按模板原意传全三样，超限提示才能指认是哪个文件。
 */
function issueMessage(issue: { code: 'empty' | 'too-large'; fileName: string; detail: string }): string {
  return issue.code === 'empty'
    ? t('settings.resources.uploadEmptyFile', { name: issue.fileName })
    : t('settings.resources.uploadTooLarge', {
      name: issue.fileName,
      detail: issue.detail,
      max: maxSizeLabel,
    });
}

function reasonOf(error: unknown): string {
  return error instanceof Error && error.message ? error.message : '';
}

async function loadAgents(teamId: number): Promise<void> {
  try {
    agents.value = await getAgentsByTeamId(teamId);
  } catch (error) {
    // 来源列只是展示优化：拉不到成员列表时降级成「成员 #ID」，不影响资源功能（PC 同）。
    console.error('[mobile][settings] load agents for resources failed', error);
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
  isLoading.value = true;
  listError.value = '';
  try {
    const result = await listResources(teamId, {
      prefix: prefixFilter.value.trim() || undefined,
      mimeType: mimeFilter.value || undefined,
      creatorId: creatorFilter.value === '' ? null : Number(creatorFilter.value),
      keyword: keywordFilter.value.trim() || undefined,
      limit: PAGE_SIZE,
      offset: append ? items.value.length : 0,
    });
    items.value = append ? [...items.value, ...result.items] : result.items;
    total.value = result.total;
    hasMore.value = result.hasMore;
  } catch (error) {
    console.error('[mobile][settings] load resources failed', error);
    if (!append) {
      items.value = [];
      total.value = null;
      hasMore.value = false;
    }
    listError.value = reasonOf(error) || t('settings.resources.loadFailed');
  } finally {
    isLoading.value = false;
  }
}

async function selectTeam(value: string): Promise<void> {
  const next = value === '' ? null : Number(value);
  if (next === selectedTeamId.value) {
    return;
  }
  selectedTeamId.value = next;
  setPreferredTeamId(next);
  closePreview();
  pendingDeleteId.value = null;
  if (next !== null) {
    await loadAgents(next);
  }
  await loadResources();
}

function clearFilters(): void {
  prefixFilter.value = '';
  mimeFilter.value = '';
  creatorFilter.value = '';
  keywordFilter.value = '';
  void loadResources();
}

// ── 预览 ──

function releasePreviewObjectUrl(): void {
  if (previewObjectUrl.value) {
    URL.revokeObjectURL(previewObjectUrl.value);
    previewObjectUrl.value = '';
  }
}

function resetPreviewState(): void {
  releasePreviewObjectUrl();
  previewContentType.value = '';
  previewServerFileName.value = '';
  previewText.value = '';
  previewTextTruncated.value = false;
  previewLoading.value = false;
  previewError.value = '';
  previewFailedFetch.value = false;
}

function closePreview(): void {
  resetPreviewState();
  previewTarget.value = null;
}

async function openPreview(resource: ResourceItem): Promise<void> {
  // 同一张卡片重复点：不重复拉流（否则前一个 ObjectURL 会被顶掉、图片闪一下）
  if (previewTarget.value?.id === resource.id && resource.team_id === selectedTeamId.value) {
    return;
  }
  resetPreviewState();
  previewTarget.value = resource;
  previewKind.value = resolvePreviewKind(resource.mime_type, resource.resource_path);
  if (previewKind.value === 'download') {
    // 不可预览类型不预拉内容：用户点「下载」时才取流，避免白拉一次几十 MB（PC 同）。
    return;
  }

  const teamId = selectedTeamId.value;
  if (teamId === null) {
    return;
  }

  previewLoading.value = true;
  try {
    const content = await fetchResourceContent(teamId, resource.id, { suppressGlobalError: true });
    previewContentType.value = content.contentType || resource.mime_type;
    previewServerFileName.value = content.fileName;

    // 初判只看元数据，回包类型才是 blob 的真实类型：pdf 必须由回包自证，否则降级。
    previewKind.value = resolveEffectiveKind(previewKind.value, content.contentType);

    if (previewKind.value === 'text') {
      const slice = content.blob.size > MAX_TEXT_PREVIEW_BYTES
        ? content.blob.slice(0, MAX_TEXT_PREVIEW_BYTES)
        : content.blob;
      previewText.value = await slice.text();
      previewTextTruncated.value = content.blob.size > MAX_TEXT_PREVIEW_BYTES;
      return;
    }

    if (previewKind.value === 'image' || previewKind.value === 'pdf') {
      previewObjectUrl.value = URL.createObjectURL(content.blob);
    }
  } catch (error) {
    console.error('[mobile][settings] fetch resource content failed', error);
    previewFailedFetch.value = true;
    previewError.value = reasonOf(error) || t('settings.resources.previewFailed');
  } finally {
    previewLoading.value = false;
  }
}

function handleImageError(): void {
  previewError.value = t('settings.resources.previewFailed');
  emit('notify', t('settings.resources.previewErrorTitle'), 'error');
}

/**
 * 下载走同一个鉴权 blob 通道（`requestBlob` 已带 token），`<a download>` 只指向 `blob:`，
 * 绝不指向后端地址——直连会把 token 拼进 URL。
 */
async function downloadResource(resource: ResourceItem | null): Promise<void> {
  const teamId = selectedTeamId.value;
  if (!resource || teamId === null) {
    return;
  }
  try {
    const content = await fetchResourceContent(teamId, resource.id, { suppressGlobalError: true });
    const url = URL.createObjectURL(content.blob);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = content.fileName || fileNameOf(resource.resource_path);
    anchor.style.display = 'none';
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    // 桌面壳是 WebKit 且下载交接异步，同步 revoke 有把下载取消掉的风险（PC 同处理）。
    setTimeout(() => URL.revokeObjectURL(url), 0);
  } catch (error) {
    console.error('[mobile][settings] download resource failed', error);
    emit('notify', reasonOf(error) || t('settings.resources.downloadFailed'), 'error');
  }
}

async function copyResourceId(resource: ResourceItem): Promise<void> {
  try {
    await navigator.clipboard.writeText(String(resource.id));
    emit('notify', t('settings.resources.copyIdSuccess', { id: resource.id }));
  } catch (error) {
    console.error('[mobile][settings] copy resource id failed', error);
    emit('notify', t('settings.resources.copyIdFailed'), 'error');
  }
}

// ── 删除 ──

async function confirmDelete(): Promise<void> {
  const targetId = pendingDeleteId.value;
  const teamId = selectedTeamId.value;
  pendingDeleteId.value = null;
  if (targetId === null || teamId === null) {
    return;
  }
  try {
    await deleteResource(teamId, targetId);
    emit('notify', t('settings.resources.deleteSuccess'));
    if (previewTarget.value?.id === targetId) {
      closePreview();
    }
    await loadResources();
  } catch (error) {
    console.error('[mobile][settings] delete resource failed', error);
    emit('notify', t('settings.feedback.actionFailed', { reason: reasonOf(error) || t('settings.resources.loadFailed') }), 'error');
  }
}

// ── 上传 ──

function addFiles(incoming: File[]): void {
  const existing = new Set(uploadFiles.value.map((file) => `${file.name}:${file.size}`));
  for (const file of incoming) {
    const key = `${file.name}:${file.size}`;
    if (!existing.has(key)) {
      uploadFiles.value.push(file);
      existing.add(key);
    }
  }
}

function onFileChange(event: Event): void {
  const input = event.target as HTMLInputElement;
  addFiles(Array.from(input.files ?? []));
  // 清空 value，否则再选同一个文件不触发 change（PC 同）
  input.value = '';
}

function removeUploadFile(index: number): void {
  uploadFiles.value.splice(index, 1);
}

function resetUploadForm(): void {
  uploadFiles.value = [];
  uploadPath.value = '';
  uploadDescription.value = '';
  uploadCurrent.value = 0;
  uploadTotal.value = 0;
  uploadSuccess.value = 0;
  uploadFailures.value = [];
}

async function submitUpload(): Promise<void> {
  const teamId = selectedTeamId.value;
  if (teamId === null || !canUpload.value) {
    return;
  }

  const multiple = uploadFiles.value.length > 1;
  uploadFailures.value = [];
  uploadSuccess.value = 0;

  // 空文件不提交，但要在结果里出现（否则用户以为漏处理了）
  for (const issue of uploadIssues.value.filter((entry) => entry.code === 'empty')) {
    uploadFailures.value.push({ fileName: issue.fileName, message: issueMessage(issue) });
  }

  const uploadable = uploadFiles.value.filter((file) => file.size > 0);
  uploadBusy.value = true;
  uploadTotal.value = uploadable.length;
  uploadCurrent.value = 0;

  for (const [index, file] of uploadable.entries()) {
    uploadCurrent.value = index + 1;
    try {
      await uploadResource(teamId, {
        file,
        resourcePath: buildResourcePath(uploadPath.value, file.name, multiple),
        description: uploadDescription.value,
      });
      uploadSuccess.value += 1;
    } catch (error) {
      console.error('[mobile][settings] upload resource failed', error);
      uploadFailures.value.push({
        fileName: file.name,
        message: reasonOf(error) || t('settings.resources.uploadFailed'),
      });
    }
  }

  uploadBusy.value = false;
  if (uploadSuccess.value > 0) {
    emit('notify', t('settings.resources.uploadSummary', {
      success: uploadSuccess.value,
      failed: uploadFailures.value.length,
    }));
    await loadResources();
  }
  if (uploadFailures.value.length === 0) {
    resetUploadForm();
    uploadOpen.value = false;
  }
}

onMounted(async () => {
  try {
    await loadTeams();
  } catch (error) {
    console.error('[mobile][settings] load teams for resources failed', error);
  }
  const preferred = preferredTeamId.value;
  const initial = (preferred !== null && teams.value.some((team) => team.id === preferred))
    ? preferred
    : teams.value[0]?.id ?? null;
  selectedTeamId.value = initial;
  if (initial !== null) {
    await loadAgents(initial);
  }
  await loadResources();
});

onBeforeUnmount(() => {
  releasePreviewObjectUrl();
});

const picker = ref<'team' | 'mime' | 'creator' | null>(null);

const selectedTeamName = computed(() => {
  const found = teams.value.find((team) => String(team.id) === teamSelectValue.value);
  return found?.name || t('settings.teams.noTeams');
});

const selectedMimeLabel = computed(
  () => MIME_FILTERS.value.find((option) => option.value === mimeFilter.value)?.label || mimeFilter.value,
);

const selectedCreatorLabel = computed(() => {
  if (!creatorFilter.value) {
    return t('settings.resources.creatorAll');
  }
  if (creatorFilter.value === '-1') {
    return t('settings.resources.creatorOperator');
  }
  const found = agents.value.find((a) => String(a.id) === creatorFilter.value);
  return found?.name || creatorFilter.value;
});
</script>

<template>
  <!-- iOS 二级选择页：团队 / 类型 / 创建者 -->
  <div v-if="picker === 'team'" class="mx-stack">
    <SettingsSection :title="t('settings.resources.teamLabel')">
      <button
        v-for="team in teams"
        :key="team.id"
        type="button"
        class="mx-menu-row mx-res-pick-row"
        :data-test="`team-option-${team.id}`"
        @click="selectTeam(String(team.id)); picker = null"
      >
        <span class="mx-menu-row__main">
          <span class="mx-menu-row__label">{{ team.name }}</span>
        </span>
        <span class="mx-menu-row__right">
          <span v-if="teamSelectValue === String(team.id)" class="mx-check-mark">✓</span>
        </span>
      </button>
      <button type="button" class="mx-cell-action" @click="picker = null">{{ t('common.cancel') }}</button>
    </SettingsSection>
  </div>

  <div v-else-if="picker === 'mime'" class="mx-stack">
    <SettingsSection :title="t('settings.resources.filterMime')">
      <button
        v-for="option in MIME_FILTERS"
        :key="option.value"
        type="button"
        class="mx-menu-row mx-res-pick-row"
        :data-test="`mime-option-${option.value || 'all'}`"
        @click="mimeFilter = option.value; picker = null; loadResources()"
      >
        <span class="mx-menu-row__main">
          <span class="mx-menu-row__label">{{ option.label }}</span>
        </span>
        <span class="mx-menu-row__right">
          <span v-if="mimeFilter === option.value" class="mx-check-mark">✓</span>
        </span>
      </button>
      <button type="button" class="mx-cell-action" @click="picker = null">{{ t('common.cancel') }}</button>
    </SettingsSection>
  </div>

  <div v-else-if="picker === 'creator'" class="mx-stack">
    <SettingsSection :title="t('settings.resources.filterCreator')">
      <button
        type="button"
        class="mx-menu-row mx-res-pick-row"
        data-test="creator-option-all"
        @click="creatorFilter = ''; picker = null; loadResources()"
      >
        <span class="mx-menu-row__main">
          <span class="mx-menu-row__label">{{ t('settings.resources.creatorAll') }}</span>
        </span>
        <span class="mx-menu-row__right">
          <span v-if="creatorFilter === ''" class="mx-check-mark">✓</span>
        </span>
      </button>
      <button
        type="button"
        class="mx-menu-row mx-res-pick-row"
        data-test="creator-option--1"
        @click="creatorFilter = '-1'; picker = null; loadResources()"
      >
        <span class="mx-menu-row__main">
          <span class="mx-menu-row__label">{{ t('settings.resources.creatorOperator') }}</span>
        </span>
        <span class="mx-menu-row__right">
          <span v-if="creatorFilter === '-1'" class="mx-check-mark">✓</span>
        </span>
      </button>
      <button
        v-for="agent in agents"
        :key="agent.id ?? agent.name"
        type="button"
        class="mx-menu-row mx-res-pick-row"
        :data-test="`creator-option-${agent.id}`"
        @click="creatorFilter = String(agent.id); picker = null; loadResources()"
      >
        <span class="mx-menu-row__main">
          <span class="mx-menu-row__label">{{ agent.name }}</span>
        </span>
        <span class="mx-menu-row__right">
          <span v-if="creatorFilter === String(agent.id)" class="mx-check-mark">✓</span>
        </span>
      </button>
      <button type="button" class="mx-cell-action" @click="picker = null">{{ t('common.cancel') }}</button>
    </SettingsSection>
  </div>

  <div v-else class="mx-stack">
    <SettingsSection :title="t('settings.resources.title')">
      <div class="mx-panel-block">
        <button type="button" class="mx-kv-row mx-kv-row--link" data-test="team-select" @click="picker = 'team'">
          <span class="mx-kv-row__label">{{ t('settings.resources.teamLabel') }}</span>
          <span class="mx-kv-row__right">
            <span class="mx-kv-row__value">{{ selectedTeamName }}</span>
            <span class="mx-kv-row__chevron" aria-hidden="true">›</span>
          </span>
        </button>

        <div class="mx-kv-row">
          <span class="mx-kv-row__label" data-test="total-label">{{ totalLabel }}</span>
          <div class="mx-res-inline-actions">
            <button type="button" class="mx-res-link" data-test="toggle-filters" @click="filtersOpen = !filtersOpen">
              {{ filtersOpen ? t('common.collapse') : t('common.filter') }}
            </button>
            <button v-if="hasFilters" type="button" class="mx-res-link" data-test="clear-filters" @click="clearFilters()">
              {{ t('settings.resources.clearFilters') }}
            </button>
            <button type="button" class="mx-res-link" data-test="refresh" :disabled="isLoading" @click="loadResources()">
              {{ t('common.refresh') }}
            </button>
          </div>
        </div>

        <!-- 筛选：四个维度与 PC 同（路径前缀 / 类型 / 来源 / 关键词） -->
        <template v-if="filtersOpen">
          <label class="mx-kv-row">
            <span class="mx-kv-row__label">{{ t('settings.resources.filterPrefix') }}</span>
            <input
              v-model="prefixFilter"
              class="mx-kv-row__input"
              data-test="filter-prefix"
              type="text"
              :placeholder="t('settings.resources.filterPrefixPlaceholder')"
              @change="loadResources()"
            />
          </label>
          <button type="button" class="mx-kv-row mx-kv-row--link" data-test="filter-mime" @click="picker = 'mime'">
            <span class="mx-kv-row__label">{{ t('settings.resources.filterMime') }}</span>
            <span class="mx-kv-row__right">
              <span class="mx-kv-row__value">{{ selectedMimeLabel }}</span>
              <span class="mx-kv-row__chevron" aria-hidden="true">›</span>
            </span>
          </button>
          <button type="button" class="mx-kv-row mx-kv-row--link" data-test="filter-creator" @click="picker = 'creator'">
            <span class="mx-kv-row__label">{{ t('settings.resources.filterCreator') }}</span>
            <span class="mx-kv-row__right">
              <span class="mx-kv-row__value">{{ selectedCreatorLabel }}</span>
              <span class="mx-kv-row__chevron" aria-hidden="true">›</span>
            </span>
          </button>
          <label class="mx-kv-row">
            <span class="mx-kv-row__label">{{ t('settings.resources.filterKeyword') }}</span>
            <input
              v-model="keywordFilter"
              class="mx-kv-row__input"
              data-test="filter-keyword"
              type="search"
              :placeholder="t('settings.resources.filterKeywordPlaceholder')"
              @change="loadResources()"
            />
          </label>
        </template>

        <!-- 列表 -->
        <p v-if="isLoading && !items.length" class="mx-empty" data-test="list-loading">{{ t('common.loading') }}</p>

        <template v-else-if="listError">
          <p class="mx-inline-error" data-test="list-error">{{ listError }}</p>
          <button type="button" class="mx-cell-action mx-cell-action--primary" data-test="list-retry" @click="loadResources()">
            {{ t('settings.feedback.retry') }}
          </button>
        </template>

        <p v-else-if="!items.length" class="mx-empty" data-test="list-empty">{{ t('settings.resources.empty') }}</p>

        <template v-else>
          <div
            v-for="item in items"
            :key="item.id"
            class="mx-panel-line mx-panel-line--stack"
            :data-test="`resource-${item.id}`"
          >
            <div class="mx-panel-line__text">
              <span class="mx-panel-line__label">{{ fileNameOf(item.resource_path) }}</span>
              <span class="mx-panel-line__note">{{ item.resource_path }}</span>
              <span v-if="item.description" class="mx-panel-line__note">{{ item.description }}</span>
              <span class="mx-panel-line__note">
                {{ item.mime_type || '-' }} · {{ formatBytes(item.size_bytes) }} ·
                {{ creatorLabel(item.creator_id) }} · {{ formatTimestamp(item.created_at) }}
              </span>
            </div>
            <div class="mx-res-inline-actions">
              <button
                type="button"
                class="mx-chip"
                :data-test="`copy-id-${item.id}`"
                :title="t('settings.resources.copyId')"
                @click="copyResourceId(item)"
              >
                #{{ item.id }}
              </button>
              <button type="button" class="mx-res-link" :data-test="`preview-${item.id}`" @click="openPreview(item)">
                {{ t('settings.resources.preview') }}
              </button>
              <template v-if="pendingDeleteId === item.id">
                <button type="button" class="mx-inline-link--danger" :data-test="`delete-confirm-${item.id}`" @click="confirmDelete()">
                  {{ t('common.delete') }}
                </button>
                <button type="button" class="mx-res-link" :data-test="`delete-cancel-${item.id}`" @click="pendingDeleteId = null">
                  {{ t('common.cancel') }}
                </button>
              </template>
              <button v-else type="button" class="mx-inline-link--danger" :data-test="`delete-${item.id}`" @click="pendingDeleteId = item.id">
                {{ t('common.delete') }}
              </button>
            </div>
            <p v-if="pendingDeleteId === item.id" class="mx-inline-error" :data-test="`delete-hint-${item.id}`">
              {{ t('settings.resources.deleteMessage', { path: fileNameOf(item.resource_path) }) }}
            </p>
          </div>

          <button
            v-if="hasMore"
            type="button"
            class="mx-cell-action mx-cell-action--primary"
            data-test="load-more"
            :disabled="isLoading"
            @click="loadResources({ append: true })"
          >
            {{ isLoading ? t('common.loading') : t('settings.resources.loadMore') }}
          </button>
        </template>
      </div>
    </SettingsSection>

    <!-- 上传 -->
    <SettingsSection :title="t('settings.resources.uploadTitle')">
      <div class="mx-panel-block">
        <button type="button" class="mx-text-action-row" data-test="toggle-upload" @click="uploadOpen = !uploadOpen">
          {{ uploadOpen ? t('common.collapse') : t('settings.resources.upload') }}
        </button>

        <template v-if="uploadOpen">
          <div class="mx-kv-row">
            <label class="mx-file-picker">
              <input
                class="mx-file-input"
                data-test="upload-file"
                type="file"
                multiple
                :disabled="uploadBusy"
                @change="onFileChange"
              />
              <span class="mx-res-link">{{ t('settings.resources.chooseFile') }}</span>
            </label>
            <span class="mx-field__hint">{{ t('settings.resources.uploadDropHint', { max: maxSizeLabel }) }}</span>
          </div>

          <div v-for="(file, index) in uploadFiles" :key="`${file.name}:${file.size}`" class="mx-panel-line">
            <div class="mx-panel-line__text">
              <span class="mx-panel-line__label">{{ file.name }}</span>
              <span class="mx-panel-line__note">{{ formatBytes(file.size) }}</span>
            </div>
            <button
              type="button"
              class="mx-chip"
              :data-test="`remove-file-${index}`"
              :disabled="uploadBusy"
              @click="removeUploadFile(index)"
            >
              {{ t('common.remove') }}
            </button>
          </div>

          <p v-if="uploadBlockingIssue" class="mx-inline-error" data-test="upload-blocking">{{ issueMessage(uploadBlockingIssue) }}</p>

          <label class="mx-kv-row">
            <span class="mx-kv-row__label">{{ t('settings.resources.uploadPathLabel') }}</span>
            <input
              v-model="uploadPath"
              class="mx-kv-row__input"
              data-test="upload-path"
              type="text"
              :placeholder="t('settings.resources.uploadPathPlaceholder')"
            />
          </label>
          <p class="mx-panel-note">{{ t('settings.resources.uploadPathHelp') }}</p>

          <label class="mx-kv-row">
            <span class="mx-kv-row__label">{{ t('settings.resources.uploadDescriptionLabel') }}</span>
            <input
              v-model="uploadDescription"
              class="mx-kv-row__input"
              data-test="upload-description"
              type="text"
              :placeholder="t('settings.resources.uploadDescriptionPlaceholder')"
            />
          </label>

          <p v-if="uploadBusy" class="mx-panel-line__note mx-upload-progress" data-test="upload-progress">
            {{ t('settings.resources.uploading', { current: uploadCurrent, total: uploadTotal }) }}
          </p>

          <p
            v-if="!uploadBusy && (uploadSuccess || uploadFailures.length)"
            class="mx-panel-line__note mx-upload-progress"
            data-test="upload-summary"
          >
            {{ t('settings.resources.uploadSummary', { success: uploadSuccess, failed: uploadFailures.length }) }}
          </p>

          <p
            v-for="failure in uploadFailures"
            :key="`${failure.fileName}:${failure.message}`"
            class="mx-inline-error"
            data-test="upload-failure"
          >
            {{ failure.fileName }}：{{ failure.message }}
          </p>

          <button
            type="button"
            class="mx-cell-action mx-cell-action--primary"
            data-test="upload-submit"
            :disabled="!canUpload"
            @click="submitUpload()"
          >
            {{ uploadBusy ? t('settings.resources.uploadingShort') : t('settings.resources.upload') }}
          </button>
          <button type="button" class="mx-cell-action" :disabled="uploadBusy" @click="uploadOpen = false">
            {{ t('common.cancel') }}
          </button>
        </template>
      </div>
    </SettingsSection>

    <!-- 预览（底部弹出层） -->
    <div v-if="previewTarget" class="mx-preview-overlay" @click.self="closePreview()">
      <div class="mx-preview-sheet" data-test="preview-panel" role="dialog" aria-modal="true">
        <div class="mx-preview-sheet__header">
          <div class="mx-panel-line__text">
            <span class="mx-panel-line__label">{{ fileNameOf(previewTarget.resource_path) }}</span>
            <span class="mx-panel-line__note">{{ previewTarget.resource_path }}</span>
          </div>
          <button type="button" class="mx-res-link" data-test="preview-close" @click="closePreview()">
            {{ t('common.close') }}
          </button>
        </div>

        <div class="mx-preview-sheet__body">
          <div class="mx-chip-row mx-resource-chips">
            <span class="mx-chip" data-test="preview-mime">{{ previewContentType || previewTarget.mime_type || '-' }}</span>
            <span class="mx-chip">{{ formatBytes(previewTarget.size_bytes) }}</span>
            <span v-if="previewTarget.creator_id === -1" class="mx-chip">{{ t('settings.resources.creatorOperator') }}</span>
            <span v-if="previewSourceOnly" class="mx-chip" data-test="preview-source-only">
              {{ t('settings.resources.sourceOnlyBadge') }}
            </span>
          </div>

          <p v-if="previewLoading" class="mx-empty" data-test="preview-loading">{{ t('common.loading') }}</p>

          <template v-else-if="previewError && previewFailedFetch">
            <p class="mx-inline-error" data-test="preview-error">{{ previewError }}</p>
          </template>

          <template v-else>
            <div v-if="previewKind === 'image'" class="mx-preview-canvas">
              <img
                v-if="previewObjectUrl"
                class="mx-preview-image"
                :src="previewObjectUrl"
                :alt="previewFileName"
                data-test="preview-image"
                @error="handleImageError"
              />
              <p v-if="previewError" class="mx-inline-error" data-test="preview-image-error">{{ previewError }}</p>
            </div>

            <div v-else-if="previewKind === 'pdf'" class="mx-preview-canvas">
              <iframe
                v-if="previewObjectUrl"
                class="mx-preview-pdf"
                :src="previewObjectUrl"
                :title="previewFileName"
                data-test="preview-pdf"
              />
            </div>

            <div v-else-if="previewKind === 'text'" class="mx-preview-text-wrap">
              <pre class="mx-pre" data-test="preview-text">{{ previewText }}</pre>
              <p v-if="previewTextTruncated" class="mx-panel-line__note" data-test="preview-truncated">
                {{ t('settings.resources.textTruncated') }}
              </p>
            </div>

            <p v-else class="mx-empty" data-test="preview-none">{{ t('settings.resources.noPreview') }}</p>
          </template>
        </div>

        <button type="button" class="mx-cell-action mx-cell-action--primary" data-test="preview-download" @click="downloadResource(previewTarget)">
          {{ t('settings.resources.download') }}
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.mx-stack {
  display: flex;
  flex-direction: column;
}

.mx-res-pick-row {
  padding-right: 14px;
}

.mx-res-inline-actions {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 14px;
}

.mx-res-link {
  border: 0;
  background: transparent;
  color: var(--state-info);
  font-family: inherit;
  font-size: 0.86rem;
  font-weight: 500;
  padding: 2px 0;
  cursor: pointer;
}

.mx-res-link:disabled {
  opacity: 0.45;
  cursor: default;
}

/* 字段下的一句说明（路径前缀规则等），字号跟行内注释一致 */
.mx-field__hint {
  color: var(--text-tertiary);
  font-size: 0.76rem;
  line-height: 1.5;
}

/* 卡片里嵌 chip 行时不需要再画一条分割线（外层 `mx-panel-actions` 已经有了） */
.mx-resource-chips {
  padding: 0;
  border-top: 0;
}

/* 视觉隐藏但仍可点：点 label 会转发到 input */
.mx-file-picker {
  display: block;
  cursor: pointer;
}

/* span 是行内元素，`mx-btn` 的 width:100% 对它不生效，必须显式撑成块 */
.mx-file-picker .mx-btn {
  display: flex;
  align-items: center;
  justify-content: center;
  box-sizing: border-box;
}

.mx-file-input {
  position: absolute;
  width: 1px;
  height: 1px;
  margin: -1px;
  padding: 0;
  border: 0;
  opacity: 0;
  overflow: hidden;
}

.mx-upload-progress {
  padding: 0 14px 6px;
}

.mx-preview-canvas {
  padding: 12px 14px;
  border-top: 1px solid var(--border-subtle);
}

.mx-preview-image {
  display: block;
  max-width: 100%;
  border-radius: 12px;
}

.mx-preview-pdf {
  display: block;
  width: 100%;
  height: 60vh;
  border: 1px solid var(--border-subtle);
  border-radius: 12px;
  background: var(--surface-panel-muted);
}

.mx-preview-text-wrap {
  padding: 12px 14px;
  border-top: 1px solid var(--border-subtle);
}

.mx-pre {
  margin: 0;
  padding: 10px 12px;
  border-radius: 10px;
  background: var(--surface-panel-muted);
  color: var(--text-primary);
  font-size: 0.76rem;
  line-height: 1.5;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  max-height: 320px;
  overflow: auto;
}

.mx-preview-overlay {
  position: fixed;
  inset: 0;
  z-index: 60;
  display: flex;
  flex-direction: column;
  justify-content: flex-end;
  /* 横屏左右安全区：加在覆盖层上——背景（含蒙版）照旧铺满到屏幕边缘，
     面板作为 flex 子元素被内缩进安全区。无刘海设备为 0px，与其他场景一致。 */
  padding-left: var(--mx-safe-left);
  padding-right: var(--mx-safe-right);
  background: rgba(5, 10, 18, 0.65);
  backdrop-filter: blur(4px);
}

.mx-preview-sheet {
  display: flex;
  flex-direction: column;
  max-height: 85vh;
  background: var(--surface-panel);
  border-top: 1px solid var(--border-subtle);
  border-radius: 18px 18px 0 0;
  padding-bottom: max(10px, env(safe-area-inset-bottom, 0px));
  overflow: hidden;
}

.mx-preview-sheet__header {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 14px 16px;
  border-bottom: 1px solid var(--border-subtle);
}

.mx-preview-sheet__body {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
}
</style>
