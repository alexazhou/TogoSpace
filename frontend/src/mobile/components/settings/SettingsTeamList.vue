<script setup lang="ts">
/**
 * 团队单选列表（#503 标准 3）。
 *
 * 只负责「把 teams 画成可点的一列 + 标出当前团队」，切换动作由页面调用
 * `useMobileRuntime().switchTeam()` —— 组件不直接改全局状态，便于单测注入。
 *
 * 停用的团队（`enabled === false`）仍然列出来但不可点：设置页要能看清「我有哪些团队」，
 * 直接隐藏会让人以为团队丢了。
 */
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import type { TeamSummary } from '../../../types';
import { displayName } from '../../../utils';

const props = defineProps<{
  teams: TeamSummary[];
  activeId: number | null;
  /** 正在切换到的团队 id（切换期间该行显示「切换中」并禁用其它行）。 */
  busyId?: number | null;
  /** 正在加载团队列表。 */
  loading?: boolean;
}>();

const emit = defineEmits<{
  select: [teamId: number];
}>();

const { t } = useI18n();

const switching = computed(() => props.busyId ?? null);

function initial(team: TeamSummary): string {
  const name = displayName(team).trim();
  return name ? name.slice(0, 1).toUpperCase() : '·';
}

function rowState(team: TeamSummary): 'active' | 'busy' | 'disabled' | 'idle' {
  if (team.id === props.activeId) {
    return 'active';
  }
  if (team.id === switching.value) {
    return 'busy';
  }
  return team.enabled === false ? 'disabled' : 'idle';
}

function choose(team: TeamSummary): void {
  if (team.enabled === false || team.id === props.activeId || switching.value !== null) {
    return;
  }
  emit('select', team.id);
}
</script>

<template>
  <p v-if="loading" class="mx-set-team__hint">…</p>
  <ul v-else class="mx-set-team" role="radiogroup">
    <li v-for="team in teams" :key="team.id">
      <button
        type="button"
        class="mx-set-team__row"
        :class="`is-${rowState(team)}`"
        role="radio"
        :aria-checked="team.id === activeId"
        :disabled="team.enabled === false"
        @click="choose(team)"
      >
        <span class="mx-set-team__badge" aria-hidden="true">{{ initial(team) }}</span>
        <span class="mx-set-team__text">
          <span class="mx-set-team__name">{{ displayName(team) }}</span>
          <span class="mx-set-team__meta">
            <slot name="meta" :team="team" />
          </span>
        </span>
        <span v-if="team.enabled === false" class="mx-set-team__tag">{{ t('settings.team.disabled') }}</span>
        <span v-else-if="team.id === switching" class="mx-set-team__tag">{{ t('settings.team.switching') }}</span>
        <span v-else-if="team.id === activeId" class="mx-set-team__check" aria-hidden="true">✓</span>
      </button>
    </li>
  </ul>
</template>

<style scoped>
.mx-set-team {
  display: flex;
  flex-direction: column;
  margin: 0;
  padding: 0;
  list-style: none;
}

.mx-set-team li + li .mx-set-team__row {
  border-top: 1px solid var(--border-subtle);
}

.mx-set-team__row {
  display: flex;
  align-items: center;
  gap: 12px;
  width: 100%;
  min-height: 58px;
  padding: 10px 14px;
  border: 0;
  background: transparent;
  color: var(--text-primary);
  font: inherit;
  text-align: left;
  cursor: pointer;
  -webkit-tap-highlight-color: transparent;
}

.mx-set-team__row.is-active {
  background: var(--interactive-selected);
}

.mx-set-team__row.is-disabled {
  opacity: 0.5;
  cursor: default;
}

.mx-set-team__badge {
  flex: none;
  display: grid;
  place-items: center;
  width: 34px;
  height: 34px;
  border-radius: 50%;
  background: var(--surface-chip);
  color: var(--text-secondary);
  font-size: 0.92rem;
  font-weight: 600;
}

.mx-set-team__text {
  flex: 1 1 auto;
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.mx-set-team__name {
  overflow: hidden;
  font-size: 0.94rem;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mx-set-team__meta {
  overflow: hidden;
  color: var(--text-tertiary);
  font-size: 0.74rem;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mx-set-team__tag {
  flex: none;
  color: var(--text-tertiary);
  font-size: 0.74rem;
}

.mx-set-team__check {
  flex: none;
  color: var(--text-primary);
  font-size: 0.95rem;
  font-weight: 700;
}

.mx-set-team__hint {
  margin: 0;
  padding: 14px;
  color: var(--text-tertiary);
  font-size: 0.82rem;
}
</style>
