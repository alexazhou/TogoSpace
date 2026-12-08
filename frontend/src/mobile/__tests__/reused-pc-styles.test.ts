/**
 * 守卫「手机端复用的 PC 组件所依赖的 CSS 变量，手机入口真的提供了」。
 *
 * 为什么需要这条：`#512` 的手机端大量**直接复用** PC 组件（`TokenUsageTrendChart.vue` 等）。
 * PC 组件的样式写的是 PC 那套变量名，其中一部分（`--accent` / `--muted` / `--divider` /
 * `--panel-bg` / …）**不在 `theme/tokens.css`**，而在 `theme/legacy-aliases.css` —— 那份文件
 * 只有 PC 入口 import，手机入口有意不 import（见 `ChatMessageItem.vue:149`）。
 *
 * 后果不是「样式差一点」，而是**数据看不见**：`var(--accent)` 未定义时整条 `background`
 * 声明在计算值阶段失效，`TokenUsageTrendChart` 的柱子整根透明。单元测试断言 DOM、高度、
 * tooltip 文本全绿，只有 393px 截图才暴露（已修，见 `mobile/styles/panels.css` 顶部的别名块）。
 *
 * 读文件用 `node:fs` 而不是 vite 的 `?raw` glob：本仓已在 `src/__tests__/node-fs-shim.d.ts`
 * 里说明过「raw glob 读 `.css` 在 vitest 里恒为空串」（CSS 被 stub），实测确实为空。
 */
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

/** vitest 的 root 在 frontend/，但也兼容从仓库根跑（cwd/frontend/src）。 */
function resolveSrcDir(): string {
  for (const candidate of [join(process.cwd(), 'src'), join(process.cwd(), 'frontend', 'src')]) {
    try {
      // 目录存在即命中（`App.vue` 在不在与「这是不是 src 目录」无关，别拿文件当判据）
      if (statSync(candidate).isDirectory() && statSync(join(candidate, 'App.vue'))) {
        return candidate;
      }
    } catch {
      /* 换下一个候选 */
    }
  }
  throw new Error('找不到 frontend/src 目录：请在 frontend/ 下运行 vitest');
}

const SRC_DIR = resolveSrcDir();
const MOBILE_DIR = join(SRC_DIR, 'mobile');
const PC_COMPONENTS_DIR = join(SRC_DIR, 'components');

/** 手机端入口 `mobile/main.ts` 真正 import 的三个 css（其余 css 在手机上不生效）。 */
const MOBILE_CSS = [
  join('theme', 'tokens.css'),
  join('mobile', 'styles', 'mobile.css'),
  join('mobile', 'styles', 'panels.css'),
];

function walkVue(dir: string, out: string[] = []): string[] {
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) {
      if (entry !== '__tests__') {
        walkVue(full, out);
      }
      continue;
    }
    if (entry.endsWith('.vue')) {
      out.push(full);
    }
  }
  return out;
}

/**
 * 去掉注释再扫描。
 *
 * 不这么做就是假绿：注释里写一句「`--accent: var(--text-secondary)`」也会被当成
 * 「这个变量有定义」，于是把真定义删掉测试照样绿（实测踩过）。
 */
function stripComments(css: string): string {
  return css.replace(/\/\*[\s\S]*?\*\//g, '');
}

function styleBlocks(source: string): string {
  const blocks: string[] = [];
  for (const match of source.matchAll(/<style[^>]*>([\s\S]*?)<\/style>/g)) {
    blocks.push(match[1]);
  }
  return blocks.join('\n');
}

function collect(text: string, pattern: RegExp): Set<string> {
  const found = new Set<string>();
  for (const match of text.matchAll(pattern)) {
    found.add(match[1]);
  }
  return found;
}

const VAR_USE = /var\((--[a-z0-9-]+)/g;
const VAR_DEFINE = /(--[a-z0-9-]+)\s*:/g;

const mobileDefined = new Set<string>();
for (const relativePath of MOBILE_CSS) {
  const css = stripComments(readFileSync(join(SRC_DIR, relativePath), 'utf8'));
  for (const name of collect(css, VAR_DEFINE)) {
    mobileDefined.add(name);
  }
}

/**
 * 手机端**跨出 `mobile/` 去 import 的 PC 组件**。
 *
 * 判定按 Node 的解析语义：导入路径相对导入方所在目录解析，解析结果落在 `src/components/`
 * 下的才算「复用 PC 组件」——手机自己 `mobile/components/` 里的同名文件不算
 * （`MobileChatComposer.vue` 就属于后者）。
 */
function reusedPcComponents(): Array<{ relativePath: string; raw: string }> {
  const reused = new Map<string, string>();
  for (const file of walkVue(MOBILE_DIR)) {
    const relativeToSrc = file.slice(SRC_DIR.length + 1);
    const stack = relativeToSrc.split('/').slice(0, -1);
    const source = readFileSync(file, 'utf8');
    for (const match of source.matchAll(/from\s+'((?:\.\.\/)+[\w./-]+\.vue)'/g)) {
      const parts = [...stack];
      for (const part of match[1].split('/')) {
        if (part === '..') {
          parts.pop();
        } else if (part !== '.' && part !== '') {
          parts.push(part);
        }
      }
      const target = parts.join('/');
      if (!target.startsWith('components/')) {
        continue;
      }
      const absolute = join(SRC_DIR, target);
      if (!reused.has(target)) {
        reused.set(target, readFileSync(absolute, 'utf8'));
      }
    }
  }
  return [...reused].map(([relativePath, raw]) => ({ relativePath, raw }));
}

describe('#512 复用 PC 组件的样式变量在手机端都有定义', () => {
  it('扫描到的复用组件清单非空（防扫描逻辑失效导致假绿）', () => {
    const reused = reusedPcComponents();
    expect(reused.length).toBeGreaterThan(0);
    // 至少覆盖到本单明确复用的那个图表组件
    expect(reused.some((entry) => entry.relativePath.endsWith('TokenUsageTrendChart.vue'))).toBe(true);
    // PC 侧的组件目录存在性（避免上面 walk 走空目录也返回 true）
    expect(statSync(PC_COMPONENTS_DIR).isDirectory()).toBe(true);
  });

  it('每个被引用的 var(--x) 都能在手机端 CSS 或组件自身 scoped 样式里解析', () => {
    const missing: Array<{ file: string; names: string[] }> = [];

    for (const entry of reusedPcComponents()) {
      const css = stripComments(styleBlocks(entry.raw));
      const used = collect(css, VAR_USE);
      const definedHere = collect(css, VAR_DEFINE);
      const unresolved = [...used].filter((name) => !definedHere.has(name) && !mobileDefined.has(name));
      if (unresolved.length > 0) {
        missing.push({ file: entry.relativePath, names: unresolved.sort() });
      }
    }

    expect(missing).toEqual([]);
  });

  it('把已知会「静默失效」的那几个别名单独钉住（回归 `--accent` 柱子透明）', () => {
    for (const name of [
      '--accent',
      '--muted',
      '--divider',
      '--panel-bg',
      '--panel-border',
      '--text-strong',
      '--focus-border',
    ]) {
      expect(mobileDefined.has(name), `手机端缺少样式别名 ${name}`).toBe(true);
    }
  });
});
