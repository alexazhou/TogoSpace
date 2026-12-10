<script setup lang="ts">
import { onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { getAgentMemories } from '../../../api';
import { formatBackendDateTime } from '../../../utils';
import type { AgentMemory } from '../../../types';
import MarkdownContent from '../../../components/ui/MarkdownContent.vue';
import SettingsSection from '../settings/SettingsSection.vue';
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

const emit = defineEmits<{
  detailChange: [open: boolean];
}>();

const { t } = useI18n();

const memories = ref<AgentMemory[]>([]);
const loading = ref(false);
const failed = ref(false);
const selectedMemory = ref<AgentMemory | null>(null);

watch(selectedMemory, (val) => {
  emit('detailChange', Boolean(val));
});

function handleBack(): boolean {
  if (selectedMemory.value) {
    selectedMemory.value = null;
    return true;
  }
  return false;
}

defineExpose({ handleBack });

function updatedTimeOf(memory: AgentMemory): string {
  return formatBackendDateTime(memory.updated_at) || formatBackendDateTime(memory.created_at);
}

function updatedLabel(memory: AgentMemory): string {
  const time = updatedTimeOf(memory);
  return time ? t('agent.memoryUpdatedAt', { time }) : '';
}

async function load(): Promise<void> {
  loading.value = true;
  failed.value = false;
  memories.value = [];
  selectedMemory.value = null;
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
    <SettingsSection v-else-if="failed">
      <p class="mx-hint mx-hint--error">{{ t('agent.memoryLoadFailed') }}</p>
      <button type="button" class="mx-cell-action mx-cell-action--primary mx-agent-panel__retry" @click="load">
        {{ t('common.refresh') }}
      </button>
    </SettingsSection>
    <p v-else-if="memories.length === 0" class="mx-hint">{{ t('agent.noMemories') }}</p>

    <!-- 记忆详情子页（点击列表行 › 推入） -->
    <template v-else-if="selectedMemory">
      <SettingsSection :title="t('agent.memoryDetail')">
        <div class="mx-memory__detail-title-row">
          <p class="mx-memory__detail-title">{{ selectedMemory.title }}</p>
        </div>
        <div v-if="memoryStarMark(selectedMemory.star_level)" class="mx-kv-row">
          <span class="mx-kv-row__label">{{ t('agent.memoryStarLabel') }}</span>
          <span class="mx-kv-row__value mx-memory__star">{{ memoryStarMark(selectedMemory.star_level) }}</span>
        </div>
        <div class="mx-kv-row">
          <span class="mx-kv-row__label">{{ t('agent.memoryStatusLabel') }}</span>
          <span class="mx-kv-row__value">
            {{ selectedMemory.status === 'archived' ? t('agent.memoryArchived') : t('agent.memoryActive') }}
          </span>
        </div>
        <div v-if="updatedTimeOf(selectedMemory)" class="mx-kv-row">
          <span class="mx-kv-row__label">{{ t('agent.memoryUpdatedLabel') }}</span>
          <span class="mx-kv-row__value">{{ updatedTimeOf(selectedMemory) }}</span>
        </div>
        <div v-if="selectedMemory.tags.length" class="mx-kv-row mx-memory__tags-kv">
          <span class="mx-kv-row__label">{{ t('agent.memoryTagsLabel') }}</span>
          <span class="mx-kv-row__value mx-memory__tags-value">{{ selectedMemory.tags.join(' · ') }}</span>
        </div>
      </SettingsSection>

      <SettingsSection v-if="selectedMemory.summary" :title="t('agent.memorySummaryLabel')">
        <p class="mx-memory__detail-text">{{ selectedMemory.summary }}</p>
      </SettingsSection>

      <SettingsSection v-if="selectedMemory.content" :title="t('agent.memoryContentLabel')">
        <div class="mx-memory__detail-body">
          <MarkdownContent :content="selectedMemory.content" class="mx-memory__markdown" />
        </div>
      </SettingsSection>
    </template>

    <!-- 记忆列表（iOS Disclosure Rows，不再内联展开） -->
    <SettingsSection v-else :title="t('agent.memoryCount', { count: memories.length })">
      <ul class="mx-agent-panel__list">
        <li
          v-for="memory in memories"
          :key="memory.id"
          class="mx-memory"
          :data-star="memory.star_level"
          :data-archived="memory.status === 'archived' ? 'true' : 'false'"
        >
          <button type="button" class="mx-menu-row mx-mem-row" @click="selectedMemory = memory">
            <span class="mx-menu-row__main">
              <span class="mx-menu-row__label">
                <span v-if="memoryStarMark(memory.star_level)" class="mx-memory__star">{{ memoryStarMark(memory.star_level) }}</span>
                {{ memory.title }}
              </span>
              <span class="mx-menu-row__sub mx-memory__sub">
                {{ memory.summary || updatedLabel(memory) }}
              </span>
            </span>
            <span class="mx-menu-row__right">
              <span v-if="memory.status === 'archived'" class="mx-memory__archived">{{ t('agent.memoryArchived') }}</span>
              <span class="mx-menu-row__chevron" aria-hidden="true">›</span>
            </span>
          </button>
        </li>
      </ul>
    </SettingsSection>
  </div>
</template>

<style scoped>
.mx-agent-panel {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.mx-agent-panel__list {
  margin: 0;
  padding: 0;
  list-style: none;
}

.mx-memory {
  border-top: 1px solid var(--border-subtle);
}

.mx-memory:first-child {
  border-top: 0;
}

.mx-mem-row {
  padding-right: 14px;
}

.mx-memory__sub {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.mx-memory__detail-title-row {
  padding: 12px 14px;
}

.mx-memory__detail-title {
  margin: 0;
  font-size: 0.98rem;
  font-weight: 600;
  line-height: 1.45;
  color: var(--text-primary);
  word-break: break-word;
}

.mx-memory__tags-kv {
  align-items: flex-start;
}

.mx-memory__tags-value {
  white-space: normal;
  text-align: right;
  max-width: 70%;
}

.mx-memory__detail-text {
  margin: 0;
  padding: 12px 14px;
  font-size: 0.9rem;
  line-height: 1.55;
  color: var(--text-primary);
  word-break: break-word;
}

.mx-memory__detail-body {
  padding: 12px 14px;
}

.mx-memory__markdown {
  font-size: 0.9rem;
  line-height: 1.6;
  color: var(--text-secondary);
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
