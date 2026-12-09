<script setup lang="ts">
/**
 * 设置面板 ·「数据维护」（#512，对齐 PC `SystemMaintenanceSection.vue`）。
 *
 * PC 这一屏两件事：**备份数据库**、**导出团队结构 JSON**。能力和 API 完全复用
 * （`api.backupDatabase` / `api.getTeamPresetExport` / `utils/platform.saveTextFile`），
 * 所以与 PC 是同一份数据、同一份导出格式。
 *
 * 手机端的两处形态差异：
 * 1. **确认不用模态**：PC 用 `ConfirmDialog`；手机端做成按钮下方的**内联二次确认**
 *    （点「备份数据库」→ 原地出现「取消 / 开始备份」）。少一层浮层，也避免在 393px 宽里
 *    挤一个带标题正文的对话框。
 * 2. **导出用浏览器的下载**：PC 走 Tauri 的 `save_text_file`（弹系统另存为），
 *    手机浏览器没有这能力。`saveTextFile()` 本身已有非 Tauri 分支（Blob + `<a download>`），
 *    所以这里直接调它，不另写下载逻辑 —— iOS Safari 会提示「下载」或「在新标签打开」。
 */
import { computed, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { backupDatabase, getTeamPresetExport } from '../../../../api';
import { teams } from '../../../../teamStore';
import type { TeamSummary } from '../../../../types';
import { displayName } from '../../../../utils';
import { saveTextFile } from '../../../../utils/platform';
import SettingsSection from '../SettingsSection.vue';

const { t } = useI18n();

const emit = defineEmits<{
  notify: [message: string, tone?: 'info' | 'success' | 'error'];
}>();

// ── 备份 ──
const backupConfirming = ref(false);
const backingUp = ref(false);

function askBackup(): void {
  backupConfirming.value = true;
}

async function confirmBackup(): Promise<void> {
  if (backingUp.value) {
    return;
  }
  backingUp.value = true;
  try {
    const result = await backupDatabase();
    backupConfirming.value = false;
    emit('notify', t('settings.maintenance.backupSuccess', { file: result.backup_file_name }));
  } catch (error) {
    console.error('[mobile][settings] backup database failed', error);
    const reason = error instanceof Error && error.message ? error.message : String(error);
    emit('notify', t('settings.feedback.actionFailed', { reason }), 'error');
  } finally {
    backingUp.value = false;
  }
}

// ── 导出团队结构 ──
const selectedTeamId = ref<number | null>(null);
const exporting = ref(false);

/** 团队列表可能还没拉到（或为空），按钮据此禁用，不做「点了没反应」。 */
const canExport = computed(() => selectedTeamId.value !== null && !exporting.value);

watch(
  () => teams.value.map((team) => team.id),
  (teamIds) => {
    if (!teamIds.length) {
      selectedTeamId.value = null;
      return;
    }
    if (selectedTeamId.value === null || !teamIds.includes(selectedTeamId.value)) {
      selectedTeamId.value = teamIds[0] ?? null;
    }
  },
  { immediate: true },
);

function teamLabel(team: TeamSummary): string {
  return displayName(team) || String(team.id);
}

const teamPickerOpen = ref(false);

const selectedTeamLabel = computed(() => {
  const found = teams.value.find((team) => team.id === selectedTeamId.value);
  return found ? teamLabel(found) : t('settings.maintenance.exportTeamPlaceholder');
});

/** 文件名清洗与 PC 完全一致（`SystemMaintenanceSection.buildTeamPresetFileName`）。 */
function buildFileName(teamName: string): string {
  const base = teamName.trim().replace(/[\\/:*?"<>|]/g, '_') || 'team_preset';
  return `${base}.json`;
}

async function exportTeam(): Promise<void> {
  const targetTeamId = selectedTeamId.value;
  if (targetTeamId === null || exporting.value) {
    return;
  }
  const targetTeam = teams.value.find((team) => team.id === targetTeamId) ?? null;
  if (!targetTeam) {
    return;
  }
  exporting.value = true;
  try {
    const preset = await getTeamPresetExport(targetTeamId);
    const fileName = buildFileName(preset.name || targetTeam.name || '');
    const saved = await saveTextFile(fileName, `${JSON.stringify(preset, null, 2)}\n`);
    if (!saved) {
      emit('notify', t('settings.feedback.actionFailed', { reason: fileName }), 'error');
      return;
    }
    emit('notify', t('settings.maintenance.exportSuccess', { file: fileName }));
  } catch (error) {
    console.error('[mobile][settings] export team preset failed', error);
    const reason = error instanceof Error && error.message ? error.message : String(error);
    emit('notify', t('settings.feedback.actionFailed', { reason }), 'error');
  } finally {
    exporting.value = false;
  }
}

function onTeamChange(event: Event): void {
  const value = (event.target as HTMLSelectElement).value;
  selectedTeamId.value = value ? Number(value) : null;
}
</script>

<template>
  <div class="mx-stack">
    <!-- 备份数据库 -->
    <SettingsSection :title="t('settings.maintenance.title')">
      <div class="mx-panel-block">
        <div class="mx-panel-line mx-panel-line--stack">
          <p class="mx-panel-line__note">{{ t('settings.maintenance.description') }}</p>
          <p class="mx-panel-line__note">{{ t('settings.maintenance.backupLocation') }}</p>
        </div>

        <template v-if="!backupConfirming">
          <button type="button" class="mx-cell-action mx-cell-action--primary" :disabled="backingUp" @click="askBackup">
            {{ backingUp ? t('settings.maintenance.backingUp') : t('settings.maintenance.backupButton') }}
          </button>
        </template>
        <template v-else>
          <!-- 内联二次确认：把「确认了什么」写在按钮上方，不靠记忆 -->
          <p class="mx-panel-note">{{ t('settings.maintenance.backupConfirmMsg') }}</p>
          <button type="button" class="mx-cell-action mx-cell-action--primary" :disabled="backingUp" @click="confirmBackup">
            {{ backingUp ? t('settings.maintenance.backingUp') : t('settings.maintenance.backupConfirmBtn') }}
          </button>
          <button type="button" class="mx-cell-action" :disabled="backingUp" @click="backupConfirming = false">
            {{ t('common.cancel') }}
          </button>
        </template>
      </div>
    </SettingsSection>

    <!-- 导出团队结构 -->
    <SettingsSection :title="t('settings.maintenance.exportTitle')">
      <div class="mx-panel-block">
        <div class="mx-panel-line mx-panel-line--stack">
          <p class="mx-panel-line__note">{{ t('settings.maintenance.exportDescription') }}</p>
          <p class="mx-panel-line__note">{{ t('settings.maintenance.exportNote') }}</p>
        </div>

        <button
          type="button"
          class="mx-kv-row mx-kv-row--link"
          :disabled="!teams.length || exporting"
          @click="teamPickerOpen = !teamPickerOpen"
        >
          <span class="mx-kv-row__label">{{ t('settings.maintenance.exportTeamLabel') }}</span>
          <span class="mx-kv-row__right">
            <span class="mx-kv-row__value">{{ selectedTeamLabel }}</span>
            <span class="mx-kv-row__chevron" aria-hidden="true">›</span>
          </span>
        </button>

        <template v-if="teamPickerOpen && teams.length">
          <button
            v-for="team in teams"
            :key="team.id"
            type="button"
            class="mx-menu-row mx-maint-pick-row"
            @click="selectedTeamId = team.id; teamPickerOpen = false"
          >
            <span class="mx-menu-row__main">
              <span class="mx-menu-row__label">{{ teamLabel(team) }}</span>
            </span>
            <span class="mx-menu-row__right">
              <span v-if="selectedTeamId === team.id" class="mx-check-mark">✓</span>
            </span>
          </button>
        </template>

        <button type="button" class="mx-cell-action mx-cell-action--primary" :disabled="!canExport" @click="exportTeam">
          {{ exporting ? t('settings.maintenance.exporting') : t('settings.maintenance.exportButton') }}
        </button>
      </div>
    </SettingsSection>
  </div>
</template>

<style scoped>
.mx-stack {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.mx-maint-pick-row {
  padding-right: 14px;
}

.mx-confirm-text {
  margin: 0 0 2px;
  color: var(--text-secondary);
  font-size: 0.84rem;
  line-height: 1.5;
  overflow-wrap: anywhere;
}
</style>
