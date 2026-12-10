<script setup lang="ts">
import { computed, nextTick, ref, useTemplateRef } from 'vue';
import { useI18n } from 'vue-i18n';

/**
 * 手机端输入区（#501）。
 *
 * 目标形态是「原生 App 的输入条」而不是网页表单：
 * - 单行起步、随内容长高，最多 5 行后内部滚动（长消息不把整页撑走）；
 * - 输入法回车 = 发送（`enterkeyhint="send"`），Shift + 回车换行；
 * - 发送中禁用按钮，避免连点发出重复消息；**发送失败不清空草稿**——草稿还在，
 *   再按一次发送就是重试，不需要额外的「重试」按钮和文案。
 */
const draft = defineModel<string>({ required: true });

const props = withDefaults(defineProps<{
  sending?: boolean;
  sendError?: string;
  /** 房间不可发言时的说明（例如观察模式 / 团队停用），给出则不渲染输入框。 */
  notice?: string;
  /** 可被 @ 提及的成员列表 */
  mentionCandidates?: { id: number; name: string; avatarUrl: string }[];
  placeholder?: string;
  sendLabel?: string;
}>(), {
  sending: false,
  sendError: '',
  notice: '',
  mentionCandidates: () => [],
  placeholder: '',
  sendLabel: '',
});

const emit = defineEmits<{ submit: [] }>();

const { t } = useI18n();
const textareaRef = useTemplateRef<HTMLTextAreaElement>('textareaRef');
const MAX_LINES = 5;
const mentionOpen = ref(false);

function insertMention(name: string): void {
  const prefix = draft.value && !/\s$/.test(draft.value) ? `${draft.value} ` : draft.value;
  draft.value = `${prefix}@${name} `;
  mentionOpen.value = false;
  void syncHeight();
  textareaRef.value?.focus();
}

const canSend = computed(() => !props.sending && draft.value.trim().length > 0);

/** 按内容重算高度：先归零再取 scrollHeight，才能短回去。上限之外的溢出交给 textarea 自己滚。 */
async function syncHeight(): Promise<void> {
  await nextTick();
  const element = textareaRef.value;
  if (!element) {
    return;
  }
  element.style.height = 'auto';
  const lineHeight = 20;
  const max = lineHeight * MAX_LINES + 18;
  element.style.height = `${Math.min(element.scrollHeight, max)}px`;
}

function submit(): void {
  if (!canSend.value) {
    return;
  }
  emit('submit');
  void syncHeight();
}

function onKeydown(event: KeyboardEvent): void {
  if (event.key !== 'Enter' || event.shiftKey) {
    return;
  }
  // 中文输入法组词中的回车是「选词」，不能当发送。
  if (event.isComposing) {
    return;
  }
  event.preventDefault();
  submit();
}

function onInput(): void {
  void syncHeight();
}

defineExpose({ focus: () => textareaRef.value?.focus() });
</script>

<template>
  <footer class="mx-composer">
    <p v-if="notice" class="mx-composer__notice">{{ notice }}</p>

    <template v-else>
      <p v-if="sendError" class="mx-composer__error">{{ sendError }}</p>

      <div v-if="mentionOpen && mentionCandidates.length" class="mx-composer__mentions">
        <button
          v-for="member in mentionCandidates"
          :key="member.id"
          type="button"
          class="mx-composer__mention-chip"
          @click="insertMention(member.name)"
        >
          <img class="mx-composer__mention-avatar" :src="member.avatarUrl" :alt="member.name" width="20" height="20" />
          <span>{{ member.name }}</span>
        </button>
      </div>

      <div class="mx-composer__row">
        <button
          v-if="mentionCandidates.length"
          type="button"
          class="mx-composer__at"
          :class="{ 'is-active': mentionOpen }"
          aria-label="@"
          @click="mentionOpen = !mentionOpen"
        >
          @
        </button>
        <textarea
          ref="textareaRef"
          v-model="draft"
          class="mx-composer__input"
          rows="1"
          enterkeyhint="send"
          autocapitalize="sentences"
          :placeholder="placeholder || t('chat.inputPlaceholder')"
          :disabled="sending"
          @input="onInput"
          @keydown="onKeydown"
        />
        <button
          type="button"
          class="mx-composer__send"
          :disabled="!canSend"
          :aria-label="sendLabel || t('chat.send')"
          @click="submit"
        >
          {{ sending ? t('common.saving') : (sendLabel || t('chat.send')) }}
        </button>
      </div>
    </template>
  </footer>
</template>

<style scoped>
.mx-composer {
  flex: 0 0 auto;
  padding: 8px 12px calc(8px + var(--mx-safe-bottom));
  border-top: 1px solid var(--border-subtle);
  background: var(--surface-panel);
}

.mx-composer__row {
  display: flex;
  align-items: flex-end;
  gap: 8px;
}

.mx-composer__at {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 36px;
  height: 36px;
  border: 1px solid var(--border-subtle);
  border-radius: 12px;
  background: var(--surface-panel-muted);
  color: var(--text-secondary);
  font-size: 1rem;
  font-weight: 600;
  cursor: pointer;
}

.mx-composer__at.is-active {
  border-color: var(--interactive-focus-border);
  background: var(--interactive-selected);
  color: var(--text-primary);
}

.mx-composer__mentions {
  display: flex;
  flex-wrap: nowrap;
  gap: 6px;
  margin-bottom: 8px;
  overflow-x: auto;
  scrollbar-width: none;
}

.mx-composer__mentions::-webkit-scrollbar {
  display: none;
}

.mx-composer__mention-chip {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 10px 5px 6px;
  border: 1px solid var(--border-subtle);
  border-radius: 999px;
  background: var(--surface-panel-muted);
  color: var(--text-primary);
  font-size: 0.78rem;
  cursor: pointer;
}

.mx-composer__mention-avatar {
  width: 20px;
  height: 20px;
  border-radius: 999px;
  object-fit: cover;
}

.mx-composer__input {
  flex: 1 1 auto;
  min-height: 38px;
  max-height: 118px;
  padding: 9px 12px;
  border: 1px solid var(--border-default);
  border-radius: 12px;
  background: var(--surface-input, var(--surface-panel-muted));
  color: var(--text-primary);
  font-family: inherit;
  /* 1rem = 16px：iOS Safari 在输入框字号 < 16px 时聚焦会整页放大（与基类 .mx-input 同一口径） */
  font-size: 1rem;
  line-height: 20px;
  resize: none;
}

.mx-composer__input:focus {
  border-color: var(--interactive-focus-border, var(--border-strong));
  outline: none;
}

.mx-composer__send {
  flex: 0 0 auto;
  min-width: 62px;
  height: 38px;
  border: 0;
  border-radius: 12px;
  /* 与「自己发的消息」同一底色（`--interactive-selected`）+ 正文色字：
   * 深浅主题都能看清。不用 `--text-on-accent`（浅色主题下近白，压浅底上等于隐形）。 */
  background: var(--interactive-selected);
  color: var(--text-primary);
  font-size: 0.86rem;
  font-weight: 600;
  -webkit-tap-highlight-color: transparent;
}

.mx-composer__send:disabled {
  opacity: 0.45;
}

.mx-composer__error {
  margin: 0 0 6px;
  color: var(--state-danger);
  font-size: 0.76rem;
}

.mx-composer__notice {
  margin: 0;
  padding: 6px 2px;
  color: var(--text-tertiary);
  font-size: 0.8rem;
}
</style>
