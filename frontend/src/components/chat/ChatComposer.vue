<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, type StyleValue } from 'vue';
import { useI18n } from 'vue-i18n';
import { isDropInsideRect } from '../../utils/dropHitTest';
import { buildDropText, insertDroppedText } from '../../utils/dropText';
import { isTauri } from '../../utils/platform';
import type { PendingImageItem } from '../../composables/useChatImageAttachments';
import { isImagePath, pickClipboardImages, pickImageFiles } from '../../utils/imageInput';
import ChatImagePreviewStrip from './ChatImagePreviewStrip.vue';

/**
 * 聊天输入区（含可拖拽分隔条）：从 `ChatPanel.vue` 抽出（P4）。
 *
 * 高度计算与拖拽逻辑仍在 `useChatComposerResize`（父组件调用后把 `composerStyle` 与
 * `dragging` 传下来），本组件只负责结构与交互事件，保持模板层级与 class 名不变。
 *
 * 拖入文件（#339）：两端都走我们自己的实现，不依赖内核默认行为——
 * - 浏览器：`drop` 事件里取 `DataTransfer.files[i].name`（**只有文件名，拿不到绝对路径，
 *   这是浏览器安全限制**），`preventDefault()` 阻止默认行为（否则整页会跳去打开文件）；
 * - 桌面（Tauri）：Tauri 默认 `dragDropEnabled: true` 会拦下 webview 的原生 drop
 *   （`tauri-runtime-wry` 的 drag_drop handler 恒返回 `true` ⇒ wry 不再回调 OS 默认行为），
 *   因此改为订阅 `getCurrentWebview().onDragDropEvent`，从 `payload.paths` 取**绝对路径**。
 *   同期监听 DOM `drop` 只为兜底 `preventDefault`，不做插入，避免双插。
 *
 * 落点判定（#340）：`onDragDropEvent` 是 webview 级事件，不带「命中哪个 DOM」，所以必须自己判——
 * 用 `payload.position`（物理像素）与输入框 `getBoundingClientRect()`（CSS 像素）按
 * `devicePixelRatio` 换算后比较，**未命中就什么都不做**；position / rect / DPR 任一不可用一律
 * 视为未命中（fail-closed：宁可漏插，不可乱插）。浏览器侧 DOM `drop` 天然只在本输入框上触发。
 */
const { t } = useI18n();

const props = withDefaults(defineProps<{
  draft: string;
  dragging: boolean;
  composerStyle: StyleValue;
  notice: string;
  /** #527：待发送图片（状态由 `useChatImageAttachments` 持有，本组件只渲染）。 */
  attachments?: PendingImageItem[];
  /** #527：是否允许发送（有文字或有图片、且不在上传中）。缺省退化为「有文字才可发」。 */
  canSend?: boolean;
  /** #527：图片相关的即时提示（被拒原因 / 桌面端拖拽不支持等），空串不显示。 */
  imageNotice?: string;
}>(), {
  // 三元显式给 `undefined`：Boolean 类型 prop 缺席时 Vue 会自动转成 `false`，
  // 那样「未传 ⇒ 退化为有文字才可发」这条存量行为就永远走不到了。
  attachments: undefined,
  canSend: undefined,
  imageNotice: undefined,
});

const emit = defineEmits<{
  updateDraft: [value: string];
  submit: [];
  resizeStart: [event: PointerEvent];
  composingChange: [value: boolean];
  /** #527：粘贴 / 选图 / 拖拽得到的图片文件（校验与去重由共享 composable 负责）。 */
  addImages: [files: File[]];
  removeImage: [localId: string];
  retryImage: [localId: string];
  /** #527：桌面端拖入图片时拿不到文件内容（只能拿到路径），提示改用粘贴/选图。 */
  imageDropUnsupported: [];
}>();

const textareaRef = ref<HTMLTextAreaElement | null>(null);
let stopDragDropListener: (() => void) | null = null;

