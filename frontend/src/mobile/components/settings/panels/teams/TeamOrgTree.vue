<script setup lang="ts">
/**
 * 团队详情 ·「组织架构」编辑器（#512，对齐 PC `TeamTreeEditor.vue` + `useTeamOrgTree`）。
 *
 * **做法：状态与动作全部复用 PC 的 `useTeamOrgTree`**（780 行的 composable），手机端只重写
 * 展示层。这样能力不是「照着抄一遍」，而是同一份逻辑，天然对齐。
 *
 * PC 的展示载体是 SVG 图（`TeamMembersCard.vue` 的 `member-graph`）+ 每个节点上的动作按钮；
 * 手机端换成**缩进列表**，节点详情用**列表下方的内联表单**（不叠模态）。
 * 注意：PC 侧没有拖拽（`draggable|dragstart` 零命中），改挂父子靠「新增下级 + 移除」，
 * 所以这里**不存在能力降级**。
 *
 * 逐能力对照（PC → 手机）：
 * 1. 进入编辑（团队启用时先确认停用，停用后自动进编辑） → 顶部动作条（composable 的 `memberPanelActions`）
 * 2. 组织树展示 → 缩进列表（节点：成员名 / 部门 / 角色 / 工号）
 * 3. 查看成员（只读） → 内联只读表单
 * 4. 编辑成员（姓名 / 角色模板 / 模型 / driver / 工号） → 内联编辑表单
 * 5. 移除成员 → 节点行「移除」（composable 的 `toggleTeamMember`，带确认）
 * 6. 新增下级部门 → 节点行「+ 下级部门」→ 生成待定槽位
 * 7. 编辑部门（部门名 / 职责） → 内联部门表单
 * 8. 查看部门 → 同上只读
 * 9. 待定槽位编辑 / 移除 → 节点行按钮
 * 10. 保存 / 取消（回滚到已提交状态） → 底部动作条
 * 11. 脏标记控制保存可用 → `hasTeamMemberChanges` / `treeHasPendingNode`（composable 内）
 */
