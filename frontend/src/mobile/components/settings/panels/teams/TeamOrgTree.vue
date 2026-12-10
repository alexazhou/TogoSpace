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
import { computed, ref, watch } from 'vue';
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
  subpageTitle: [title: string];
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

function isDepartmentNode(node: TeamGraphNode | null | undefined): boolean {
  return Boolean(node && node.kind === 'member' && node.hasDepartment && node.departmentName?.trim());
}

const hasDepartmentTree = computed(() => isDepartmentNode(graphRootNode.value));

const departmentNodes = computed<FlatNode[]>(() =>
  flatNodes.value.filter((item) => isDepartmentNode(item.node) || item.node.kind === 'pending'),
);

const deptStack = ref<string[]>([]);

function findGraphNode(node: TeamGraphNode | null, id: string): TeamGraphNode | null {
  if (!node) {
    return null;
  }
  if (node.id === id) {
    return node;
  }
  for (const child of node.children ?? []) {
    const found = findGraphNode(child, id);
    if (found) {
      return found;
    }
  }
  return null;
}

const currentDeptNode = computed<TeamGraphNode | null>(() => {
  const id = deptStack.value[deptStack.value.length - 1];
  return id ? findGraphNode(graphRootNode.value, id) : null;
});

const currentDeptMembers = computed(() =>
  (currentDeptNode.value?.children ?? []).filter((c) => c.kind === 'member' && !isDepartmentNode(c)),
);

const currentDeptSubDepts = computed(() =>
  (currentDeptNode.value?.children ?? []).filter((c) => isDepartmentNode(c)),
);

const currentDeptPendingSlots = computed(() =>
  (currentDeptNode.value?.children ?? []).filter((c) => c.kind === 'pending'),
);

function syncDepartmentForm(nodeId: string): void {
  if (isReadonly.value) {
    openDepartmentViewer(nodeId);
  } else {
    openDepartmentEditor(nodeId);
  }
}

function enterDepartment(nodeId: string): void {
  deptStack.value = [...deptStack.value, nodeId];
  syncDepartmentForm(nodeId);
}

function onSaveDepartment(): void {
  const id = currentDeptNode.value?.id;
  saveDepartmentEditor();
  if (id) {
    syncDepartmentForm(id);
  }
}

function directMemberCount(dept: TeamGraphNode): number {
  return (dept.children ?? []).filter((c) => c.kind === 'member' && !isDepartmentNode(c)).length;
}

watch([() => currentDeptNode.value?.id, isReadonly], ([nodeId]) => {
  if (nodeId && !memberEditorOpen.value) {
    syncDepartmentForm(nodeId);
  }
});

watch(graphRootNode, (root) => {
  if (deptStack.value.length && !findGraphNode(root, deptStack.value[deptStack.value.length - 1])) {
    deptStack.value = [];
    closeDepartmentEditor();
  }
});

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

const memberPicker = ref<'role' | 'model' | 'driver' | null>(null);

const selectedModelLabel = computed(() => {
  const found = memberModelOptions.value.find((o) => o.value === memberEditorModel.value);
  return found?.label || memberEditorModel.value || currentTemplateModelLabel.value;
});

const selectedDriverLabel = computed(() => {
  const found = memberDriverOptions.value.find((o) => o.value === memberEditorDriver.value);
  return found?.label || memberEditorDriver.value || t('common.notConfigured');
});

watch(memberEditorOpen, (open) => {
  if (!open) {
    memberPicker.value = null;
  }
});

const activeSubpageTitle = computed(() => {
  if (memberEditorOpen.value) {
    if (memberPicker.value === 'role') {
      return t('member.selectedRole');
    }
    if (memberPicker.value === 'model') {
      return t('member.model');
    }
    if (memberPicker.value === 'driver') {
      return t('member.driver');
    }
    return memberEditorName.value || (memberEditorEditable.value ? t('teamTree.editMember') : t('teamTree.viewMember'));
  }
  if (currentDeptNode.value) {
    return currentDeptNode.value.departmentName || currentDeptNode.value.name || t('teamTree.viewDept');
  }
  return '';
});

watch(activeSubpageTitle, (title) => {
  emit('subpageTitle', title);
}, { immediate: true });

