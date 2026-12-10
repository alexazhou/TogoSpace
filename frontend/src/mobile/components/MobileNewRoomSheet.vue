<script setup lang="ts">
import { computed, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import { createTeamRoom } from '../../api';
import { useMobileSheet } from '../composables/useMobileSheet';
import { displayName } from '../../utils';
import type { AgentInfo } from '../../types';

/**
 * 手机端「新建对话」底部弹层（#492 标准 3 的顶栏第 3 项）。
 *
 * 复用 PC 的 `api.createTeamRoom`（`POST /teams/{id}/rooms/create.json`）与相同的 payload
 * `{ name, agent_ids }`——`type` 不传，走后端默认（与 PC `CreateRoomDialog` 一致）。
 * 不新造接口、不改后端。
 *
 * 建完**不在这里直接进聊天页**：房间 id 要等列表重拉后才拿得到，由父组件处理跳转，
 * 这样「列表 → 新建 → 新房间」的数据刷新只发生在列表页一处。
 */
const props = defineProps<{
  teamId: number | null;
  agents: AgentInfo[];
}>();

const emit = defineEmits<{
  (event: 'close'): void;
  (event: 'created', roomName: string): void;
}>();

const { t } = useI18n();

const panelRef = ref<HTMLElement | null>(null);

/**
 * iOS sheet 范式（#523）：下滑关闭 / Escape / 焦点陷阱 / 关闭后焦点归还。
 * 三个原有关闭路径（关闭按钮、scrim、建完自动关）都不受影响。
 */
const { dragOffset, dragging } = useMobileSheet(panelRef, { onClose: () => emit('close') });

const name = ref('');
const selectedIds = ref<number[]>([]);
const submitting = ref(false);
const errorMessage = ref('');

const candidates = computed(() => props.agents.filter((agent) => typeof agent.id === 'number' && agent.id > 0));
const canSubmit = computed(() => props.teamId !== null && name.value.trim().length > 0 && selectedIds.value.length > 0 && !submitting.value);

function toggleMember(agentId: number): void {
  const index = selectedIds.value.indexOf(agentId);
  if (index >= 0) {
    selectedIds.value.splice(index, 1);
    return;
  }
  selectedIds.value.push(agentId);
}

async function submit(): Promise<void> {
  if (!canSubmit.value || props.teamId === null) {
    return;
  }
  submitting.value = true;
  errorMessage.value = '';
  try {
    const result = await createTeamRoom(props.teamId, {
      name: name.value.trim(),
      agent_ids: [...selectedIds.value],
    });
    emit('created', result.room_name);
  } catch (error) {
    errorMessage.value = t('createRoom.createFailed');
    console.error('[mobile][new-room] create failed', error);
  } finally {
    submitting.value = false;
  }
}
</script>

<template>
  <div class="mx-sheet" role="dialog" aria-modal="true" :aria-label="t('createRoom.title')">
    <button type="button" class="mx-sheet__scrim" :aria-label="t('common.close')" @click="emit('close')"></button>

    <div
      ref="panelRef"
      class="mx-sheet__panel"
      tabindex="-1"
      :class="{ 'mx-sheet__panel--dragging': dragging }"
      :style="dragOffset ? { transform: `translateY(${dragOffset}px)` } : undefined"
    >
      <div class="mx-sheet__grabber" aria-hidden="true"></div>
      <header class="mx-sheet__head">
        <h2 class="mx-sheet__title">{{ t('createRoom.title') }}</h2>
        <button type="button" class="mx-sheet__close" :aria-label="t('common.close')" @click="emit('close')">
          <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true">
            <path d="M6 6l12 12M18 6L6 18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" />
          </svg>
        </button>
      </header>

      <label class="mx-sheet__field">
        <span class="mx-sheet__label">{{ t('createRoom.nameLabel') }}</span>
        <input
          v-model="name"
          class="mx-sheet__input"
          type="text"
          :placeholder="t('createRoom.namePlaceholder')"
          autocomplete="off"
          enterkeyhint="done"
        >
      </label>

      <div class="mx-sheet__field">
        <span class="mx-sheet__label">
          {{ t('createRoom.selectMembers') }}
          <span v-if="selectedIds.length" class="mx-sheet__count">{{ t('createRoom.selectedCount', { count: selectedIds.length }) }}</span>
        </span>
        <p v-if="candidates.length === 0" class="mx-sheet__hint">{{ t('createRoom.noAvailableMembers') }}</p>
        <ul v-else class="mx-sheet__members">
          <li v-for="agent in candidates" :key="agent.id as number">
            <button
              type="button"
              class="mx-sheet__member"
              :class="{ 'mx-sheet__member--selected': selectedIds.includes(agent.id as number) }"
              :aria-pressed="selectedIds.includes(agent.id as number)"
              @click="toggleMember(agent.id as number)"
            >
              <span class="mx-sheet__member-name">{{ displayName(agent) }}</span>
              <svg v-if="selectedIds.includes(agent.id as number)" viewBox="0 0 24 24" class="mx-sheet__check" aria-hidden="true">
                <path d="M5 12.5 10 17l9-9.5" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />
              </svg>
            </button>
          </li>
        </ul>
      </div>

      <p v-if="errorMessage" class="mx-sheet__error" role="alert">{{ errorMessage }}</p>

      <button type="button" class="mx-sheet__submit" :disabled="!canSubmit" @click="submit">
        {{ submitting ? t('common.saving') : t('common.create') }}
      </button>
    </div>
  </div>
</template>

<style scoped>
.mx-sheet {
  position: fixed;
  inset: 0;
  z-index: 20;
  display: flex;
  flex-direction: column;
  justify-content: flex-end;
}

.mx-sheet__scrim {
  position: absolute;
  inset: 0;
  border: 0;
  background: rgba(4, 10, 18, 0.52);
  -webkit-tap-highlight-color: transparent;
}

.mx-sheet__panel {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 14px;
  max-height: 82vh;
  padding: 16px 16px calc(16px + var(--mx-safe-bottom));
  /* 横屏左右安全区：加在**面板**上而不是 .mx-sheet 容器上——scrim 是 inset:0 的独立子元素，
     给容器加 padding 会让那层暗色蒙版也一起内缩，刘海侧就会露出页面底色。
     无刘海设备上两个变量为 0px，等于原来的 16px。 */
  padding-left: calc(16px + var(--mx-safe-left));
  padding-right: calc(16px + var(--mx-safe-right));
  border-radius: 20px 20px 0 0;
  background: var(--surface-elevated);
  box-shadow: var(--shadow-panel);
  overflow-y: auto;
  /* #523：滚到底后不要把滚动链传给背后的页面（弹层打开时底层不得跟着滚）。 */
  overscroll-behavior: contain;
}

/* 跟手时不能有过渡，松手才回弹——否则面板会在手指下「粘住」。 */
.mx-sheet__panel--dragging {
  transition: none;
}

/* iOS sheet 的拖拽条：纯视觉提示（aria-hidden），告诉用户「这块可以往下拉」。 */
.mx-sheet__grabber {
  flex: 0 0 auto;
  align-self: center;
  width: 36px;
  height: 5px;
  margin: -8px 0 6px;
  border-radius: 999px;
  background: var(--border-default);
}

.mx-sheet__head {
  display: flex;
  align-items: center;
  gap: 8px;
}

.mx-sheet__title {
  flex: 1 1 auto;
  margin: 0;
  color: var(--text-primary);
  font-size: 1.06rem;
  font-weight: 700;
}

.mx-sheet__close {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 34px;
  height: 34px;
  border: 0;
  border-radius: 10px;
  background: transparent;
  color: var(--text-secondary);
  -webkit-tap-highlight-color: transparent;
}

.mx-sheet__field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.mx-sheet__label {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--text-secondary);
  font-size: 0.8rem;
}

