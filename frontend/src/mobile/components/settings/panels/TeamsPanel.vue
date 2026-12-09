<script setup lang="ts">
/**
 * 设置面板 ·「团队管理」(#512，对齐 PC `TeamsSettingsSection.vue` 1061 行)。
 *
 * PC 由三块拼成：团队列表（启用/停用分组 + 每队指标卡）/ 团队详情（信息编辑 + 组织树 +
 * 删除 + 清数据）/ 新建团队（`TeamCreateSection`）。手机端保留同一套动作，形态改为
 * 「列表 ⇄ 详情 ⇄ 新建」三个面板内视图，组织树见 `teams/TeamOrgTree.vue`。
 *
 * 对齐要点：
 * - 列表按 `enabled` 分两组，每队显示 成员/部门/聊天室/组织层级 四个计数（+ 有离岗才显示离岗数），
 *   计数复用 PC 的 `useTeamSummaries`（同一份口径，不另算一套）。
 * - 启停、删除都要二次确认；启停确认后调 `setTeamEnabled` 并重载。
 * - 团队信息保存走 `updateTeam({name, working_directory, config: {...原 config, slogan, rules}})` ——
 *   **config 是合并而不是覆盖**（PC 用 `...(selectedTeamDetail.config || {})`），写错会抹掉别的配置。
 * - 清空数据分两种范围：团队全量（`clearTeamData`）与单个成员（`clearAgentData`），
 *   先选范围再确认（PC 的 `ClearDataChoiceDialog` 同）。
 */
