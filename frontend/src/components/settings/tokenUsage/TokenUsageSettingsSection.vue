<script setup lang="ts">
/**
 * Token 用量统计（#481）。设置页体系内的一个 section：入口在左侧导航，返回上一级走面包屑。
 *
 * 页面结构（自顶向下）：
 *   1. 时间范围（今天 / 近 7 天 / 近 30 天 / 自定义）——**所有区块共用同一窗口**
 *   2. 合计卡（prompt / completion / total / 调用条数）——始终对应当前维度与当前下钻条件
 *   3. 维度切换 + 排行列表（团队 / agent / 模型）或按天趋势图
 *   4. 按天趋势图（选排行维度时**始终显示**，跟着下钻条件一起变）
 *   5. 口径说明（模型归属、跳过行）
 *
 * 数据来源只有 #480 的 `GET /stats/token-usage.json`；本页不写任何本地缓存，
 * 因为「合计 == 分项之和」这条不变式只有在同一批响应里才成立。
 */
import { computed, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { getTokenUsage, type TokenUsageItem, type TokenUsageQuery, type TokenUsageResponse } from '../../../api/stats';
import {
  buildDateRange,
  checkTotalsConsistency,
  fillMissingDays,
  formatExactCount,
  formatTokenCount,
  pickExtremeDay,
  validateCustomRange,
  type DateRange,
  type TokenUsageRangePreset,
} from '../../../utils/tokenUsage/format';
import SettingsBreadcrumb from '../SettingsBreadcrumb.vue';
import TokenUsageTrendChart from './TokenUsageTrendChart.vue';
import type { SettingsBreadcrumbItem } from '../types';

defineProps<{
  breadcrumbItems: SettingsBreadcrumbItem[];
}>();

const emit = defineEmits<{
  navigateBreadcrumb: [key: string];
}>();

const { t, locale } = useI18n();

type Dimension = 'day' | 'team' | 'agent' | 'model';

const RANGE_PRESETS: TokenUsageRangePreset[] = ['today', 'last7', 'last30', 'custom'];
const DIMENSIONS: Dimension[] = ['day', 'team', 'agent', 'model'];

const ZERO_BUCKET = {
  prompt_tokens: 0,
  completion_tokens: 0,
  total_tokens: 0,
  count: 0,
  legacy_count: 0,
};

const currentLocale = computed(() => (locale.value === 'en' ? 'en' : 'zh-CN'));

const preset = ref<TokenUsageRangePreset>('last7');
const customFrom = ref(buildDateRange('last30').from);
const customTo = ref(buildDateRange('today').to);
const dimension = ref<Dimension>('day');
const filterTeamId = ref<number | null>(null);
const filterAgentId = ref<number | null>(null);

const dimensionData = ref<TokenUsageResponse | null>(null);
const trendData = ref<TokenUsageResponse | null>(null);
const isLoading = ref(false);
const errorMessage = ref('');

/** 当前生效的窗口。自定义模式直接用输入值，非法时由 `rangeError` 拦住不发请求。 */
const activeRange = computed<DateRange>(() => {
  if (preset.value === 'custom') {
    return { from: customFrom.value, to: customTo.value };
  }
  return buildDateRange(preset.value);
});

const rangeError = computed<'invalid' | 'reversed' | null>(() => {
  if (preset.value !== 'custom') {
    return null;
  }
  return validateCustomRange(customFrom.value, customTo.value);
});

const rangeErrorText = computed(() => {
  if (rangeError.value === 'invalid') {
    return t('settings.tokenUsage.range.invalid');
  }
  if (rangeError.value === 'reversed') {
    return t('settings.tokenUsage.range.reversed');
  }
  return '';
});

const dimensionItems = computed<TokenUsageItem[]>(() => dimensionData.value?.items ?? []);
const total = computed(() => dimensionData.value?.total ?? ZERO_BUCKET);
/**
 * 趋势图的数据。按天时必须补零成连续日历轴（后端只返回有行的日期），
 * 否则「中间没调用的一天」会被画成相邻两根柱子，峰谷读数跟着失真。
 */
const trendItems = computed<TokenUsageItem[]>(() => {
  const source = dimension.value === 'day' ? dimensionData.value : trendData.value;
  const items = source?.items ?? [];
  if (!items.length) {
    return [];
  }
  return fillMissingDays(items, source?.from ?? activeRange.value.from, source?.to ?? activeRange.value.to);
});

/** 顶部合计 vs 分项之和：不一致就亮红（架构变更时能立刻发现，不会安静地显示错数）。 */
const consistency = computed(() => checkTotalsConsistency(total.value, dimensionItems.value));

const extremes = computed(() => pickExtremeDay(trendItems.value));

const hasAnyData = computed(() => dimensionItems.value.length > 0);
const scannedRows = computed(() => dimensionData.value?.rows_scanned ?? 0);
const skippedRows = computed(() => dimensionData.value?.skipped.rows ?? 0);

const isEmpty = computed(() => (
  !isLoading.value && !errorMessage.value && !rangeError.value && !hasAnyData.value
));

/** 空态分两种：真的没有记录，还是有记录但都没有可用的 usage（`skipped` 三分类）。 */
const emptyReason = computed<'noRows' | 'noRows-but-skipped'>(() => (
  scannedRows.value > 0 ? 'noRows-but-skipped' : 'noRows'
));

const maxRankValue = computed(() => (
  dimensionItems.value.reduce((acc, item) => Math.max(acc, item.total_tokens), 0)
));

const activeRangeText = computed(() => t('settings.tokenUsage.range.captured', {
  from: dimensionData.value?.from ?? activeRange.value.from,
  to: dimensionData.value?.to ?? activeRange.value.to,
}));

const filterChips = computed(() => {
  const chips: Array<{ key: 'team' | 'agent'; label: string }> = [];
  if (filterTeamId.value !== null) {
    chips.push({ key: 'team', label: t('settings.tokenUsage.filter.teamChip', { id: filterTeamId.value }) });
  }
  if (filterAgentId.value !== null) {
    chips.push({ key: 'agent', label: t('settings.tokenUsage.filter.agentChip', { id: filterAgentId.value }) });
  }
  return chips;
});

/**
 * 「按模型」的两类行必须**同时可见**：`count - legacy_count` 是行自带 `usage.model` 的精确行，
 * `legacy_count` 是按 agent 当前模型回落来的近似行。只给回落数不够——用户看不出「这个范围里
 * 到底有多少是真数据」，而这正是李哥在 #480 验收里指出、小马哥要求界面必须体现的点。
 */
const modelAttributionStat = computed(() => {
  if (dimension.value !== 'model') {
    return '';
  }
  const counted = total.value.count;
  if (counted <= 0) {
    return '';
  }
  const legacy = total.value.legacy_count;
  return t('settings.tokenUsage.note.modelAttributionStat', {
    count: exact(counted),
    precise: exact(counted - legacy),
    legacy: exact(legacy),
  });
});

const skippedSummary = computed(() => {
  const data = dimensionData.value;
  const skipped = data?.skipped;
  if (!skipped || skipped.rows === 0) {
    return '';
  }
  // 文案是「扫描 {rows} 条记录，其中 …」⇒ 这里必须是**区间内扫描的总行数**（rows_scanned），
  // 不能喂 skipped.rows：那会让「扫描 50 条，其中 50 条跳过、75 条计入」自相矛盾（50 < 75）。
  // rows_scanned 缺失时按契约不变式 `rows_scanned == count + skipped.rows` 兜底，
  // 而不是回落到 skipped.rows（那等于把 bug 藏起来）。
  const scanned = data?.rows_scanned ?? (total.value.count + skipped.rows);
  return t('settings.tokenUsage.note.skippedRows', {
    rows: formatExactCount(scanned, currentLocale.value),
    nullRows: formatExactCount(skipped.null_usage, currentLocale.value),
    invalidRows: formatExactCount(skipped.invalid_usage, currentLocale.value),
    partialRows: formatExactCount(skipped.no_token_fields, currentLocale.value),
  });
});

/**
 * 错误文案：后端给的中文 `error_desc` 直接用；但**浏览器层面的失败**（断网、被拦截）
 * 抛出来的是 `Failed to fetch` / `Load failed` 这类英文串，对中文界面用户毫无信息量，
 * 这种情况换成一句能动手的提示（配合旁边的「重试」按钮）。
 */
const BROWSER_LEVEL_ERROR = /failed to fetch|load failed|networkerror|network error/i;

function describeError(error: unknown): string {
  if (error instanceof Error && error.message && !BROWSER_LEVEL_ERROR.test(error.message)) {
    return error.message;
  }
  return t('settings.tokenUsage.error.fallback');
}

let requestToken = 0;

async function load(): Promise<void> {
  if (rangeError.value) {
    // 自定义窗口非法：不发请求，也不要把上一次的结果留在屏幕上冒充当前条件。
    dimensionData.value = null;
    trendData.value = null;
    errorMessage.value = '';
    isLoading.value = false;
    return;
  }

  const token = ++requestToken;
  isLoading.value = true;
  errorMessage.value = '';

  const baseQuery: TokenUsageQuery = {
    groupBy: dimension.value,
    from: activeRange.value.from,
    to: activeRange.value.to,
    teamId: filterTeamId.value,
    agentId: filterAgentId.value,
  };

  try {
    const primary = await getTokenUsage(baseQuery);
    // 排行维度下趋势图必须跟着过滤条件走，所以再取一次 `day`；两个请求共用同一窗口与过滤条件。
    const trend = dimension.value === 'day'
      ? null
      : await getTokenUsage({ ...baseQuery, groupBy: 'day' });

    if (token !== requestToken) {
      return;
    }
    dimensionData.value = primary;
    trendData.value = trend;
  } catch (error) {
    if (token !== requestToken) {
      return;
    }
    dimensionData.value = null;
    trendData.value = null;
    errorMessage.value = describeError(error);
  } finally {
    if (token === requestToken) {
      isLoading.value = false;
    }
  }
}

watch([preset, customFrom, customTo, dimension, filterTeamId, filterAgentId], () => {
  void load();
}, { immediate: true });

function selectPreset(next: TokenUsageRangePreset): void {
  if (preset.value === next) {
    return;
  }
  preset.value = next;
}

function canDrill(item: TokenUsageItem): boolean {
  if (dimension.value === 'team') {
    // `key === null` 是「未知团队（成员已删除）」，没有可下钻的目标 id。
    return typeof item.key === 'number';
  }
  if (dimension.value === 'agent') {
    return typeof item.key === 'number' && item.key >= 0;
  }
  return false;
}

function drillLabel(): string {
  if (dimension.value === 'team') {
    return t('settings.tokenUsage.rank.drillTeam');
  }
  return t('settings.tokenUsage.rank.drillAgent');
}

function drill(item: TokenUsageItem): void {
  if (!canDrill(item)) {
    return;
  }
  const key = Number(item.key);
  if (dimension.value === 'team') {
    filterTeamId.value = key;
    // 下钻一层：团队 → 该团队的 agent 排行；趋势图同步跟着 team_id 变。
    dimension.value = 'agent';
    return;
  }
  if (dimension.value === 'agent') {
    filterAgentId.value = key;
    dimension.value = 'model';
  }
}

function clearFilters(): void {
  filterTeamId.value = null;
  filterAgentId.value = null;
}

function rankBarWidth(item: TokenUsageItem): string {
  if (maxRankValue.value <= 0) {
    return '0%';
  }
  const ratio = item.total_tokens / maxRankValue.value;
  return `${Math.max(item.total_tokens > 0 ? 1 : 0, ratio * 100)}%`;
}

function exact(value: number): string {
  return formatExactCount(value, currentLocale.value);
}

function compact(value: number): string {
  return formatTokenCount(value, currentLocale.value);
}
</script>

<template>
  <section id="tokenUsage" class="config-section token-usage">
    <SettingsBreadcrumb :items="breadcrumbItems" @navigate="emit('navigateBreadcrumb', $event)" />

    <header class="tu-head">
      <div class="tu-head__text">
        <h4>{{ t('settings.tokenUsage.title') }}</h4>
        <p>{{ t('settings.tokenUsage.desc') }}</p>
      </div>
      <button type="button" class="ghost-button tu-refresh" :disabled="isLoading || rangeError !== null" @click="load">
        {{ isLoading ? t('common.loading') : t('common.refresh') }}
      </button>
    </header>

    <div class="tu-toolbar">
      <div class="tu-segmented" role="group" :aria-label="t('settings.tokenUsage.range.label')">
        <button
          v-for="item in RANGE_PRESETS"
          :key="item"
          type="button"
          class="tu-segmented__item"
          :class="{ 'is-active': preset === item }"
          :aria-pressed="preset === item"
          @click="selectPreset(item)"
        >
          {{ t(`settings.tokenUsage.range.${item}`) }}
        </button>
      </div>

      <div v-if="preset === 'custom'" class="tu-custom">
        <label class="tu-custom__field">
          <span class="tu-custom__label">{{ t('settings.tokenUsage.range.from') }}</span>
          <input v-model="customFrom" type="date" class="tu-input" />
        </label>
        <span class="tu-custom__dash">—</span>
        <label class="tu-custom__field">
          <span class="tu-custom__label">{{ t('settings.tokenUsage.range.to') }}</span>
          <input v-model="customTo" type="date" class="tu-input" />
        </label>
      </div>
    </div>

    <p v-if="rangeError" class="tu-range-error" role="alert">{{ rangeErrorText }}</p>

    <p v-if="errorMessage" class="tu-error" role="alert">
      <span>{{ errorMessage }}</span>
      <button type="button" class="ghost-button tu-error__retry" @click="load">
        {{ t('settings.tokenUsage.error.retry') }}
      </button>
    </p>

    <div v-if="isLoading" class="tu-loading" aria-busy="true">
      <div class="tu-loading__cards">
        <span v-for="index in 4" :key="`sk-${index}`" class="tu-skeleton tu-skeleton--card"></span>
      </div>
      <span class="tu-skeleton tu-skeleton--chart"></span>
    </div>

    <template v-else-if="!rangeError">
      <div class="tu-cards">
        <div class="tu-card tu-card--primary">
          <span class="tu-card__label">{{ t('settings.tokenUsage.metric.total') }}</span>
          <strong class="tu-card__value" :title="exact(total.total_tokens)">
            {{ compact(total.total_tokens) }}
          </strong>
          <span class="tu-card__hint">{{ exact(total.total_tokens) }}</span>
        </div>
        <div class="tu-card">
          <span class="tu-card__label">{{ t('settings.tokenUsage.metric.prompt') }}</span>
          <strong class="tu-card__value" :title="exact(total.prompt_tokens)">
            {{ compact(total.prompt_tokens) }}
          </strong>
          <span class="tu-card__hint">{{ exact(total.prompt_tokens) }}</span>
        </div>
        <div class="tu-card">
          <span class="tu-card__label">{{ t('settings.tokenUsage.metric.completion') }}</span>
          <strong class="tu-card__value" :title="exact(total.completion_tokens)">
            {{ compact(total.completion_tokens) }}
          </strong>
          <span class="tu-card__hint">{{ exact(total.completion_tokens) }}</span>
        </div>
        <div class="tu-card">
          <span class="tu-card__label">{{ t('settings.tokenUsage.metric.count') }}</span>
          <strong class="tu-card__value" :title="exact(total.count)">{{ exact(total.count) }}</strong>
          <span class="tu-card__hint" :title="activeRangeText">{{ activeRangeText }}</span>
        </div>
      </div>

      <p v-if="!consistency.ok" class="tu-mismatch" role="alert">
        {{ t('settings.tokenUsage.consistency.mismatch', { fields: Object.keys(consistency.diffs).join(', ') }) }}
      </p>

      <div v-if="filterChips.length" class="tu-chips">
        <span class="tu-chips__label">{{ t('settings.tokenUsage.filter.active') }}</span>
        <span v-for="chip in filterChips" :key="chip.key" class="tu-chip">{{ chip.label }}</span>
        <button type="button" class="ghost-button tu-chips__clear" @click="clearFilters">
          {{ t('settings.tokenUsage.filter.clear') }}
        </button>
      </div>

      <div class="tu-panel">
        <div class="tu-panel__head">
          <div class="tu-panel__title-row">
            <h5>{{ t('settings.tokenUsage.dimension.label') }}</h5>
            <div class="tu-segmented tu-segmented--sm" role="group">
              <button
                v-for="item in DIMENSIONS"
                :key="item"
                type="button"
                class="tu-segmented__item"
                :class="{ 'is-active': dimension === item }"
                :aria-pressed="dimension === item"
                @click="dimension = item"
              >
                {{ t(`settings.tokenUsage.dimension.${item}`) }}
              </button>
            </div>
          </div>
        </div>

        <div v-if="dimension === 'model'" class="tu-note">
          <p>{{ t('settings.tokenUsage.note.modelAttribution') }}</p>
          <p v-if="modelAttributionStat" class="tu-note__stat">{{ modelAttributionStat }}</p>
        </div>

        <p v-if="isEmpty" class="tu-empty">
          <strong>{{ t('settings.tokenUsage.empty.title') }}</strong>
          <span v-if="emptyReason === 'noRows-but-skipped'">
            {{ t('settings.tokenUsage.empty.skipped', {
              rows: exact(scannedRows),
              skipped: exact(skippedRows),
            }) }}
          </span>
          <span v-else>{{ t('settings.tokenUsage.empty.noRows') }}</span>
          <span class="tu-empty__hint">{{ t('settings.tokenUsage.empty.hint') }}</span>
        </p>

        <TokenUsageTrendChart
          v-else-if="dimension === 'day'"
          :items="trendItems"
          :highlight-key="extremes.peak ? String(extremes.peak.key) : null"
        />

        <template v-else>
          <div v-if="trendItems.length" class="tu-trend-block">
            <div class="tu-trend-block__head">
              <h6>{{ t('settings.tokenUsage.chart.title') }}</h6>
              <span class="tu-trend-block__extreme">
                <span v-if="extremes.peak">
                  {{ t('settings.tokenUsage.chart.peak', {
                    label: extremes.peak.label,
                    value: exact(extremes.peak.total_tokens),
                  }) }}
                </span>
                <span v-if="extremes.peak && extremes.valley" class="tu-sep">·</span>
                <span v-if="extremes.valley">
                  {{ t('settings.tokenUsage.chart.valley', {
                    label: extremes.valley.label,
                    value: exact(extremes.valley.total_tokens),
                  }) }}
                </span>
              </span>
            </div>
            <TokenUsageTrendChart
              :items="trendItems"
              :highlight-key="extremes.peak ? String(extremes.peak.key) : null"
            />
          </div>

          <ol class="tu-rank">
            <li v-for="item in dimensionItems" :key="`${dimension}-${String(item.key)}`">
              <component
                :is="canDrill(item) ? 'button' : 'div'"
                :type="canDrill(item) ? 'button' : undefined"
                class="tu-rank__row"
                :class="{ 'is-drillable': canDrill(item) }"
                :title="canDrill(item) ? drillLabel() : undefined"
                @click="drill(item)"
              >
                <span class="tu-rank__name">{{ item.label }}</span>
                <span class="tu-rank__bar" aria-hidden="true">
                  <span class="tu-rank__bar-fill" :style="{ width: rankBarWidth(item) }"></span>
                </span>
                <span class="tu-rank__value" :title="exact(item.total_tokens)">{{ compact(item.total_tokens) }}</span>
                <span class="tu-rank__count">{{ t('settings.tokenUsage.metric.countUnit', { count: exact(item.count) }) }}</span>
                <span v-if="dimension === 'model' && item.legacy_count > 0" class="tu-rank__badge">
                  {{ t('settings.tokenUsage.note.legacyBadge', {
                    legacy: exact(item.legacy_count),
                    count: exact(item.count),
                  }) }}
                </span>
              </component>
            </li>
          </ol>
        </template>
      </div>

      <p v-if="!isEmpty && dimension === 'day' && extremes.peak" class="tu-extreme">
        {{ t('settings.tokenUsage.chart.peak', {
          label: extremes.peak.label,
          value: exact(extremes.peak.total_tokens),
        }) }}
        <span v-if="extremes.valley" class="tu-sep">·</span>
        <span v-if="extremes.valley">
          {{ t('settings.tokenUsage.chart.valley', {
            label: extremes.valley.label,
            value: exact(extremes.valley.total_tokens),
          }) }}
        </span>
      </p>

      <div class="tu-footnote">
        <p>{{ t('settings.tokenUsage.note.totalsSource') }}</p>
        <p v-if="skippedSummary">{{ skippedSummary }}</p>
      </div>
    </template>
  </section>
</template>

<style scoped>
.token-usage {
  padding: 12px 0 0;
  display: grid;
  gap: 14px;
}

.tu-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}

