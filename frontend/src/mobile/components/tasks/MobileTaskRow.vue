<script setup lang="ts">
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import type { AgentTask } from '../../../types';
import { formatRoomListTime } from '../../../utils';

/**
 * 任务列表行（#502）。
 *
 * 视觉沿用 #492 定下的「通栏行 + 1px 分割线 + 无外层卡片」，与对话列表同一套语言；
 * 状态文案复用 `agent.taskStatus.*`（PC 任务面板同一套），不新造中文。
 * 只读：整行是一个进入详情的按钮，不含任何写操作。
 */
const props = defineProps<{
  task: AgentTask;
  /** 负责人展示名（空串则不渲染该段）。 */
  owner: string;
}>();

const emit = defineEmits<{ open: [] }>();

const { t } = useI18n();

const statusLabel = computed(() => t(`agent.taskStatus.${props.task.status}`));
const statusClass = computed(() => `mx-task-row__status--${props.task.status.toLowerCase()}`);
const timeLabel = computed(() => formatRoomListTime(props.task.updated_at ?? props.task.created_at));
</script>

<template>
  <button type="button" class="mx-task-row" @click="emit('open')">
    <span class="mx-task-row__main">
      <span class="mx-task-row__title">{{ task.title }}</span>
      <span class="mx-task-row__meta">
        <span class="mx-task-row__status" :class="statusClass">{{ statusLabel }}</span>
        <span v-if="owner" class="mx-task-row__owner">{{ owner }}</span>
        <span class="mx-task-row__time">{{ timeLabel }}</span>
      </span>
    </span>

    <svg class="mx-task-row__chevron" viewBox="0 0 24 24" width="16" height="16" aria-hidden="true">
      <path
        d="M9.5 5.5 16 12l-6.5 6.5"
        fill="none"
        stroke="currentColor"
        stroke-width="1.9"
        stroke-linecap="round"
        stroke-linejoin="round"
      />
    </svg>
  </button>
</template>

<style scoped>
.mx-task-row {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  padding: 12px 16px;
  border: 0;
  border-bottom: 1px solid var(--mx-row-divider);
  background: transparent;
  color: inherit;
  font: inherit;
  text-align: left;
  -webkit-tap-highlight-color: transparent;
}

.mx-task-row:active {
  background: var(--surface-panel-muted);
}

.mx-task-row__main {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  gap: 5px;
  min-width: 0;
}

.mx-task-row__title {
  overflow: hidden;
  color: var(--text-primary);
  font-size: 0.94rem;
  font-weight: 600;
  line-height: 1.35;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mx-task-row__meta {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  color: var(--text-tertiary);
  font-size: 0.74rem;
}

.mx-task-row__status {
  flex: 0 0 auto;
  padding: 1px 7px;
  border-radius: 7px;
  background: var(--surface-chip);
  color: var(--text-secondary);
  font-size: 0.66rem;
  white-space: nowrap;
}

/* 在办：蓝；验收相关：橙（与 PC 任务面板同一套状态色语意） */
.mx-task-row__status--in_progress,
.mx-task-row__status--wait_review,
.mx-task-row__status--todo,
.mx-task-row__status--pending {
  background: color-mix(in srgb, var(--state-info) 22%, transparent);
  color: var(--state-info);
}

.mx-task-row__status--reviewing {
  background: color-mix(in srgb, var(--state-warning) 22%, transparent);
  color: var(--state-warning);
}

.mx-task-row__status--on_hold {
  background: color-mix(in srgb, var(--state-warning) 16%, transparent);
  color: var(--state-warning);
}

.mx-task-row__owner {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mx-task-row__time {
  flex: 0 0 auto;
  margin-left: auto;
}

.mx-task-row__chevron {
  flex: 0 0 auto;
  color: var(--text-tertiary);
}
</style>
