const AVATAR_COUNT = 77;
const AVATAR_BG_COUNT = 6;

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
  return `/avatars-pixel/${String(getAgentAvatarIndex(agentName)).padStart(3, '0')}.svg`;
}

export function getAgentAvatarBgColor(agentName: string): string {
  if (!agentName) {
    return 'var(--avatar-bg-0)';
  }

  const index = hashString(`bg:${agentName}`) % AVATAR_BG_COUNT;
  return `var(--avatar-bg-${index})`;
}

export function getAgentAvatarStyle(agentName: string): Record<string, string> {
  return {
    backgroundColor: getAgentAvatarBgColor(agentName),
    boxShadow: 'inset 0 0 0 1px var(--avatar-ring-subtle)',
    imageRendering: 'pixelated',
  };
}
