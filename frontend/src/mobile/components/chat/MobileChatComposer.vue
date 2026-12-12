<script setup lang="ts">
import { computed, nextTick, ref, useTemplateRef } from 'vue';
import { useI18n } from 'vue-i18n';
import ChatImagePreviewStrip from '../../../components/chat/ChatImagePreviewStrip.vue';
import type { PendingImageItem } from '../../../composables/useChatImageAttachments';
import { pickClipboardImages } from '../../../utils/imageInput';

/**
 * 手机端输入区（#501 / #528 T6）。
 *
 * 目标形态是「原生 App 的输入条」而不是网页表单：
 * - 单行起步、随内容长高，最多 5 行后内部滚动（长消息不把整页撑走）；
 * - 输入法回车 = 发送（`enterkeyhint="send"`），Shift + 回车换行；
 * - 发送中禁用按钮，避免连点发出重复消息；**发送失败不清空草稿**——草稿还在，
 *   再按一次发送就是重试，不需要额外的「重试」按钮和文案。
 *
 * 图片（#528 T6，设计 §3.2）：本组件只做**输入与展示**，状态机在父组件持有的
 * `useChatImageAttachments` 里（与 PC `ChatComposer` 同一形态：父传 `attachments`，
 * 子抛 `addImages/removeImage/retryImage`）。这样两端只有一份上传/校验/缓存逻辑。
 * 预览条落在 `.mx-composer__row` **上方**且限高、横向滚动，虚拟键盘弹出时不会把
 * 输入行挤出可视区。
 */
const draft = defineModel<string>({ required: true });

const props = withDefaults(defineProps<{
  sending?: boolean;
  sendError?: string;
  /** 房间不可发言时的说明（例如观察模式 / 团队停用），给出则不渲染输入框。 */
  notice?: string;
  /** 可被 @ 提及的成员列表 */
  mentionCandidates?: { id: number; name: string; avatarUrl: string }[];
  placeholder?: string;
  sendLabel?: string;
  /** #528：待发送图片（状态由父组件的 `useChatImageAttachments` 持有，本组件只渲染）。 */
  attachments?: PendingImageItem[];
  /**
   * #528：可发送性由父组件算（`useChatImageAttachments().canSend(draft)`）。
   *
   * 必须是**三元**：`undefined` 表示父组件没接管（退化为「草稿非空」的存量行为）。
   * Boolean prop 缺席时 Vue 会转成 `false`，所以 withDefaults 里显式写 `undefined`。
   */
  canSend?: boolean;
  /** #528：图片被拒/上传失败的提示（父组件算好文案）。 */
  imageNotice?: string;
  /**
   * #533：输入区形态。
   * - `wechat`（对话页）：通栏浅灰底 + 白色圆角输入框（次要图标在框内右侧）+ 右端胶囊主键；
   * - `plain`（默认，存量）：左侧一排图标 + 右端「发送」文字按钮。
   *
   * 为什么做成形态而不是直接改：本组件被**督导区** `MobileAgentActivityPanel` 复用，
   * #533 的范围只要对话页，督导区必须保持原样（同一个组件、两种形态，各自不变）。
   */
  chrome?: 'plain' | 'wechat';
}>(), {
  sending: false,
  sendError: '',
  notice: '',
  mentionCandidates: () => [],
  placeholder: '',
  sendLabel: '',
  attachments: () => [],
  canSend: undefined,
  imageNotice: undefined,
  chrome: 'plain',
});

const emit = defineEmits<{
  submit: [];
  addImages: [files: File[]];
  removeImage: [localId: string];
  retryImage: [localId: string];
}>();

const { t } = useI18n();
const textareaRef = useTemplateRef<HTMLTextAreaElement>('textareaRef');
const MAX_LINES = 5;
const mentionOpen = ref(false);

/** #533：对话页的微信形态；督导区不传 `chrome`，走存量形态。 */
const isWechat = computed(() => props.chrome === 'wechat');

function insertMention(name: string): void {
  const prefix = draft.value && !/\s$/.test(draft.value) ? `${draft.value} ` : draft.value;
  draft.value = `${prefix}@${name} `;
  mentionOpen.value = false;
  void syncHeight();
  textareaRef.value?.focus();
}

const canSend = computed(() => {
  if (props.sending) {
    return false;
  }
  // 父组件接管时以它为准（有图无字也可发）；没接管则保持存量口径：草稿非空。
  if (props.canSend !== undefined) {
    return props.canSend;
  }
  return draft.value.trim().length > 0;
});