.tu-head__text h4 {
  margin: 0 0 4px;
  color: var(--text-strong);
  font-size: 0.98rem;
}

.tu-head__text p {
  margin: 0;
  color: var(--muted);
  font-size: 0.8rem;
}

.tu-refresh {
  flex: 0 0 auto;
  height: 30px;
  padding: 0 14px;
  font-size: 0.8rem;
}

.tu-toolbar {
  display: flex;
  align-items: center;
  gap: 13px;
  flex-wrap: wrap;
}

.tu-segmented {
  display: inline-flex;
  padding: 3px;
  gap: 2px;
  border: 1px solid var(--divider);
  border-radius: 10px;
  background: var(--surface-soft, transparent);
}

.tu-segmented__item {
  border: 0;
  background: transparent;
  color: var(--text-secondary);
  font-size: 0.8rem;
  line-height: 1;
  padding: 7px 12px;
  border-radius: 8px;
  cursor: pointer;
  transition: background 0.12s ease, color 0.12s ease;
}

.tu-segmented__item:hover {
  color: var(--text-primary);
  background: var(--surface-panel-muted, transparent);
}

.tu-segmented__item.is-active {
  background: var(--interactive-selected, var(--selected, var(--accent)));
  color: var(--text-strong);
}

.tu-segmented--sm .tu-segmented__item {
  padding: 5px 10px;
  font-size: 0.76rem;
}