function handleBack(): boolean {
  if (memberEditorOpen.value && memberPicker.value) {
    memberPicker.value = null;
    return true;
  }
  if (memberEditorOpen.value) {
    closeMemberEditor();
    return true;
  }
  if (deptStack.value.length > 0) {
    deptStack.value = deptStack.value.slice(0, -1);
    if (deptStack.value.length === 0) {
      closeDepartmentEditor();
    }
    return true;
  }
  return false;
}

defineExpose({ handleBack });
</script>

<template>
  <!-- 成员选择器（四级：角色 / 模型 / 驱动，iOS Checkmark 列表） -->
  <div v-if="memberEditorOpen && memberPicker" class="mx-org-subpage" data-test="member-picker">
    <template v-if="memberPicker === 'role'">
      <SettingsSection>
        <label class="mx-kv-row">
          <span class="mx-kv-row__label">{{ t('member.searchRole') }}</span>
          <input
            :value="memberEditorKeyword"
            class="mx-kv-row__input"
            type="text"
            :placeholder="t('member.searchRole')"
            @input="memberEditorKeyword = ($event.target as HTMLInputElement).value"
          />
        </label>
      </SettingsSection>
      <SettingsSection :title="t('member.selectedRole')">
        <button
          type="button"
          class="mx-menu-row mx-org-row"
          @click="replaceSelectedTemplate(null); memberPicker = null"
        >
          <span class="mx-menu-row__main">
            <span class="mx-menu-row__label">{{ t('common.notConfigured') }}</span>
          </span>
          <span class="mx-menu-row__right">
            <span v-if="memberEditorTemplateId === null" class="mx-org-check">✓</span>
          </span>
        </button>
        <button
          v-for="opt in filteredMemberTemplateOptions"
          :key="opt.id"
          type="button"
          class="mx-menu-row mx-org-row"
          @click="replaceSelectedTemplate(opt.id); memberPicker = null"
        >
          <span class="mx-menu-row__main">
            <span class="mx-menu-row__label">{{ opt.displayName }}</span>
            <span v-if="opt.soul" class="mx-menu-row__sub">{{ opt.soul.slice(0, 48) }}</span>
          </span>
          <span class="mx-menu-row__right">
            <span v-if="memberEditorTemplateId === opt.id" class="mx-org-check">✓</span>
          </span>
        </button>
      </SettingsSection>
    </template>

    <SettingsSection v-else-if="memberPicker === 'model'" :title="t('member.model')">
      <button
        v-for="opt in memberModelOptions"
        :key="opt.value"
        type="button"
        class="mx-menu-row mx-org-row"
        @click="memberEditorModel = opt.value; memberPicker = null"
      >
        <span class="mx-menu-row__main">
          <span class="mx-menu-row__label">{{ opt.label }}</span>
        </span>
        <span class="mx-menu-row__right">
          <span v-if="memberEditorModel === opt.value" class="mx-org-check">✓</span>
        </span>
      </button>
    </SettingsSection>

    <SettingsSection v-else :title="t('member.driver')">
      <button
        v-for="opt in memberDriverOptions"
        :key="opt.value"
        type="button"
        class="mx-menu-row mx-org-row"
        @click="memberEditorDriver = opt.value; memberPicker = null"
      >
        <span class="mx-menu-row__main">
          <span class="mx-menu-row__label">{{ opt.label }}</span>
        </span>
        <span class="mx-menu-row__right">
          <span v-if="memberEditorDriver === opt.value" class="mx-org-check">✓</span>
        </span>
      </button>
    </SettingsSection>
  </div>

  <!-- 成员编辑器（三级：iOS Key-Value 列表） -->
  <div v-else-if="memberEditorOpen" class="mx-org-subpage" data-test="member-editor">
    <SettingsSection :title="t('member.title')">
      <label class="mx-kv-row">
        <span class="mx-kv-row__label">{{ t('member.name') }}</span>
        <input
          :value="memberEditorName"
          class="mx-kv-row__input"
          data-test="member-name"
          type="text"
          :readonly="!memberEditorEditable"
          @input="memberEditorName = ($event.target as HTMLInputElement).value"
        />
      </label>
      <div v-if="currentEditingMemberEmployeeNumber" class="mx-kv-row">
        <span class="mx-kv-row__label">{{ t('member.employeeId') }}</span>
        <span class="mx-kv-row__value">#{{ currentEditingMemberEmployeeNumber }}</span>
      </div>

      <button
        v-if="memberEditorEditable"
        type="button"
        class="mx-kv-row mx-kv-row--link"
        data-test="member-template"
        @click="memberPicker = 'role'"
      >
        <span class="mx-kv-row__label">{{ t('member.selectedRole') }}</span>
        <span class="mx-kv-row__right">
          <span class="mx-kv-row__value">{{ currentTemplateName || t('common.notConfigured') }}</span>
          <span class="mx-kv-row__chevron" aria-hidden="true">›</span>
        </span>
      </button>
      <div v-else class="mx-kv-row">
        <span class="mx-kv-row__label">{{ t('member.selectedRole') }}</span>
        <span class="mx-kv-row__value">{{ currentTemplateName || t('common.notConfigured') }}</span>
      </div>

      <button
        v-if="memberEditorEditable"
        type="button"
        class="mx-kv-row mx-kv-row--link"
        data-test="member-model"
        @click="memberPicker = 'model'"
      >
        <span class="mx-kv-row__label">{{ t('member.model') }}</span>
        <span class="mx-kv-row__right">
          <span class="mx-kv-row__value">{{ selectedModelLabel }}</span>
          <span class="mx-kv-row__chevron" aria-hidden="true">›</span>
        </span>
      </button>
      <div v-else class="mx-kv-row">
        <span class="mx-kv-row__label">{{ t('member.model') }}</span>
        <span class="mx-kv-row__value">{{ selectedModelLabel }}</span>
      </div>

      <button
        v-if="memberEditorEditable"
        type="button"
        class="mx-kv-row mx-kv-row--link"
        data-test="member-driver"
        @click="memberPicker = 'driver'"
      >
        <span class="mx-kv-row__label">{{ t('member.driver') }}</span>
        <span class="mx-kv-row__right">
          <span class="mx-kv-row__value">{{ selectedDriverLabel }}</span>
          <span class="mx-kv-row__chevron" aria-hidden="true">›</span>
        </span>
      </button>
      <div v-else class="mx-kv-row">
        <span class="mx-kv-row__label">{{ t('member.driver') }}</span>
        <span class="mx-kv-row__value">{{ selectedDriverLabel }}</span>
      </div>

      <p v-if="memberEditorStatus" class="mx-inline-error mx-org-subnote">{{ memberEditorStatus }}</p>
    </SettingsSection>

    <SettingsSection v-if="currentTemplateSoul" :title="currentTemplateName || t('member.selectedRole')">
      <p class="mx-org-soul">{{ currentTemplateSoul }}</p>
    </SettingsSection>

    <SettingsSection v-if="memberEditorEditable">
      <button
        type="button"
        class="mx-cell-action mx-cell-action--primary"
        data-test="member-save"
        @click="saveMemberEditor()"
      >
        {{ t('common.save') }}
      </button>
      <button type="button" class="mx-cell-action" data-test="member-close" @click="closeMemberEditor()">
        {{ t('common.cancel') }}
      </button>
    </SettingsSection>
  </div>

  <!-- 二级：部门子菜单（部门信息 + 部门主管 + 部门成员 + 下级部门） -->
  <div v-else-if="currentDeptNode" class="mx-org-subpage" data-test="department-editor">
    <SettingsSection :title="t('teamTree.deptInfo')">
      <label class="mx-kv-row">
        <span class="mx-kv-row__label">{{ t('dept.name') }}</span>
        <input
          :value="departmentEditorName"
          class="mx-kv-row__input"
          data-test="dept-name"
          type="text"
          :readonly="isReadonly"
          @input="departmentEditorName = ($event.target as HTMLInputElement).value"
        />
      </label>
      <div class="mx-org-textarea-row">
        <span class="mx-kv-row__label">{{ t('dept.responsibility') }}</span>
        <textarea
          :value="departmentEditorResponsibility"
          class="mx-org-textarea"
          data-test="dept-responsibility"
          rows="3"
          :readonly="isReadonly"
          @input="departmentEditorResponsibility = ($event.target as HTMLTextAreaElement).value"
        />
      </div>
      <button
        v-if="!isReadonly"
        type="button"
        class="mx-cell-action mx-cell-action--primary"
        data-test="dept-save"
        @click="onSaveDepartment()"
      >
        {{ t('teamTree.saveDept') }}
      </button>
    </SettingsSection>

    <SettingsSection :title="t('teamTree.deptManager')">
      <button
        type="button"
        class="mx-menu-row mx-org-row"
        :data-test="isReadonly ? `view-agent-${currentDeptNode.id}` : `edit-agent-${currentDeptNode.id}`"
        @click="
          isReadonly
            ? openMemberViewerByNode(currentDeptNode.agentId ?? null, currentDeptNode.id, currentDeptNode.name)
            : openMemberEditor(currentDeptNode.id)
        "
      >
        <span class="mx-menu-row__main">
          <span class="mx-menu-row__label">
            {{ currentDeptNode.name }}
            <span v-if="currentDeptNode.employeeNumber" class="mx-org-meta">#{{ currentDeptNode.employeeNumber }}</span>
          </span>
          <span v-if="currentDeptNode.subtitle" class="mx-menu-row__sub">{{ currentDeptNode.subtitle }}</span>
        </span>
        <span class="mx-menu-row__right">
          <span class="mx-menu-row__chevron" aria-hidden="true">›</span>
        </span>
      </button>
    </SettingsSection>

    <SettingsSection :title="t('teamTree.deptMembers')">
      <p v-if="!currentDeptMembers.length" class="mx-empty">{{ t('teamTree.noDeptMembers') }}</p>
      <button
        v-for="member in currentDeptMembers"
        :key="member.id"
        type="button"
        class="mx-menu-row mx-org-row"
        :data-test="isReadonly ? `view-agent-${member.id}` : `edit-agent-${member.id}`"
        @click="
          isReadonly
            ? openMemberViewerByNode(member.agentId ?? null, member.id, member.name)
            : openMemberEditor(member.id)
        "
      >
        <span class="mx-menu-row__main">
          <span class="mx-menu-row__label">
            {{ member.name }}
            <span v-if="member.employeeNumber" class="mx-org-meta">#{{ member.employeeNumber }}</span>
          </span>
          <span v-if="member.subtitle" class="mx-menu-row__sub">{{ member.subtitle }}</span>
        </span>
        <span class="mx-menu-row__right">
          <span class="mx-menu-row__chevron" aria-hidden="true">›</span>
        </span>
      </button>
    </SettingsSection>

    <SettingsSection
      v-if="currentDeptSubDepts.length || currentDeptPendingSlots.length || !isReadonly"
      :title="t('teamTree.subDepts')"
    >
      <button
        v-for="sub in currentDeptSubDepts"
        :key="sub.id"
        type="button"
        class="mx-menu-row mx-org-row"
        :data-test="isReadonly ? `view-dept-${sub.id}` : `edit-dept-${sub.id}`"
        @click="enterDepartment(sub.id)"
      >
        <span class="mx-menu-row__main">
          <span class="mx-menu-row__label">{{ sub.departmentName }}</span>
          <span class="mx-menu-row__sub">
            {{ sub.name }} · {{ t('teamTree.memberCount', { count: directMemberCount(sub) }) }}
          </span>
        </span>
        <span class="mx-menu-row__right">
          <span class="mx-menu-row__chevron" aria-hidden="true">›</span>
        </span>
      </button>

      <div v-for="slot in currentDeptPendingSlots" :key="slot.id" class="mx-org-node" :data-test="`org-node-${slot.id}`">
        <div class="mx-menu-row__main">
          <span class="mx-menu-row__label">{{ t('teamTree.subtitle') }}</span>
          <span class="mx-menu-row__sub">{{ t('teamTree.newDeptPrefix') }}</span>
        </div>
        <div class="mx-org-inline-actions">
          <button
            type="button"
            class="mx-inline-link"
            :data-test="`pending-edit-${slot.id}`"
            @click="editPendingSlot(slot.id)"
          >
            {{ t('common.edit') }}
          </button>
          <button
            type="button"
            class="mx-inline-link mx-inline-link--danger"
            :data-test="`pending-remove-${slot.id}`"
            @click="removePendingSlot(slot.id)"
          >
            {{ t('common.delete') }}
          </button>
        </div>
      </div>

      <button
        v-if="!isReadonly"
        type="button"
        class="mx-cell-action mx-cell-action--primary"
        :data-test="`add-sub-${currentDeptNode.id}`"
        @click="addSubordinate(currentDeptNode.id)"
      >
        {{ t('teamTree.addSubordinate') }}
      </button>
    </SettingsSection>
  </div>

  <!-- 一级：组织架构主列表（按部门分组入口） -->
  <SettingsSection v-else :title="t('teamTree.editTeamOrg')">
    <p v-if="memberPanelStatus" class="mx-org-status">{{ memberPanelStatus }}</p>
    <p v-if="inlineTeamMemberStatus" class="mx-org-status">{{ inlineTeamMemberStatus }}</p>

    <p v-if="!flatNodes.length" class="mx-empty">{{ t('teamTree.noMembers') }}</p>

    <!-- 1) 有部门树：按部门列出，每个部门一个子菜单入口 -->
    <template v-else-if="hasDepartmentTree">
      <template v-for="item in departmentNodes" :key="item.node.id">
        <div v-if="item.node.kind === 'pending'" class="mx-org-node" :style="{ paddingLeft: `${14 + item.depth * 14}px` }">
          <div class="mx-menu-row__main">
            <span class="mx-menu-row__label">{{ t('teamTree.subtitle') }}</span>
            <span class="mx-menu-row__sub">{{ t('teamTree.newDeptPrefix') }}</span>
          </div>
          <div class="mx-org-inline-actions">
            <button type="button" class="mx-inline-link" :data-test="`pending-edit-${item.node.id}`" @click="editPendingSlot(item.node.id)">
              {{ t('common.edit') }}
            </button>
            <button type="button" class="mx-inline-link mx-inline-link--danger" :data-test="`pending-remove-${item.node.id}`" @click="removePendingSlot(item.node.id)">
              {{ t('common.delete') }}
            </button>
          </div>
        </div>

        <button
          v-else
          type="button"
          class="mx-menu-row mx-org-row"
          :style="{ paddingLeft: `${14 + item.depth * 14}px` }"
          :data-test="isReadonly ? `view-dept-${item.node.id}` : `edit-dept-${item.node.id}`"
          @click="enterDepartment(item.node.id)"
        >
          <span class="mx-menu-row__main">
            <span class="mx-menu-row__label">{{ item.node.departmentName }}</span>
            <span class="mx-menu-row__sub">
              {{ item.node.name }} · {{ t('teamTree.memberCount', { count: directMemberCount(item.node) }) }}
            </span>
          </span>
          <span class="mx-menu-row__right">
            <span class="mx-menu-row__chevron" aria-hidden="true">›</span>
          </span>
        </button>
      </template>
    </template>

    <!-- 2) 无部门树 fallback（纯平铺成员列表） -->
    <template v-else>
      <template v-for="item in flatNodes" :key="item.node.id">
        <button
          v-if="isReadonly && item.node.kind !== 'pending'"
          type="button"
          class="mx-menu-row mx-org-row"
          :style="{ paddingLeft: `${14 + item.depth * 14}px` }"
          :data-test="`view-agent-${item.node.id}`"
          @click="openMemberViewerByNode(item.node.agentId ?? null, item.node.id, item.node.name)"
        >
          <span class="mx-menu-row__main">
            <span class="mx-menu-row__label">
              {{ item.node.name }}
              <span v-if="item.node.employeeNumber" class="mx-org-meta">#{{ item.node.employeeNumber }}</span>
            </span>
            <span v-if="item.node.subtitle" class="mx-menu-row__sub">{{ item.node.subtitle }}</span>
          </span>
          <span class="mx-menu-row__right">
            <span class="mx-menu-row__chevron" aria-hidden="true">›</span>
          </span>
        </button>

        <div
          v-else
          class="mx-org-node"
          :style="{ paddingLeft: `${14 + item.depth * 14}px` }"
          :data-test="`org-node-${item.node.id}`"
        >
          <div class="mx-menu-row__main">
            <span class="mx-menu-row__label">
              {{ item.node.kind === 'pending' ? t('teamTree.subtitle') : item.node.name }}
              <span v-if="item.node.employeeNumber" class="mx-org-meta">#{{ item.node.employeeNumber }}</span>
            </span>
            <span class="mx-menu-row__sub">
              <template v-if="item.node.kind === 'pending'">{{ t('teamTree.newDeptPrefix') }}</template>
              <template v-else>{{ item.node.subtitle }}</template>
            </span>
          </div>
          <div class="mx-org-inline-actions">
            <template v-if="item.node.kind === 'pending'">
              <button type="button" class="mx-inline-link" :data-test="`pending-edit-${item.node.id}`" @click="editPendingSlot(item.node.id)">
                {{ t('common.edit') }}
              </button>
              <button type="button" class="mx-inline-link mx-inline-link--danger" :data-test="`pending-remove-${item.node.id}`" @click="removePendingSlot(item.node.id)">
                {{ t('common.delete') }}
              </button>
            </template>
            <template v-else>
              <button type="button" class="mx-inline-link" :data-test="`edit-agent-${item.node.id}`" @click="openMemberEditor(item.node.id)">
                {{ t('common.edit') }}
              </button>
              <button type="button" class="mx-inline-link" :data-test="`add-sub-${item.node.id}`" @click="addSubordinate(item.node.id)">
                {{ t('teamTree.addSubordinate') }}
              </button>
              <button type="button" class="mx-inline-link mx-inline-link--danger" :data-test="`remove-member-${item.node.id}`" @click="toggleTeamMember(item.node.id)">
                {{ t('teamTree.removeMember') }}
              </button>
            </template>
          </div>
        </div>
      </template>
    </template>

    <!-- 危险动作确认（composable 的 confirmState）-->
    <div v-if="confirmVisible" class="mx-org-subcard" data-test="org-confirm">
      <div class="mx-org-confirm-body">
        <strong class="mx-menu-row__label">{{ confirmState.title }}</strong>
        <p class="mx-menu-row__sub">{{ confirmState.message }}</p>
      </div>
      <button
        type="button"
        class="mx-cell-action"
        :class="confirmState.danger ? 'mx-cell-action--danger' : 'mx-cell-action--primary'"
        data-test="org-confirm-ok"
        @click="onConfirm()"
      >
        {{ confirmState.confirmLabel }}
      </button>
      <button type="button" class="mx-cell-action" @click="closeConfirmDialog()">{{ t('common.cancel') }}</button>
    </div>

    <!-- 底部动作条：只读态只有「编辑组织」，编辑态是「取消 / 保存」 -->
    <button
      v-for="action in memberPanelActions"
      :key="action.key"
      type="button"
      class="mx-cell-action"
      :class="action.primary ? 'mx-cell-action--primary' : ''"
      :disabled="action.disabled"
      :data-test="`org-action-${action.key}`"
      @click="onAction(action.key)"
    >
      {{ action.label }}
    </button>
  </SettingsSection>
