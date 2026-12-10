<script setup lang="ts">
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import type { AgentDetail, ContainerRuntimeInfo } from '../../../types';
import SettingsSection from '../settings/SettingsSection.vue';

/**
 * 手机端「容器」面板（#514）。
 *
 * 数据来自 Agent 详情接口里携带的容器快照（`containers` / `exec_env` /
 * `current_container_id` / `container_count`），与 PC `AgentContainerPanel` 同源，
 * 不额外请求、不订阅实时事件（实时变化由 WS 推进 runtimeStore，卡片是「此刻快照」）。
 *
 * 呈现差异：PC 用四列表格，393px 上表格必然横向溢出；这里改成每容器一张小卡，
 * 字段名与字段值上下排列，`state` 保持 Docker 原样（PC 明确不翻译，这里也不翻译）。
 */
const props = defineProps<{ agent: AgentDetail | null }>();

const { t } = useI18n();

const execEnvLabel = computed(() => (
  props.agent?.exec_env === 'container' ? t('agent.execEnv.container') : t('agent.execEnv.host')
));

const currentContainerId = computed(() => props.agent?.current_container_id ?? null);

const containers = computed<ContainerRuntimeInfo[]>(() => props.agent?.containers ?? []);

/** 与 PC 一致：优先用接口的 `container_count`，缺失时退回列表长度。 */
const containerCount = computed(() => {
  const fromApi = props.agent?.container_count;
  if (typeof fromApi === 'number') {
    return fromApi;
  }
  return containers.value.length;
});
</script>

<template>
  <div class="mx-agent-panel">
    <p v-if="!agent" class="mx-hint">{{ t('agent.loadingInfo') }}</p>

    <template v-else>
      <SettingsSection :title="t('agent.execEnv.label')">
        <div class="mx-kv-row">
          <span class="mx-kv-row__label">{{ t('agent.execEnv.label') }}</span>
          <span class="mx-kv-row__value mx-env__value">{{ execEnvLabel }}</span>
        </div>
        <div v-if="currentContainerId" class="mx-kv-row">
          <span class="mx-kv-row__label">{{ t('agent.execEnv.currentContainer') }}</span>
          <span class="mx-kv-row__value mx-env__value--mono">{{ currentContainerId }}</span>
        </div>
      </SettingsSection>

      <SettingsSection :title="containerCount > 0 ? `${t('agent.containers.label')} · ${containerCount}` : t('agent.containers.label')">
        <p v-if="containers.length === 0" class="mx-empty">{{ t('agent.containers.empty') }}</p>

        <ul v-else class="mx-container-list">
          <li v-for="item in containers" :key="item.record_id" class="mx-container">
            <div class="mx-kv-row">
              <span class="mx-kv-row__label mx-container__name">{{ item.container_name }}</span>
              <span v-if="item.is_entered" class="mx-kv-row__value mx-container__entered">{{ t('agent.containers.entered') }}</span>
            </div>
            <div class="mx-kv-row">
              <span class="mx-kv-row__label">{{ t('agent.containers.containerId') }}</span>
              <span class="mx-kv-row__value mx-container__mono">{{ item.container_id || t('agent.containers.pending') }}</span>
            </div>
            <div class="mx-kv-row">
              <span class="mx-kv-row__label">{{ t('agent.containers.image') }}</span>
              <span class="mx-kv-row__value mx-container__mono">{{ item.image }}</span>
            </div>
            <div class="mx-kv-row">
              <span class="mx-kv-row__label">{{ t('agent.containers.state') }}</span>
              <span class="mx-kv-row__value mx-container__mono">{{ item.state }}</span>
            </div>
          </li>
        </ul>
      </SettingsSection>
    </template>
  </div>
</template>

<style scoped>
.mx-agent-panel {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.mx-env__value--mono,
.mx-container__mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 0.84rem;
}

.mx-container-list {
  margin: 0;
  padding: 0;
  list-style: none;
}

.mx-container {
  border-top: 1px solid var(--border-subtle);
}

.mx-container:first-child {
  border-top: 0;
}

.mx-container__name {
  font-weight: 600;
  word-break: break-all;
}

.mx-container__entered {
  color: var(--state-success, var(--good));
  font-weight: 500;
}
</style>