import { computed, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import {
  clearAgentData,
  clearTeamData,
  createTeam,
  deleteTeam,
  getTeamDetail,
  setTeamEnabled,
  updateTeam,
} from '../../../../api';
import type { TeamDetail, TeamSummary } from '../../../../types';
import { displayName } from '../../../../utils';
import { loadTeams, teams as teamStoreTeams } from '../../../../teamStore';
import { useTeamSummaries } from '../../../../composables/useTeamSummaries';
import SettingsSection from '../SettingsSection.vue';
import SettingsToggle from '../SettingsToggle.vue';
import TeamOrgTree from './teams/TeamOrgTree.vue';

const emit = defineEmits<{
  notify: [message: string, tone?: 'error'];
  subpageTitle: [title: string];
}>();

const { t } = useI18n();

type View = { kind: 'list' } | { kind: 'detail'; teamId: number } | { kind: 'create' };
const view = ref<View>({ kind: 'list' });

const orgTreeRef = ref<InstanceType<typeof TeamOrgTree> | null>(null);
const orgSubpageTitle = ref('');

const currentSubpageTitle = computed(() => {
  if (view.value.kind === 'create') {
    return t('settings.teams.newTeam');
  }
  if (view.value.kind === 'detail') {
    if (orgSubpageTitle.value) {
      return orgSubpageTitle.value;
    }
    return detail.value ? displayName(detail.value) : t('settings.nav.teams');
  }
  return '';
});

watch(currentSubpageTitle, (title) => {
  emit('subpageTitle', title);
}, { immediate: true });

function handleBack(): boolean {
  if (view.value.kind === 'detail' && orgTreeRef.value?.handleBack()) {
    return true;
  }
  if (view.value.kind === 'list') {
    return false;
  }
  backToList();
  return true;
}

defineExpose({ handleBack });

const teams = teamStoreTeams;
const listLoading = ref(false);
const listFailed = ref(false);
const { loadTeamSummaries, teamSummaries } = useTeamSummaries(teams);

const enabledTeams = computed(() => teams.value.filter((team) => team.enabled));
const disabledTeams = computed(() => teams.value.filter((team) => !team.enabled));

/** 启停中/删除中的团队 id（按钮禁用，避免连点）。 */
const pendingTeamId = ref<number | null>(null);
/** 内联确认：启停 / 删除 / 清空范围。 */
const confirming = ref<
  | { kind: 'toggle'; teamId: number; teamName: string; next: boolean }
  | { kind: 'delete'; teamId: number }
  | { kind: 'clearScope'; teamId: number }
  | { kind: 'clearTeam'; teamId: number; teamName: string }
  | { kind: 'clearAgent'; teamId: number; agentId: number; agentName: string }
  | null
>(null);

// ── 详情 ──
const detail = ref<TeamDetail | null>(null);
const detailLoading = ref(false);
const detailError = ref('');
const infoDraft = ref({ name: '', workingDirectory: '', slogan: '', rules: '' });
const savingInfo = ref(false);

const hasInfoChanges = computed(() => {
  if (!detail.value) {
    return false;
  }
  return (
    infoDraft.value.name.trim() !== (detail.value.name ?? '').trim()
    || infoDraft.value.workingDirectory !== (detail.value.working_directory ?? '')
    || infoDraft.value.slogan !== String(detail.value.config?.slogan ?? '')
    || infoDraft.value.rules !== String(detail.value.config?.rules ?? '')
  );
});

// ── 新建 ──
const createDraft = ref({ name: '', workingDirectory: '', slogan: '', rules: '' });
const creating = ref(false);
const createConfirming = ref(false);
const canCreate = computed(() => createDraft.value.name.trim().length > 0 && !creating.value);

function reasonOf(error: unknown): string {
  return error instanceof Error && error.message ? error.message : String(error);
}

async function loadList(): Promise<void> {
  listLoading.value = true;
  listFailed.value = false;
  try {
    await loadTeams();
    await loadTeamSummaries();
    listFailed.value = teams.value.length === 0 && listFailed.value;
  } catch (error) {
    console.error('[mobile][settings] load teams failed', error);
    listFailed.value = true;
  } finally {
    listLoading.value = false;
  }
}

function buildInfoDraft(source: TeamDetail): { name: string; workingDirectory: string; slogan: string; rules: string } {
  return {
    name: source.name ?? '',
    workingDirectory: source.working_directory ?? '',
    slogan: String(source.config?.slogan ?? ''),
    rules: String(source.config?.rules ?? ''),
  };
}

async function openDetail(teamId: number): Promise<void> {
  view.value = { kind: 'detail', teamId };
  detail.value = null;
  detailError.value = '';
  detailLoading.value = true;
  confirming.value = null;
  try {
    const loaded = await getTeamDetail(teamId);
    detail.value = loaded;
    infoDraft.value = buildInfoDraft(loaded);
  } catch (error) {
    console.error('[mobile][settings] load team detail failed', error);
    detailError.value = t('settings.teams.loadFailed');
  } finally {
    detailLoading.value = false;
  }
}

function backToList(): void {
  view.value = { kind: 'list' };
  detail.value = null;
  confirming.value = null;
  void loadList();
}

async function saveInfo(): Promise<void> {
  if (!detail.value || !hasInfoChanges.value || savingInfo.value) {
    return;
  }
  savingInfo.value = true;
  try {
    await updateTeam(detail.value.id, {
      name: infoDraft.value.name.trim(),
      working_directory: infoDraft.value.workingDirectory,
      // config 合并而非覆盖：否则会把 team 的其它配置整块抹掉（PC 同）
      config: {
        ...(detail.value.config || {}),
        slogan: infoDraft.value.slogan,
        rules: infoDraft.value.rules,
      },
    });
    emit('notify', t('settings.page.teamSaved'));
    await openDetail(detail.value.id);
  } catch (error) {
    console.error('[mobile][settings] save team info failed', error);
    emit('notify', t('settings.page.teamSaveFailed'), 'error');
  } finally {
    savingInfo.value = false;
  }
}

function resetInfoDraft(): void {
  if (!detail.value) {
    return;
  }
  infoDraft.value = buildInfoDraft(detail.value);
}

async function confirmToggle(): Promise<void> {
  const pending = confirming.value;
  confirming.value = null;
  if (!pending || pending.kind !== 'toggle') {
    return;
  }
  pendingTeamId.value = pending.teamId;
  try {
    await setTeamEnabled(pending.teamId, pending.next);
    emit('notify', pending.next ? t('settings.page.teamEnabled') : t('settings.page.teamDisabled'));
    await loadTeams();
    if (view.value.kind === 'detail' && detail.value) {
      await openDetail(detail.value.id);
    }
  } catch (error) {
    console.error('[mobile][settings] toggle team failed', error);
    emit('notify', t('settings.feedback.actionFailed', { reason: reasonOf(error) }), 'error');
  } finally {
    pendingTeamId.value = null;
  }
}

async function confirmDeleteTeam(): Promise<void> {
  const pending = confirming.value;
  confirming.value = null;
  if (!pending || pending.kind !== 'delete') {
    return;
  }
  pendingTeamId.value = pending.teamId;
  try {
    await deleteTeam(pending.teamId);
    emit('notify', t('settings.page.teamDeleted'));
    backToList();
  } catch (error) {
    console.error('[mobile][settings] delete team failed', error);
    emit('notify', t('settings.feedback.actionFailed', { reason: reasonOf(error) }), 'error');
  } finally {
    pendingTeamId.value = null;
  }
}

async function confirmClearTeam(): Promise<void> {
  const pending = confirming.value;
  confirming.value = null;
  if (!pending || (pending.kind !== 'clearTeam' && pending.kind !== 'clearAgent')) {
    return;
  }
  try {
    if (pending.kind === 'clearTeam') {
      const result = await clearTeamData(pending.teamId);
      emit('notify', t('settings.page.clearDataSuccess', {
        name: pending.teamName,
        rooms: result.deleted.rooms,
        tasks: result.deleted.tasks,
        histories: result.deleted.histories,
        messages: result.deleted.messages,
        activities: result.deleted.activities,
      }));
    } else {
      await clearAgentData(pending.agentId);
      emit('notify', t('settings.page.clearDataSuccess', {
        name: pending.agentName,
        rooms: 0,
        tasks: 0,
        histories: 0,
        messages: 0,
        activities: 0,
      }));
    }
  } catch (error) {
    console.error('[mobile][settings] clear data failed', error);
    emit('notify', t('settings.feedback.actionFailed', { reason: reasonOf(error) }), 'error');
  }
}

function openCreate(): void {
  createDraft.value = { name: '', workingDirectory: '', slogan: '', rules: '' };
  createConfirming.value = false;
  confirming.value = null;
  view.value = { kind: 'create' };
}

async function confirmCreate(): Promise<void> {
  if (!canCreate.value) {
    return;
  }
  creating.value = true;
  createConfirming.value = false;
  try {
    const created = await createTeam({
      name: createDraft.value.name.trim(),
      working_directory: createDraft.value.workingDirectory.trim(),
      config: { slogan: createDraft.value.slogan.trim(), rules: createDraft.value.rules.trim() },
    });
    emit('notify', t('settings.teams.createSuccess'));
    await loadTeams();
    await openDetail(created.id);
  } catch (error) {
    console.error('[mobile][settings] create team failed', error);
    emit('notify', t('settings.teams.createFailed'), 'error');
  } finally {
    creating.value = false;
  }
}

function summaryOf(teamId: number) {
  return teamSummaries.value[teamId] ?? null;
}

/** 与 PC 同：`YYYY-MM-DD HH:mm:ss`，解析失败则原样截断显示。 */
function formatDateTime(value: string): string {
  if (!value) {
    return t('common.unknown');
  }
  const normalized = value.includes('T') ? value : value.replace(' ', 'T');
  const date = new Date(normalized);
  if (Number.isNaN(date.getTime())) {
    return value.replace('T', ' ').split('.')[0];
  }
  return new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  }).format(date);
}