/**
 * 桌面端拖放落点是否命中输入框（物理像素 ÷ DPR 后与 CSS 像素矩形比较，fail-closed）。
 *
 * 命中区域取 **textarea 本身**，不取 `.composer-editor` 整块：浏览器端 DOM `drop` 只挂在
 * textarea 上，若桌面端把底部提示/发送行也算命中，就又造出一个「拖到底部行：桌面插、浏览器不插」
 * 的不一致。要放宽必须两端一起放宽（属扩需求），不要单边改这一行。
 */
function isDropInsideComposer(position: { x: number; y: number } | null | undefined): boolean {
  const textarea = textareaRef.value;
  if (!textarea) {
    return false;
  }
  return isDropInsideRect(position, textarea.getBoundingClientRect(), window.devicePixelRatio);
}

/** 在聊天框光标处插入拖入项；桌面端传绝对路径，浏览器端传文件名。 */
function insertDroppedItems(items: readonly string[]): void {
  const element = textareaRef.value;
  const block = buildDropText(items);
  if (!element || block.length === 0) {
    return;
  }

  const { value, caret } = insertDroppedText(
    element.value,
    element.selectionStart ?? element.value.length,
    element.selectionEnd ?? element.value.length,
    block,
    // 双插保护（#339 R1）：桌面端若 webview 原生也已插入同一路径，这里不再重复插入。
    { skipIfAlreadyBeforeCaret: true },
  );
  if (value === element.value) {
    return;
  }
  emit('updateDraft', value);
  void nextTick(() => {
    element.focus();
    element.setSelectionRange(caret, caret);
  });
}

/**
 * #527：粘贴图片。**只在剪贴板没有纯文本时** `preventDefault`——
 * 设计要求「文本 + 图片同时存在时，文本照常插入光标处、图片进预览条」，
 * 所以有文本时放行默认粘贴，只旁路取走图片文件。
 */
function handlePaste(event: ClipboardEvent): void {
  const clipboard = event.clipboardData;
  if (!clipboard) {
    return;
  }
  const files = pickClipboardImages(clipboard);
  if (files.length === 0) {
    return;
  }

  emit('addImages', files);
  const hasPlainText = (clipboard.getData('text/plain') ?? '').length > 0;
  if (!hasPlainText) {
    // 纯图片粘贴：不让 textarea 产生多余换行/占位。
    event.preventDefault();
  }
}

const fileInputRef = ref<HTMLInputElement | null>(null);

function openImagePicker(): void {
  fileInputRef.value?.click();
}

function handleFileInputChange(event: Event): void {
  const input = event.target as HTMLInputElement;
  const files = Array.from(input.files ?? []);
  if (files.length > 0) {
    emit('addImages', files);
  }
  // 允许连续选同一张图（不清空 value 时第二次 change 不触发）。
  input.value = '';
}

function handleDrop(event: DragEvent): void {
  if (!dragCarriesFiles(event)) {
    return;
  }
  event.preventDefault();
  dropActive.value = false;

  if (isTauri()) {
    // 桌面端插入交给 onDragDropEvent（DOM 层拿不到真实文件路径），这里只阻止默认行为。
    // 保留这个早退而不是「两条通道都插」：`dragDropEnabled = true`（默认）时 wry 的 drag_drop
    // handler 会吞掉 drop、DOM `drop` 根本不派发；`= false` 时 handler 不安装、事件通道也不发
    // 事件——两条通道按源码是互斥的（我们**没有**真机拖拽能力实测这一点），所以早退不会漏插。
    // 若将来要把 `dragDropEnabled` 设成 false，必须同时删掉这段早退并各自补真机验证。
    return;
  }

  const dropped = Array.from(event.dataTransfer?.files ?? []);
  const images = pickImageFiles(dropped);
  if (images.length > 0) {
    // #527：图片进待发列表，**不再**把文件名当文本插进草稿（那会污染用户正文）。
    emit('addImages', images);
  }
  const rest = dropped.filter((file) => !images.includes(file));
  if (rest.length > 0) {
    insertDroppedItems(rest.map((file) => file.name));
  }
}

