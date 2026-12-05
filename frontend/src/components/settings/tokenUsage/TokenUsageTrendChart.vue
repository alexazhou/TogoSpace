<script setup lang="ts">
/**
 * 按天趋势图（#481）：纯 HTML/CSS 柱子 + 手写刻度线，**不引任何图表库**。
 *
 * 为什么不用 SVG：柱子只需要「按比例的高度 + 悬浮读数」，用弹性盒子就能做到，
 * 宽度天然自适应、文字不会跟着拉伸变形（`viewBox` 缩放会把轴标签压扁，除非再手算像素）。
 * 后续要加折线/双轴时再换 SVG，届时本组件的 props 契约不变。
 */
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import type { TokenUsageItem } from '../../../api/stats';
import {
  buildScaleTicks,
  formatExactCount,
  formatTokenCount,
  shortDayLabel,
} from '../../../utils/tokenUsage/format';

const props = withDefaults(
  defineProps<{
    items: TokenUsageItem[];
    /** 横轴最多显示几个日期标签；天多时抽稀显示（每 N 天一个），避免文字叠在一起。 */
    maxAxisLabels?: number;
    /** 已被选中的日期（下钻/高亮用），不影响柱子高度。 */
    highlightKey?: string | null;
  }>(),
  { maxAxisLabels: 8, highlightKey: null },
);

const { t, locale } = useI18n();

const currentLocale = computed(() => (locale.value === 'en' ? 'en' : 'zh-CN'));

const maxValue = computed(() => props.items.reduce((acc, item) => Math.max(acc, item.total_tokens), 0));

/** 自下而上的刻度值（含 0）。 */
const ticks = computed(() => buildScaleTicks(maxValue.value));

/** 由上到下的刻度（渲染顺序 = 从顶到底）。 */
const ticksTopDown = computed(() => [...ticks.value].reverse());

const axisStep = computed(() => {
  const total = props.items.length;
  if (total <= props.maxAxisLabels) {
    return 1;
  }
  return Math.ceil(total / props.maxAxisLabels);
});

/**
 * 抽稀标签的锚点选在**末尾**（最后一天 = 今天），而不是从第一天往后数。
 *
 * 从前往后 step 取模时，最后一天只能靠「破例补一个」显示，于是它常与上一个标签
 * 挨在一起（12-05 / 12-06 挤成一坨）；从后往前数则天然把「今天」放在最右，
 * 间距均匀，也不需要破例。
 */
const labelIndices = computed(() => {
  const total = props.items.length;
  const indices = new Set<number>();
  for (let i = total - 1; i >= 0; i -= axisStep.value) {
    indices.add(i);
  }
  return indices;
});

/**
 * 柱高百分比。非 0 值给 1.5% 的下限，否则「有调用但占比极小」的天会完全看不见，
 * 被误读成「这天没有数据」。
 */
function barHeight(item: TokenUsageItem): string {
  if (maxValue.value <= 0) {
    return '0%';
  }
  const ratio = item.total_tokens / maxValue.value;
  const percent = Math.max(item.total_tokens > 0 ? 1.5 : 0, ratio * 100);
  return `${percent}%`;
}

function exact(value: number): string {
  return formatExactCount(value, currentLocale.value);
}

function compact(value: number): string {
  return formatTokenCount(value, currentLocale.value);
}
</script>

<template>
  <div class="token-chart" role="img" :aria-label="t('settings.tokenUsage.chart.ariaLabel')">
    <div class="token-chart__body">
      <div class="token-chart__gutter">
        <span v-for="(tick, index) in ticksTopDown" :key="`tick-${index}`" class="token-chart__tick">
          {{ compact(tick) }}
        </span>
      </div>

      <div class="token-chart__plot">
        <div class="token-chart__grid" aria-hidden="true">
          <span v-for="(tick, index) in ticksTopDown" :key="`grid-${index}`" class="token-chart__grid-line"></span>
        </div>

        <div class="token-chart__cols">
          <div
            v-for="item in items"
            :key="String(item.key)"
            class="token-chart__col"
            :class="{
              'is-highlight': highlightKey !== null && String(item.key) === highlightKey,
              'is-zero': item.total_tokens === 0,
            }"
            tabindex="0"
          >
            <span class="token-chart__bar" :style="{ height: barHeight(item) }">
              <span class="token-chart__bar-cap"></span>
            </span>

            <span class="token-chart__tip">
              <span class="token-chart__tip-title">{{ item.label }}</span>
              <span class="token-chart__tip-row">
                <span class="token-chart__tip-key">{{ t('settings.tokenUsage.metric.total') }}</span>
                <span class="token-chart__tip-value">{{ exact(item.total_tokens) }}</span>
              </span>
              <span class="token-chart__tip-row">
                <span class="token-chart__tip-key">{{ t('settings.tokenUsage.metric.prompt') }}</span>
                <span class="token-chart__tip-value">{{ exact(item.prompt_tokens) }}</span>
              </span>
              <span class="token-chart__tip-row">
                <span class="token-chart__tip-key">{{ t('settings.tokenUsage.metric.completion') }}</span>
                <span class="token-chart__tip-value">{{ exact(item.completion_tokens) }}</span>
              </span>
              <span class="token-chart__tip-row">
                <span class="token-chart__tip-key">{{ t('settings.tokenUsage.metric.count') }}</span>
                <span class="token-chart__tip-value">{{ exact(item.count) }}</span>
              </span>
            </span>
          </div>
        </div>
      </div>
    </div>

    <div class="token-chart__axis">
      <span class="token-chart__axis-gutter"></span>
      <div class="token-chart__axis-labels">
        <span
          v-for="(item, index) in items"
          :key="`axis-${String(item.key)}`"
          class="token-chart__axis-label"
        >
          {{ labelIndices.has(index) ? shortDayLabel(item.label || String(item.key ?? '')) : '' }}
        </span>
      </div>
    </div>
  </div>
