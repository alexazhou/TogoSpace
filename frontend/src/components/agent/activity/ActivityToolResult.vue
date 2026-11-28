<template>
  <ActivityImageResult v-if="image" :image="image" />
  <p v-else class="agent-activity-item__tool-result">{{ content }}</p>
</template>

<script setup lang="ts">
/**
 * 普通工具结果块（#213 从 AgentActivityItem 内联模板拆出）。
 * 样式由父组件 `:deep(.agent-activity-item__tool-result)` 穿透提供。
 *
 * #361 起兼任「read_image 图片块」的出口：`image` 有值时改渲染
 * `ActivityImageResult`，无值时输出与改动前**完全一致**的 `<p>`。
 * 这样图片能力不需要在父模板新起一个 `v-if` 分支（那会给每条活动多一个占位节点，
 * 活动项 DOM 结构就多出一层，`activityStyleHitSet.test.ts` 的逐 selector 命中计数会变）。
 * 同理**模板里不能写注释**：开发/测试构建会把模板注释保留成 DOM 注释节点（实测踩出来的，
 * 不是猜的），同样会让结构计数类判据失准。
 */
import ActivityImageResult from './ActivityImageResult.vue';
import type { ActivityImage } from './activityViewModel';

withDefaults(defineProps<{
  content: string;
  image?: ActivityImage | null;
}>(), {
  image: null,
});
</script>
