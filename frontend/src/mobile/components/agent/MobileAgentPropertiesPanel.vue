<script setup lang="ts">
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import type { AgentDetail } from '../../../types';
import SettingsSection from '../settings/SettingsSection.vue';
import { agentCardTabLabelKey, configEntries, configModeLabelKey, configModeOf } from './agentCardView';

/**
 * 手机端「属性」面板（#514）—— **只读快照**。
 *
 * 数据全部来自已加载的 Agent 详情（`GET /agents/<id>.json`），不额外请求、
 * 不调用 `updateAgentProperties`：PC 那张面板是编辑表单，手机端按本单边界
 * 「不做 PC 上没有的操作按钮」，所以这里只把当前值摊开给人看。
 *
 * 字段口径与 PC 对齐：
 * - `role_template_id` 非正数 = 未配置模板（PC `roleTemplateId` 同判据）；
 * - `allow_tools` / `allow_skills` 为 `null` = **不限**（自动），空数组 = 手动但一条没选。
 *   这两种不能画成同一句话，否则「全部开放」和「一条都没开」在界面上长得一样。
 * - 顺带一条：不限（`null`）时**不画计数 chip**，取值走行内左对齐的 `.mx-props__mode`；
 *   手动空选才画 `0`。否则「不限」被写成「0」，正好把意思说反（验收打回项）。
 */
const props = defineProps<{ agent: AgentDetail | null }>();

const { t } = useI18n();

const templateLabel = computed(() => {
  const id = props.agent?.role_template_id;
  if (typeof id === 'number' && id > 0) {
    return t('agent.templateFallback', { id });
  }
  return t('agent.noTemplate');
});

const modelLabel = computed(() => props.agent?.model?.trim() || t('common.notSet'));

const toolsModeLabel = computed(() => t(configModeLabelKey(props.agent?.allow_tools)));
const skillsModeLabel = computed(() => t(configModeLabelKey(props.agent?.allow_skills)));

/**
 * 计数 chip 只在**手动**模式下有意义：
 * `null` = 不限（自动），这时候画个 `0` 会读成「一个工具都没开」，与「全部开放」正好相反。
 * 空数组才是真的 0 条，那时 chip 显示 0 是对的。
 */
const toolsMode = computed(() => configModeOf(props.agent?.allow_tools));
const skillsMode = computed(() => configModeOf(props.agent?.allow_skills));

const toolEntries = computed(() => configEntries(props.agent?.allow_tools));
const skillEntries = computed(() => configEntries(props.agent?.allow_skills));
</script>

<template>
  <div class="mx-agent-panel">
    <p v-if="!agent" class="mx-hint">{{ t('agent.loadingInfo') }}</p>

    <template v-else>
      <SettingsSection :title="t(agentCardTabLabelKey('properties'))">
        <div class="mx-kv-row">
          <span class="mx-kv-row__label">{{ t('agent.template.label') }}</span>
          <span class="mx-kv-row__value">{{ templateLabel }}</span>
        </div>
        <div class="mx-kv-row">
          <span class="mx-kv-row__label">{{ t('member.model') }}</span>
          <span class="mx-kv-row__value mx-props__value--mono">{{ modelLabel }}</span>
        </div>
        <div class="mx-kv-row">
          <span class="mx-kv-row__label">{{ t('common.configMode') }}</span>
          <span class="mx-kv-row__value">{{ toolsModeLabel }} / {{ skillsModeLabel }}</span>
        </div>
      </SettingsSection>

      <SettingsSection :title="t('agent.allowTools')">
        <div class="mx-kv-row">
          <span class="mx-kv-row__label">{{ t('common.configMode') }}</span>
          <span v-if="toolsMode === 'manual'" class="mx-kv-row__value mx-props__count">{{ toolEntries.length }}</span>
          <span v-else class="mx-kv-row__value mx-props__mode">{{ toolsModeLabel }}</span>
        </div>
        <div v-for="tool in toolEntries" :key="tool" class="mx-kv-row">
          <span class="mx-kv-row__label mx-props__chip">{{ tool }}</span>
        </div>
      </SettingsSection>

      <SettingsSection :title="t('agent.skills')">
        <div class="mx-kv-row">
          <span class="mx-kv-row__label">{{ t('common.configMode') }}</span>
          <span v-if="skillsMode === 'manual'" class="mx-kv-row__value mx-props__count">{{ skillEntries.length }}</span>
          <span v-else class="mx-kv-row__value mx-props__mode">{{ skillsModeLabel }}</span>
        </div>
        <div v-for="skill in skillEntries" :key="skill" class="mx-kv-row">
          <span class="mx-kv-row__label mx-props__chip">{{ skill }}</span>
        </div>
      </SettingsSection>
    </template>
  </div>
</template>

<style scoped>
.mx-agent-panel {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.mx-props__value--mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 0.86rem;
}

.mx-props__chip {
  word-break: break-all;
}
</style>
