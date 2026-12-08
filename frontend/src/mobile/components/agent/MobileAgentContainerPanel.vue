<script setup lang="ts">
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import type { AgentDetail, ContainerRuntimeInfo } from '../../../types';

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
      <section class="mx-env">
        <div class="mx-env__row">
          <span class="mx-env__label">{{ t('agent.execEnv.label') }}</span>
          <span class="mx-env__value">{{ execEnvLabel }}</span>
        </div>
        <div v-if="currentContainerId" class="mx-env__row">
          <span class="mx-env__label">{{ t('agent.execEnv.currentContainer') }}</span>
          <span class="mx-env__value mx-env__value--mono">{{ currentContainerId }}</span>
        </div>
      </section>

      <section class="mx-agent-group">
        <h2 class="mx-agent-group__title">
          {{ t('agent.containers.label') }}
          <span v-if="containerCount > 0" class="mx-agent-group__count">{{ containerCount }}</span>
        </h2>

        <p v-if="containers.length === 0" class="mx-hint">{{ t('agent.containers.empty') }}</p>

        <ul v-else class="mx-container-list">
          <li v-for="item in containers" :key="item.record_id" class="mx-container">
            <div class="mx-container__head">
              <span class="mx-container__name">{{ item.container_name }}</span>
              <span v-if="item.is_entered" class="mx-container__entered">{{ t('agent.containers.entered') }}</span>
            </div>
            <dl class="mx-container__fields">
              <div class="mx-container__field">
                <dt>{{ t('agent.containers.containerId') }}</dt>
                <dd class="mx-container__mono">{{ item.container_id || t('agent.containers.pending') }}</dd>
              </div>
              <div class="mx-container__field">
                <dt>{{ t('agent.containers.image') }}</dt>
                <dd class="mx-container__mono">{{ item.image }}</dd>
              </div>
              <div class="mx-container__field">
                <dt>{{ t('agent.containers.state') }}</dt>
                <dd class="mx-container__mono">{{ item.state }}</dd>
              </div>
            </dl>
          </li>
        </ul>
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

.mx-env {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px;
  border-radius: 12px;
  background: var(--surface-panel, var(--surface-soft));
  border: 1px solid var(--panel-border, var(--border-subtle));
}

.mx-env__row {
  display: flex;
  gap: 10px;
  align-items: baseline;
  font-size: 0.8rem;
}

.mx-env__label {
  flex: 0 0 72px;
  color: var(--text-tertiary, var(--muted));
}

.mx-env__value {
  color: var(--text-primary);
  word-break: break-word;
}

.mx-env__value--mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 0.76rem;
}

.mx-agent-group {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.mx-agent-group__title {
  margin: 0;
  font-size: 0.78rem;
  font-weight: 600;
  color: var(--text-secondary);
  display: flex;
  align-items: center;
  gap: 6px;
}

.mx-agent-group__count {
  padding: 0 6px;
  border-radius: 6px;
  font-size: 0.66rem;
  font-weight: 500;
  color: var(--text-tertiary, var(--muted));
  background: color-mix(in srgb, var(--surface-pill, var(--surface-soft)) 86%, transparent);
}

.mx-container-list {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.mx-container {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px;
  border-radius: 12px;
  background: var(--surface-panel, var(--surface-soft));
  border: 1px solid var(--panel-border, var(--border-subtle));
}

.mx-container__head {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.mx-container__name {
  font-size: 0.86rem;
  font-weight: 600;
  color: var(--text-primary);
  word-break: break-all;
}

.mx-container__entered {
  padding: 1px 6px;
  border-radius: 6px;
  font-size: 0.66rem;
  color: var(--state-success, var(--good));
  background: color-mix(in srgb, var(--state-success, var(--good)) 14%, transparent);
}

.mx-container__fields {
  margin: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.mx-container__field {
  display: flex;
  gap: 8px;
  align-items: baseline;
}

.mx-container__field dt {
  flex: 0 0 64px;
  font-size: 0.7rem;
  color: var(--text-tertiary, var(--muted));
}

.mx-container__field dd {
  margin: 0;
  flex: 1 1 auto;
  min-width: 0;
  font-size: 0.72rem;
  color: var(--text-secondary);
  word-break: break-all;
}

.mx-container__mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}
</style>
