<script setup lang="ts">
/**
 * 设置面板 ·「角色管理」(#512，对齐 PC `RolesSettingsSection.vue` + `RoleTemplateEditorDialog.vue`)。
 *
 * PC 是「一张表（ID / 名称 / 系统或用户 / 编辑）+ 一个编辑模态」；手机端改成
 * 「竖排列表 ⇄ 面板内编辑视图」。
 *
 * 三条与 PC 逐行对齐、不能自己发挥的规则：
 * 1. **系统模板只读**：`type` 忽略大小写等于 `system` 时，名称与 Soul 都不可编辑、且不显示删除
 *    （删除按钮的可用条件是 `!isCreating && 有详情 && !系统模板`）。
 * 2. **保存要二次确认**，且 `canSave` 的判据分创建/编辑两种：创建只要求名称非空；
 *    编辑要求「非系统模板 + 有改动」。
 * 3. 取消/返回时若有未保存改动，先确认再丢弃（不是静默丢）。
 *
 * 形态差异：模态 → 面板内视图；三个 `ConfirmDialog` → 内联确认条（保存 / 删除 / 放弃改动）。
 */
import { computed, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import {
  createRoleTemplate,
  deleteRoleTemplate,
  getRoleTemplateDetail,
  getRoleTemplates,
  updateRoleTemplate,
} from '../../../../api';
import type { RoleTemplateDetail, RoleTemplateSummary } from '../../../../types';
import { displayName } from '../../../../utils';
import SettingsSection from '../SettingsSection.vue';

const emit = defineEmits<{
  notify: [message: string, tone?: 'error'];
  subpageTitle: [title: string];
}>();

const { t } = useI18n();

const templates = ref<RoleTemplateSummary[]>([]);
const isLoading = ref(false);
const loadError = ref('');

type View = { kind: 'list' } | { kind: 'editor'; templateId: number | null };
const view = ref<View>({ kind: 'list' });

const currentDetail = ref<RoleTemplateDetail | null>(null);
const editorLoading = ref(false);
const isSaving = ref(false);
const isDeleting = ref(false);
const form = ref({ name: '', soul: '' });

/** 内联确认：同一时刻只有一种。 */
const confirming = ref<'save' | 'delete' | 'discard' | null>(null);

const currentSubpageTitle = computed(() => {
  if (view.value.kind !== 'editor') {
    return '';
  }
  if (isCreating.value) {
    return t('settings.roles.newTitle');
  }
  return currentDetail.value ? displayName(currentDetail.value) : t('settings.roles.detailFallback');
});

watch(currentSubpageTitle, (title) => {
  emit('subpageTitle', title);
}, { immediate: true });

function handleBack(): boolean {
  if (view.value.kind !== 'editor') {
    return false;
  }
  requestBack();
  return true;
}

defineExpose({ handleBack });

function equalsIgnoreCase(value: string | null | undefined, expected: string): boolean {
  return String(value ?? '').trim().toLowerCase() === expected.toLowerCase();
}

function isSystemType(type: string | null | undefined): boolean {
  return equalsIgnoreCase(type, 'system');
}

const isCreating = computed(() => view.value.kind === 'editor' && view.value.templateId === null);
const isSystemTemplate = computed(() => isSystemType(currentDetail.value?.type));
const isNameReadonly = computed(() => !isCreating.value && isSystemTemplate.value);
const isSystemReadonlyFields = computed(() => !isCreating.value && isSystemTemplate.value);
const canDelete = computed(
  () => !isCreating.value && !!currentDetail.value && !isSystemTemplate.value && !isDeleting.value,
);

const isDirty = computed(() => {
  if (isCreating.value) {
    return true;
  }
  if (!currentDetail.value) {
    return false;
  }
  return (
    form.value.name.trim() !== currentDetail.value.name.trim()
    || form.value.soul !== (currentDetail.value.soul ?? '')
  );
});

const canSave = computed(() => {
  if (isSaving.value || editorLoading.value) {
    return false;
  }
  if (isCreating.value) {
    return form.value.name.trim().length > 0;
  }
  return !!currentDetail.value && !isSystemTemplate.value && isDirty.value;
});

function reasonOf(error: unknown): string {
  return error instanceof Error && error.message ? error.message : String(error);
}

async function loadTemplates(): Promise<void> {
  isLoading.value = true;
  loadError.value = '';
  try {
    templates.value = await getRoleTemplates();
  } catch (error) {
    console.error('[mobile][settings] load role templates failed', error);
    loadError.value = t('settings.roles.loadFailed');
  } finally {
    isLoading.value = false;
  }
}

function openCreate(): void {
  currentDetail.value = null;
  editorLoading.value = false;
  form.value = { name: '', soul: '' };
  confirming.value = null;
  view.value = { kind: 'editor', templateId: null };
}

async function openEdit(templateId: number): Promise<void> {
  currentDetail.value = null;
  editorLoading.value = true;
  form.value = { name: '', soul: '' };
  confirming.value = null;
  view.value = { kind: 'editor', templateId };
  try {
    const detail = await getRoleTemplateDetail(templateId);
    currentDetail.value = detail;
    form.value = { name: detail.name || '', soul: detail.soul || '' };
  } catch (error) {
    console.error('[mobile][settings] load role template detail failed', error);
    emit('notify', t('settings.roles.loadFailed'), 'error');
    view.value = { kind: 'list' };
  } finally {
    editorLoading.value = false;
  }
}

function backToList(): void {
  view.value = { kind: 'list' };
  currentDetail.value = null;
  confirming.value = null;
  void loadTemplates();
}

/** 返回列表：有未保存改动先确认（PC 的 `requestClose` → cancelConfirm）。 */
function requestBack(): void {
  if (isDirty.value) {
    confirming.value = 'discard';
    return;
  }
  backToList();
}

function discardAndBack(): void {
  confirming.value = null;
  backToList();
}

async function doSave(): Promise<void> {
  confirming.value = null;
  if (!canSave.value) {
    return;
  }
  isSaving.value = true;
  try {
    if (isCreating.value) {
      const created = await createRoleTemplate({ name: form.value.name.trim(), soul: form.value.soul });
      emit('notify', t('settings.roles.createSuccess'));
      backToList();
      // preferredId 在本端只用于选中，列表已重载，这里不需要额外处理
      void created;
      return;
    }
    if (view.value.kind !== 'editor' || view.value.templateId === null) {
      return;
    }
    await updateRoleTemplate(view.value.templateId, {
      name: form.value.name.trim(),
      soul: form.value.soul,
    });
    emit('notify', t('settings.roles.saveSuccess'));
    backToList();
  } catch (error) {
    console.error('[mobile][settings] save role template failed', error);
    emit('notify', t('settings.roles.saveFailed'), 'error');
  } finally {
    isSaving.value = false;
  }
}

async function doDelete(): Promise<void> {
  confirming.value = null;
  if (!canDelete.value || view.value.kind !== 'editor' || view.value.templateId === null) {
    return;
  }
  isDeleting.value = true;
  try {
    await deleteRoleTemplate(view.value.templateId);
    emit('notify', t('settings.roles.deleteSuccess'));
    backToList();
  } catch (error) {
    console.error('[mobile][settings] delete role template failed', error);
    emit('notify', t('settings.roles.deleteFailed'), 'error');
  } finally {
    isDeleting.value = false;
  }
}

onMounted(() => {
  void loadTemplates();
});
</script>

<template>
  <div class="mx-stack">
    <!-- ═══ 编辑器 ═══ -->
    <template v-if="view.kind === 'editor'">
      <SettingsSection :title="isCreating ? t('settings.roles.newTitle') : t('settings.roles.detailFallback')">
        <div class="mx-panel-block">
          <p v-if="editorLoading" class="mx-skeleton">{{ t('settings.roles.loading') }}</p>

          <template v-else>
            <div class="mx-kv-row">
              <span class="mx-kv-row__label">{{ t('settings.roles.nameLabel') }}</span>
              <input
                v-model="form.name"
                class="mx-kv-row__input"
                data-test="role-name"
                type="text"
                :placeholder="t('settings.roles.namePlaceholder')"
                :readonly="isNameReadonly"
              />
            </div>

            <div class="mx-kv-row">
              <span class="mx-kv-row__label">{{ t('settings.roles.typeLabel') }}</span>
              <span class="mx-kv-row__value">{{ isCreating ? t('settings.roles.unsaved') : (isSystemTemplate ? t('settings.roles.systemTemplate') : t('settings.roles.userTemplate')) }}</span>
            </div>

            <div class="mx-kv-textarea-wrap">
              <span class="mx-kv-row__label">Soul</span>
              <textarea
                v-model="form.soul"
                class="mx-kv-textarea"
                data-test="role-soul"
                rows="10"
                :placeholder="t('settings.roles.soulPlaceholder')"
                :readonly="isSystemReadonlyFields"
              />
            </div>
            <p v-if="isSystemTemplate" class="mx-panel-note">
              {{ t('settings.roles.systemReadonlyHint', '系统模板为只读，可复制一份改名后编辑。') }}
            </p>
          </template>

          <button
            type="button"
            class="mx-cell-action mx-cell-action--primary"
            data-test="role-save"
            :disabled="!canSave"
            @click="confirming = 'save'"
          >
            {{ isSaving ? t('settings.roles.saving') : (isCreating ? t('settings.roles.createBtn') : t('settings.roles.saveBtn')) }}
          </button>
          <button
            v-if="canDelete"
            type="button"
            class="mx-cell-action mx-cell-action--danger"
            data-test="role-delete"
            :disabled="isDeleting"
            @click="confirming = 'delete'"
          >
            {{ isDeleting ? t('settings.roles.deleting') : t('settings.roles.deleteBtn') }}
          </button>
          <button type="button" class="mx-cell-action" data-test="role-back" @click="requestBack()">
            {{ t('common.back') }}
          </button>

          <!-- 内联确认：把「确认的是什么」写在按钮上方 -->
          <div v-if="confirming" class="mx-confirm" data-test="role-confirm">
            <p class="mx-panel-note">
              <template v-if="confirming === 'save'">{{ t('settings.roles.saveConfirmMsg') }}</template>
              <template v-else-if="confirming === 'delete'">{{ t('settings.roles.deleteConfirmMsg', { name: currentDetail?.name || '' }) }}</template>
              <template v-else>{{ t('settings.roles.cancelConfirmMsg') }}</template>
            </p>
            <button
              v-if="confirming === 'save'"
              type="button"
              class="mx-cell-action mx-cell-action--primary"
              data-test="role-confirm-ok"
              @click="doSave()"
            >
              {{ t('common.save') }}
            </button>
            <button
              v-else-if="confirming === 'delete'"
              type="button"
              class="mx-cell-action mx-cell-action--danger"
              data-test="role-confirm-ok"
              @click="doDelete()"
            >
              {{ t('settings.roles.deleteConfirmBtn') }}
            </button>
            <button
              v-else
              type="button"
              class="mx-cell-action mx-cell-action--danger"
              data-test="role-confirm-ok"
              @click="discardAndBack()"
            >
              {{ t('common.confirm') }}
            </button>
            <button type="button" class="mx-cell-action" @click="confirming = null">
              {{ t('common.cancel') }}
            </button>
          </div>
        </div>
      </SettingsSection>
    </template>

    <!-- ═══ 列表 ═══ -->
    <template v-else>
      <SettingsSection :title="t('settings.nav.roles')">
        <div class="mx-panel-block">
          <p v-if="isLoading" class="mx-skeleton">{{ t('settings.roles.loading') }}</p>

          <template v-else-if="loadError">
            <p class="mx-inline-error">{{ loadError }}</p>
            <button type="button" class="mx-cell-action mx-cell-action--primary" @click="loadTemplates">{{ t('settings.feedback.retry') }}</button>
          </template>

          <p v-else-if="!templates.length" class="mx-empty">{{ t('settings.roles.empty') }}</p>

          <template v-else>
            <button
              v-for="template in templates"
              :key="template.id"
              type="button"
              class="mx-menu-row"
              :data-test="`role-edit-${template.id}`"
              @click="openEdit(template.id)"
            >
              <span class="mx-menu-row__main">
                <span class="mx-menu-row__label">{{ displayName(template) }}</span>
                <span class="mx-menu-row__sub">
                  #{{ template.id }} · {{ isSystemType(template.type) ? t('settings.roles.systemTemplate') : t('settings.roles.userTemplate') }}
                </span>
              </span>
              <span class="mx-menu-row__chevron" aria-hidden="true">›</span>
            </button>
          </template>

          <button type="button" class="mx-text-action-row" data-test="role-new" @click="openCreate()">
            {{ t('settings.roles.newTemplate') }}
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

.mx-confirm {
  margin-top: 10px;
  padding: 10px 12px;
  border-radius: 12px;
  background: var(--surface-panel-muted);
  display: flex;
  flex-direction: column;
  gap: 10px;
}
</style>