const imageInputRef = useTemplateRef<HTMLInputElement>('imageInputRef');

/**
 * 调起系统相册/拍照。
 *
 * `accept="image/*"` 而不是具体白名单：iOS/Android 的相册选择器按 MIME 前缀过滤，
 * 写死 `image/png,image/jpeg,...` 在部分 WebView 上会退化成「文件」选择器（不能拍照）。
 * 真正的白名单校验在共享层 `classifyImageFiles`，拦在选完之后。
 * 不用 `capture`：加了会直接开相机，用户就选不了相册了。
 */
function openImagePicker(): void {
  if (props.sending) {
    return;
  }
  imageInputRef.value?.click();
}

function onPickerChange(event: Event): void {
  const input = event.target as HTMLInputElement | null;
  const files = input?.files ? Array.from(input.files) : [];
  // 清空 value：同一张图连选两次也要能再次触发 change（浏览器不会对相同值派发事件）。
  if (input) {
    input.value = '';
  }
  if (files.length > 0) {
    emit('addImages', files);
  }
}

/** 粘贴图片（部分手机浏览器支持剪贴板图片，例如从相册复制后粘贴）。 */
function handlePaste(event: ClipboardEvent): void {
  const files = pickClipboardImages(event.clipboardData);
  if (files.length === 0) {
    return;
  }
  // 有图片时阻止默认：否则部分 WebView 会把图片当文件/富文本插进 textarea。
  event.preventDefault();
  emit('addImages', files);
}

/** 按内容重算高度：先归零再取 scrollHeight，才能短回去。上限之外的溢出交给 textarea 自己滚。 */
async function syncHeight(): Promise<void> {
  await nextTick();
  const element = textareaRef.value;
  if (!element) {
    return;
  }
  element.style.height = 'auto';
  const lineHeight = 20;
  const max = lineHeight * MAX_LINES + 18;
  element.style.height = `${Math.min(element.scrollHeight, max)}px`;
}

function submit(): void {
  if (!canSend.value) {
    return;
  }
  emit('submit');
  void syncHeight();
}

function onKeydown(event: KeyboardEvent): void {
  if (event.key !== 'Enter' || event.shiftKey) {
    return;
  }
  // 中文输入法组词中的回车是「选词」，不能当发送。
  if (event.isComposing) {
    return;
  }
  event.preventDefault();
  submit();
}

function onInput(): void {
  void syncHeight();
}

defineExpose({ focus: () => textareaRef.value?.focus() });
</script>

