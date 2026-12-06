// 参与 hash 分配的头像张数：只在 001–100 里取，101–112（12 张）是备用素材，不分配。
// 换素材时优先在这 100 张的槽位里替换，不要轻易改这个数 —— 改它会整体重排所有 Agent 的头像。
const AVATAR_COUNT = 100;

function hashString(value: string): number {
  let hash = 2166136261;

  for (let index = 0; index < value.length; index += 1) {
    hash ^= value.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }

  return hash >>> 0;
}

export function getAgentAvatarIndex(agentName: string): number {
  if (!agentName) {
    return 1;
  }

  return (hashString(agentName) % AVATAR_COUNT) + 1;
}

export function getAgentAvatarUrl(agentName: string): string {
  return `/avatars/${String(getAgentAvatarIndex(agentName)).padStart(3, '0')}.png`;
}
