<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import {
  getAvailableSkills,
  getAvailableTools,
  getFrontendConfig,
  updateAgentProperties,
  type SkillConfig,
  type ToolConfig,
} from '../../../api';
import {
  avatarIndexFromRef,
  avatarUrlByIndex,
  buildBuiltinAvatarRef,
  getAgentAvatarUrl,
  listAvatarUrls,
  normalizeAvatarRef,
} from '../../../avatar';
import type { AgentDetail, AvailableModelOption, ModelSlotOption } from '../../../types';
import { buildModelPickerOptions } from '../../../utils/modelPickerOptions';
import SettingsCheckPicker, { type CheckPickerOption } from '../settings/SettingsCheckPicker.vue';
import SettingsSection from '../settings/SettingsSection.vue';
import { agentCardTabLabelKey } from './agentCardView';

type PropsSubview = null | 'model' | 'avatar' | 'toolsMode' | 'tools' | 'skillsMode' | 'skills';

const props = defineProps<{ agent: AgentDetail | null }>();

const emit = defineEmits<{
  saved: [agent: AgentDetail];
  detailChange: [title: string];
}>();

const { t } = useI18n();

const availableTools = ref<ToolConfig[]>([]);
const availableSkills = ref<SkillConfig[]>([]);
const modelSlots = ref<ModelSlotOption[]>([]);
const availableModels = ref<AvailableModelOption[]>([]);

const selectedModel = ref('');
const selectedAvatar = ref<string | null>(null);
const configModeTools = ref<'auto' | 'manual'>('auto');
const selectedTools = ref<string[]>([]);
const configModeSkills = ref<'auto' | 'manual'>('auto');
const selectedSkills = ref<string[]>([]);

const subview = ref<PropsSubview>(null);
const saving = ref(false);
const saveError = ref('');
const saveSuccess = ref('');

const avatarOptions = listAvatarUrls();

function syncFromAgent(agent: AgentDetail | null): void {
  saveError.value = '';
  saveSuccess.value = '';
  if (!agent) {
    selectedModel.value = '';
    selectedAvatar.value = null;
    configModeTools.value = 'auto';
    selectedTools.value = [];
    configModeSkills.value = 'auto';
    selectedSkills.value = [];
    return;
  }
  selectedModel.value = agent.model || '';
  selectedAvatar.value = normalizeAvatarRef(agent.avatar);
  if (agent.allow_tools === null || agent.allow_tools === undefined) {
    configModeTools.value = 'auto';
    selectedTools.value = [];
  } else {
    configModeTools.value = 'manual';
    selectedTools.value = [...agent.allow_tools];
  }
  if (agent.allow_skills === null || agent.allow_skills === undefined) {
    configModeSkills.value = 'auto';
    selectedSkills.value = [];
  } else {
    configModeSkills.value = 'manual';
    selectedSkills.value = [...agent.allow_skills];
  }
}

watch(() => props.agent, syncFromAgent, { immediate: true });

const subviewTitle = computed(() => {
  switch (subview.value) {
    case 'model':
      return t('member.model');
    case 'avatar':
      return t('agent.avatarSectionTitle');
    case 'toolsMode':
    case 'tools':
      return t('agent.allowTools');
    case 'skillsMode':
    case 'skills':
      return t('agent.skills');
    default:
      return '';
  }
});

watch(subviewTitle, (title) => {
  emit('detailChange', title);
});

function handleBack(): boolean {
  if (subview.value !== null) {
    subview.value = null;
    return true;
  }
  return false;
}

defineExpose({ handleBack });

async function loadConfig(): Promise<void> {
  try {
    const [tools, skills, frontendConfig] = await Promise.all([
      getAvailableTools(),
      getAvailableSkills(),
      getFrontendConfig(),
    ]);
    availableTools.value = tools;
    availableSkills.value = skills;
    modelSlots.value = frontendConfig.model_slots;
    availableModels.value = frontendConfig.available_models ?? [];
  } catch (error) {
    console.error('[mobile][agent-props] load config failed', error);
  }
}

onMounted(loadConfig);

const templateLabel = computed(() => {
  const id = props.agent?.role_template_id;
  if (typeof id === 'number' && id > 0) {
    return t('agent.templateFallback', { id });
  }
  return t('agent.noTemplate');
});

const modelLabel = computed(() => selectedModel.value.trim() || t('common.auto'));

