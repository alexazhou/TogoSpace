<script setup lang="ts">
import { onMounted, ref, useTemplateRef } from 'vue';
import { useI18n } from 'vue-i18n';
import { useKeyboardViewport } from '../composables/useKeyboardViewport';

const props = defineProps<{
  busy: boolean;
  message: string;
  /** 失败时给「刷新」重试：重新探测一次后端鉴权状态。
   *  注意它对 token 错同样为真——那种情况点刷新等于重新判定一次，不误导、也不多余；
   *  沿用 PC 的「重试 ≠ 重输」措辞即可，不必按错误类型再分叉。 */
  canRetry: boolean;
}>();

const emit = defineEmits<{
  (event: 'submit', token: string): void;
  (event: 'retry'): void;
}>();

const { t } = useI18n();
const pageRef = useTemplateRef<HTMLElement>('pageRef');
useKeyboardViewport(pageRef);
const token = ref('');
const inputRef = ref<HTMLInputElement | null>(null);
const canPaste = ref(false);

onMounted(() => {
  // 只在安全上下文（https / localhost）才有 clipboard.readText；局域网 http 下不显示按钮，
  // 用户用输入框长按粘贴即可。
  canPaste.value = typeof navigator !== 'undefined' && !!navigator.clipboard?.readText;
  inputRef.value?.focus();
});

function submit(): void {
  if (props.busy) {
    return;
  }
  emit('submit', token.value);
}

async function pasteFromClipboard(): Promise<void> {
  try {
    const text = await navigator.clipboard.readText();
    if (text) {
      token.value = text.trim();
    }
  } catch {
    // 用户拒绝授权/浏览器不支持：静默，输入框仍可手动粘贴
  }
}
</script>

<template>
  <section ref="pageRef" class="mx-login">
    <div class="mx-login__card">
      <p class="mx-login__eyebrow">{{ t('auth.dialogEyebrow') }}</p>
      <h1 class="mx-login__title">{{ t('auth.dialogTitle') }}</h1>
      <p class="mx-login__hint">{{ t('auth.dialogMessage') }}</p>

      <form class="mx-login__form" @submit.prevent="submit">
        <div class="mx-login__field">
          <input
            ref="inputRef"
            v-model="token"
            class="mx-login__input"
            :class="{ 'mx-login__input--error': !!message }"
            type="text"
            inputmode="text"
            autocomplete="off"
            autocapitalize="off"
            autocorrect="off"
            spellcheck="false"
            :placeholder="t('auth.tokenPlaceholder')"
            :disabled="busy"
            enterkeyhint="done"
            aria-label="token"
          />
          <button
            v-if="canPaste"
            type="button"
            class="mx-login__paste"
            :disabled="busy"
            @click="pasteFromClipboard"
          >
            {{ t('common.paste') }}
          </button>
        </div>

        <p v-if="message" class="mx-login__error" role="alert">{{ message }}</p>

        <button type="submit" class="mx-login__submit" :disabled="busy">
          {{ busy ? t('auth.verifying') : t('auth.confirm') }}
        </button>

        <button
          v-if="canRetry"
          type="button"
          class="mx-login__retry"
          :disabled="busy"
          @click="emit('retry')"
        >
          {{ t('common.refresh') }}
        </button>
      </form>
    </div>
  </section>
</template>

<style scoped>
.mx-login {
  flex: 1 1 auto;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: calc(24px + var(--mx-safe-top)) 20px calc(24px + var(--mx-safe-bottom));
  background: var(--surface-page);
}

.mx-login__card {
  width: 100%;
  max-width: 380px;
  padding: 22px 18px;
  border: 1px solid var(--border-subtle);
  border-radius: 18px;
  background: var(--surface-panel);
}

.mx-login__eyebrow {
  margin: 0 0 6px;
  color: var(--text-tertiary);
  font-size: 0.72rem;
  font-weight: 700;
  letter-spacing: 0.12em;
  text-transform: uppercase;
}

.mx-login__title {
  margin: 0 0 8px;
  color: var(--text-primary);
  font-size: 1.3rem;
  font-weight: 700;
}

.mx-login__hint {
  margin: 0 0 18px;
  color: var(--text-secondary);
  font-size: 0.84rem;
  line-height: 1.5;
}

.mx-login__form {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.mx-login__field {
  display: flex;
  gap: 8px;
}

.mx-login__input {
  flex: 1 1 auto;
  min-width: 0;
  /* 16px：iOS 上小于 16px 的输入框聚焦会自动放大页面 */
  padding: 12px 14px;
  border: 1px solid var(--border-default);
  border-radius: 12px;
  background: var(--surface-input);
  color: var(--text-primary);
  font-family: inherit;
  font-size: 1rem;
  outline: none;
}

.mx-login__input:focus {
  border-color: var(--input-focus-border);
  box-shadow: 0 0 0 3px var(--input-focus-ring);
}

.mx-login__input--error {
  border-color: var(--state-danger);
}

.mx-login__paste {
  flex: 0 0 auto;
  padding: 0 14px;
  border: 1px solid var(--border-default);
  border-radius: 12px;
  background: var(--surface-panel-muted);
  color: var(--text-secondary);
  font-family: inherit;
  font-size: 0.86rem;
  -webkit-tap-highlight-color: transparent;
}

.mx-login__error {
  margin: 0;
  color: var(--state-danger);
  font-size: 0.84rem;
  line-height: 1.45;
}

.mx-login__submit {
  min-height: 46px;
  border: 0;
  border-radius: 12px;
  background: var(--state-info);
  color: #fff;
  font-family: inherit;
  font-size: 0.98rem;
  font-weight: 600;
  -webkit-tap-highlight-color: transparent;
}

.mx-login__submit:disabled,
.mx-login__paste:disabled {
  opacity: 0.6;
}

.mx-login__submit:active:not(:disabled) {
  transform: scale(0.99);
}

.mx-login__retry {
  min-height: 42px;
  border: 1px solid var(--border-default);
  border-radius: 12px;
  background: transparent;
  color: var(--text-secondary);
  font-family: inherit;
  font-size: 0.9rem;
  -webkit-tap-highlight-color: transparent;
}
</style>
