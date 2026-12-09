<script setup lang="ts">
/**
 * 设置面板 ·「用量统计」（#512，对齐 PC `tokenUsage/TokenUsageSettingsSection.vue`）。
 *
 * **只读仪表盘**，没有任何写操作。与 PC 是同一份数据（`GET /stats/token-usage.json`）、
 * 同一套计算工具（`utils/tokenUsage/format.ts`：日期区间、补零、刻度、一致性校验），
 * 以及**同一张趋势图组件**（`components/settings/tokenUsage/TokenUsageTrendChart.vue`）——
 * 所以手机与 PC 看到的数字与图形是同一个来源，不存在两套口径。
 *
 * 形态上的手机化（不减少能力）：
 * - 表格/多列排行 → 竖排排行行（名 + 条形比例 + 数值），点行下钻；
 * - 图标卡横排 → 2×2 指标卡；
 * - 趋势图复用 PC 组件，只把横轴标签抽稀到 5 个（393px 放 8 个会挤在一起）。
 *
 * 两条 PC 已定的语义**必须保留**，否则读数是错的：
 * 1. 趋势数据必须 `fillMissingDays` 补零 —— 后端只返回有行的日期，不补零会把「中间没调用的一天」
 *    画成相邻两根柱子，峰谷读数失真；
 * 2. 自定义区间非法（不完整/起止颠倒）时**不发请求**，并把上一次结果清空，
 *    不让旧数据冒充当前条件的结果。
 */