const currentAvatarPreviewUrl = computed(() => {
  const idx = avatarIndexFromRef(selectedAvatar.value);
  if (idx !== null) {
    return avatarUrlByIndex(idx);
  }
  return props.agent?.name ? getAgentAvatarUrl(props.agent.name) : '';
});

const toolsModeLabel = computed(() => t(configModeTools.value === 'auto' ? 'common.auto' : 'common.manual'));
const skillsModeLabel = computed(() => t(configModeSkills.value === 'auto' ? 'common.auto' : 'common.manual'));

const modelPickerOptions = computed<CheckPickerOption[]>(() =>
  buildModelPickerOptions({
    slots: modelSlots.value,
    availableModels: availableModels.value,
    currentValue: selectedModel.value,
    t: (key, params) => t(key, params ?? {}),
  }).map((opt) => ({
    value: opt.value,
    label: opt.label,
    group: opt.group,
  })),
);

const modePickerOptions = computed<CheckPickerOption[]>(() => [
  { value: 'auto', label: t('common.auto') },
  { value: 'manual', label: t('common.manual') },
]);

const hasChanges = computed(() => {
  const agent = props.agent;
  if (!agent) {
    return false;
  }
  if ((agent.model || '') !== selectedModel.value) {
    return true;
  }
  if (normalizeAvatarRef(agent.avatar) !== selectedAvatar.value) {
    return true;
  }
  const initialAutoTools = agent.allow_tools === null || agent.allow_tools === undefined;
  const isCurrentlyAutoTools = configModeTools.value === 'auto';
  if (initialAutoTools !== isCurrentlyAutoTools) {
    return true;
  }
  if (!isCurrentlyAutoTools) {
    const a = [...(agent.allow_tools || [])].sort().join(',');
    const b = [...selectedTools.value].sort().join(',');
    if (a !== b) {
      return true;
    }
  }
  const initialAutoSkills = agent.allow_skills === null || agent.allow_skills === undefined;
  const isCurrentlyAutoSkills = configModeSkills.value === 'auto';
  if (initialAutoSkills !== isCurrentlyAutoSkills) {
    return true;
  }
  if (!isCurrentlyAutoSkills) {
    const a = [...(agent.allow_skills || [])].sort().join(',');
    const b = [...selectedSkills.value].sort().join(',');
    if (a !== b) {
      return true;
    }
  }
  return false;
});

const canSave = computed(() => Boolean(props.agent?.id) && !saving.value && hasChanges.value);

function toggleTool(name: string): void {
  saveSuccess.value = '';
  saveError.value = '';
  selectedTools.value = selectedTools.value.includes(name)
    ? selectedTools.value.filter((item) => item !== name)
    : [...selectedTools.value, name];
}

function toggleSkill(name: string): void {
  saveSuccess.value = '';
  saveError.value = '';
  selectedSkills.value = selectedSkills.value.includes(name)
    ? selectedSkills.value.filter((item) => item !== name)
    : [...selectedSkills.value, name];
}

function handleRestore(): void {
  syncFromAgent(props.agent);
}

async function handleSave(): Promise<void> {
  if (!props.agent?.id || !canSave.value) {
    return;
  }
  saving.value = true;
  saveError.value = '';
  saveSuccess.value = '';
  try {
    const updated = await updateAgentProperties(props.agent.id, {
      model: selectedModel.value,
      allow_tools: configModeTools.value === 'auto' ? null : selectedTools.value,
      allow_skills: configModeSkills.value === 'auto' ? null : selectedSkills.value,
      avatar: selectedAvatar.value,
    });
    saveSuccess.value = t('agent.propertiesSaved');
    emit('saved', updated);
  } catch (error) {
    saveError.value = error instanceof Error ? error.message : t('common.saveFailed');
    console.error('[mobile][agent-props] save failed', error);
  } finally {
    saving.value = false;
  }
}
</script>

