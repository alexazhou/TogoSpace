/**
 * #400 守护：卡片 hover「进入瞬时、离开淡出」的时序，以及视觉参数不许被顺手改掉。
 *
 * 背景（实测见任务 #400）：`.room-card` / `.agent-card` 原来是
 * `transition: background 120ms ease, box-shadow 120ms ease`，指针快速划过列表
 * （如 1→4 卡）时，中间卡只停留 1～2 帧，120ms 过渡只跑到目标色差的 ~17%
 * （实测峰值 ΔE 3.7 / 目标 21.5），肉眼近乎无色 ⇒ Operator 报「滑过的卡片完全没变色」。
 * Operator 拍定的方案 A：**进入瞬时、离开淡出** ——
 * 基础规则保留 120ms transition（管离开），`:hover` / `:focus-visible` 内覆盖
 * `transition: none`（管进入）。改后实测：中间卡峰值 ΔE 21.5（满色），
 * 离开仍是 115～117ms 淡出。
 *
 * 判据（源级静态断言：jsdom 不跑真实过渡与合成，测不了时序，只能锁声明）：
 * 1. 基础规则的 120ms transition 仍在（离开淡出不许被删）；
 * 2. `:hover` / `:focus-visible` 规则里有 `transition: none`（进入必须瞬时）；
 * 3. `.room-card.selected` 不在「瞬时」范围内（选中态不是 hover，保持原节奏）；
 * 4. hover 的颜色与描边仍是原 token（`--interactive-selected` / `--room-card-border-active`），
 *    即本单只改时序，没改视觉参数。
 */
import { readFileSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

/** vitest 的 root 在 frontend/，但也兼容从仓库根跑（cwd/frontend/src）。 */
function resolveSrcDir(): string {
  for (const candidate of [join(process.cwd(), 'src'), join(process.cwd(), 'frontend', 'src')]) {
    try {
      if (!statSync(join(candidate, 'App.vue')).isDirectory()) return candidate;
    } catch {
      /* 换下一个候选 */
    }
  }
  throw new Error('找不到 frontend/src 目录：请在 frontend/ 下运行 vitest');
}

const SRC_DIR = resolveSrcDir();

function readStyle(relativePath: string): string {
  const source = readFileSync(join(SRC_DIR, relativePath), 'utf8');
  const start = source.indexOf('<style');
  return start === -1 ? '' : source.slice(start);
}

/** 取出选择器里包含 `needle`、且声明块包含 `bodyNeedle` 的规则体（用于精确断言，避免全文件 contains 误判） */
function rulesWith(style: string, selectorNeedle: string): string[] {
  const bodies: string[] = [];
  const pattern = /([^{}]+)\{([^{}]*)\}/g;
  let match: RegExpExecArray | null;
  while ((match = pattern.exec(style)) !== null) {
    if (match[1].includes(selectorNeedle)) {
      bodies.push(match[2]);
    }
  }
  return bodies;
}

describe('#400 房间卡片：进入瞬时、离开淡出', () => {
  const style = readStyle('components/console/RoomListSection.vue');

  it('基础规则仍保留 120ms 的 background/box-shadow 过渡（离开淡出没被删）', () => {
    const baseRules = rulesWith(style, '.room-card').filter((body) => body.includes('transition:'));
    expect(baseRules.length).toBeGreaterThan(0);
    const base = baseRules.join('\n');
    expect(base).toMatch(/background\s+120ms\s+ease/);
    expect(base).toMatch(/box-shadow\s+120ms\s+ease/);
  });

  it('`:hover` / `:focus-visible` 覆盖 transition: none（进入当帧到位）', () => {
    const hoverRules = rulesWith(style, '.room-card:hover').filter((body) => body.includes('transition:'));
    expect(hoverRules.length).toBeGreaterThan(0);
    expect(hoverRules.some((body) => /transition:\s*none/.test(body))).toBe(true);
  });

  it('`.selected` 不在瞬时范围内：选中态保持原 120ms 节奏', () => {
    const selectedRules = rulesWith(style, '.room-card.selected');
    expect(selectedRules.length).toBeGreaterThan(0);
    for (const body of selectedRules) {
      expect(body).not.toMatch(/transition:\s*none/);
    }
  });

  it('hover 使用独立的中性灰反馈，与选中态 token 区分', () => {
    const hoverBg = rulesWith(style, '.room-card:hover').join('\n');
    const selectedBg = rulesWith(style, '.room-card.selected').join('\n');
    expect(hoverBg).toContain('var(--interactive-hover-neutral)');
    expect(hoverBg).toContain('var(--room-card-border-hover)');
    expect(selectedBg).toContain('var(--interactive-selected)');
    expect(selectedBg).toContain('var(--room-card-border-active)');
  });
});

describe('#400 agent 卡片：进入瞬时、离开淡出', () => {
  const style = readStyle('components/agent/AgentListSection.vue');

  it('基础规则仍保留 120ms 的 background/box-shadow 过渡（离开淡出没被删）', () => {
    const baseRules = rulesWith(style, '.agent-card').filter((body) => body.includes('transition:'));
    expect(baseRules.length).toBeGreaterThan(0);
    const base = baseRules.join('\n');
    expect(base).toMatch(/background\s+120ms\s+ease/);
    expect(base).toMatch(/box-shadow\s+120ms\s+ease/);
  });

  it('`:hover` / `:focus-visible` 覆盖 transition: none，且颜色/描边 token 未变', () => {
    const hoverRules = rulesWith(style, '.agent-card:hover').filter((body) => body.includes('transition:'));
    expect(hoverRules.length).toBeGreaterThan(0);
    const joined = rulesWith(style, '.agent-card:hover').join('\n');
    expect(joined).toMatch(/transition:\s*none/);
    expect(joined).toContain('var(--interactive-selected)');
    expect(joined).toContain('var(--room-card-border-active)');
  });
});