.mx-sheet__count {
  color: var(--state-info);
  font-size: 0.75rem;
}

.mx-sheet__input {
  height: 42px;
  padding: 0 12px;
  border: 1px solid var(--border-default);
  border-radius: 12px;
  background: var(--surface-input);
  color: var(--text-primary);
  /* 16px 防 iOS 聚焦缩放 */
  font-size: 16px;
  font-family: inherit;
  outline: none;
}

.mx-sheet__input:focus {
  border-color: var(--input-focus-border);
}

.mx-sheet__members {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.mx-sheet__member {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 7px 12px;
  border: 1px solid var(--border-subtle);
  border-radius: 999px;
  background: var(--surface-chip);
  color: var(--text-secondary);
  font-family: inherit;
  font-size: 0.84rem;
  -webkit-tap-highlight-color: transparent;
}

.mx-sheet__member--selected {
  border-color: var(--interactive-focus-border);
  background: color-mix(in srgb, var(--interactive-selected) 34%, transparent);
  color: var(--text-primary);
}

.mx-sheet__check {
  width: 14px;
  height: 14px;
  color: var(--state-success);
}

.mx-sheet__hint {
  margin: 0;
  color: var(--text-tertiary);
  font-size: 0.82rem;
}

.mx-sheet__error {
  margin: 0;
  color: var(--state-danger);
  font-size: 0.82rem;
}

.mx-sheet__submit {
  height: 46px;
  border: 0;
  border-radius: 14px;
  background: var(--state-info);
  color: var(--text-on-accent);
  font-family: inherit;
  font-size: 0.96rem;
  font-weight: 600;
  -webkit-tap-highlight-color: transparent;
}

.mx-sheet__submit:disabled {
  opacity: 0.5;
}
</style>