<template>
  <footer class="mx-composer" :class="{ 'mx-composer--wechat': isWechat }">
    <p v-if="notice" class="mx-composer__notice">{{ notice }}</p>

    <template v-else>
      <p v-if="sendError" class="mx-composer__error">{{ sendError }}</p>

      <!-- 图片提示（被拒 / 上传失败）：与 sendError 同位置、同一行高，不额外占高度 -->
      <p v-if="props.imageNotice" class="mx-composer__image-notice">{{ props.imageNotice }}</p>

      <!-- 待发送图片：在输入行**上方**，限高且横向滚动 —— 虚拟键盘弹出时页面高度被
           --mx-vv-height 收紧，纵向堆叠的缩略图会把输入行顶出可视区。 -->
      <ChatImagePreviewStrip
        class="mx-composer__images"
        :items="props.attachments"
        @remove="emit('removeImage', $event)"
        @retry="emit('retryImage', $event)"
      />

      <!-- 隐藏的图片选择器：两种形态共用一份（微信态在通栏左端，存量态在输入行左侧）。 -->
      <input
        ref="imageInputRef"
        class="mx-composer__image-input"
        type="file"
        accept="image/*"
        multiple
        hidden
        @change="onPickerChange"
      />

      <div v-if="mentionOpen && mentionCandidates.length" class="mx-composer__mentions">
        <button
          v-for="member in mentionCandidates"
          :key="member.id"
          type="button"
          class="mx-composer__mention-chip"
          @click="insertMention(member.name)"
        >
          <img class="mx-composer__mention-avatar" :src="member.avatarUrl" :alt="member.name" width="20" height="20" />
          <span>{{ member.name }}</span>
        </button>
      </div>

      <!-- ── 微信形态（#533，对话页）─────────────────────────────────────────
           通栏浅灰底 → 左端圆形功能键（选图）→ 中间白色圆角输入框（框内右侧放 @）
           → 右端主操作键（有草稿时可点的「发送」）。
           只放真实存在的功能：没有语音/加号，就不画语音/加号。 -->
      <div v-if="isWechat" class="mx-composer__bar">
        <button
          type="button"
          class="mx-composer__image mx-composer__image--round"
          :disabled="sending"
          :aria-label="t('chat.imagePick')"
          :title="t('chat.imagePick')"
          @click="openImagePicker"
        >
          <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true">
            <rect x="3" y="4.5" width="18" height="15" rx="3" fill="none" stroke="currentColor" stroke-width="1.6" />
            <circle cx="8.5" cy="9.5" r="1.6" fill="none" stroke="currentColor" stroke-width="1.6" />
            <path d="M4.5 17l4.7-4.6 3.2 3.1 2.6-2.5 4.5 4" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" />
          </svg>
        </button>

        <div class="mx-composer__field">
          <textarea
            ref="textareaRef"
            v-model="draft"
            class="mx-composer__input"
            rows="1"
            enterkeyhint="send"
            autocapitalize="sentences"
            :placeholder="placeholder || t('chat.inputPlaceholder')"
            :disabled="sending"
            @input="onInput"
            @keydown="onKeydown"
            @paste="handlePaste"
          />
          <button
            v-if="mentionCandidates.length"
            type="button"
            class="mx-composer__at mx-composer__at--inline"
            :class="{ 'is-active': mentionOpen }"
            aria-label="@"
            @click="mentionOpen = !mentionOpen"
          >
            @
          </button>
        </div>

        <button
          type="button"
          class="mx-composer__send mx-composer__send--pill"
          :disabled="!canSend"
          :aria-label="sendLabel || t('chat.send')"
          @click="submit"
        >
          {{ sending ? t('common.saving') : (sendLabel || t('chat.send')) }}
        </button>
      </div>

      <!-- ── 存量形态（默认；督导区 `MobileAgentActivityPanel` 复用，本次不动）── -->
      <div v-else class="mx-composer__row">
        <!-- 图片按钮：`accept="image/*"` 让系统弹出「相册 / 拍照」选择器（设计 §3.2） -->
        <button
          type="button"
          class="mx-composer__image"
          :disabled="sending"
          :aria-label="t('chat.imagePick')"
          :title="t('chat.imagePick')"
          @click="openImagePicker"
        >
          <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true">
            <rect x="3" y="4.5" width="18" height="15" rx="3" fill="none" stroke="currentColor" stroke-width="1.6" />
            <circle cx="8.5" cy="9.5" r="1.6" fill="none" stroke="currentColor" stroke-width="1.6" />
            <path d="M4.5 17l4.7-4.6 3.2 3.1 2.6-2.5 4.5 4" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" />
          </svg>
        </button>
        <button
          v-if="mentionCandidates.length"
          type="button"
          class="mx-composer__at"
          :class="{ 'is-active': mentionOpen }"
          aria-label="@"
          @click="mentionOpen = !mentionOpen"
        >
          @
        </button>
        <textarea
          ref="textareaRef"
          v-model="draft"
          class="mx-composer__input"
          rows="1"
          enterkeyhint="send"
          autocapitalize="sentences"
          :placeholder="placeholder || t('chat.inputPlaceholder')"
          :disabled="sending"
          @input="onInput"
          @keydown="onKeydown"
          @paste="handlePaste"
        />
        <button
          type="button"
          class="mx-composer__send"
          :disabled="!canSend"
          :aria-label="sendLabel || t('chat.send')"
          @click="submit"
        >
          {{ sending ? t('common.saving') : (sendLabel || t('chat.send')) }}
        </button>
      </div>
    </template>
  </footer>
</template>

<style scoped>
.mx-composer {
  flex: 0 0 auto;
  padding: 8px 12px calc(8px + var(--mx-safe-bottom));
  border-top: 1px solid var(--border-subtle);
  background: var(--surface-panel);
}

.mx-composer__row {
  display: flex;
  align-items: flex-end;
  gap: 8px;
}

/* 图片按钮（#528 T6）：视觉 36×36，命中区用伪元素撑到 44×44 ——
 * 与 #523 既定的「小按钮不放大视觉尺寸、只扩命中区」同一口径（见 mobile/__tests__/higTouchTargets.test.ts）。 */
