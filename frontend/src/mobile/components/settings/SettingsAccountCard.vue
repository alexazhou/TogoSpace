<script setup lang="ts">
/**
 * 账号卡（#503 标准 4）：显示当前登录身份 + 退出登录。
 *
 * 退出做成两步（先点「退出登录」→ 出现「确认退出 / 取消」），因为退出会把 token 清掉、
 * 再进来要重新输入；手机上误触的概率比误点高。确认与取消都是独立按钮，不依赖长按或滑动。
 *
 * 组件不发请求，只把「确认退出」抛给页面（`useMobileAuth().signOut()`），便于单测。
 */
import { ref } from 'vue';
import { useI18n } from 'vue-i18n';

defineProps<{
  avatarUrl: string;
  /** 身份主标题，如「已登录（Token 鉴权）」。 */
  title: string;
  /** 身份附加值，逐行展示（label 可为空）。 */
  details: Array<{ label?: string; value: string }>;
  /** 不需要鉴权的实例没有「退出登录」语义；由页面判定。 */
  canLogout: boolean;
  /** 退出进行中（禁用按钮，防重复点）。 */
  busy?: boolean;
}>();

const emit = defineEmits<{
  logout: [];
}>();

const { t } = useI18n();

const confirming = ref(false);

function askConfirm(): void {
  confirming.value = true;
}

function cancel(): void {
  confirming.value = false;
}

function confirm(): void {
  confirming.value = false;
  emit('logout');
}
</script>

<template>
  <div class="mx-set-account">
    <div class="mx-set-account__head">
      <img class="mx-set-account__avatar" :src="avatarUrl" alt="" width="44" height="44" />
      <div class="mx-set-account__text">
        <span class="mx-set-account__title">{{ title }}</span>
        <span v-for="(detail, index) in details" :key="index" class="mx-set-account__detail">
          <template v-if="detail.label">{{ detail.label }} · </template>{{ detail.value }}
        </span>
      </div>
    </div>

    <div v-if="canLogout" class="mx-set-account__actions">
      <button v-if="!confirming" type="button" class="mx-set-account__logout" :disabled="busy" @click="askConfirm">
        {{ t('settings.account.logout') }}
      </button>
      <template v-else>
        <button type="button" class="mx-set-account__cancel" @click="cancel">{{ t('common.cancel') }}</button>
        <button type="button" class="mx-set-account__logout" :disabled="busy" @click="confirm">
          {{ busy ? t('settings.account.loggingOut') : t('settings.account.confirmLogout') }}
        </button>
      </template>
    </div>
  </div>
</template>

<style scoped>
.mx-set-account {
  display: flex;
  flex-direction: column;
}

.mx-set-account__head {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 14px;
}

.mx-set-account__avatar {
  flex: none;
  border-radius: 12px;
  background: var(--surface-chip);
}

.mx-set-account__text {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}

.mx-set-account__title {
  color: var(--text-primary);
  font-size: 0.96rem;
  font-weight: 600;
}

.mx-set-account__detail {
  overflow: hidden;
  color: var(--text-tertiary);
  font-size: 0.76rem;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mx-set-account__actions {
  display: flex;
  gap: 8px;
  padding: 0 14px 14px;
}

.mx-set-account__logout,
.mx-set-account__cancel {
  flex: 1 1 0;
  min-height: 42px;
  border: 1px solid var(--border-subtle);
  border-radius: 12px;
  background: var(--surface-chip);
  color: var(--text-primary);
  font: inherit;
  font-size: 0.88rem;
  cursor: pointer;
  -webkit-tap-highlight-color: transparent;
}

.mx-set-account__logout {
  border-color: var(--border-danger-item);
  background: var(--surface-danger-item);
  color: var(--text-danger-strong);
  font-weight: 600;
}

.mx-set-account__logout:disabled {
  opacity: 0.6;
  cursor: default;
}
</style>