function dragCarriesFiles(event: DragEvent): boolean {
  return Array.from(event.dataTransfer?.types ?? []).includes('Files');
}

/** 拖拽悬停高亮（产品 §3.1.3「展示清晰的投放高亮提示」）。 */
const dropActive = ref(false);

function handleDragOver(event: DragEvent): void {
  // 不让浏览器接管拖放，否则 drop 不会触发、松手还会跳去打开文件。
  if (dragCarriesFiles(event)) {
    event.preventDefault();
    dropActive.value = true;
  }
}

function handleDragLeave(): void {
  dropActive.value = false;
}


onMounted(async () => {
  if (!isTauri()) {
    return;
  }
  try {
    const { getCurrentWebview } = await import('@tauri-apps/api/webview');
    // 依赖：`tauri.conf.json` 的 window `dragDropEnabled` 必须保持默认 true。
    // 显式设成 false 后 Tauri 不再安装 drag_drop handler、事件通道不再发事件，
    // 而 DOM `drop` 在 Tauri 形态下又被 `handleDrop` 早退挡掉 ⇒ 拖入会**静默失效**。
    stopDragDropListener = await getCurrentWebview().onDragDropEvent((event) => {
      if (event.payload.type !== 'drop') {
        return;
      }
      // webview 级事件无落点信息，必须自己判：拖到侧边栏/设置页时不能插进聊天草稿。
      if (!isDropInsideComposer(event.payload.position)) {
        return;
      }
      // #527：桌面端只能拿到绝对路径，读不到文件内容 ⇒ 图片走不通这条通道。
      // 这里把图片路径**滤掉**（否则会把 `C:\\xxx\\a.png` 当文本插进草稿），
      // 并抛事件让上层提示「请用粘贴或选图按钮」。
      const imagePaths = event.payload.paths.filter((path) => isImagePath(path));
      const restPaths = event.payload.paths.filter((path) => !isImagePath(path));
      if (imagePaths.length > 0) {
        emit('imageDropUnsupported');
      }
      insertDroppedItems(restPaths);
    });
  } catch (error) {
    console.warn('onDragDropEvent failed:', error);
  }
});

onBeforeUnmount(() => {
  stopDragDropListener?.();
  stopDragDropListener = null;
});

function handleInput(event: Event): void {
  emit('updateDraft', (event.target as HTMLTextAreaElement).value);
}

const submitDisabled = computed(() => (
  props.canSend === undefined ? !props.draft.trim() : !props.canSend
));

function handleEnterKey(e: KeyboardEvent): void {
  // 输入法组合态下的回车用于选词，不能当发送；keyCode 229 是 Safari/旧 WebKit 的组合态标记。
  if (e.isComposing || e.keyCode === 229) {
    return;
  }
  e.preventDefault();
  emit('submit');
}
</script>

