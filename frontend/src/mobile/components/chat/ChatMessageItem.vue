<script setup lang="ts">
import { computed } from 'vue';
import MarkdownContent from '../../../components/ui/MarkdownContent.vue';
import { getAgentAvatarUrl } from '../../../avatar';
import { bubbleSide, formatTime } from '../../../utils';
import type { MessageInfo } from '../../../types';

/**
 * 手机端单条消息（#501）。
 *
 * 只做「一条消息怎么画」，不碰数据：消息从 `MessageInfo` 原样拿，头像/时间/左右分侧复用
 * 与 PC 同一套规则（`getAgentAvatarUrl` 按 agent 名哈希取图、`bubbleSide` 按 sender_id 分侧、
 * `formatTime` 同一时间格式），避免两端各写一份后慢慢漂移。
 *
 * 分侧口径（与 PC 一致）：`-1` = 人（Operator，靠右）、`-2` = 系统（居中）、其余 = Agent（靠左）。
 */
const props = withDefaults(defineProps<{
  message: MessageInfo;
  /** 是否显示发送者名（同一人连续发言时只在首条显示，减噪）。 */
  showSender?: boolean;
  /** 是否显示头像（同上）。 */
  showAvatar?: boolean;
}>(), {
  showSender: true,
  showAvatar: true,
});

const emit = defineEmits<{ 'open-agent': [agentId: number] }>();

const side = computed(() => bubbleSide(props.message.sender_id));
const senderName = computed(() => props.message.sender_display_name || '—');
const timeText = computed(() => formatTime(props.message.time));
const avatarUrl = computed(() => getAgentAvatarUrl(senderName.value));

/**
 * 只有「Agent 发的、靠左的气泡」才有活动卡片可看（#514 入口）。
 *
 * 分侧口径见上：`-1` 是 Operator 自己、`-2` 是系统消息，两者都不是 Agent，
 * 点了没有卡片可开——所以头像与名字在它们上面保持纯文本，不做成按钮。
 */
const canOpenAgent = computed(() => side.value === 'left' && props.message.sender_id > 0);

function openAgent(): void {
  if (!canOpenAgent.value) {
    return;
  }
  emit('open-agent', props.message.sender_id);
}
</script>

<template>
  <article class="mx-msg" :class="`mx-msg--${side}`" :data-sender-id="message.sender_id" :data-db-id="message.db_id ?? ''">
    <button
      v-if="side === 'left' && showAvatar"
      type="button"
      class="mx-msg__avatar-btn"
      :aria-label="senderName"
      :disabled="!canOpenAgent"
      @click="openAgent"
    >
      <img
        class="mx-msg__avatar"
        :src="avatarUrl"
        :alt="senderName"
        width="28"
        height="28"
        loading="lazy"
      />
    </button>
    <div v-else-if="side === 'left'" class="mx-msg__avatar mx-msg__avatar--ghost" aria-hidden="true" />

    <div class="mx-msg__main">
      <div v-if="side !== 'center' && showSender" class="mx-msg__meta">
        <button
          v-if="canOpenAgent"
          type="button"
          class="mx-msg__sender mx-msg__sender--link"
          @click="openAgent"
        >
          {{ senderName }}
        </button>
        <span v-else class="mx-msg__sender">{{ senderName }}</span>
        <time class="mx-msg__time" :datetime="message.time">{{ timeText }}</time>
      </div>

      <div class="mx-msg__bubble">
        <MarkdownContent :content="message.content" />
      </div>

      <time v-if="side === 'center'" class="mx-msg__time mx-msg__time--center" :datetime="message.time">
        {{ timeText }}
      </time>
    </div>
  </article>
</template>

<style scoped>
.mx-msg {
  display: flex;
  align-items: flex-end;
  gap: 8px;
  margin-bottom: 12px;
}

.mx-msg--right {
  flex-direction: row-reverse;
}

.mx-msg--center {
  justify-content: center;
}

.mx-msg__avatar {
  flex: 0 0 auto;
  width: 28px;
  height: 28px;
  box-sizing: border-box;
  padding: 4px 2px 0;
  border-radius: 50%;
  object-fit: contain;
  object-position: center bottom;
  background: var(--surface-panel-muted);
}

/* 头像按钮（#514 入口）：只承担「点开 Agent 卡片」，所以把按钮外观完全抹平，
 * 视觉上仍是原来那个 28px 圆头像；`disabled` 时（Operator / 系统消息）不显示可点感。 */
.mx-msg__avatar-btn {
  flex: 0 0 auto;
  display: block;
  width: 28px;
  height: 28px;
  padding: 0;
  border: 0;
  background: transparent;
  line-height: 0;
}

.mx-msg__avatar-btn:disabled {
  cursor: default;
}

.mx-msg__sender--link {
  padding: 0;
  border: 0;
  background: transparent;
  font: inherit;
  color: inherit;
  text-align: left;
  cursor: pointer;
}

.mx-msg__sender--link:active {
  color: var(--accent);
}

.mx-msg__avatar--ghost {
  background: transparent;
}

.mx-msg__main {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
  max-width: 82%;
}

.mx-msg--center .mx-msg__main {
  align-items: center;
  max-width: 88%;
}

.mx-msg__meta {
  display: flex;
  align-items: baseline;
  gap: 8px;
  padding: 0 2px;
}

.mx-msg--right .mx-msg__meta {
  flex-direction: row-reverse;
}

.mx-msg__sender {
  overflow: hidden;
  color: var(--text-secondary);
  font-size: 0.74rem;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mx-msg__time {
  flex: 0 0 auto;
  color: var(--text-tertiary);
  font-size: 0.66rem;
}

.mx-msg__bubble {
  padding: 9px 12px;
  border: 1px solid var(--border-subtle);
  border-radius: 14px;
  background: var(--surface-panel);
  color: var(--text-primary);
  font-size: 0.9rem;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.mx-msg--right .mx-msg__bubble {
  border-color: transparent;
  /* 自己的消息用「选中色」底 + 正文色字：深/浅两套主题下都是同一个变量、对比度都够。
   * 刻意不用 `--bubble-*`（那是 PC 的 legacy-aliases.css，手机端没有 import 那份文件），
   * 也不用 `--text-on-accent`（浅色主题下是近白色，压在浅底上会看不见）。 */
  background: var(--interactive-selected);
  color: var(--text-primary);
}

.mx-msg--center .mx-msg__bubble {
  border-style: dashed;
  background: transparent;
  color: var(--text-tertiary);
  font-size: 0.8rem;
}

/* 气泡里的 Markdown 由共享组件渲染，它自带 PC 的排版尺度；这里只把首末行距压平，
 * 免得小屏上气泡被上下留白撑高。 */
.mx-msg__bubble :deep(p:first-child) {
  margin-top: 0;
}

.mx-msg__bubble :deep(p:last-child) {
  margin-bottom: 0;
}

.mx-msg__time--center {
  padding: 0;
}
</style>