function memberOptions() {
  return (detail.value?.members ?? []).map((member) => ({
    id: member.id,
    name: member.name,
  }));
}

onMounted(() => {
  void loadList();
});
</script>

<template>
  <div class="mx-stack">
    <!-- ═══ 新建团队 ═══ -->
    <template v-if="view.kind === 'create'">
      <SettingsSection :title="t('settings.teams.newTeam')">
        <div class="mx-panel-block">
          <label class="mx-kv-row">
            <span class="mx-kv-row__label">{{ t('team.name') }}</span>
            <input v-model="createDraft.name" class="mx-kv-row__input" data-test="create-name" type="text" />
          </label>
          <label class="mx-kv-row">
            <span class="mx-kv-row__label">{{ t('team.workDir') }}</span>
            <input v-model="createDraft.workingDirectory" class="mx-kv-row__input" data-test="create-dir" type="text" />
          </label>
          <label class="mx-kv-row">
            <span class="mx-kv-row__label">{{ t('team.slogan') }}</span>
            <input v-model="createDraft.slogan" class="mx-kv-row__input" type="text" />
          </label>
          <div class="mx-kv-textarea-wrap">
            <span class="mx-kv-row__label">{{ t('team.responsibility') }}</span>
            <textarea v-model="createDraft.rules" class="mx-kv-textarea" rows="4" />
          </div>

          <button
            type="button"
            class="mx-cell-action mx-cell-action--primary"
            data-test="create-submit"
            :disabled="!canCreate"
            @click="createConfirming = true"
          >
            {{ t('settings.teams.createBtn') }}
          </button>
          <button type="button" class="mx-cell-action" @click="backToList()">{{ t('common.cancel') }}</button>
          <!-- 新建也要确认（PC 的 createConfirm） -->
          <div v-if="createConfirming" class="mx-confirm" data-test="create-confirm">
            <p class="mx-panel-note">{{ t('settings.teams.createConfirmMsg') }}</p>
            <button type="button" class="mx-cell-action mx-cell-action--primary" data-test="create-confirm-ok" :disabled="creating" @click="confirmCreate()">
              {{ creating ? t('settings.teams.creating') : t('settings.teams.createConfirmBtn') }}
            </button>
            <button type="button" class="mx-cell-action" @click="createConfirming = false">{{ t('common.cancel') }}</button>
          </div>
        </div>
      </SettingsSection>
    </template>

    <!-- ═══ 团队详情 ═══ -->
    <template v-else-if="view.kind === 'detail'">
      <p v-if="detailLoading" class="mx-skeleton">{{ t('common.loading') }}</p>
      <p v-else-if="detailError" class="mx-inline-error">{{ detailError }}</p>

      <template v-else-if="detail">
        <SettingsSection v-show="!orgSubpageTitle">
          <div class="mx-panel-block">
            <div class="mx-panel-line">
              <div class="mx-panel-line__text">
                <span class="mx-panel-line__label">{{ t('settings.teams.enabled') }}</span>
                <span class="mx-panel-line__note">#{{ detail.id }}</span>
              </div>
              <SettingsToggle
                :model-value="Boolean(detail.enabled)"
                :label="displayName(detail)"
                :disabled="pendingTeamId === detail.id"
                data-test="detail-toggle"
                @update:model-value="confirming = { kind: 'toggle', teamId: detail.id, teamName: detail.name, next: $event }"
              />
            </div>
            <div v-if="confirming?.kind === 'toggle' && confirming.teamId === detail.id" class="mx-confirm" data-test="toggle-confirm">
              <p class="mx-panel-note">
                {{ confirming.next ? t('settings.page.toggleEnableMsg', { name: confirming.teamName }) : t('settings.page.toggleDisableMsg', { name: confirming.teamName }) }}
              </p>
              <button type="button" class="mx-cell-action mx-cell-action--primary" data-test="toggle-confirm-ok" @click="confirmToggle()">
                {{ confirming.next ? t('settings.page.toggleEnableBtn') : t('settings.page.toggleDisableBtn') }}
              </button>
              <button type="button" class="mx-cell-action" @click="confirming = null">{{ t('common.cancel') }}</button>
            </div>
          </div>
        </SettingsSection>

        <SettingsSection v-show="!orgSubpageTitle" :title="t('team.info')">
          <div class="mx-panel-block">
            <label class="mx-kv-row">
              <span class="mx-kv-row__label">{{ t('team.name') }}</span>
              <input v-model="infoDraft.name" class="mx-kv-row__input" data-test="info-name" type="text" />
            </label>
            <label class="mx-kv-row">
              <span class="mx-kv-row__label">{{ t('team.workDir') }}</span>
              <input v-model="infoDraft.workingDirectory" class="mx-kv-row__input" data-test="info-dir" type="text" />
            </label>
            <label class="mx-kv-row">
              <span class="mx-kv-row__label">{{ t('team.slogan') }}</span>
              <input v-model="infoDraft.slogan" class="mx-kv-row__input" data-test="info-slogan" type="text" />
            </label>
            <div class="mx-kv-textarea-wrap">
              <span class="mx-kv-row__label">{{ t('team.responsibility') }}</span>
              <textarea v-model="infoDraft.rules" class="mx-kv-textarea" data-test="info-rules" rows="4" />
            </div>
            <button
              type="button"
              class="mx-cell-action mx-cell-action--primary"
              data-test="info-save"
              :disabled="!hasInfoChanges || savingInfo"
              @click="saveInfo()"
            >
              {{ savingInfo ? t('settings.teams.saving') : t('settings.teams.saveBtn') }}
            </button>
            <button v-if="hasInfoChanges" type="button" class="mx-cell-action" data-test="info-reset" :disabled="savingInfo" @click="resetInfoDraft()">
              {{ t('settings.teams.reset') }}
            </button>
          </div>
        </SettingsSection>

        <!-- 组织树：逐能力对齐 PC（见 teams/TeamOrgTree.vue 顶部说明） -->
        <TeamOrgTree
          ref="orgTreeRef"
          :team-id="detail.id"
          :team-name="detail.name"
          :team-enabled="detail.enabled"
          @notify="(msg, tone) => emit('notify', msg, tone)"
          @team-state-changed="openDetail(detail!.id)"
          @subpage-title="orgSubpageTitle = $event"
        />

        <SettingsSection v-show="!orgSubpageTitle">
          <div class="mx-panel-block">
            <button
              type="button"
              class="mx-cell-action mx-cell-action--danger"
              data-test="clear-data"
              @click="confirming = { kind: 'clearScope', teamId: detail.id }"
            >
              {{ t('settings.teams.clearData') }}
            </button>
            <button
              type="button"
              class="mx-cell-action mx-cell-action--danger"
              data-test="delete-team"
              @click="confirming = { kind: 'delete', teamId: detail.id }"
            >
              {{ t('settings.teams.deleteTeam') }}
            </button>

            <!-- 清空数据：先选范围（团队 / 某成员），再确认 -->
            <div v-if="confirming?.kind === 'clearScope'" class="mx-confirm" data-test="clear-scope">
              <p class="mx-panel-note">{{ t('settings.page.clearDataChoiceMsg') }}</p>
              <button
                type="button"
                class="mx-cell-action mx-cell-action--danger"
                data-test="clear-team-scope"
                @click="confirming = { kind: 'clearTeam', teamId: detail.id, teamName: detail.name }"
              >
                {{ t('settings.page.clearTeamData') }}
              </button>
              <template v-if="memberOptions().length">
                <p class="mx-panel-note">{{ t('settings.page.clearPersonalData') }}</p>
                <button
                  v-for="member in memberOptions()"
                  :key="member.id"
                  type="button"
                  class="mx-cell-action mx-cell-action--danger"
                  :data-test="`clear-agent-${member.id}`"
                  @click="confirming = { kind: 'clearAgent', teamId: detail!.id, agentId: member.id, agentName: member.name }"
                >
                  {{ member.name }}
                </button>
              </template>
              <button type="button" class="mx-cell-action" @click="confirming = null">{{ t('common.cancel') }}</button>
            </div>

            <!-- 确认条 -->
            <div v-if="confirming?.kind === 'delete' || confirming?.kind === 'clearTeam' || confirming?.kind === 'clearAgent'" class="mx-confirm" data-test="danger-confirm">
              <p class="mx-panel-note">
                <template v-if="confirming.kind === 'delete'">{{ t('settings.page.deleteMsg') }}</template>
                <template v-else-if="confirming.kind === 'clearTeam'">{{ t('settings.page.clearMsg') }}</template>
                <template v-else>{{ t('settings.page.clearPersonalData') }} · {{ confirming.agentName }}</template>
              </p>
              <button
                v-if="confirming.kind === 'delete'"
                type="button"
                class="mx-cell-action mx-cell-action--danger"
                data-test="danger-confirm-ok"
                @click="confirmDeleteTeam()"
              >
                {{ t('settings.page.deleteBtn') }}
              </button>
              <button
                v-else
                type="button"
                class="mx-cell-action mx-cell-action--danger"
                data-test="danger-confirm-ok"
                @click="confirmClearTeam()"
              >
                {{ t('settings.page.clearBtn') }}
              </button>
              <button type="button" class="mx-cell-action" @click="confirming = null">{{ t('common.cancel') }}</button>
            </div>
          </div>
        </SettingsSection>
      </template>
    </template>

    <!-- ═══ 列表 ═══ -->
    <template v-else>
      <p v-if="listLoading" class="mx-skeleton">{{ t('common.loading') }}</p>
      <template v-else-if="listFailed">
        <p class="mx-inline-error">{{ t('settings.teams.loadFailed') }}</p>
        <p class="mx-panel-line__note">{{ t('settings.teams.loadFailedMsg') }}</p>
        <button type="button" class="mx-cell-action mx-cell-action--primary" data-test="list-retry" @click="loadList()">{{ t('settings.feedback.retry') }}</button>
      </template>

      <template v-else>
        <p v-if="!teams.length" class="mx-empty">{{ t('settings.teams.noTeams') }}</p>

        <SettingsSection
          v-for="group in [
            { key: 'enabled', title: t('settings.teams.enabledGroup'), items: enabledTeams },
            { key: 'disabled', title: t('settings.teams.disabledGroup'), items: disabledTeams },
          ]"
          v-show="group.items.length"
          :key="group.key"
          :title="`${group.title} · ${t('settings.teams.count', { count: group.items.length })}`"
        >
          <div v-for="team in group.items" :key="team.id" class="mx-panel-block">
            <div class="mx-panel-line">
              <button
                type="button"
                class="mx-row-nav"
                :data-test="`detail-${team.id}`"
                @click="openDetail(team.id)"
              >
                <span class="mx-panel-line__text">
                  <span class="mx-panel-line__label">{{ displayName(team) }} <span class="mx-team-id">#{{ team.id }}</span></span>
                  <span class="mx-panel-line__note">
                    {{ t('settings.teams.memberCount', { count: summaryOf(team.id)?.activeMemberCount ?? 0 }) }} ·
                    {{ t('settings.teams.deptCount', { count: summaryOf(team.id)?.deptCount ?? 0 }) }} ·
                    {{ t('settings.teams.roomCount', { count: summaryOf(team.id)?.roomCount ?? 0 }) }} ·
                    {{ t('settings.teams.hierarchyCount', { count: summaryOf(team.id)?.hierarchyLevelCount ?? 0 }) }}
                    <template v-if="(summaryOf(team.id)?.offBoardMemberCount ?? 0) > 0">
                      · {{ t('settings.teams.offboardCount', { count: summaryOf(team.id)?.offBoardMemberCount ?? 0 }) }}
                    </template>
                  </span>
                  <span class="mx-panel-line__note">{{ t('settings.teams.lastActive', { time: formatDateTime(team.updated_at) }) }}</span>
                </span>
              </button>
              <SettingsToggle
                :model-value="Boolean(team.enabled)"
                :label="displayName(team)"
                :disabled="pendingTeamId === team.id"
                :data-test="`toggle-${team.id}`"
                @update:model-value="confirming = { kind: 'toggle', teamId: team.id, teamName: team.name, next: $event }"
              />
              <button
                type="button"
                class="mx-chevron-btn"
                :aria-label="displayName(team)"
                @click="openDetail(team.id)"
              >
                <span class="mx-menu-row__chevron" aria-hidden="true">›</span>
              </button>
            </div>
            <div v-if="confirming?.kind === 'toggle' && confirming.teamId === team.id" class="mx-confirm" data-test="toggle-confirm">
              <p class="mx-panel-note">
                {{ confirming.next ? t('settings.page.toggleEnableMsg', { name: confirming.teamName }) : t('settings.page.toggleDisableMsg', { name: confirming.teamName }) }}
              </p>
              <button type="button" class="mx-cell-action mx-cell-action--primary" data-test="toggle-confirm-ok" @click="confirmToggle()">
                {{ confirming.next ? t('settings.page.toggleEnableBtn') : t('settings.page.toggleDisableBtn') }}
              </button>
              <button type="button" class="mx-cell-action" @click="confirming = null">{{ t('common.cancel') }}</button>
            </div>
          </div>
        </SettingsSection>

        <SettingsSection>
          <div class="mx-panel-block">
            <button type="button" class="mx-text-action-row" data-test="new-team" @click="openCreate()">
              {{ t('settings.teams.newTeam') }}
            </button>
          </div>
        </SettingsSection>
      </template>
    </template>
  </div>
</template>

<style scoped>
.mx-stack {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.mx-confirm {
  margin-top: 10px;
  padding: 10px 12px;
  border-radius: 12px;
  background: var(--surface-panel-muted);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.mx-team-id {
  color: var(--text-secondary);
  font-size: 0.78rem;
}
</style>
