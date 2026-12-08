<script setup lang="ts">
/**
 * 头像选择器（#517）—— **唯一实现**，两处入口都用它：
 *   - Agent 互动状态页 →「属性」页（`components/agent/AgentPropertiesPanel.vue`）
 *   - 团队管理后台 → 成员编辑弹窗（`components/team/MemberEditorDialog.vue`）
 *
 * 只做「选」这一件事：不自己发请求、不自己弹 toast。写库由调用方决定（属性页跟随
 * 该页的「保存」按钮；成员编辑弹窗是即时保存），这样同一个控件在两种保存节奏下都能用。
 *
 * `modelValue === null` 表示**未设置**（沿用按名字哈希），不是「第 0 张」。
 * 这是产品硬线：加头像字段不允许让存量 Agent 洗牌，所以「清除设置」必须是独立状态。
 */
import { computed, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { getAgentAvatarIndex, listAvatarUrls, normalizeAvatarIndex } from '../../avatar';

const props = withDefaults(defineProps<{
  /** 当前选中的素材编号；`null` = 未设置（沿用名字哈希）。 */
  modelValue: number | null;
  /** 未设置时用来算「默认会是哪张」，仅作展示，不写库。 */
  agentName?: string;
  disabled?: boolean;
}>(), {
  agentName: '',
  disabled: false,
});

const emit = defineEmits<{
  'update:modelValue': [value: number | null];
}>();

const { t } = useI18n();

const avatars = listAvatarUrls();

/** 未设置时实际显示的那张（hash 结果），用于「默认」按钮旁边的预览。 */
const defaultIndex = computed(() => getAgentAvatarIndex(props.agentName));

/** 当前**实际生效**的编号（未设置时等于默认值），用于高亮。 */
const effectiveIndex = computed(() => normalizeAvatarIndex(props.modelValue) ?? defaultIndex.value);

const usingDefault = computed(() => normalizeAvatarIndex(props.modelValue) === null);

/**
 * 只看当前这一个 Agent：列表每次切换 Agent 要重置滚动位置，否则会停在上一位的浏览位置。
 */
const gridRef = ref<HTMLElement | null>(null);
watch(() => props.agentName, () => {
  gridRef.value?.scrollTo?.({ top: 0 });
});

function select(index: number): void {
  if (props.disabled) {
    return;
  }
  emit('update:modelValue', index);
}

function useDefault(): void {
  if (props.disabled) {
    return;
  }
  emit('update:modelValue', null);
}
</script>

<template>
  <div class="avatar-picker" :class="{ 'is-disabled': disabled }">
    <div class="avatar-picker__header">
      <span class="avatar-picker__current">
        <img class="avatar-picker__current-img" :src="`/avatars/${String(effectiveIndex).padStart(3, '0')}.png`" alt="" />
        <span class="avatar-picker__current-text">
          {{ usingDefault ? t('agent.avatarDefaultHint', { index: effectiveIndex }) : t('agent.avatarSelectedHint', { index: effectiveIndex }) }}
        </span>
      </span>
      <button
        type="button"
        class="avatar-picker__default-btn"
        :class="{ 'is-active': usingDefault }"
        :disabled="disabled"
        @click="useDefault"
      >
        {{ t('agent.avatarUseDefault') }}
      </button>
    </div>

    <div ref="gridRef" class="avatar-picker__grid">
      <button
        v-for="item in avatars"
        :key="item.index"
        type="button"
        class="avatar-picker__item"
        :class="{
          'is-selected': !usingDefault && item.index === effectiveIndex,
          'is-default': usingDefault && item.index === effectiveIndex,
        }"
        :disabled="disabled"
        :title="t('agent.avatarItemTitle', { index: item.index })"
        :data-avatar-index="item.index"
        @click="select(item.index)"
      >
        <img :src="item.url" :alt="t('agent.avatarItemTitle', { index: item.index })" loading="lazy" />
      </button>
    </div>
  </div>
</template>

<style scoped>
.avatar-picker {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.avatar-picker.is-disabled {
  opacity: 0.6;
}

.avatar-picker__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.avatar-picker__current {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.avatar-picker__current-img {
  width: 28px;
  height: 28px;
  border-radius: 50%;
  border: 1px solid var(--panel-border);
  background: var(--panel-bg);
  object-fit: cover;
}

.avatar-picker__current-text {
  font-size: 0.72rem;
  color: var(--muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.avatar-picker__default-btn {
  flex: 0 0 auto;
  border: 1px solid var(--panel-border);
  background: var(--panel-bg);
  color: var(--text-strong);
  border-radius: 8px;
  padding: 4px 10px;
  font-size: 0.7rem;
  cursor: pointer;
}

.avatar-picker__default-btn.is-active {
  border-color: var(--accent, #6b8afd);
  color: var(--accent, #6b8afd);
}

.avatar-picker__grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(44px, 1fr));
  gap: 6px;
  max-height: 240px;
  overflow-y: auto;
  padding: 2px;
}

.avatar-picker__item {
  padding: 0;
  border: 2px solid transparent;
  border-radius: 50%;
  background: transparent;
  cursor: pointer;
  line-height: 0;
}

.avatar-picker__item img {
  width: 100%;
  aspect-ratio: 1;
  border-radius: 50%;
  object-fit: cover;
  background: var(--panel-bg);
}

.avatar-picker__item:hover {
  border-color: var(--panel-border);
}

.avatar-picker__item.is-selected {
  border-color: var(--accent, #6b8afd);
  box-shadow: 0 0 0 2px color-mix(in srgb, var(--accent, #6b8afd) 25%, transparent 75%);
}

/* 未设置时：标出「按名字哈希会是这张」，但用虚线区分「已选」——它并没有写进库。 */
.avatar-picker__item.is-default {
  border-color: var(--panel-border);
  border-style: dashed;
}

.avatar-picker__item:disabled {
  cursor: default;
}
</style>