<template>
  <form
    v-if="!notice"
    class="composer active"
    :style="composerStyle"
    @submit.prevent="emit('submit')"
  >
    <button
      type="button"
      class="composer-drag-zone"
      :class="{ dragging }"
      aria-label="调整消息区和输入框高度"
      @pointerdown="emit('resizeStart', $event)"
    >
      <span class="composer-drag-zone__grip"></span>
    </button>
    <div
      class="composer-editor"
      :class="{ 'is-drop-active': dropActive }"
      @dragenter="handleDragOver"
      @dragleave="handleDragLeave"
    >
      <div v-if="dropActive" class="composer-drop-hint">{{ t('chat.imageDropHint') }}</div>
      <ChatImagePreviewStrip
        :items="props.attachments ?? []"
        @remove="emit('removeImage', $event)"
        @retry="emit('retryImage', $event)"
      />
      <textarea
        ref="textareaRef"
        :value="draft"
        :placeholder="t('chat.inputPlaceholder')"
        rows="2"
        @input="handleInput"
        @paste="handlePaste"
        @dragover="handleDragOver"
        @dragleave="handleDragLeave"
        @drop="handleDrop"
        @compositionstart="emit('composingChange', true)"
        @compositionend="emit('composingChange', false)"
        @keydown.enter.exact="handleEnterKey"
      ></textarea>
      <div class="composer-foot">
        <button
          type="button"
          class="composer-image-picker"
          :title="t('chat.imagePick')"
          :aria-label="t('chat.imagePick')"
          @click="openImagePicker"
        >
          {{ t('chat.imagePick') }}
        </button>
        <span>{{ t('chat.sendHint') }}</span>
        <span v-if="props.imageNotice" class="composer-image-notice">{{ props.imageNotice }}</span>
        <input
          ref="fileInputRef"
          class="composer-image-input"
          type="file"
          accept="image/png,image/jpeg,image/webp,image/gif"
          multiple
          hidden
          @change="handleFileInputChange"
        />
        <button type="submit" class="composer-submit" :disabled="submitDisabled">{{ t('chat.send') }}</button>
      </div>
    </div>
  </form>

  <div v-else class="composer-hint">{{ notice }}</div>
</template>

<style scoped>
.composer-drag-zone {
  display: flex;
  align-items: center;
  justify-content: center;
  flex: 0 0 auto;
  height: var(--composer-drag-zone-height, 8px);
  padding: 0;
  border: none;
  background: transparent;
  cursor: row-resize;
  touch-action: none;
}

.composer-drag-zone__grip {
  width: 100%;
  height: 1px;
  border-radius: 999px;
  background: color-mix(in srgb, var(--border-default) 72%, transparent);
  transition:
    background 0.18s ease,
    transform 0.18s ease;
}

.composer-drag-zone:hover .composer-drag-zone__grip,
.composer-drag-zone.dragging .composer-drag-zone__grip {
  background: color-mix(in srgb, var(--interactive-focus-border) 48%, var(--border-default) 52%);
}

.composer-drag-zone.dragging .composer-drag-zone__grip {
  transform: scaleY(1.4);
}

.composer {
  box-sizing: border-box;
  background: transparent;
  padding: 0;
  overflow: hidden;
  display: flex;
  flex-direction: column;
  min-height: 0;
}

.composer-editor {
  background: var(--surface-input);
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  min-height: 0;
  border: 1px solid color-mix(in srgb, var(--border-subtle) 78%, var(--border-default) 22%);
  border-radius: 8px;
  overflow: hidden;
  transition:
    border-color 160ms ease,
    box-shadow 160ms ease;
}

.composer-editor:focus-within {
  border-color: var(--input-focus-border);
  box-shadow: 0 0 0 2px var(--input-focus-ring);
}

.composer textarea {
  width: 100%;
  resize: none;
  flex: 1 1 auto;
  min-height: 40px;
  border: none;
  border-radius: 0;
  padding: 12px;
  color: var(--text-primary);
  background: transparent;
  outline: none;
  font-size: 0.8rem;
  line-height: 1.3;
  display: block;
}

.composer textarea::placeholder {
  color: var(--text-secondary);
}

.composer textarea:focus {
  box-shadow: none;
}

.composer textarea:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.composer-foot {
  position: relative;
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
  margin-top: 0;
  /* 右侧只给发送按钮留位（图片按钮已移到左下角） */
  padding: 10px 56px 10px 10px;
  font-size: 0.74rem;
  background: transparent;
}

/* 提示文字靠右（贴着发送按钮），图片按钮留在左下角 */
.composer-foot span:not(.composer-image-notice) {
  margin-left: auto;
}

.composer-foot span {
  display: block;
  color: var(--text-secondary);
  line-height: 1;
}

