<script setup lang="ts">
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import type { AgentDetail } from '../../../types';
import { configEntries, configModeLabelKey } from './agentCardView';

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

const toolEntries = computed(() => configEntries(props.agent?.allow_tools));
const skillEntries = computed(() => configEntries(props.agent?.allow_skills));
</script>

<template>
  <div class="mx-agent-panel">
    <p v-if="!agent" class="mx-hint">{{ t('agent.loadingInfo') }}</p>

    <template v-else>
      <section class="mx-props">
        <div class="mx-props__row">
          <span class="mx-props__label">{{ t('agent.template.label') }}</span>
          <span class="mx-props__value">{{ templateLabel }}</span>
        </div>
        <div class="mx-props__row">
          <span class="mx-props__label">{{ t('member.model') }}</span>
          <span class="mx-props__value mx-props__value--mono">{{ modelLabel }}</span>
        </div>
        <div class="mx-props__row">
          <span class="mx-props__label">{{ t('common.configMode') }}</span>
          <span class="mx-props__value">{{ toolsModeLabel }} / {{ skillsModeLabel }}</span>
        </div>
      </section>

      <section class="mx-props__section">
        <h2 class="mx-props__section-title">
          {{ t('agent.allowTools') }}
          <span class="mx-props__count">{{ toolEntries.length }}</span>
        </h2>
        <p v-if="toolEntries.length === 0" class="mx-hint">{{ toolsModeLabel }}</p>
        <p v-else class="mx-props__chips">
          <span v-for="tool in toolEntries" :key="tool" class="mx-props__chip">{{ tool }}</span>
        </p>
      </section>

      <section class="mx-props__section">
        <h2 class="mx-props__section-title">
          {{ t('agent.skills') }}
          <span class="mx-props__count">{{ skillEntries.length }}</span>
        </h2>
        <p v-if="skillEntries.length === 0" class="mx-hint">{{ skillsModeLabel }}</p>
        <p v-else class="mx-props__chips">
          <span v-for="skill in skillEntries" :key="skill" class="mx-props__chip">{{ skill }}</span>
        </p>
      </section>
    </template>
  </div>
</template>

<style scoped>
.mx-agent-panel {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.mx-props {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px;
  border-radius: 12px;
  background: var(--surface-panel, var(--surface-soft));
  border: 1px solid var(--panel-border, var(--border-subtle));
}

.mx-props__row {
  display: flex;
  gap: 10px;
  align-items: baseline;
  font-size: 0.8rem;
}

.mx-props__label {
  flex: 0 0 72px;
  color: var(--text-tertiary, var(--muted));
}

.mx-props__value {
  flex: 1 1 auto;
  min-width: 0;
  color: var(--text-primary);
  word-break: break-word;
}

.mx-props__value--mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 0.76rem;
}

.mx-props__section {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.mx-props__section-title {
  margin: 0;
  font-size: 0.78rem;
  font-weight: 600;
  color: var(--text-secondary);
  display: flex;
  align-items: center;
  gap: 6px;
}

.mx-props__count {
  padding: 0 6px;
  border-radius: 6px;
  font-size: 0.66rem;
  font-weight: 500;
  color: var(--text-tertiary, var(--muted));
  background: color-mix(in srgb, var(--surface-pill, var(--surface-soft)) 86%, transparent);
}

.mx-props__chips {
  margin: 0;
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.mx-props__chip {
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 0.7rem;
  color: var(--text-secondary);
  background: color-mix(in srgb, var(--surface-pill, var(--surface-soft)) 84%, transparent);
  word-break: break-all;
}
</style>