</template>

<style scoped>
.mx-org-status {
  margin: 0;
  padding: 10px 14px;
  color: var(--text-secondary);
  font-size: 0.84rem;
  border-bottom: 1px solid var(--border-subtle);
}

.mx-org-row {
  padding-right: 14px;
}

.mx-org-node {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding-top: 10px;
  padding-right: 14px;
  padding-bottom: 10px;
  border-top: 1px solid var(--border-subtle);
}

.mx-org-node:first-child {
  border-top: 0;
}

.mx-org-meta {
  color: var(--text-secondary);
  font-size: 0.78rem;
  font-weight: 400;
}

.mx-org-inline-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
}

.mx-inline-link {
  padding: 2px 0;
  border: 0;
  background: transparent;
  color: var(--state-info);
  font-family: inherit;
  font-size: 0.84rem;
  font-weight: 500;
  cursor: pointer;
}

.mx-inline-link--danger {
  color: var(--state-danger);
}

.mx-org-subpage {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.mx-org-check {
  color: var(--state-info);
  font-size: 1rem;
  font-weight: 600;
}

.mx-org-soul {
  margin: 0;
  padding: 12px 14px;
  color: var(--text-secondary);
  font-size: 0.88rem;
  line-height: 1.5;
  white-space: pre-wrap;
}

.mx-org-subcard {
  border-top: 1px solid var(--border-subtle);
  background: var(--surface-panel-muted);
}

.mx-org-subcard__head {
  padding: 10px 14px 4px;
  color: var(--text-secondary);
  font-size: 0.78rem;
  font-weight: 600;
}

.mx-org-subnote {
  margin: 0;
  padding: 2px 14px 8px;
  color: var(--text-secondary);
  font-size: 0.78rem;
}

.mx-kv-row__select {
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
  text-align-last: right;
  padding: 0;
}

.mx-org-textarea-row {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px 14px;
  border-top: 1px solid var(--border-subtle);
}

.mx-org-textarea {
  width: 100%;
  border: 0;
  outline: none;
  resize: none;
  background: transparent;
  color: var(--text-secondary);
  font-family: inherit;
  /* 1rem = 16px：iOS Safari 在输入框字号 < 16px 时聚焦会整页放大（与基类 .mx-input 同一口径） */
  font-size: 1rem;
  line-height: 1.45;
  padding: 0;
  box-sizing: border-box;
}

.mx-org-textarea:focus {
  color: var(--text-primary);
}

.mx-org-confirm-body {
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
</style>
