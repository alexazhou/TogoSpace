<script setup lang="ts">
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';

/**
 * 下拉刷新指示器（#523）。
 *
 * 高度就是跟手位移：内容被它顶下去，松手回弹到 0 时高度归零——
 * 这样不需要给列表另套一层 `transform`，也就不会和列表既有的定位/粘性样式打架。
 * 文案零新增：读屏标签复用既有 `common.refresh`。
 */
const props = defineProps<{
  distance: number;
  armed: boolean;
  refreshing: boolean;
  threshold: number;
}>();

const { t } = useI18n();

/** 转动角度：拉到阈值时正好转满一圈，给「再拉就刷」一个可看出来的进度。 */
const rotation = computed(() => Math.round((props.distance / props.threshold) * 180));

const visible = computed(() => props.refreshing || props.distance > 0);
</script>

<template>
  <div
    class="mx-ptr"
    :class="{ 'mx-ptr--refreshing': refreshing }"
    :style="{ height: `${refreshing ? threshold : distance}px` }"
    role="status"
    :aria-label="t('common.refresh')"
    :aria-hidden="!visible"
    data-test="pull-indicator"
  >
    <svg
      v-if="visible"
      class="mx-ptr__icon"
      :class="{ 'mx-ptr__icon--armed': armed, 'mx-ptr__icon--spin': refreshing }"
      :style="refreshing ? undefined : { transform: `rotate(${rotation}deg)` }"
      viewBox="0 0 24 24"
      aria-hidden="true"
    >
      <path
        d="M12 5v12M6 12l6 6 6-6"
        fill="none"
        stroke="currentColor"
        stroke-width="1.9"
        stroke-linecap="round"
        stroke-linejoin="round"
      />
    </svg>
  </div>
</template>

<style scoped>
.mx-ptr {
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
  color: var(--text-tertiary);
  /* 松手回弹 / 刷新结束收起的过渡；跟手阶段由 JS 每帧改高度，无需过渡。 */
  transition: height 0.18s ease;
}

.mx-ptr--refreshing {
  transition: none;
}

.mx-ptr__icon {
  width: 20px;
  height: 20px;
  transition: transform 0.18s ease, color 0.18s ease;
}

.mx-ptr__icon--armed {
  color: var(--state-info);
}

.mx-ptr__icon--spin {
  animation: mx-ptr-spin 0.9s linear infinite;
}

@keyframes mx-ptr-spin {
  to {
    transform: rotate(360deg);
  }
}
</style>
