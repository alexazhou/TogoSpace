<script setup lang="ts">
/**
 * 设置面板 ·「技能」（#512，对齐 PC `SkillsSettingsSection.vue`）。
 *
 * PC 这一屏是**只读**的：一张表（名称 / 内置或自定义 / 描述截断 / 「查看」），点「查看」开
 * `SkillDetailDialog`，里面两个 tab —— 描述全文与文件清单。顶部还有一句「改动后需重启生效」。
 * 手机端保持同一份数据（`api.getSkills()`）与同一组字段，形态改成：
 *
 * - 表格 → **竖排列表行**（名称 + 类型标签 + 一行描述），393px 放不下 4 列表格；
 * - 对话框 → **面板内的详情视图**（不叠模态：手机上二级层本来就是「整页推进」，
 *   再叠一层浮层，返回路径会变成「关浮层 → 再返回」，与 PC 一致但更难按）；
 * - tab → 分段切换（描述 / 文件）。
 *
 * 只读：本屏没有任何写操作（PC 也没有），所以不做「保存」按钮，也不假装能编辑。
 */
import { computed, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { getSkills } from '../../../../api';
import type { SkillInfo } from '../../../../types';

const emit = defineEmits<{
  subpageTitle: [title: string];
}>();

const { t } = useI18n();

const skills = ref<SkillInfo[]>([]);
const isLoading = ref(false);
const loadError = ref('');

/** 详情视图选中的技能；为空时显示列表。 */
const selected = ref<SkillInfo | null>(null);
type DetailTab = 'desc' | 'files';
const detailTab = ref<DetailTab>('desc');

const hasSkills = computed(() => skills.value.length > 0);

function reasonOf(error: unknown): string {
  return error instanceof Error && error.message ? error.message : String(error);
}

async function load(): Promise<void> {
  isLoading.value = true;
  loadError.value = '';
  try {
    skills.value = await getSkills();
  } catch (error) {
    console.error('[mobile][settings] load skills failed', error);
    loadError.value = reasonOf(error);
  } finally {
    isLoading.value = false;
  }
}

function openDetail(skill: SkillInfo): void {
  selected.value = skill;
  // 每次打开都回到第一个 tab：否则上次停在「文件」的会带过来，看着像详情不全
  detailTab.value = 'desc';
}

function closeDetail(): void {
  selected.value = null;
}

watch(selected, (skill) => {
  emit('subpageTitle', skill ? skill.name : '');
}, { immediate: true });

function handleBack(): boolean {
  if (!selected.value) {
    return false;
  }
  closeDetail();
  return true;
}

defineExpose({ handleBack });

/** PC 是 `desc.length > 60 ? slice(0,60) + '...'`，手机端一行更短，取 40。 */
function shortDesc(desc: string): string {
  if (!desc) {
    return t('common.none');
  }
  return desc.length > 40 ? `${desc.slice(0, 40)}…` : desc;
}

onMounted(() => {
  void load();
});
</script>

<template>
  <!-- ── 详情视图（面板内的第二层，返回回到列表）── -->
  <template v-if="selected">
    <button type="button" class="mx-subback" @click="closeDetail">
      <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
        <path
          d="M14.5 5.5 8 12l6.5 6.5"
          fill="none"
          stroke="currentColor"
          stroke-width="1.9"
          stroke-linecap="round"
          stroke-linejoin="round"
        />
      </svg>
      {{ t('settings.skills.title') }}
    </button>

    <section class="mx-detail">
      <h3 class="mx-detail__title">{{ selected.name }}</h3>
      <p class="mx-detail__meta">
        {{ selected.is_builtin ? t('settings.skills.builtin') : t('settings.skills.userCustom') }}
      </p>

      <div class="mx-segmented" role="tablist">
        <button
          type="button"
          role="tab"
          class="mx-segmented__item"
          :class="{ 'is-active': detailTab === 'desc' }"
          :aria-selected="detailTab === 'desc'"
          @click="detailTab = 'desc'"
        >
          {{ t('settings.skills.table.description') }}
        </button>
        <button
          type="button"
          role="tab"
          class="mx-segmented__item"
          :class="{ 'is-active': detailTab === 'files' }"
          :aria-selected="detailTab === 'files'"
          @click="detailTab = 'files'"
        >
          {{ t('settings.skills.files') }}
        </button>
      </div>

      <p v-if="detailTab === 'desc'" class="mx-detail__desc">
        {{ selected.description || t('common.none') }}
      </p>
      <ul v-else-if="selected.files.length" class="mx-file-list">
        <li v-for="file in selected.files" :key="file" class="mx-file-item">{{ file }}</li>
      </ul>
      <p v-else class="mx-detail__desc">{{ t('common.none') }}</p>
    </section>
  </template>

  <!-- ── 列表视图 ── -->
  <template v-else>
    <p class="mx-banner">{{ t('settings.skills.restartPrompt') }}</p>

    <p v-if="isLoading" class="mx-empty">{{ t('settings.skills.loading') }}</p>

    <template v-else-if="loadError">
      <p class="mx-inline-error">{{ loadError }}</p>
      <button type="button" class="mx-cell-action mx-cell-action--primary" @click="load">
        {{ t('settings.feedback.retry') }}
      </button>
    </template>

    <section v-else-if="hasSkills" class="mx-list">
      <button
        v-for="skill in skills"
        :key="skill.name"
        type="button"
        class="mx-list-item"
        @click="openDetail(skill)"
      >
        <span class="mx-list-item__body">
          <span class="mx-list-item__title">
            {{ skill.name }}
            <span class="mx-tag" :class="skill.is_builtin ? 'mx-tag--info' : 'mx-tag--ok'">
              {{ skill.is_builtin ? t('settings.skills.builtin') : t('settings.skills.userCustom') }}
            </span>
          </span>
          <span class="mx-list-item__desc">{{ shortDesc(skill.description) }}</span>
        </span>
        <svg class="mx-list-item__chevron" viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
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
    </section>

    <p v-else class="mx-empty">{{ t('settings.skills.empty') }}</p>
  </template>
</template>

<style scoped>
/* 面板内的「返回上一层」：比页面级返回小一号，位置在内容顶部 */
.mx-subback {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  min-height: 44px;
  margin: -6px 0 4px -6px;
  padding: 6px 10px 6px 6px;
  border: 0;
  border-radius: 10px;
  background: transparent;
  color: var(--text-secondary);
  font-family: inherit;
  font-size: 0.86rem;
  cursor: pointer;
  -webkit-tap-highlight-color: transparent;
}

.mx-subback:active {
  background: var(--surface-panel-muted);
}

.mx-banner {
  margin: 0 0 10px;
  padding: 10px 12px;
  border-radius: 10px;
  background: var(--surface-panel-muted);
  color: var(--text-secondary);
  font-size: 0.78rem;
  line-height: 1.5;
}

.mx-list {
  display: flex;
  flex-direction: column;
  overflow: hidden;
  border: 1px solid var(--border-subtle);
  border-radius: 16px;
}

.mx-list-item {
  display: flex;
  align-items: center;
  gap: 10px;
  box-sizing: border-box;
  width: 100%;
  min-height: 56px;
  padding: 12px 14px;
  border: 0;
  border-top: 1px solid var(--border-subtle);
  background: transparent;
  color: var(--text-primary);
  font-family: inherit;
  text-align: left;
  cursor: pointer;
  -webkit-tap-highlight-color: transparent;
}

.mx-list-item:first-child {
  border-top: 0;
}

.mx-list-item:active {
  background: var(--mx-row-selected-bg);
}

.mx-list-item__body {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}

.mx-list-item__title {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 0.92rem;
  font-weight: 600;
  overflow-wrap: anywhere;
}

.mx-list-item__desc {
  color: var(--text-tertiary);
  font-size: 0.78rem;
  line-height: 1.4;
  overflow-wrap: anywhere;
}

.mx-list-item__chevron {
  flex: none;
  color: var(--text-tertiary);
}

.mx-tag {
  flex: none;
  padding: 1px 6px;
  border-radius: 999px;
  font-size: 0.68rem;
  font-weight: 500;
}

.mx-tag--info {
  background: color-mix(in srgb, #4a9eff 18%, transparent);
  color: #4a9eff;
}

.mx-tag--ok {
  background: color-mix(in srgb, var(--state-success) 18%, transparent);
  color: var(--state-success);
}

.mx-retry {
  width: auto;
  min-width: 120px;
  margin: 0 auto 16px;
  display: block;
}

/* 详情视图 */
.mx-detail {
  display: flex;
  flex-direction: column;
  overflow: hidden;
  border: 1px solid var(--border-subtle);
  border-radius: 16px;
}

.mx-detail__title {
  margin: 0;
  padding: 14px 14px 2px;
  color: var(--text-primary);
  font-size: 1.02rem;
  overflow-wrap: anywhere;
}

.mx-detail__meta {
  margin: 0;
  padding: 0 14px 12px;
  color: var(--text-tertiary);
  font-size: 0.78rem;
}

.mx-detail__desc {
  margin: 0;
  padding: 12px 14px 14px;
  border-top: 1px solid var(--border-subtle);
  color: var(--text-secondary);
  font-size: 0.86rem;
  line-height: 1.6;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}

.mx-file-list {
  margin: 0;
  padding: 10px 14px 14px;
  border-top: 1px solid var(--border-subtle);
  list-style: none;
}

.mx-file-item {
  padding: 6px 0;
  border-top: 1px solid var(--border-subtle);
  color: var(--text-secondary);
  font-size: 0.82rem;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  overflow-wrap: anywhere;
}

.mx-file-item:first-child {
  border-top: 0;
}
</style>