.tu-custom {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.tu-custom__field {
  display: grid;
  gap: 4px;
}

.tu-custom__label {
  color: var(--muted);
  font-size: 0.7rem;
}

.tu-custom__dash {
  color: var(--muted);
  align-self: flex-end;
  padding-bottom: 8px;
}

.tu-input {
  height: 30px;
  padding: 0 8px;
  box-sizing: border-box;
  border: 1px solid var(--border-default);
  border-radius: 8px;
  background: var(--surface-input, var(--surface-soft, transparent));
  color: var(--text-primary);
  font-size: 0.8rem;
}

.tu-input:focus {
  outline: none;
  border-color: var(--focus-border, var(--accent));
}

.tu-range-error,
.tu-mismatch {
  margin: 0;
  padding: 8px 12px;
  border-radius: 10px;
  font-size: 0.8rem;
  border: 1px solid color-mix(in srgb, var(--state-warning, #e0a33a) 40%, var(--panel-border));
  background: color-mix(in srgb, var(--state-warning, #e0a33a) 12%, transparent);
  color: var(--text-primary);
}

.tu-error,
.tu-mismatch {
  border-color: color-mix(in srgb, var(--state-danger, #ff6b6b) 42%, var(--panel-border));
  background: color-mix(in srgb, var(--state-danger, #ff6b6b) 10%, transparent);
}

.tu-error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin: 0;
  padding: 8px 12px;
  border: 1px solid color-mix(in srgb, var(--state-danger, #ff6b6b) 42%, var(--panel-border));
  border-radius: 10px;
  font-size: 0.8rem;
  color: var(--text-primary);
}

.tu-error__retry {
  flex: 0 0 auto;
  height: 26px;
  padding: 0 12px;
  font-size: 0.76rem;
}

.tu-loading {
  display: grid;
  gap: 14px;
}

.tu-loading__cards {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 12px;
}

.tu-skeleton {
  display: block;
  border-radius: 12px;
  background: linear-gradient(
    90deg,
    var(--surface-soft, rgba(255, 255, 255, 0.04)) 25%,
    var(--surface-panel-muted, rgba(255, 255, 255, 0.08)) 37%,
    var(--surface-soft, rgba(255, 255, 255, 0.04)) 63%
  );
  background-size: 400% 100%;
  animation: tu-shimmer 1.4s ease infinite;
}

.tu-skeleton--card {
  height: 78px;
}

.tu-skeleton--chart {
  height: 200px;
}

@keyframes tu-shimmer {
  0% { background-position: 100% 0; }
  100% { background-position: 0 0; }
}

.tu-cards {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 12px;
}

.tu-card {
  display: grid;
  gap: 4px;
  padding: 12px 14px;
  border: 1px solid var(--divider);
  border-radius: 12px;
  background: var(--surface-panel, transparent);
  min-width: 0;
}

.tu-card--primary {
  border-color: color-mix(in srgb, var(--accent) 45%, var(--divider));
  background: color-mix(in srgb, var(--accent) 9%, var(--surface-panel, transparent));
}

.tu-card__label {
  color: var(--muted);
  font-size: 0.74rem;
}

.tu-card__value {
  color: var(--text-strong);
  font-size: 1.32rem;
  font-weight: 600;
  line-height: 1.15;
  font-variant-numeric: tabular-nums;
  /* 极端长数字（亿万级）也不许破版：超出就省略，精确值在 title 与下一行 */
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.tu-card__hint {
  color: var(--muted);
  font-size: 0.7rem;
  font-variant-numeric: tabular-nums;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.tu-chips {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.tu-chips__label {
  color: var(--muted);
  font-size: 0.76rem;
}

.tu-chip {
  padding: 3px 9px;
  border-radius: 999px;
  border: 1px solid color-mix(in srgb, var(--accent) 42%, var(--divider));
  background: color-mix(in srgb, var(--accent) 12%, transparent);
  color: var(--text-primary);
  font-size: 0.74rem;
}

.tu-chips__clear {
  height: 24px;
  padding: 0 10px;
  font-size: 0.74rem;
}

.tu-panel {
  padding: 14px;
  border: 1px solid var(--divider);
  border-radius: 14px;
  background: var(--surface-panel, transparent);
  display: grid;
  gap: 12px;
}

.tu-panel__title-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.tu-panel__title-row h5 {
  margin: 0;
  color: var(--text-strong);
  font-size: 0.86rem;
}

.tu-note {
  margin: 0;
  padding: 8px 11px;
  display: grid;
  gap: 4px;
  border-radius: 10px;
  border: 1px dashed color-mix(in srgb, var(--accent) 38%, var(--divider));
  background: color-mix(in srgb, var(--accent) 7%, transparent);
  color: var(--text-secondary);
  font-size: 0.76rem;
  line-height: 1.5;
}

.tu-note p {
  margin: 0;
}

.tu-note__stat {
  color: var(--text-primary);
  font-variant-numeric: tabular-nums;
}

.tu-empty {
  display: grid;
  gap: 6px;
  justify-items: center;
  text-align: center;
  padding: 26px 12px;
  color: var(--muted);
  font-size: 0.82rem;
}

.tu-empty strong {
  color: var(--text-primary);
  font-size: 0.88rem;
}

.tu-empty__hint {
  font-size: 0.76rem;
}

.tu-trend-block {
  display: grid;
  gap: 8px;
  padding-bottom: 10px;
  border-bottom: 1px dashed var(--divider);
}

.tu-trend-block__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.tu-trend-block__head h6 {
  margin: 0;
  color: var(--text-secondary);
  font-size: 0.8rem;
}

.tu-trend-block__extreme,
.tu-extreme {
  color: var(--muted);
  font-size: 0.74rem;
  font-variant-numeric: tabular-nums;
}

.tu-sep {
  margin: 0 6px;
  color: var(--muted);
}

.tu-rank {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  gap: 2px;
}

.tu-rank__row {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  padding: 7px 8px;
  border: 0;
  border-radius: 9px;
  background: transparent;
  color: inherit;
  font: inherit;
  text-align: left;
}

.tu-rank__row.is-drillable {
  cursor: pointer;
}

.tu-rank__row.is-drillable:hover {
  background: var(--surface-panel-muted, var(--surface-soft, transparent));
}

.tu-rank__row.is-drillable:focus-visible {
  outline: 2px solid var(--focus-border, var(--accent));
  outline-offset: -1px;
}

.tu-rank__name {
  flex: 0 1 30%;
  min-width: 88px;
  color: var(--text-primary);
  font-size: 0.8rem;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.tu-rank__bar {
  flex: 1 1 auto;
  min-width: 40px;
  height: 8px;
  border-radius: 999px;
  background: var(--surface-soft, var(--divider));
  overflow: hidden;
}

.tu-rank__bar-fill {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: linear-gradient(90deg, var(--accent), color-mix(in srgb, var(--accent) 55%, transparent));
}

.tu-rank__value {
  flex: 0 0 auto;
  min-width: 62px;
  text-align: right;
  color: var(--text-strong);
  font-size: 0.8rem;
  font-variant-numeric: tabular-nums;
}

.tu-rank__count {
  flex: 0 0 auto;
  min-width: 64px;
  text-align: right;
  color: var(--muted);
  font-size: 0.74rem;
  font-variant-numeric: tabular-nums;
}

.tu-rank__badge {
  flex: 0 0 auto;
  padding: 2px 7px;
  border-radius: 999px;
  border: 1px solid var(--divider);
  color: var(--muted);
  font-size: 0.68rem;
}

.tu-footnote {
  display: grid;
  gap: 4px;
  color: var(--muted);
  font-size: 0.74rem;
  line-height: 1.55;
}

.tu-footnote p {
  margin: 0;
}
</style>