</template>

<style scoped>
.token-chart {
  display: grid;
  gap: 6px;
}

.token-chart__body {
  display: flex;
  gap: 8px;
  height: 200px;
}

.token-chart__gutter {
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  width: 54px;
  flex: 0 0 auto;
  /* 刻度文字落在网格线上：用「向上平移半个行高」让文字中心对齐刻度线，而不是顶端对齐 */
  transform: translateY(-0.5em);
}

.token-chart__tick {
  color: var(--muted);
  font-size: 0.68rem;
  line-height: 1;
  text-align: right;
  white-space: nowrap;
}

.token-chart__plot {
  position: relative;
  flex: 1 1 auto;
  min-width: 0;
}

.token-chart__grid {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  pointer-events: none;
}

.token-chart__grid-line {
  height: 1px;
  background: var(--divider);
  opacity: 0.7;
}

.token-chart__cols {
  position: relative;
  display: flex;
  align-items: flex-end;
  gap: 2px;
  height: 100%;
}

.token-chart__col {
  position: relative;
  flex: 1 1 0;
  min-width: 0;
  height: 100%;
  display: flex;
  align-items: flex-end;
  justify-content: center;
  outline: none;
}

.token-chart__bar {
  display: block;
  width: 100%;
  max-width: 34px;
  border-radius: 4px 4px 0 0;
  background: linear-gradient(
    180deg,
    color-mix(in srgb, var(--accent) 78%, transparent),
    color-mix(in srgb, var(--accent) 34%, transparent)
  );
  transition: filter 0.12s ease;
}

.token-chart__bar-cap {
  display: block;
  height: 2px;
  border-radius: 2px 2px 0 0;
  background: var(--accent);
}

.token-chart__col:hover .token-chart__bar,
.token-chart__col:focus-visible .token-chart__bar {
  filter: brightness(1.25) saturate(1.1);
}

/* 峰值柱：只是亮一点点在深色主题下看不出来，改成实色（其余柱子是半透明渐变），一眼能定位 */
.token-chart__col.is-highlight .token-chart__bar {
  background: var(--accent);
  filter: none;
}

/*
 * 0 值的天（后端不返回，由 fillMissingDays 补出来的）只留一根基线刻度，
 * 并压暗到不参与读数比较——否则那 2px 的柱帽会被看成「这天有一点点用量」。
 */
.token-chart__col.is-zero .token-chart__bar-cap {
  opacity: 0.4;
}

.token-chart__col.is-zero .token-chart__bar {
  background: none;
}

.token-chart__col:focus-visible {
  box-shadow: 0 0 0 2px var(--focus-border, var(--accent));
  border-radius: 6px;
}

.token-chart__tip {
  position: absolute;
  bottom: calc(100% - 8px);
  left: 50%;
  transform: translate(-50%, -6px);
  z-index: 5;
  display: grid;
  gap: 2px;
  min-width: 156px;
  padding: 8px 10px;
  border: 1px solid var(--panel-border);
  border-radius: 10px;
  background: var(--surface-elevated, var(--panel-bg));
  box-shadow: 0 10px 24px rgba(0, 0, 0, 0.28);
  color: var(--text-primary);
  font-size: 0.74rem;
  line-height: 1.35;
  opacity: 0;
  visibility: hidden;
  transition: opacity 0.12s ease;
  pointer-events: none;
}

/* 首尾两根柱子：提示框贴边对齐，否则会溢出容器被裁掉 */
.token-chart__col:first-child .token-chart__tip {
  left: 0;
  transform: translate(0, -6px);
}

.token-chart__col:last-child .token-chart__tip {
  left: auto;
  right: 0;
  transform: translate(0, -6px);
}

.token-chart__col:hover .token-chart__tip,
.token-chart__col:focus-visible .token-chart__tip {
  opacity: 1;
  visibility: visible;
}

.token-chart__tip-title {
  color: var(--text-strong);
  font-weight: 600;
  margin-bottom: 2px;
}

.token-chart__tip-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
}

.token-chart__tip-key {
  color: var(--muted);
}

.token-chart__tip-value {
  font-variant-numeric: tabular-nums;
}

.token-chart__axis {
  display: flex;
  gap: 8px;
}

.token-chart__axis-gutter {
  width: 54px;
  flex: 0 0 auto;
}

.token-chart__axis-labels {
  display: flex;
  gap: 2px;
  flex: 1 1 auto;
  min-width: 0;
}

.token-chart__axis-label {
  flex: 1 1 0;
  min-width: 0;
  text-align: center;
  color: var(--muted);
  font-size: 0.68rem;
  line-height: 1.2;
  white-space: nowrap;
  overflow: hidden;
}
</style>