<template>
  <div class="mx-agent-panel">
    <p v-if="!agent" class="mx-hint">{{ t('agent.loadingInfo') }}</p>

    <!-- 二级子页：模型选择 -->
    <SettingsCheckPicker
      v-else-if="subview === 'model'"
      :title="t('member.model')"
      :options="modelPickerOptions"
      :model-value="selectedModel"
      @select="selectedModel = $event; saveSuccess = ''; subview = null"
      @cancel="subview = null"
    />

    <!-- 二级子页：工具/技能模式 -->
    <SettingsCheckPicker
      v-else-if="subview === 'toolsMode'"
      :title="t('common.configMode')"
      :options="modePickerOptions"
      :model-value="configModeTools"
      @select="configModeTools = $event as 'auto' | 'manual'; saveSuccess = ''; subview = null"
      @cancel="subview = null"
    />

    <SettingsCheckPicker
      v-else-if="subview === 'skillsMode'"
      :title="t('common.configMode')"
      :options="modePickerOptions"
      :model-value="configModeSkills"
      @select="configModeSkills = $event as 'auto' | 'manual'; saveSuccess = ''; subview = null"
      @cancel="subview = null"
    />

    <!-- 二级子页：工具多选 -->
    <div v-else-if="subview === 'tools'" class="mx-stack">
      <SettingsSection :title="t('agent.allowTools')">
        <button
          v-for="tool in availableTools"
          :key="tool.name"
          type="button"
          class="mx-menu-row mx-pick-row"
          @click="toggleTool(tool.name)"
        >
          <span class="mx-menu-row__main">
            <span class="mx-menu-row__label">{{ tool.name }}</span>
            <span v-if="tool.category" class="mx-menu-row__sub">{{ tool.category }}</span>
          </span>
          <span class="mx-menu-row__right">
            <span v-if="selectedTools.includes(tool.name)" class="mx-check-mark">✓</span>
          </span>
        </button>
        <p v-if="availableTools.length === 0" class="mx-hint">{{ t('common.none') }}</p>
        <button type="button" class="mx-cell-action mx-cell-action--primary" @click="subview = null">
          {{ t('common.confirm') }}
        </button>
      </SettingsSection>
    </div>

    <!-- 二级子页：技能多选 -->
    <div v-else-if="subview === 'skills'" class="mx-stack">
      <SettingsSection :title="t('agent.skills')">
        <button
          v-for="skill in availableSkills"
          :key="skill.name"
          type="button"
          class="mx-menu-row mx-pick-row"
          @click="toggleSkill(skill.name)"
        >
          <span class="mx-menu-row__main">
            <span class="mx-menu-row__label">{{ skill.name }}</span>
            <span class="mx-menu-row__sub">
              {{ skill.is_builtin ? t('agent.builtinSkill') : t('agent.userSkill') }}
            </span>
          </span>
          <span class="mx-menu-row__right">
            <span v-if="selectedSkills.includes(skill.name)" class="mx-check-mark">✓</span>
          </span>
        </button>
        <p v-if="availableSkills.length === 0" class="mx-hint">{{ t('common.none') }}</p>
        <button type="button" class="mx-cell-action mx-cell-action--primary" @click="subview = null">
          {{ t('common.confirm') }}
        </button>
      </SettingsSection>
    </div>

    <!-- 二级子页：头像选择 -->
    <div v-else-if="subview === 'avatar'" class="mx-stack">
      <SettingsSection :title="t('agent.avatarSectionTitle')">
        <button
          type="button"
          class="mx-menu-row mx-pick-row"
          @click="selectedAvatar = null; saveSuccess = ''; subview = null"
        >
          <span class="mx-menu-row__main">
            <span class="mx-menu-row__label">{{ t('common.auto') }}</span>
          </span>
          <span class="mx-menu-row__right">
            <span v-if="selectedAvatar === null" class="mx-check-mark">✓</span>
          </span>
        </button>
        <div class="mx-avatar-grid">
          <button
            v-for="item in avatarOptions"
            :key="item.index"
            type="button"
            class="mx-avatar-grid__item"
            :class="{ 'mx-avatar-grid__item--active': avatarIndexFromRef(selectedAvatar) === item.index }"
            :aria-label="String(item.index)"
            @click="selectedAvatar = buildBuiltinAvatarRef(item.index); saveSuccess = ''; subview = null"
          >
            <img :src="item.url" :alt="String(item.index)" width="44" height="44" loading="lazy" />
          </button>
        </div>
        <button type="button" class="mx-cell-action" @click="subview = null">{{ t('common.cancel') }}</button>
      </SettingsSection>
    </div>

    <!-- 主视图 -->
    <template v-else>
      <SettingsSection :title="t(agentCardTabLabelKey('properties'))">
        <div class="mx-kv-row">
          <span class="mx-kv-row__label">{{ t('agent.template.label') }}</span>
          <span class="mx-kv-row__value">{{ templateLabel }}</span>
        </div>
        <button type="button" class="mx-menu-row" data-test="props-avatar-row" @click="subview = 'avatar'">
          <span class="mx-menu-row__main">
            <span class="mx-menu-row__label">{{ t('agent.avatarSectionTitle') }}</span>
          </span>
          <span class="mx-menu-row__right">
            <img
              v-if="currentAvatarPreviewUrl"
              class="mx-props__avatar"
              :src="currentAvatarPreviewUrl"
              :alt="agent.name"
              width="28"
              height="28"
            />
            <span class="mx-menu-row__chevron" aria-hidden="true">›</span>
          </span>
        </button>
        <button type="button" class="mx-menu-row" data-test="props-model-row" @click="subview = 'model'">
          <span class="mx-menu-row__main">
            <span class="mx-menu-row__label">{{ t('member.model') }}</span>
          </span>
          <span class="mx-menu-row__right">
            <span class="mx-menu-row__value mx-props__value--mono">{{ modelLabel }}</span>
            <span class="mx-menu-row__chevron" aria-hidden="true">›</span>
          </span>
        </button>
      </SettingsSection>

      <SettingsSection :title="t('agent.allowTools')">
        <button type="button" class="mx-menu-row" data-test="props-tools-mode-row" @click="subview = 'toolsMode'">
          <span class="mx-menu-row__main">
            <span class="mx-menu-row__label">{{ t('common.configMode') }}</span>
          </span>
          <span class="mx-menu-row__right">
            <span class="mx-menu-row__value mx-props__mode">{{ toolsModeLabel }}</span>
            <span class="mx-menu-row__chevron" aria-hidden="true">›</span>
          </span>
        </button>
        <button
          v-if="configModeTools === 'manual'"
          type="button"
          class="mx-menu-row"
          data-test="props-tools-edit-row"
          @click="subview = 'tools'"
        >
          <span class="mx-menu-row__main">
            <span class="mx-menu-row__label">{{ t('agent.allowTools') }}</span>
          </span>
          <span class="mx-menu-row__right">
            <span class="mx-menu-row__value mx-props__count">{{ selectedTools.length }}</span>
            <span class="mx-menu-row__chevron" aria-hidden="true">›</span>
          </span>
        </button>
      </SettingsSection>

      <SettingsSection :title="t('agent.skills')">
        <button type="button" class="mx-menu-row" data-test="props-skills-mode-row" @click="subview = 'skillsMode'">
          <span class="mx-menu-row__main">
            <span class="mx-menu-row__label">{{ t('common.configMode') }}</span>
          </span>
          <span class="mx-menu-row__right">
            <span class="mx-menu-row__value mx-props__mode">{{ skillsModeLabel }}</span>
            <span class="mx-menu-row__chevron" aria-hidden="true">›</span>
          </span>
        </button>
        <button
          v-if="configModeSkills === 'manual'"
          type="button"
          class="mx-menu-row"
          data-test="props-skills-edit-row"
          @click="subview = 'skills'"
        >
          <span class="mx-menu-row__main">
            <span class="mx-menu-row__label">{{ t('agent.skills') }}</span>
          </span>
          <span class="mx-menu-row__right">
            <span class="mx-menu-row__value mx-props__count">{{ selectedSkills.length }}</span>
            <span class="mx-menu-row__chevron" aria-hidden="true">›</span>
          </span>
        </button>
      </SettingsSection>

      <SettingsSection>
        <button
          type="button"
          class="mx-cell-action mx-cell-action--primary"
          data-test="props-save-btn"
          :disabled="!canSave"
          @click="handleSave"
        >
          {{ saving ? t('common.saving') : t('common.save') }}
        </button>
        <button
          type="button"
          class="mx-cell-action"
          data-test="props-restore-btn"
          :disabled="!hasChanges || saving"
          @click="handleRestore"
        >
          {{ t('common.restore') }}
        </button>
      </SettingsSection>

      <p v-if="saveError" class="mx-hint mx-hint--error">{{ saveError }}</p>
      <p v-else-if="saveSuccess" class="mx-hint">{{ saveSuccess }}</p>
    </template>
  </div>
</template>

<style scoped>
.mx-props__value--mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 0.86rem;
}

.mx-props__chip {
  word-break: break-all;
}

.mx-props__avatar {
  border-radius: 8px;
  object-fit: cover;
}

.mx-avatar-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(52px, 1fr));
  gap: 8px;
  padding: 12px 14px;
  border-top: 1px solid var(--border-subtle);
}

.mx-avatar-grid__item {
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 4px;
  border: 2px solid transparent;
  border-radius: 12px;
  background: var(--surface-panel-muted);
}

.mx-avatar-grid__item--active {
  border-color: var(--accent);
}

.mx-avatar-grid__item img {
  border-radius: 8px;
  object-fit: cover;
}
</style>
