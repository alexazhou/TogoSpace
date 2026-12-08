// 头像规则（PC / 移动端共用）。
//
// 两层：
//   1. **默认**：由 Agent 名字哈希决定（老规则，不改）——`hash(name) % AVATAR_COUNT + 1`。
//   2. **显式设置**（#517）：Agent 在 `agents.avatar_index` 里存了编号时，覆盖哈希结果。
//
// 为什么用「名字 → 编号」的进程内注册表，而不是让每个调用点自己读 Agent 对象：
// 头像的调用点遍布消息流、成员抽屉、房间列表、Agent 卡片、移动端页面（14+ 处），
// 其中多数手上**只有 name 字符串**（例如消息流按 `sender_id` 反查出 name 再取图）。
// 若改成「每处都传 Agent 对象」，等于把 14 个调用点全部改一遍、且任何漏改的地方
// 会出现「这里新头像、那里旧头像」——正是需求明确禁止的形态。
// 注册表让调用点签名保持不变，全局生效由这一处保证。
//
// 注册表的 key 为什么同时收「原始 name」和「各语言 display_name」：
// 现有调用点传进来的字符串并不统一——消息流与大部分组件传 `agent.name`，而
// 移动端房间行的 `avatarTitle()` 传的是 `displayName(agent)`（随当前语言变化）。
// 这些调用点**不能改**：改传参就等于换掉哈希的输入、会让存量 Agent 头像整体洗牌
// （需求硬线）。所以注册时把 name 与 i18n.display_name 的每个取值都登记一遍。
// 同名 display_name 会互相覆盖——哈希规则本身也有同样的性质（同名必同图），不是新引入的问题。
//
// 这里用 Vue 的 `reactive` 存表：模板/`computed` 里读 `avatarOverrides[name]` 会建立依赖，
// 设置后所有正在展示该 Agent 的位置自动重渲染。用普通 `Map` 不会触发更新。
import { reactive } from 'vue';

// 参与 hash 分配的头像张数：只在 001–100 里取，101–112（12 张）是备用素材，不分配。
// 换素材时优先在这 100 张的槽位里替换，不要轻易改这个数 —— 改它会整体重排所有 Agent 的头像。
const AVATAR_COUNT = 100;

/** 素材编号下界（含）。镜像后端 `constants.AVATAR_INDEX_MIN`。 */
export const AVATAR_MIN_INDEX = 1;

/**
 * 素材编号上界（含）。镜像后端 `constants.AVATAR_INDEX_MAX`。
 *
 * 注意它**大于** `AVATAR_COUNT`：101–116 不参与哈希分配，但可以被显式选中。
 * 所以「校验范围」和「哈希取模范围」是两个数，不要合并。
 */
export const AVATAR_MAX_INDEX = 116;

/** `name`（含各语言 display_name）→ 显式设置的编号。不在表里 = 未设置。 */
const avatarOverrides = reactive<Record<string, number>>({});

function hashString(value: string): number {
  let hash = 2166136261;

  for (let index = 0; index < value.length; index += 1) {
    hash ^= value.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }

  return hash >>> 0;
}

/**
 * 把任意输入收敛成合法的素材编号；非法（非整数 / 越界 / 空）返回 `null`。
 *
 * 后端的写入路径也做同一档校验（`agentController._assert_valid_avatar_index`），
 * 这里是**展示侧**的兜底：历史数据、手改库、或将来后端放宽时，前端不应该因为一个
 * 坏值渲染出 404 图片。
 */
export function normalizeAvatarIndex(value: unknown): number | null {
  if (value === null || value === undefined || value === '') {
    return null;
  }
  const index = typeof value === 'number' ? value : Number(value);
  if (!Number.isInteger(index) || index < AVATAR_MIN_INDEX || index > AVATAR_MAX_INDEX) {
    return null;
  }
  return index;
}

/** `NNN.png` —— 编号补零到 3 位，与 `public/avatars/` 的文件名一致。 */
export function avatarUrlByIndex(index: number): string {
  return `/avatars/${String(index).padStart(3, '0')}.png`;
}

/** 全部可选头像（选择器用）。 */
export function listAvatarUrls(): { index: number; url: string }[] {
  const items: { index: number; url: string }[] = [];
  for (let index = AVATAR_MIN_INDEX; index <= AVATAR_MAX_INDEX; index += 1) {
    items.push({ index, url: avatarUrlByIndex(index) });
  }
  return items;
}

function collectAvatarKeys(agent: { name?: string | null; i18n?: Record<string, unknown> | null }): string[] {
  const keys = new Set<string>();
  const name = typeof agent.name === 'string' ? agent.name : '';
  if (name) {
    keys.add(name);
  }
  const displayName = agent.i18n?.display_name;
  if (displayName && typeof displayName === 'object') {
    for (const value of Object.values(displayName as Record<string, unknown>)) {
      if (typeof value === 'string' && value) {
        keys.add(value);
      }
    }
  }
  return [...keys];
}

/**
 * 写入/清除一个 Agent 的头像设置（`null` = 清除，回到哈希）。
 *
 * `keys` 可显式给出（测试或特殊场景）；缺省由 `agent` 的 name + 各语言 display_name 推出。
 */
export function setAgentAvatarOverride(
  agent: { name?: string | null; i18n?: Record<string, unknown> | null },
  value: unknown,
  keys?: readonly string[],
): void {
  const index = normalizeAvatarIndex(value);
  const targets = keys ?? collectAvatarKeys(agent);
  for (const key of targets) {
    if (!key) {
      continue;
    }
    if (index === null) {
      delete avatarOverrides[key];
    } else {
      avatarOverrides[key] = index;
    }
  }
}

/**
 * 用一批 Agent（列表或详情响应）刷新注册表。
 *
 * 只覆盖这一批里出现的 Agent：未出现的保留原值，避免「局部刷新把别人的头像抹掉」。
 */
export function syncAgentAvatarOverrides(
  agents: ReadonlyArray<{ name?: string | null; i18n?: Record<string, unknown> | null; avatar_index?: number | null }>,
): void {
  for (const agent of agents) {
    if (!agent || !agent.name) {
      continue;
    }
    setAgentAvatarOverride(agent, agent.avatar_index ?? null);
  }
}

/** 仅供测试：清空注册表，避免用例间互相污染。 */
export function __resetAgentAvatarOverrides(): void {
  for (const key of Object.keys(avatarOverrides)) {
    delete avatarOverrides[key];
  }
}

export function getAgentAvatarIndex(agentName: string): number {
  if (!agentName) {
    return 1;
  }

  const override = avatarOverrides[agentName];
  if (typeof override === 'number') {
    return override;
  }

  return (hashString(agentName) % AVATAR_COUNT) + 1;
}

export function getAgentAvatarUrl(agentName: string): string {
  return avatarUrlByIndex(getAgentAvatarIndex(agentName));
}