import { computed, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import {
  getTokenUsage,
  type TokenUsageItem,
  type TokenUsageQuery,
  type TokenUsageResponse,
} from '../../../../api/stats';
import {
  buildDateRange,
  checkTotalsConsistency,
  fillMissingDays,
  formatExactCount,
  formatTokenCount,
  pickExtremeDay,
  shortDayLabel,
  validateCustomRange,
  type DateRange,
  type TokenUsageRangePreset,
} from '../../../../utils/tokenUsage/format';
import TokenUsageTrendChart from '../../../../components/settings/tokenUsage/TokenUsageTrendChart.vue';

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

const trendItems = computed<TokenUsageItem[]>(() => {
  const source = dimension.value === 'day' ? dimensionData.value : trendData.value;
  const items = source?.items ?? [];
  if (!items.length) {
    return [];
  }
  return fillMissingDays(items, source?.from ?? activeRange.value.from, source?.to ?? activeRange.value.to);
});

const consistency = computed(() => checkTotalsConsistency(total.value, dimensionItems.value));
const extremes = computed(() => pickExtremeDay(trendItems.value));

const hasAnyData = computed(() => dimensionItems.value.length > 0);
const scannedRows = computed(() => dimensionData.value?.rows_scanned ?? 0);

const isEmpty = computed(() => (
  !isLoading.value && !errorMessage.value && !rangeError.value && !hasAnyData.value
));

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

const skippedSummary = computed(() => {
  const data = dimensionData.value;
  const skipped = data?.skipped;
  if (!skipped || skipped.rows === 0) {
    return '';
  }
  // `rows_scanned` 缺失时按契约不变式 `rows_scanned == count + skipped.rows` 兜底，
  // 不回落到 `skipped.rows`（那会把「扫描 N 条」写成一个比计入数还小的数）。
  const scanned = data?.rows_scanned ?? (total.value.count + skipped.rows);
  return t('settings.tokenUsage.note.skippedRows', {
    rows: formatExactCount(scanned, currentLocale.value),
    nullRows: formatExactCount(skipped.null_usage, currentLocale.value),
    invalidRows: formatExactCount(skipped.invalid_usage, currentLocale.value),
    partialRows: formatExactCount(skipped.no_token_fields, currentLocale.value),
  });
});

const BROWSER_LEVEL_ERROR = /failed to fetch|load failed|networkerror|network error/i;

function describeError(error: unknown): string {
  if (error instanceof Error && error.message && !BROWSER_LEVEL_ERROR.test(error.message)) {
    return error.message;
  }
  return t('settings.tokenUsage.error.fallback');
}

/** 竞态保护：切维度/区间很快时，只认最后一次请求的结果。 */
let requestToken = 0;

async function load(): Promise<void> {
  if (rangeError.value) {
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
    // 排行维度下趋势图必须跟着过滤条件走，所以再取一次 `day`（PC 同逻辑）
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

function selectDimension(next: Dimension): void {
  if (dimension.value === next) {
    return;
  }
  dimension.value = next;
  // 换维度时清掉下钻条件：从「按团队」下钻到 agent 后再切到「按模型」，
  // 留着 teamId 会把模型排行也限制在那个团队里，用户会以为数据少了。
  filterTeamId.value = null;
  filterAgentId.value = null;
}

function canDrill(item: TokenUsageItem): boolean {
  if (dimension.value === 'team') {
    return typeof item.key === 'number';
  }
  if (dimension.value === 'agent') {
    return typeof item.key === 'number' && item.key >= 0;
  }
  return false;
}

function drillLabel(): string {
  return dimension.value === 'team'
    ? t('settings.tokenUsage.rank.drillTeam')
    : t('settings.tokenUsage.rank.drillAgent');
}

function drill(item: TokenUsageItem): void {
  if (!canDrill(item)) {
    return;
  }
  const id = item.key as number;
  if (dimension.value === 'team') {
    filterTeamId.value = id;
    // 下钻到该团队的 Agent 分布（PC 同行为）
    dimension.value = 'agent';
  } else {
    filterAgentId.value = id;
    dimension.value = 'model';
  }
}

function clearFilters(): void {
  filterTeamId.value = null;
  filterAgentId.value = null;
}

/** 峰/谷的横轴标签：日期键取「MM-DD」，其它维度退回原始键。 */
const peakLabel = computed(() => {
  const key = extremes.value.peak?.key;
  return typeof key === 'string' ? shortDayLabel(key) : '-';
});

const valleyLabel = computed(() => {
  const key = extremes.value.valley?.key;
  return typeof key === 'string' ? shortDayLabel(key) : '-';
});

function itemLabel(item: TokenUsageItem): string {
  if (typeof item.key === 'string' && item.key) {
    return item.key;
  }
  if (typeof item.key === 'number') {
    return `#${item.key}`;
  }
  return t('common.none');
}

function barWidth(item: TokenUsageItem): string {
  if (maxRankValue.value <= 0) {
    return '0%';
  }
  const pct = Math.round((item.total_tokens / maxRankValue.value) * 100);
  return `${Math.max(pct, 1)}%`;
}
</script>

<template>
  <div class="mx-stack">
    <!-- 范围 -->
    <section class="mx-card">
      <p class="mx-card__desc">{{ t('settings.tokenUsage.desc') }}</p>

      <div class="mx-segmented" role="group" :aria-label="t('settings.tokenUsage.range.label')">
        <button
          v-for="item in RANGE_PRESETS"
          :key="item"
          type="button"
          class="mx-segmented__item"
          :class="{ 'is-active': preset === item }"
          @click="selectPreset(item)"
        >
          {{ t(`settings.tokenUsage.range.${item}`) }}
        </button>
      </div>

      <div v-if="preset === 'custom'" class="mx-panel-block">
        <label class="mx-kv-row">
          <span class="mx-kv-row__label">{{ t('settings.tokenUsage.range.from') }}</span>
          <input v-model="customFrom" type="date" class="mx-kv-row__input" />
        </label>
        <label class="mx-kv-row">
          <span class="mx-kv-row__label">{{ t('settings.tokenUsage.range.to') }}</span>
          <input v-model="customTo" type="date" class="mx-kv-row__input" />
        </label>
      </div>

      <p v-if="rangeErrorText" class="mx-inline-error">{{ rangeErrorText }}</p>
      <p v-else class="mx-card__meta">{{ activeRangeText }}</p>
    </section>

    <!-- 合计 -->
    <section class="mx-card">
      <div v-if="isLoading" class="mx-metric-grid">
        <span v-for="i in 4" :key="i" class="mx-skeleton mx-skeleton--metric" />
      </div>
      <div v-else class="mx-metric-grid">
        <div class="mx-metric">
          <span class="mx-metric__label">{{ t('settings.tokenUsage.metric.total') }}</span>
          <span class="mx-metric__value">{{ formatTokenCount(total.total_tokens, currentLocale) }}</span>
        </div>
        <div class="mx-metric">
          <span class="mx-metric__label">{{ t('settings.tokenUsage.metric.prompt') }}</span>
          <span class="mx-metric__value">{{ formatTokenCount(total.prompt_tokens, currentLocale) }}</span>
        </div>
        <div class="mx-metric">
          <span class="mx-metric__label">{{ t('settings.tokenUsage.metric.completion') }}</span>
          <span class="mx-metric__value">{{ formatTokenCount(total.completion_tokens, currentLocale) }}</span>
        </div>
        <div class="mx-metric">
          <span class="mx-metric__label">{{ t('settings.tokenUsage.metric.count') }}</span>
          <span class="mx-metric__value">{{ formatExactCount(total.count, currentLocale) }}</span>
        </div>
      </div>

      <p v-if="!consistency.ok" class="mx-inline-error">
        {{ t('settings.tokenUsage.consistency.mismatch', { fields: Object.keys(consistency.diffs).join(', ') }) }}
      </p>
    </section>

    <!-- 维度 + 排行 -->
    <section class="mx-card">
      <div class="mx-segmented" role="group" :aria-label="t('settings.tokenUsage.dimension.label')">
        <button
          v-for="item in DIMENSIONS"
          :key="item"
          type="button"
          class="mx-segmented__item"
          :class="{ 'is-active': dimension === item }"
          @click="selectDimension(item)"
        >
          {{ t(`settings.tokenUsage.dimension.${item}`) }}
        </button>
      </div>

      <div v-if="filterChips.length" class="mx-chip-row">
        <span class="mx-chip-row__label">{{ t('settings.tokenUsage.filter.active') }}</span>
        <span v-for="chip in filterChips" :key="chip.key" class="mx-chip">{{ chip.label }}</span>
        <button type="button" class="mx-chip mx-chip--action" @click="clearFilters">
          {{ t('settings.tokenUsage.filter.clear') }}
        </button>
      </div>

      <p v-if="isLoading" class="mx-empty">{{ t('common.loading') }}</p>

      <template v-else-if="errorMessage">
        <p class="mx-inline-error">{{ errorMessage }}</p>
        <button type="button" class="mx-cell-action mx-cell-action--primary" @click="load">
          {{ t('settings.tokenUsage.error.retry') }}
        </button>
      </template>

      <template v-else-if="isEmpty">
        <p class="mx-empty">{{ t('settings.tokenUsage.empty.title') }}</p>
        <p class="mx-empty mx-empty--sub">
          {{ emptyReason === 'noRows-but-skipped'
            ? t('settings.tokenUsage.empty.skipped', { rows: formatExactCount(scannedRows, currentLocale), skipped: formatExactCount(scannedRows, currentLocale) })
            : t('settings.tokenUsage.empty.noRows') }}
        </p>
        <p class="mx-empty mx-empty--sub">{{ t('settings.tokenUsage.empty.hint') }}</p>
      </template>

      <!-- 排行（day 维度不显示排行，直接看图） -->
      <ul v-else-if="dimension !== 'day'" class="mx-rank">
        <li v-for="item in dimensionItems" :key="String(item.key)">
          <button
            type="button"
            class="mx-rank__row"
            :class="{ 'is-drillable': canDrill(item) }"
            :disabled="!canDrill(item)"
            :title="canDrill(item) ? drillLabel() : undefined"
            @click="drill(item)"
          >
            <span class="mx-rank__head">
              <span class="mx-rank__name">{{ itemLabel(item) }}</span>
              <span class="mx-rank__value">{{ formatTokenCount(item.total_tokens, currentLocale) }}</span>
            </span>
            <span class="mx-rank__bar" aria-hidden="true">
              <span class="mx-rank__fill" :style="{ width: barWidth(item) }" />
            </span>
            <span class="mx-rank__meta">
              {{ t('settings.tokenUsage.metric.countUnit', { count: formatExactCount(item.count, currentLocale) }) }}
            </span>
          </button>
        </li>
      </ul>
    </section>

    <!-- 趋势图：排行维度下也显示（跟着过滤条件走） -->
    <section v-if="!isLoading && !errorMessage && trendItems.length" class="mx-card mx-card--chart">
      <h4 class="mx-card__title">{{ t('settings.tokenUsage.chart.title') }}</h4>
      <div class="mx-chart-wrap">
        <TokenUsageTrendChart :items="trendItems" :max-axis-labels="5" />
      </div>
      <p class="mx-card__meta">
        {{ t('settings.tokenUsage.chart.peak', { label: peakLabel, value: formatExactCount(extremes.peak?.total_tokens ?? 0, currentLocale) }) }}
        ·
        {{ t('settings.tokenUsage.chart.valley', { label: valleyLabel, value: formatExactCount(extremes.valley?.total_tokens ?? 0, currentLocale) }) }}
      </p>
    </section>

    <p v-if="skippedSummary && !isLoading" class="mx-note">{{ skippedSummary }}</p>
  </div>
</template>

<style scoped>
.mx-stack {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.mx-card {
  overflow: hidden;
  border: 1px solid var(--border-subtle);
  border-radius: 16px;
}

.mx-card--chart {
  padding-bottom: 8px;
}

.mx-card__title {
  margin: 0;
  padding: 12px 14px 10px;
  color: var(--text-primary);
  font-size: 0.9rem;
}

.mx-chart-wrap {
  padding: 8px 10px 0;
}

.mx-card__desc {
  margin: 0;
  padding: 12px 14px 4px;
  color: var(--text-tertiary);
  font-size: 0.76rem;
  line-height: 1.5;
}

.mx-card__meta {
  margin: 0;
  padding: 8px 14px 12px;
  color: var(--text-tertiary);
  font-size: 0.74rem;
  line-height: 1.45;
  overflow-wrap: anywhere;
}

.mx-field-row {
  display: flex;
  gap: 8px;
  border-top: 1px solid var(--border-subtle);
}

.mx-field--half {
  flex: 1 1 0;
  min-width: 0;
  border-top: 0;
}

.mx-skeleton--metric {
  height: 62px;
  border-radius: 12px;
}

.mx-chip-row__label {
  align-self: center;
  color: var(--text-tertiary);
  font-size: 0.74rem;
}

.mx-chip--action {
  border: 0;
  color: var(--state-success);
  font-family: inherit;
  cursor: pointer;
}

.mx-rank {
  margin: 0;
  padding: 0;
  list-style: none;
}

.mx-rank__row {
  display: flex;
  flex-direction: column;
  gap: 6px;
  box-sizing: border-box;
  width: 100%;
  padding: 12px 14px;
  border: 0;
  border-top: 1px solid var(--border-subtle);
  background: transparent;
  color: var(--text-primary);
  font-family: inherit;
  text-align: left;
  cursor: default;
  -webkit-tap-highlight-color: transparent;
}

.mx-rank__row.is-drillable {
  cursor: pointer;
}

.mx-rank__row.is-drillable:active {
  background: var(--mx-row-selected-bg);
}

.mx-rank__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
}

.mx-rank__name {
  min-width: 0;
  font-size: 0.88rem;
  font-weight: 600;
  overflow-wrap: anywhere;
}

.mx-rank__value {
  flex: none;
  color: var(--text-secondary);
  font-size: 0.84rem;
  font-variant-numeric: tabular-nums;
}

.mx-rank__bar {
  display: block;
  height: 6px;
  overflow: hidden;
  border-radius: 999px;
  background: var(--surface-panel-muted);
}

.mx-rank__fill {
  display: block;
  height: 100%;
  border-radius: 999px;
  background: var(--state-success);
}

.mx-rank__meta {
  color: var(--text-tertiary);
  font-size: 0.72rem;
}

.mx-retry {
  width: auto;
  min-width: 120px;
  margin: 0 auto 14px;
  display: block;
}

.mx-empty--sub {
  padding-top: 0;
  font-size: 0.8rem;
}

.mx-note {
  margin: 0;
  padding: 0 4px;
  color: var(--text-tertiary);
  font-size: 0.72rem;
  line-height: 1.5;
  overflow-wrap: anywhere;
}
</style>