.composer-toggle {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin-top: 5px;
  font-size: 0.74rem;
  color: var(--text-secondary);
  cursor: pointer;
  user-select: none;
}

.composer-toggle input {
  display: none;
}

.composer-toggle.active {
  color: #f59e0b;
}

.composer-hint {
  background: transparent;
  border-top: 1px solid var(--border-subtle);
  color: var(--text-tertiary);
  text-align: center;
  padding: 3px 8px;
  font-size: 0.74rem;
}

.composer-submit {
  position: absolute;
  right: 9px;
  bottom: 9px;
  border: 0;
  border-radius: 6px;
  padding: 5px 10px;
  background: var(--interactive-selected);
  color: var(--text-primary);
  font-weight: 700;
  cursor: pointer;
  font-size: 0.74rem;
}

.composer-editor.is-drop-active {
  border-color: var(--input-focus-border);
  box-shadow: 0 0 0 2px var(--input-focus-ring);
}

.composer-drop-hint {
  padding: 6px 12px;
  font-size: 0.72rem;
  color: var(--text-secondary);
  border-bottom: 1px dashed var(--border-subtle);
}

/* 与 Agent 督导输入区的「选择图片」文本按钮同形（#527 反馈：emoji 换成文本） */
.composer-image-picker {
  flex-shrink: 0;
  padding: 1px 6px;
  border: 1px solid var(--border-subtle);
  border-radius: 4px;
  background: transparent;
  color: var(--text-secondary);
  font-size: 0.72rem;
  font-family: inherit;
  line-height: 1.4;
  white-space: nowrap;
  cursor: pointer;
}

.composer-image-picker:hover:not(:disabled) {
  color: var(--text-primary);
  border-color: var(--accent);
}

.composer-image-notice {
  display: block;
  margin-top: 4px;
  color: #f59e0b;
  line-height: 1.3;
}

.composer-submit:disabled {
  cursor: not-allowed;
  opacity: 0.4;
}

:global(html.bp-layout-narrow) .chat-head,
:global(html.bp-layout-narrow) .composer-foot {
  flex-direction: column;
  align-items: flex-start;
}

:global(html.bp-compact) .composer {
  --composer-drag-zone-height: 10px;
}

:global(html.bp-compact) .composer textarea {
  min-height: 40px;
  padding: 12px 12px 10px;
  font-size: 0.86rem;
  line-height: 1.45;
}

:global(html.bp-compact) .composer-foot {
  min-height: 58px;
  padding: 10px 76px 11px 12px;
}

:global(html.bp-compact) .composer-foot span {
  line-height: 1.35;
}

:global(html.bp-compact) .composer-submit {
  right: 10px;
  bottom: 10px;
  min-width: 56px;
  min-height: 36px;
  font-size: 0.76rem;
}

:global(html.bp-compact) .composer-hint {
  padding: 8px 10px calc(8px + env(safe-area-inset-bottom, 0px));
  line-height: 1.4;
}

:global(html.bp-console-short) .composer {
  --composer-drag-zone-height: 4px;
}

:global(html.bp-console-short) .composer-editor {
  border-radius: 8px;
}

:global(html.bp-console-short) .composer textarea {
  min-height: 32px;
  padding: 8px 8px 6px;
  font-size: 0.76rem;
  line-height: 1.3;
}

:global(html.bp-console-short) .composer-foot {
  min-height: 34px;
  padding: 6px 54px 6px 8px;
  font-size: 0.64rem;
}

:global(html.bp-console-short) .composer-foot span {
  line-height: 1.2;
}

:global(html.bp-console-short) .composer-submit {
  right: 6px;
  bottom: 5px;
  min-width: 44px;
  min-height: 24px;
  font-size: 0.66rem;
}

:global(html.bp-console-short) .composer-hint {
  padding: 4px 6px;
  font-size: 0.66rem;
}
</style>
