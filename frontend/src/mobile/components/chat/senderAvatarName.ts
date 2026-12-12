/**
 * 手机端取头像时用的「发送者稳定名」——与 PC `MessageStream.resolveSenderStableName` 同口径。
 *
 * 为什么需要它：`avatar.ts` 的默认头像是**按名字哈希**取的（`hash(name) % 100 + 1`），
 * 所以两端传给它的字符串必须一致，否则同一个人在 PC 与手机上会拿到不同图。
 * PC 传的是 **`agent.name`（内部名）**，而手机端原先传的是 `sender_display_name`（展示名，
 * 随语言变化），于是 14/18 个成员两端头像不同（#535）。
 *
 * 这里只负责把「消息里的 sender_id」翻成 PC 用的那个稳定名，**不碰哈希输入本身**：
 * 把 `avatar.ts` 改成按展示名哈希会让存量头像整体洗牌，那是硬线（见 `avatar.ts` 顶部注释）。
 *
 * 兜底口径与 PC 完全一致，避免出现「同一个人有时新图有时旧图」：
 * - `-1`（OPERATOR）→ `'OPERATOR'`，`-2`（SYSTEM）→ `'SYSTEM'`；
 * - 查得到成员 → 其**内部名**；
 * - 查不到（例如历史消息的发送者已不在成员列表）→ `String(senderId)`，与 PC 相同。
 */

/** 操作者（人）的虚拟发送者 id，与 `realtime/readCursor.ts` 的 `OPERATOR_ID` 一致。 */
const OPERATOR_SENDER_ID = -1;
/** 系统消息的虚拟发送者 id，与后端 `SpecialAgent.SYSTEM` 一致。 */
const SYSTEM_SENDER_ID = -2;

/**
 * 取消息发送者的头像稳定名。
 *
 * @param senderId 消息里的 `sender_id`
 * @param profileName 该成员（Agent）的**内部名** `agent.name`；查不到时传 `undefined`/`null`
 */
export function resolveSenderAvatarName(
  senderId: number,
  profileName?: string | null,
): string {
  if (senderId === OPERATOR_SENDER_ID) {
    return 'OPERATOR';
  }
  if (senderId === SYSTEM_SENDER_ID) {
    return 'SYSTEM';
  }
  const name = typeof profileName === 'string' ? profileName.trim() : '';
  return name || String(senderId);
}
