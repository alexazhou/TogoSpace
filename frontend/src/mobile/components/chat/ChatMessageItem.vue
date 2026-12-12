<script setup lang="ts">
import { computed } from 'vue';
import MarkdownContent from '../../../components/ui/MarkdownContent.vue';
import ChatImageGrid from '../../../components/chat/ChatImageGrid.vue';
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
  /**
   * #528：当前团队 ID，图片附件按 `(teamId, resourceId)` 拉内容。
   * 缺省 `null` 时不发请求、只显示占位（团队未就绪 / 单元测试不关心图片）。
   */
  teamId?: number | null;
  /**
   * #535：该条消息发送者的**头像稳定名**（内部名 `agent.name`），由列表层按成员表解析后传入。
   *
   * 头像默认按名字哈希取图（`avatar.ts`），PC 传内部名、手机端原先传 `sender_display_name`
   * （展示名）⇒ 内部名 ≠ 展示名的成员两端头像不同。这里优先用稳定名，取不到（未传）时才
   * 退回展示名——**不要**在这里拿展示名当主口径。
   */
  avatarName?: string;
}>(), {
  showSender: true,
  showAvatar: true,
  teamId: null,
  avatarName: '',
});

const emit = defineEmits<{
  'open-agent': [agentId: number];
  /** #528：点缩略图 → 交给消息流打开全屏预览（`index` 是已就绪图里的下标）。 */
  'open-image': [index: number, images: Array<{ url: string; filename: string }>];
}>();

/**
 * #528：图片附件（历史与实时两条路径都经 `normalizeMessage` 归一化 ⇒ 恒为数组）。
 * 空正文的纯图片消息也要照常出图，所以这里不看 `content`。
 */
const attachments = computed(() => props.message.attachments ?? []);

const side = computed(() => bubbleSide(props.message.sender_id));
const senderName = computed(() => props.message.sender_display_name || '—');
const timeText = computed(() => formatTime(props.message.time));
/** #535：头像优先用「内部名」（与 PC 同口径），拿不到才退回展示名。 */
const avatarUrl = computed(() => getAgentAvatarUrl(props.avatarName || senderName.value));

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

function handleOpenImages(index: number, images: Array<{ url: string; filename: string }>): void {
  emit('open-image', index, images);
}
</script>

<template>
  <article class="mx-msg" :class="`mx-msg--${side}`" :data-sender-id="message.sender_id" :data-db-id="message.db_id ?? ''">
    <!-- 头像与名字同行、压在气泡**上方**（与 PC 消息流行结构一致）：靠左是 Agent，靠右是 Operator。
         连续发言合并时整行（含头像）不重复出现。 -->
    <div v-if="side !== 'center' && showSender" class="mx-msg__meta">
      <button
        v-if="canOpenAgent"
        type="button"
        class="mx-msg__avatar-btn"
        :aria-label="senderName"
        @click="openAgent"
      >
        <img
          class="mx-msg__avatar"
          :src="avatarUrl"
          :alt="senderName"
          width="44"
          height="44"
          loading="lazy"
        />
      </button>
      <img
        v-else-if="showAvatar"
        class="mx-msg__avatar"
        :src="avatarUrl"
        :alt="senderName"
        width="44"
        height="44"
        loading="lazy"
      />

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

    <!-- #528：图片附件在气泡内、正文之上（纯图片消息正文为空，不渲染空段落）。 -->
    <div
      v-if="attachments.length || message.content"
      class="mx-msg__bubble"
      :class="{ 'mx-msg__bubble--images': attachments.length > 0 }"
    >
      <ChatImageGrid
        v-if="attachments.length"
        class="mx-msg__images"
        :attachments="attachments"
        :team-id="teamId"
        @open="handleOpenImages"
      />
      <MarkdownContent v-if="message.content" :content="message.content" />
    </div>

    <time v-if="side === 'center'" class="mx-msg__time mx-msg__time--center" :datetime="message.time">
      {{ timeText }}
    </time>
  </article>
</template>

<style scoped>
.mx-msg {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
  margin-bottom: 12px;
}

.mx-msg--right {
  align-items: flex-end;
}

.mx-msg--center {
  align-items: center;
}

/* 发送者行（名字/时间/头像）与气泡分列上下——头像压在这条消息的**上方**，
   而不是原先贴着气泡底边的侧栏。 */
.mx-msg__meta {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 0 2px;
}

/* 靠右（Operator）时整行反向：时间在左、名字居中、头像贴最右（与 PC 同序）。 */
.mx-msg--right .mx-msg__meta {
  flex-direction: row-reverse;
}

/* 头像图本身就是「底色 + 半身像」的方形图，直接裁圆铺满即可。
   之前加了 `padding: 4px 2px 0` + 底色 + `contain`，方块图缩小后在圆里露出一圈灰边。 */
.mx-msg__avatar {
  flex: 0 0 auto;
  display: block;
  width: 44px;
  height: 44px;
  border-radius: 50%;
  object-fit: cover;
}

/* 头像按钮（#514 入口）：只承担「点开 Agent 卡片」，所以把按钮外观完全抹平，
 * 视觉上仍是那个 28px 圆头像；不可点的 Operator 头像直接渲染 `<img>`，不包按钮。 */
.mx-msg__avatar-btn {
  flex: 0 0 auto;
  display: block;
  width: 44px;
  height: 44px;
  padding: 0;
  border: 0;
  border-radius: 50%;
  background: transparent;
  line-height: 0;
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
  max-width: 82%;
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
  max-width: 88%;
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

/* #528：带图片的气泡把内边距收到 6px（纯图片时不留一圈文字内边距），
 * 网格宽度跟随气泡而不是写死 320px —— 小屏气泡只有 ~82vw。 */
.mx-msg__bubble--images {
  padding: 6px;
}

.mx-msg__images {
  margin-bottom: 6px;
}

.mx-msg__images :deep(.chat-image-grid) {
  max-width: 100%;
}

.mx-msg__bubble--images :deep(.chat-image-grid.is-single .chat-image-grid__image) {
  max-width: 100%;
  max-height: 260px;
}

.mx-msg__time--center {
  padding: 0;
}
</style>
