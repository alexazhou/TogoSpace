/**
 * #448 守护：全局错误提示层必须**高于任何弹窗**。
 *
 * 背景（Operator 2026-12-03 的原话）：「为什么加载失败的时候，页面没有弹出来提示」。
 * 其中一条成因是层级：错误提示层 `z-index: 140`，而 `ResourcePreviewModal` 用
 * `ModalDialog :z-index="150"`；两者都是 `position: fixed` 且都 `Teleport to="body"`，
 * 于是同一层叠上下文里 150 压在 140 之上 —— **弹窗打开期间发生的失败，提示弹了等于没弹**。
 *
 * 判据（源级静态断言：happy-dom 没有合成/层叠引擎，做不了真实遮挡测量）：
 * 1. 存在 `.global-error-toast-layer` 的 z-index 声明，且它**严格大于**所有 `:z-index="N"`
 *    的 ModalDialog 调用点最大值（否则任何一处弹窗都能盖住错误提示）；
 * 2. 它必须**小于** `WindowControls` 的 z-index（右上角窗口按钮必须仍可点，不能被提示挡住）；
 * 3. 它必须仍在 `Teleport to="body"` 之内 —— 否则它和弹窗不在同一层叠上下文，
 *    数值比较就失去意义（本判据会变成假守护）。
 */
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

/**
 * 只依赖 `src/__tests__/node-fs-shim.d.ts` 已声明的 `node:fs` API（无 `existsSync`）：
 * 用「能不能读到 App.vue」来判断目录，别为一条用例去扩共享类型垫片。
 */
function resolveSrcDir(): string {
  for (const candidate of [join(process.cwd(), 'src'), join(process.cwd(), 'frontend', 'src')]) {
    try {
      readFileSync(join(candidate, 'App.vue'), 'utf8');
      return candidate;
    } catch {
      /* 换下一个候选 */
    }
  }
  throw new Error('找不到 frontend/src 目录：请在 frontend/ 下运行 vitest');
}

const SRC_DIR = resolveSrcDir();

function listVueSources(dir: string, out: string[] = []): string[] {
  for (const entry of readdirSync(dir)) {
    if (entry === 'node_modules' || entry.startsWith('.')) continue;
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) {
      listVueSources(full, out);
    } else if (full.endsWith('.vue')) {
      out.push(full);
    }
  }
  return out;
}

/** 取某个选择器规则块里的 z-index（只认该选择器自己的规则块）。 */
function zIndexOfRule(source: string, selector: string): number | null {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const block = new RegExp(`${escaped}\\s*\\{([^}]*)\\}`, 'm').exec(source);
  if (!block) return null;
  const decl = /z-index\s*:\s*(-?\d+)/.exec(block[1]);
  return decl ? Number(decl[1]) : null;
}

const appSource = readFileSync(join(SRC_DIR, 'App.vue'), 'utf8');

describe('#448 错误提示层与弹窗的层级关系', () => {
  it('错误提示层高于所有 ModalDialog 调用点，且低于窗口按钮', () => {
    const toastZ = zIndexOfRule(appSource, '.global-error-toast-layer');
    expect(toastZ).not.toBeNull();

    const modalZValues: { file: string; z: number }[] = [];
    for (const file of listVueSources(SRC_DIR)) {
      const source = readFileSync(file, 'utf8');
      for (const match of source.matchAll(/:z-index="(\d+)"/g)) {
        modalZValues.push({ file: file.slice(SRC_DIR.length), z: Number(match[1]) });
      }
      // ModalDialog 的默认 zIndex（未显式传值时生效）。
      if (file.endsWith(join('ui', 'ModalDialog.vue'))) {
        const fallback = /zIndex:\s*(\d+)\s*,/.exec(source);
        if (fallback) modalZValues.push({ file: file.slice(SRC_DIR.length), z: Number(fallback[1]) });
      }
    }
    expect(modalZValues.length).toBeGreaterThan(0);
    const maxModalZ = Math.max(...modalZValues.map((item) => item.z));

    const windowControlsZ = zIndexOfRule(
      readFileSync(join(SRC_DIR, 'components', 'layout', 'WindowControls.vue'), 'utf8'),
      '.window-controls',
    );
    expect(windowControlsZ).not.toBeNull();

    expect(
      toastZ!,
      `错误提示层 z-index=${toastZ} 必须高于最高弹窗 z-index=${maxModalZ}（否则弹窗内的失败提示被遮罩盖住）`,
    ).toBeGreaterThan(maxModalZ);
    expect(
      toastZ!,
      `错误提示层 z-index=${toastZ} 不能高于窗口按钮 z-index=${windowControlsZ}（否则挡住关闭/最小化）`,
    ).toBeLessThan(windowControlsZ!);
  });

  it('错误提示层仍在 Teleport to="body" 内（与弹窗同一层叠上下文，数值比较才成立）', () => {
    const toastIndex = appSource.indexOf('class="global-error-toast-layer"');
    expect(toastIndex).toBeGreaterThan(-1);

    const teleportBefore = appSource.lastIndexOf('<Teleport to="body">', toastIndex);
    expect(teleportBefore).toBeGreaterThan(-1);

    // Teleport 开标签与目标节点之间不应先出现闭合标签（否则说明提示层不在该 Teleport 内）。
    const between = appSource.slice(teleportBefore, toastIndex);
    expect(between.includes('</Teleport>')).toBe(false);
  });
});
