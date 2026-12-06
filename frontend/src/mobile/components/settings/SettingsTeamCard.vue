<script setup lang="ts">
/**
 * 顶部团队卡片（#507 对齐参考图第一张卡）。
 *
 * 左侧团队图标 + 团队名 + 第二行「主机:端口 · 连接状态（带状态点）」，右侧箭头，整卡可点进团队选择。
 *
 * **连接状态不是装饰**：`status` 必须由页面从真实信号推出（WS 连接态），组件自己不猜、不默认
 * `connected`。三种状态各有自己的文字与点色，`connecting` 用中性色而不是绿色——「正在连」不是「已连上」。
 *
 * 团队名为空（还没加载到团队）时显示占位文案，且**不显示**状态点：没有团队就谈不上「连到哪个团队」。
 */
import SettingsIcon from './SettingsIcon.vue';

withDefaults(defineProps<{
  /** 当前团队名；空字符串表示还没解析出团队。 */
  teamName: string;
  /** 主机与端口，如 `localhost:8180`；由页面从真实来源取（`location.host`）。 */
  host: string;
  /** 连接状态：必须来自真实信号。 */
  status: 'connected' | 'connecting' | 'offline';
  /** 状态文案（页面按当前语言给出）。 */
  statusText: string;
  /** 团队名缺失时的占位文案。 */
  placeholder?: string;
  /** 切换团队进行中：卡片禁用，避免连点。 */
  busy?: boolean;
}>(), {
  placeholder: '',
  busy: false,
});

const emit = defineEmits<{
  select: [];
}>();

function onClick(busy: boolean): void {
  if (!busy) {
    emit('select');
  }
}
</script>

<template>
  <button
    type="button"
    class="mx-set-teamcard"
    :class="{ 'is-busy': busy }"
    :disabled="busy"
    @click="onClick(busy)"
  >
    <SettingsIcon name="team" tone="blue" :size="38" />
    <span class="mx-set-teamcard__text">
      <span class="mx-set-teamcard__name">{{ teamName || placeholder }}</span>
      <span v-if="teamName" class="mx-set-teamcard__meta">
        <span class="mx-set-teamcard__host">{{ host }}</span>
        <span class="mx-set-teamcard__sep" aria-hidden="true">·</span>
        <span class="mx-set-teamcard__status" :data-status="status">
          <span class="mx-set-teamcard__dot" aria-hidden="true" />
          {{ statusText }}
        </span>
      </span>
    </span>
    <svg
      class="mx-set-teamcard__chevron"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      stroke-width="2"
      stroke-linecap="round"
      stroke-linejoin="round"
      aria-hidden="true"
    >
      <path d="M9 5l7 7-7 7" />
    </svg>
  </button>
</template>

<style scoped>
.mx-set-teamcard {
  display: flex;
  width: 100%;
  align-items: center;
  gap: 12px;
  min-height: 66px;
  padding: 12px 14px;
  border: 1px solid var(--border-subtle);
  border-radius: 16px;
  background: var(--surface-panel);
  color: var(--text-primary);
  font: inherit;
  text-align: left;
  cursor: pointer;
  -webkit-tap-highlight-color: transparent;
}

.mx-set-teamcard:active:not(.is-busy) {
  background: var(--mx-row-selected-bg);
}

.mx-set-teamcard.is-busy {
  opacity: 0.7;
  cursor: default;
}

.mx-set-teamcard__text {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}

.mx-set-teamcard__name {
  overflow: hidden;
  font-size: 0.98rem;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mx-set-teamcard__meta {
  display: flex;
  align-items: center;
  gap: 5px;
  overflow: hidden;
  color: var(--text-tertiary);
  font-size: 0.78rem;
  white-space: nowrap;
}

.mx-set-teamcard__host {
  overflow: hidden;
  text-overflow: ellipsis;
}

.mx-set-teamcard__sep {
  opacity: 0.6;
}

.mx-set-teamcard__status {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex: none;
}

.mx-set-teamcard__dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--text-tertiary);
}

/* 绿点只在「真的连上了」时出现 */
.mx-set-teamcard__status[data-status='connected'] .mx-set-teamcard__dot {
  background: var(--state-success, #4ec6b0);
}

.mx-set-teamcard__status[data-status='connecting'] .mx-set-teamcard__dot {
  background: var(--state-warning, #e5a13a);
  /* 呼吸动画：正在连，不是已连上 */
  animation: mx-set-pulse 1.2s ease-in-out infinite;
}

.mx-set-teamcard__status[data-status='offline'] .mx-set-teamcard__dot {
  background: var(--text-danger-strong, #f3c4d5);
}

@keyframes mx-set-pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.35; }
}

@media (prefers-reduced-motion: reduce) {
  .mx-set-teamcard__status[data-status='connecting'] .mx-set-teamcard__dot {
    animation: none;
  }
}

.mx-set-teamcard__chevron {
  flex: none;
  width: 16px;
  height: 16px;
  color: var(--text-tertiary);
  opacity: 0.8;
}
</style>
