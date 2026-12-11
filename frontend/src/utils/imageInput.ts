/**
 * 图片输入的纯工具（#527 共享层）：粘贴 / 选图 / 拖拽三处都要「从一堆东西里挑出图片」。
 *
 * 判定只看 **MIME**（浏览器给的 `File.type`），不看扩展名——扩展名可以随便改，
 * 而 MIME 是内容协商与后端白名单同一套口径。唯一例外是 Tauri 拖拽：
 * 那条通道只给绝对路径、没有 MIME，只能退化为按扩展名判断（见 `isImagePath`）。
 */

export const IMAGE_MIME_PREFIX = 'image/';

/** 桌面端路径拖入时按扩展名识别图片（拿不到 MIME 时的退路）。 */
const IMAGE_PATH_PATTERN = /\.(png|jpe?g|webp|gif)$/i;

export function isImageFile(file: Pick<File, 'type'>): boolean {
  return (file.type || '').toLowerCase().startsWith(IMAGE_MIME_PREFIX);
}

export function pickImageFiles(files: Iterable<File>): File[] {
  return Array.from(files).filter(isImageFile);
}

export function isImagePath(path: string): boolean {
  return IMAGE_PATH_PATTERN.test(path);
}

/**
 * 从粘贴事件里取图片文件。
 *
 * 两种来源都要看：`clipboardData.files`（多数浏览器）与 `clipboardData.items`
 * （部分 WebView 只填 items）。同一张图可能两边都有，所以优先用 `files`，
 * 为空才回退到 `items`，避免重复添加。
 */
export function pickClipboardImages(clipboard: DataTransfer | null): File[] {
  if (!clipboard) {
    return [];
  }

  const fromFiles = pickImageFiles(clipboard.files ?? []);
  if (fromFiles.length > 0) {
    return fromFiles;
  }

  return Array.from(clipboard.items ?? [])
    .filter((item) => item.kind === 'file' && (item.type || '').toLowerCase().startsWith(IMAGE_MIME_PREFIX))
    .map((item) => item.getAsFile())
    .filter((file): file is File => file !== null);
}
