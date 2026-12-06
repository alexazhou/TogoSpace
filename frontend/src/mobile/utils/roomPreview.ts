import { renderMarkdownPreviewText } from '../../utils/markdown';

/**
 * 列表摘要（`RoomState.preview`）的文本清洗（#492 标准 2）。
 *
 * `preview` 由 `runtimeActions` / `runtimeStore` 用 `formatPreview()` 拼成
 * 「发送人: 正文」，正文是**消息原文**——可能带 `**加粗**`、反引号、列表符。列表是单行，
 * Markdown 不会渲染，所以这里把标记压平成可读文本。
 *
 * 注意：不引入 PC 的 `AgentTaskEventTimeline` 里那份 `stripMarkdown`（那是组件内私有函数），
 * 而是复用公共的 `renderMarkdownPreviewText()`（markdown-it 渲染后取纯文本），
 * 这样重排/嵌套语法的处理与 PC 侧一致。
 */

const SENDER_SEPARATOR = ': ';

/**
 * 清掉 Markdown 渲染后**仍然残留**的标记字符。
 *
 * 为什么需要第二道：`**` 这种不成对的符号不是合法 Markdown，markdown-it 会原样留在文本里
 * （实测：`'Alex: **'` 渲染后取文本仍是 `'**'`）。标准 2 要求「预览里不再出现 `**`、反引号」，
 * 所以这里补一刀。
 *
 * 只删「成组/成对」的标记，**故意不删单个 `*` 和单个 `_`**：`2*3`、`foo_bar` 删了就是把正文改错，
 * 而单字符在列表里也不影响可读性。
 */
function stripResidualMarkers(text: string): string {
  return text
    .replace(/\*{2,}/g, '')
    .replace(/_{2,}/g, '')
    .replace(/~~/g, '')
    .replace(/`/g, '');
}

/** 把「发送人: 正文」拆成两段。没有分隔符时整串当正文（发送人为空）。 */
export function splitRoomPreview(preview: string | null | undefined): { sender: string; body: string } {
  const raw = preview ?? '';
  const index = raw.indexOf(SENDER_SEPARATOR);
  if (index <= 0) {
    return { sender: '', body: raw };
  }
  return { sender: raw.slice(0, index), body: raw.slice(index + SENDER_SEPARATOR.length) };
}

/**
 * 摘要行要显示的一行文本。
 *
 * 三种情况（都要有明确文案，不能出现空白行）：
 * - 正文清洗后非空 → 用清洗结果；
 * - 正文非空但清洗后为空（例如消息只有图片 / 只有 ``` 代码块围栏）→ `fallback.symbolOnly`；
 * - preview 本身为空（房间还没消息）→ `fallback.empty`。
 *
 * 注意这里**只清洗正文、保留发送人前缀**：设计稿的摘要行就是「Alex: 内容」。
 * 返回值不含发送人，由调用方决定是否单独渲染发送人（当前列进同一行，见 `MobileRoomRow`）。
 */
export function cleanRoomPreview(
  preview: string | null | undefined,
  fallback: { empty: string; symbolOnly: string },
  options?: {
    /**
     * 是否保留「发送人: 」前缀。默认保留。
     * 私聊行要传 `false`——左侧头像已经说明是谁，再写一遍前缀等于同一信息给两次，
     * 还会把正文挤短（设计稿里就没有前缀；PC `roomPreviewText` 对私聊也是这么处理的）。
     * 群聊行保留：多成员场景下必须知道这句是谁说的。
     */
    keepSender?: boolean;
  },
): string {
  const { sender, body } = splitRoomPreview(preview);
  const cleanedBody = stripResidualMarkers(renderMarkdownPreviewText(body))
    .replace(/\s+/g, ' ')
    .trim();

  const text = cleanedBody || (body.trim() ? fallback.symbolOnly : fallback.empty);
  const withSender = options?.keepSender !== false && sender !== '';
  return withSender ? `${sender}${SENDER_SEPARATOR}${text}` : text;
}