import { computed, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import { setTeamEnabled } from '../../../../../api';
import { useTeamOrgTree } from '../../../../../composables/useTeamOrgTree';
import type { TeamGraphNode } from '../../../../../components/team/teamGraphTypes';
import SettingsSection from '../../SettingsSection.vue';

const props = defineProps<{
  teamId: number;
  teamName: string;
  teamEnabled: boolean;
}>();

const emit = defineEmits<{
  notify: [message: string, tone?: 'error'];
  teamStateChanged: [];
  saved: [];
  disableTeam: [teamId: number];
}>();

const { t } = useI18n();

const {
  isReadonly,
  memberEditorStatus,
  departmentEditorName,
  departmentEditorResponsibility,
  departmentEditorEditable,
  confirmState,
  memberPanelStatus,
  inlineTeamMemberStatus,
  currentEditingMemberEmployeeNumber,
  currentTemplateModelLabel,
  currentTemplateName,
  currentTemplateSoul,
  graphRootNode,
  departmentEditorOpen,
  currentDepartmentMemberName,
  memberPanelActions,
  handleMemberPanelAction,
  toggleTeamMember,
  saveMemberEditor,
  addSubordinate,
  openDepartmentEditor,
  openDepartmentViewer,
  closeDepartmentEditor,
  saveDepartmentEditor,
  editPendingSlot,
  removePendingSlot,
  closeConfirmDialog,
  confirmDangerAction,
  openMemberViewerByNode,
  memberEditorName,
  memberEditorKeyword,
  memberEditorTemplateId,
  memberEditorModel,
  memberEditorDriver,
  memberEditorOpen,
  memberEditorEditable,
  memberEditorAgentId,
  memberModelOptions,
  filteredMemberTemplateOptions,
  memberDriverOptions,
  openMemberEditor,
  closeMemberEditor,
  replaceSelectedTemplate,
} = useTeamOrgTree(props, emit, t);

/** 展平成「缩进列表」：递归出 (node, depth)，避免再写一个递归组件。 */
type FlatNode = { node: TeamGraphNode; depth: number };

function flatten(node: TeamGraphNode | null, depth = 0, out: FlatNode[] = []): FlatNode[] {
  if (!node) {
    return out;
  }
  out.push({ node, depth });
  for (const child of node.children ?? []) {
    flatten(child, depth + 1, out);
  }
  return out;
}

const flatNodes = computed<FlatNode[]>(() => flatten(graphRootNode.value));

/** composable 内的确认（停用后才能编辑、取消编辑确认等）—— 内联展示。 */
const confirmVisible = computed(() => !!confirmState.value.action);

const enablingPending = ref(false);

/** 停用团队以便编辑（composable 在 teamEnabled 变 false 后会自动进编辑态）。 */
async function disableTeamForEdit(): Promise<void> {
  if (enablingPending.value) {
    return;
  }
  enablingPending.value = true;
  try {
    await setTeamEnabled(props.teamId, false);
    emit('notify', t('settings.page.teamDisabled'));
    emit('teamStateChanged');
  } catch (error) {
    console.error('[mobile][settings] disable team for edit failed', error);
    emit('notify', t('settings.feedback.actionFailed', { reason: error instanceof Error ? error.message : String(error) }), 'error');
  } finally {
    enablingPending.value = false;
  }
}

function onAction(key: string): void {
  handleMemberPanelAction(key);
}

function onConfirm(): void {
  const action = confirmState.value.action;
  // composable 的 confirmDangerAction 会按 action.type 走：disable-team / cancel-edit / remove-member。
  // 「停用后自动进入编辑态」依赖它内部置位的 `pendingEditAfterDisable` —— 所以这条路径
  // **必须先走 confirmDangerAction**，再自己调接口；绕过它会变成「停用了但没进编辑态，
  // 用户得再点一次编辑」。
  if (action && action.type === 'disable-team') {
    confirmDangerAction();
    void disableTeamForEdit();
    return;
  }
  confirmDangerAction();
}
</script>

<template>
  <SettingsSection :title="t('teamTree.editTeamOrg')">
    <div class="mx-panel-block">
      <p v-if="memberPanelStatus" class="mx-panel-line__note">{{ memberPanelStatus }}</p>
      <p v-if="inlineTeamMemberStatus" class="mx-panel-line__note">{{ inlineTeamMemberStatus }}</p>

      <p v-if="!flatNodes.length" class="mx-empty">{{ t('teamTree.noMembers') }}</p>

      <!-- 组织树（缩进列表） -->
      <div
        v-for="item in flatNodes"
        :key="item.node.id"
        class="mx-org-node"
        :style="{ paddingLeft: `${item.depth * 14}px` }"
        :data-test="`org-node-${item.node.id}`"
      >
        <div class="mx-panel-line__text">
          <span class="mx-panel-line__label">
            {{ item.node.kind === 'pending' ? t('teamTree.subtitle') : item.node.name }}
            <span v-if="item.node.employeeNumber" class="mx-org-meta">#{{ item.node.employeeNumber }}</span>
          </span>
          <span class="mx-panel-line__note">
            <template v-if="item.node.kind !== 'pending'">
              {{ item.node.departmentName }}<template v-if="item.node.subtitle"> · {{ item.node.subtitle }}</template>
            </template>
            <template v-else>{{ t('teamTree.newDeptPrefix') }}</template>
          </span>
        </div>
        <div class="mx-panel-actions">
          <template v-if="item.node.kind === 'pending'">
            <button type="button" class="mx-btn" :data-test="`pending-edit-${item.node.id}`" @click="editPendingSlot(item.node.id)">
              {{ t('common.edit') }}
            </button>
            <button type="button" class="mx-btn mx-btn--danger" :data-test="`pending-remove-${item.node.id}`" @click="removePendingSlot(item.node.id)">
              {{ t('common.delete') }}
            </button>
          </template>
          <template v-else>
            <!-- 查看部门 / 查看成员 -->
            <button
              v-if="item.node.hasDepartment"
              type="button"
              class="mx-btn"
              :data-test="`view-dept-${item.node.id}`"
              @click="openDepartmentViewer(item.node.id)"
            >
              {{ t('teamTree.viewDept') }}
            </button>
            <button
              v-else
              type="button"
              class="mx-btn"
              :data-test="`view-agent-${item.node.id}`"
              @click="openMemberViewerByNode(item.node.agentId ?? null, item.node.id, item.node.name)"
            >
              {{ t('teamTree.viewMember') }}
            </button>
            <template v-if="!isReadonly">
              <button
                v-if="item.node.hasDepartment"
                type="button"
                class="mx-btn"
                :data-test="`edit-dept-${item.node.id}`"
                @click="openDepartmentEditor(item.node.id)"
              >
                {{ t('common.edit') }}
              </button>
              <button v-else type="button" class="mx-btn" :data-test="`edit-agent-${item.node.id}`" @click="openMemberEditor(item.node.id)">
                {{ t('common.edit') }}
              </button>
              <button type="button" class="mx-btn" :data-test="`add-sub-${item.node.id}`" @click="addSubordinate(item.node.id)">
                {{ t('teamTree.addSubordinate') }}
              </button>
              <button
                v-if="!item.node.hasDepartment"
                type="button"
                class="mx-btn mx-btn--danger"
                :data-test="`remove-member-${item.node.id}`"
                @click="toggleTeamMember(item.node.id)"
              >
                {{ t('teamTree.removeMember') }}
              </button>
            </template>
          </template>
        </div>
      </div>

      <!-- 成员编辑器（内联，替代 PC 的 MemberEditorDialog） -->
      <div v-if="memberEditorOpen" class="mx-confirm" data-test="member-editor">
        <p class="mx-panel-line__note">
          {{ memberEditorEditable ? t('teamTree.editMember') : t('teamTree.viewMember') }}
          <template v-if="currentEditingMemberEmployeeNumber"> · #{{ currentEditingMemberEmployeeNumber }}</template>
        </p>
        <label class="mx-field">
          <span class="mx-field__label">{{ t('member.name') }}</span>
          <input
            :value="memberEditorName"
            class="mx-input"
            data-test="member-name"
            type="text"
            :readonly="!memberEditorEditable"
            @input="memberEditorName = ($event.target as HTMLInputElement).value"
          />
        </label>
        <label class="mx-field">
          <span class="mx-field__label">{{ t('member.selectedRole') }}</span>
          <input
            :value="memberEditorKeyword"
            class="mx-input"
            type="text"
            :placeholder="t('member.searchRole')"
            :readonly="!memberEditorEditable"
            @input="memberEditorKeyword = ($event.target as HTMLInputElement).value"
          />
          <select
            class="mx-select"
            data-test="member-template"
            :value="memberEditorTemplateId === null ? '' : String(memberEditorTemplateId)"
            :disabled="!memberEditorEditable"
            @change="replaceSelectedTemplate(Number(($event.target as HTMLSelectElement).value) || null)"
          >
            <option value="">{{ t('common.notConfigured') }}</option>
            <option v-for="opt in filteredMemberTemplateOptions" :key="opt.id" :value="String(opt.id)">
              {{ opt.displayName }}
            </option>
          </select>
          <span v-if="currentTemplateName" class="mx-panel-line__note">
            {{ currentTemplateName }}<template v-if="currentTemplateSoul"> · {{ currentTemplateSoul.slice(0, 40) }}</template>
          </span>
        </label>
        <label class="mx-field">
          <span class="mx-field__label">{{ t('member.model') }}</span>
          <select
            class="mx-select"
            data-test="member-model"
            :value="memberEditorModel"
            :disabled="!memberEditorEditable"
            @change="memberEditorModel = ($event.target as HTMLSelectElement).value"
          >
            <option v-for="opt in memberModelOptions" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
          </select>
          <span class="mx-panel-line__note">{{ currentTemplateModelLabel }}</span>
        </label>
        <label class="mx-field">
          <span class="mx-field__label">{{ t('member.driver') }}</span>
          <select
            class="mx-select"
            data-test="member-driver"
            :value="memberEditorDriver"
            :disabled="!memberEditorEditable"
            @change="memberEditorDriver = ($event.target as HTMLSelectElement).value"
          >
            <option v-for="opt in memberDriverOptions" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
          </select>
        </label>
        <p v-if="memberEditorStatus" class="mx-inline-error">{{ memberEditorStatus }}</p>
        <div class="mx-panel-actions">
          <button type="button" class="mx-btn" data-test="member-close" @click="closeMemberEditor()">{{ t('common.close') }}</button>
          <button
            v-if="memberEditorEditable"
            type="button"
            class="mx-btn mx-btn--primary"
            data-test="member-save"
            @click="saveMemberEditor()"
          >
            {{ t('common.save') }}
          </button>
        </div>
      </div>

      <!-- 部门编辑器（内联，替代 PC 的 DepartmentEditorDialog） -->
      <div v-if="departmentEditorOpen" class="mx-confirm" data-test="department-editor">
        <p class="mx-panel-line__note">
          {{ currentDepartmentMemberName }} · {{ departmentEditorEditable ? t('teamTree.editDept') : t('teamTree.viewDept') }}
        </p>
        <label class="mx-field">
          <span class="mx-field__label">{{ t('dept.name') }}</span>
          <input
            :value="departmentEditorName"
            class="mx-input"
            data-test="dept-name"
            type="text"
            :readonly="!departmentEditorEditable"
            @input="departmentEditorName = ($event.target as HTMLInputElement).value"
          />
        </label>
        <label class="mx-field">
          <span class="mx-field__label">{{ t('dept.responsibility') }}</span>
          <textarea
            :value="departmentEditorResponsibility"
            class="mx-textarea"
            data-test="dept-responsibility"
            rows="4"
            :readonly="!departmentEditorEditable"
            @input="departmentEditorResponsibility = ($event.target as HTMLTextAreaElement).value"
          />
        </label>
        <div class="mx-panel-actions">
          <button type="button" class="mx-btn" data-test="dept-close" @click="closeDepartmentEditor()">{{ t('common.close') }}</button>
          <button
            v-if="departmentEditorEditable"
            type="button"
            class="mx-btn mx-btn--primary"
            data-test="dept-save"
            @click="saveDepartmentEditor()"
          >
            {{ t('common.save') }}
          </button>
        </div>
      </div>

      <!-- 危险动作确认（composable 的 confirmState）-->
      <div v-if="confirmVisible" class="mx-confirm" data-test="org-confirm">
        <strong class="mx-panel-line__label">{{ confirmState.title }}</strong>
        <p class="mx-panel-line__note">{{ confirmState.message }}</p>
        <div class="mx-panel-actions">
          <button
            type="button"
            class="mx-btn"
            :class="confirmState.danger ? 'mx-btn--danger' : 'mx-btn--primary'"
            data-test="org-confirm-ok"
            @click="onConfirm()"
          >
            {{ confirmState.confirmLabel }}
          </button>
          <button type="button" class="mx-btn" @click="closeConfirmDialog()">{{ t('common.cancel') }}</button>
        </div>
      </div>

      <!-- 顶部动作条：只读态只有「编辑组织」，编辑态是「取消 / 保存」 -->
      <div class="mx-panel-actions">
        <button
          v-for="action in memberPanelActions"
          :key="action.key"
          type="button"
          class="mx-btn"
          :class="action.primary ? 'mx-btn--primary' : ''"
          :disabled="action.disabled"
          :data-test="`org-action-${action.key}`"
          @click="onAction(action.key)"
        >
          {{ action.label }}
        </button>
      </div>
    </div>
  </SettingsSection>
</template>

<style scoped>
.mx-confirm {
  margin-top: 10px;
  padding: 10px 12px;
  border-radius: 12px;
  background: var(--surface-panel-muted);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.mx-org-node {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding-top: 8px;
  padding-bottom: 8px;
  border-top: 1px solid var(--border-subtle);
}

.mx-org-node:first-child {
  border-top: 0;
}

.mx-org-meta {
  color: var(--text-secondary);
  font-size: 0.76rem;
}
</style>
