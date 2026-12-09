// 头像引用（`avatar` 字段）的编码形态与解析 —— **纯函数、不依赖 Vue**。
//
// 为什么单独一个文件：这份解析/校验需要被两处使用 ——
//   1. `src/avatar.ts`（展示侧，注册表 + 哈希兜底，引了 Vue 的 `reactive`）；
//   2. `src/api/normalizers/agent.ts`（把后端 JSON 收敛成前端类型；normalizer 层不该
//      反向依赖任何 UI 模块，否则会在纯数据层拉起 Vue 运行时）。
// 放在这里，两边共用**同一份** kind 白名单与编号范围，不会各写一份后悄悄漂移。
//
// 存储形态（与后端 `src/constants.py` 的 AVATAR_* 常量互为镜像）：
//   * `null`        = 未设置 ⇒ 展示侧沿用「按 name 哈希」的老规则
//   * `builtin:044` = 内置素材 `public/avatars/044.png`
//   * 未来形态（`user:<id>` / `url:<...>`）共享同一编码空间，但本版**只放行 builtin**。

/** 已实现的 kind：内置素材。 */
export const AVATAR_KIND_BUILTIN = 'builtin';

/** 内置素材编号下界（含）。 */
export const AVATAR_MIN_INDEX = 1;

/**
 * 内置素材编号上界（含）。
 *
 * 注意它**大于** `avatar.ts` 里的 `AVATAR_COUNT(100)`：101–116 不参与哈希分配，
 * 但可以被显式选中。所以「素材范围」和「哈希取模范围」是两个数，不要合并。
 */
export const AVATAR_MAX_INDEX = 116;

/** 引用整串的最大长度（防御性上限）。当前最长合法值 `builtin:116` 只有 11 字符。 */
export const AVATAR_REF_MAX_LEN = 64;

/** `<kind>:<payload>`；kind 小写、可含下划线与数字（便于未来 `user`、`url` 之类扩展）。 */
const AVATAR_REF_RE = /^([a-z][a-z0-9_]{0,15}):(.+)$/;

export interface ParsedAvatarRef {
  kind: string;
  payload: string;
}

/**
 * 解析任意字符串的编码形态，**不做 kind 白名单校验**。
 *
 * 单独暴露它，是为了让「编码空间能容纳未来形态」这件事可以被测试直接证明：
 * `parseAvatarRef('user:123')` 解析得出 `{kind:'user', payload:'123'}`，
 * 而 `normalizeAvatarRef('user:123')` 返回 `null`（本版不实现、不放行）。
 */
export function parseAvatarRef(value: unknown): ParsedAvatarRef | null {
  if (typeof value !== 'string') {
    return null;
  }
  const trimmed = value.trim();
  if (!trimmed || trimmed.length > AVATAR_REF_MAX_LEN) {
    return null;
  }
  const match = AVATAR_REF_RE.exec(trimmed);
  if (match === null) {
    return null;
  }
  return { kind: match[1], payload: match[2] };
}

/** `NNN.png` —— 编号补零到 3 位，与 `public/avatars/` 的文件名一致。 */
export function avatarUrlByIndex(index: number): string {
  return `/avatars/${String(index).padStart(3, '0')}.png`;
}

/** 全部可选的内置素材（选择器用）：`[{ index: 1, url: '/avatars/001.png' }, …]`。 */
export function listAvatarUrls(): { index: number; url: string }[] {
  const items: { index: number; url: string }[] = [];
  for (let index = AVATAR_MIN_INDEX; index <= AVATAR_MAX_INDEX; index += 1) {
    items.push({ index, url: avatarUrlByIndex(index) });
  }
  return items;
}

/** 由内置素材编号构造引用（`57` → `'builtin:057'`；存库形态唯一，不产出 `builtin:57`）。 */
export function buildBuiltinAvatarRef(index: number): string {
  return `${AVATAR_KIND_BUILTIN}:${String(index).padStart(3, '0')}`;
}

/** 编号是否落在素材范围内（含边界）。 */
export function isValidAvatarIndex(value: number): boolean {
  return Number.isInteger(value) && value >= AVATAR_MIN_INDEX && value <= AVATAR_MAX_INDEX;
}

/**
 * 把任意输入收敛成**合法的、规范化的**引用；不该当设置的一律返回 `null`。
 *
 * 归 `null` 的情形：`null`/`undefined`/空串/非字符串/不匹配编码形态/kind 未实现/
 * 编号越界或非 ASCII 十进制。展示侧据此回落哈希默认，绝不渲染 404 图。
 *
 * 规范化：`builtin:57` 与 `builtin:057` 都收敛成 `builtin:057` —— 同一语义只有一种写法。
 */
export function normalizeAvatarRef(value: unknown): string | null {
  const parsed = parseAvatarRef(value);
  if (parsed === null || parsed.kind !== AVATAR_KIND_BUILTIN) {
    return null;
  }
  const { payload } = parsed;
  // `isAsciiDigits`：`Number('٠٤٤')` 在 JS 里是 NaN，但 `'٠٤٤'.trim()` 之类仍需挡住
  // 非 ASCII 数字，避免同一编号出现"能解析但无法复现"的写法。
  if (!/^\d{1,3}$/.test(payload)) {
    return null;
  }
  const index = Number(payload);
  return isValidAvatarIndex(index) ? buildBuiltinAvatarRef(index) : null;
}

/** 从引用里取出内置素材编号（非 `builtin` 或非法 → `null`）。 */
export function avatarIndexFromRef(value: unknown): number | null {
  const normalized = normalizeAvatarRef(value);
  if (normalized === null) {
    return null;
  }
  const parsed = parseAvatarRef(normalized);
  return parsed === null ? null : Number(parsed.payload);
}
