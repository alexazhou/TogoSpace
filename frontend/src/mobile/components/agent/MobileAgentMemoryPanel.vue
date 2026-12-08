<script setup lang="ts">
import { onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { getAgentMemories } from '../../../api';
import { formatBackendDateTime } from '../../../utils';
import type { AgentMemory } from '../../../types';
import { memoryStarMark } from './agentCardView';

/**
 * 手机端「记忆」面板（#514）。
 *
 * 数据走 PC 同一接口 `GET /agents/<id>/memories.json`（`getAgentMemories(agentId, true)`，
 * 与 PC `AgentMemoryPanel` 一样把已归档的也取回来——否则「归档过什么」在手机上永远看不到）。
 *
 * 只读：不提供加星/归档/删除。星标用 ★/★★ 符号表达，正文默认收起
 * （记忆正文可能上千字，手机上直接铺开会把整屏吃掉）。
 */
const props = defineProps<{ agentId: number }>();

const { t } = useI18n();

const memories = ref<AgentMemory[]>([]);
const loading = ref(false);
const failed = ref(false);

function updatedLabel(memory: AgentMemory): string {
  const time = formatBackendDateTime(memory.updated_at) || formatBackendDateTime(memory.created_at);
  return time ? t('agent.memoryUpdatedAt', { time }) : '';
}

async function load(): Promise<void> {
  loading.value = true;
  failed.value = false;
  memories.value = [];
  try {
    memories.value = await getAgentMemories(props.agentId, true);
  } catch (error) {
    failed.value = true;
    console.error('[mobile][agent-card] memories load failed', error);
  } finally {
    loading.value = false;
  }
}

onMounted(load);
watch(() => props.agentId, () => void load());
</script>

<template>
  <div class="mx-agent-panel">
    <p v-if="loading" class="mx-hint">{{ t('agent.loadingMemories') }}</p>
    <template v-else-if="failed">
      <p class="mx-hint mx-hint--error">{{ t('agent.memoryLoadFailed') }}</p>
      <button type="button" class="mx-agent-panel__retry" @click="load">{{ t('common.refresh') }}</button>
    </template>
    <p v-else-if="memories.length === 0" class="mx-hint">{{ t('agent.noMemories') }}</p>

    <template v-else>
      <p class="mx-agent-panel__count">{{ t('agent.memoryCount', { count: memories.length }) }}</p>
      <ul class="mx-agent-panel__list">
        <li
          v-for="memory in memories"
          :key="memory.id"
          class="mx-memory"
          :data-star="memory.star_level"
          :data-archived="memory.status === 'archived' ? 'true' : 'false'"
        >
          <div class="mx-memory__head">
            <span v-if="memoryStarMark(memory.star_level)" class="mx-memory__star">
              {{ memoryStarMark(memory.star_level) }}
            </span>
            <p class="mx-memory__title">{{ memory.title }}</p>
            <span v-if="memory.status === 'archived'" class="mx-memory__archived">
              {{ t('agent.memoryArchived') }}
            </span>
          </div>

          <p v-if="memory.summary" class="mx-memory__summary">{{ memory.summary }}</p>

          <p v-if="memory.tags.length" class="mx-memory__tags">
            <span v-for="tag in memory.tags" :key="tag" class="mx-memory__tag">{{ tag }}</span>
          </p>

          <details v-if="memory.content" class="mx-memory__details">
            <summary class="mx-memory__toggle">{{ t('agent.memoryExpand') }}</summary>
            <p class="mx-memory__content">{{ memory.content }}</p>
          </details>

          <p v-if="updatedLabel(memory)" class="mx-memory__meta">{{ updatedLabel(memory) }}</p>
        </li>
      </ul>
    </template>
  </div>
</template>

<style scoped>
.mx-agent-panel {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.mx-agent-panel__count {
  margin: 0;
  font-size: 0.72rem;
  color: var(--text-tertiary, var(--muted));
}

.mx-agent-panel__list {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.mx-memory {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 10px;
  border-radius: 12px;
  background: var(--surface-panel, var(--surface-soft));
  border: 1px solid var(--panel-border, var(--border-subtle));
}

.mx-memory[data-archived='true'] {
  opacity: 0.72;
}

.mx-memory__head {
  display: flex;
  align-items: baseline;
  gap: 6px;
}

.mx-memory__star {
  flex: 0 0 auto;
  color: var(--state-warning, var(--warn, #d19a00));
  font-size: 0.78rem;
}

.mx-memory__title {
  margin: 0;
  flex: 1 1 auto;
  min-width: 0;
  font-size: 0.88rem;
  font-weight: 600;
  color: var(--text-primary);
  word-break: break-word;
}

.mx-memory__archived {
  flex: 0 0 auto;
  padding: 1px 6px;
  border-radius: 6px;
  font-size: 0.66rem;
  color: var(--text-tertiary, var(--muted));
  background: color-mix(in srgb, var(--surface-pill, var(--surface-soft)) 86%, transparent);
}

.mx-memory__summary,
.mx-memory__content,
.mx-memory__meta {
  margin: 0;
  font-size: 0.76rem;
  color: var(--text-secondary);
  word-break: break-word;
}

.mx-memory__meta {
  font-size: 0.7rem;
  color: var(--text-tertiary, var(--muted));
}

.mx-memory__tags {
  margin: 0;
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.mx-memory__tag {
  padding: 1px 6px;
  border-radius: 999px;
  font-size: 0.66rem;
  color: var(--text-secondary);
  background: color-mix(in srgb, var(--surface-pill, var(--surface-soft)) 80%, transparent);
}

.mx-memory__toggle {
  font-size: 0.72rem;
  color: var(--state-info, var(--accent));
  cursor: pointer;
}

.mx-memory__content {
  margin-top: 4px;
  white-space: pre-wrap;
}

.mx-agent-panel__retry {
  align-self: center;
  padding: 8px 14px;
  border-radius: 10px;
  border: 1px solid var(--panel-border, var(--border-subtle));
  background: transparent;
  color: var(--text-secondary);
  font-size: 0.8rem;
}
</style>