.mx-composer__image {
  position: relative;
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 36px;
  height: 36px;
  margin-bottom: 1px;
  padding: 0;
  border: 1px solid var(--border-subtle);
  border-radius: 12px;
  background: var(--surface-panel-muted);
  color: var(--text-secondary);
  -webkit-tap-highlight-color: transparent;
}

.mx-composer__image::after {
  content: '';
  position: absolute;
  top: 50%;
  left: 50%;
  width: 44px;
  height: 44px;
  transform: translate(-50%, -50%);
}

.mx-composer__image:disabled {
  opacity: 0.45;
}

/* 待发送预览条：单行横向滚动 + 限高。
 * 键盘弹起时页面高度 = --mx-vv-height（见 MobileChatPage），若预览条换行堆叠，
 * 输入行会被顶出可视区；横向滚动恒定只占一行（56px + 内边距）。 */
.mx-composer__images :deep(.chat-image-strip) {
  flex-wrap: nowrap;
  overflow-x: auto;
  overflow-y: hidden;
  max-height: 76px;
  margin-bottom: 6px;
  padding: 0;
  scrollbar-width: none;
}

.mx-composer__images :deep(.chat-image-strip)::-webkit-scrollbar {
  display: none;
}

.mx-composer__image-notice {
  margin: 0 0 6px;
  color: var(--text-tertiary);
  font-size: 0.74rem;
}

.mx-composer__at {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 36px;
  height: 36px;
  border: 1px solid var(--border-subtle);
  border-radius: 12px;
  background: var(--surface-panel-muted);
  color: var(--text-secondary);
  font-size: 1rem;
  font-weight: 600;
  cursor: pointer;
}

.mx-composer__at.is-active {
  border-color: var(--interactive-focus-border);
  background: var(--interactive-selected);
  color: var(--text-primary);
}

.mx-composer__mentions {
  display: flex;
  flex-wrap: nowrap;
  gap: 6px;
  margin-bottom: 8px;
  overflow-x: auto;
  scrollbar-width: none;
}

.mx-composer__mentions::-webkit-scrollbar {
  display: none;
}

.mx-composer__mention-chip {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 10px 5px 6px;
  border: 1px solid var(--border-subtle);
  border-radius: 999px;
  background: var(--surface-panel-muted);
  color: var(--text-primary);
  font-size: 0.78rem;
  cursor: pointer;
}

.mx-composer__mention-avatar {
  width: 20px;
  height: 20px;
  border-radius: 999px;
  object-fit: cover;
}

.mx-composer__input {
  flex: 1 1 auto;
  min-height: 38px;
  max-height: 118px;
  padding: 9px 12px;
  border: 1px solid var(--border-default);
  border-radius: 12px;
  background: var(--surface-input, var(--surface-panel-muted));
  color: var(--text-primary);
  font-family: inherit;
  /* 1rem = 16px：iOS Safari 在输入框字号 < 16px 时聚焦会整页放大（与基类 .mx-input 同一口径） */
  font-size: 1rem;
  line-height: 20px;
  resize: none;
}

.mx-composer__input:focus {
  border-color: var(--interactive-focus-border, var(--border-strong));
  outline: none;
}

.mx-composer__send {
  flex: 0 0 auto;
  min-width: 62px;
  height: 38px;
  border: 0;
  border-radius: 12px;
  /* 与「自己发的消息」同一底色（`--interactive-selected`）+ 正文色字：
   * 深浅主题都能看清。不用 `--text-on-accent`（浅色主题下近白，压浅底上等于隐形）。 */
  background: var(--interactive-selected);
  color: var(--text-primary);
  font-size: 0.86rem;
  font-weight: 600;
  -webkit-tap-highlight-color: transparent;
}

.mx-composer__send:disabled {
  opacity: 0.45;
}

.mx-composer__error {
  margin: 0 0 6px;
  color: var(--state-danger);
  font-size: 0.76rem;
}

.mx-composer__notice {
  margin: 0;
  padding: 6px 2px;
  color: var(--text-tertiary);
  font-size: 0.8rem;
}

/* ── 微信形态（#533，`chrome="wechat"`，只有对话页用；督导区走默认形态）───────────
 * 对照图（资源 24 收起 / 26 展开）实测取色：通栏底 rgb(246,246,246)、两态一致；
 * 输入框内部纯白 rgb(255,255,255)；收起态通栏一直铺到屏幕底（home indicator 那条压在
 * 浅灰底上，不是白块）。
 * 用 token 不硬编码灰/绿：浅色主题 `--surface-page` = #f2f2f2 正好对上，深色主题自动跟随；
 * 主键用本仓「自己发的消息」同一底色（`--interactive-selected`），深浅主题都看得清。
 */
.mx-composer--wechat {
  /* 底部安全区可由页面在「键盘已展开」时压成 0：
   * iOS PWA standalone 下键盘弹出后仍报 env(safe-area-inset-bottom)=34px，
   * 但 home indicator 已被键盘盖住，再垫一段安全区就是白撑 34pt 的空隙
   * （Safari 浏览器模式该值为 0，所以只有 PWA 看得出）。页面在键盘展开时把
   * `--mx-composer-inset-bottom` 置 0px、收起时移除，这里保留 `--mx-safe-bottom`
   * 作为兜底 —— 未设置该变量时行为与原来完全一致。 */
  padding: 6px 10px calc(6px + var(--mx-composer-inset-bottom, var(--mx-safe-bottom)));
  border-top: 0;
  background: var(--surface-page);
}

.mx-composer--wechat .mx-composer__bar {
  display: flex;
  align-items: flex-end;
  gap: 8px;
}

/* 左端圆形功能键：只有描边的圆圈（图 24 的语音键那一圈），承载的真实功能是「选图」。
 * 命中区仍靠 `.mx-composer__image::after` 撑到 44×44（#523 口径，规则在上面共用）。 */
.mx-composer--wechat .mx-composer__image--round {
  width: 34px;
  height: 34px;
  margin: 0;
  border: 1.5px solid var(--text-tertiary);
  border-radius: 999px;
  background: transparent;
  color: var(--text-secondary);
}

/* 中间白色圆角输入框：外层就是那个「白框」，textarea 只负责文字。
 * `align-items: flex-end` 让框内 @ 与多行文字都贴底，长高时整框一起长。 */
.mx-composer--wechat .mx-composer__field {
  /* 手机端入口（mobile/main.ts）**没有** PC `style.css` 里的 `* { box-sizing: border-box }`，
   * 所以这里必须自己声明：否则下面 textarea 的 `min-height` 算的是**内容盒**，
   * 再加 8+8 的纵向内边距，一行空输入框会变成 52px 高（看着像两行）。 */
  box-sizing: border-box;
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  align-items: flex-end;
  gap: 2px;
  padding: 0 4px 0 12px;
  border-radius: 18px;
  background: var(--surface-panel);
}

/* 框内 textarea：去掉自己的边框/底色；一行高度 = 行高 20 + 上下内边距 8+8 = **36px**
 * （`box-sizing: border-box` 让 `min-height` 直接就是控件总高；不声明时按内容盒算，会多出 16px）。
 * 与 `syncHeight()` 的 `lineHeight * MAX_LINES + 18` 同一口径：5 行以上才在框内滚动。 */
.mx-composer--wechat .mx-composer__input {
  box-sizing: border-box;
  border: 0;
  border-radius: 0;
  background: transparent;
  padding: 8px 0;
  min-height: 36px;
}

.mx-composer--wechat .mx-composer__input:focus {
  border-color: transparent;
  outline: none;
}

/* 框内右侧次要图标（@）：无边框、贴底；只有真的能 @ 时才渲染。 */
.mx-composer--wechat .mx-composer__at--inline {
  width: 30px;
  height: 30px;
  margin-bottom: 3px;
  border: 0;
  border-radius: 999px;
  background: transparent;
  color: var(--text-tertiary);
}

.mx-composer--wechat .mx-composer__at--inline.is-active {
  color: var(--text-primary);
}

/* 右端主操作键：胶囊「发送」。
 *
 * 与左端圆形选图键**同一套视觉语言**：都是 34px 高、1.5px 描边。空草稿时是**空心描边**
 * （和左边那个圆一模一样的一圈线，不再是一块实心浅蓝压在空的输入框旁边）；
 * 有草稿时才填充「自己发的消息」那个底色，表示可用。
 * 用 `--interactive-selected` 而不用 `--text-on-accent`：浅色主题下后者近白，压浅底等于隐形。 */
.mx-composer--wechat .mx-composer__send--pill {
  min-width: 56px;
  height: 34px;
  margin: 0;
  border: 1.5px solid var(--text-tertiary);
  border-radius: 999px;
  background: transparent;
  color: var(--text-secondary);
  font-size: 0.84rem;
}

.mx-composer--wechat .mx-composer__send--pill:not(:disabled) {
  border-color: transparent;
  background: var(--interactive-selected);
  color: var(--text-primary);
}
</style>
