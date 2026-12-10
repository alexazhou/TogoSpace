/**
 * 守卫 #522（手机端 iOS HIG P0）的两条：①输入框字号 ≥ 16px；②横屏左右安全区齐全。
 *
 * 为什么用「读 CSS 源文本」而不是跑 DOM 断言：scoped 样式在 happy-dom 里**不会**参与计算样式
 * （`getComputedStyle` 拿不到 `<style scoped>` 里的字号），所以 DOM 层的事件/文案用例
 * 无论字号写成 0.9rem 还是 1rem 都全绿——`#512` 已经踩过一次「测试全绿、肉眼才看得出」
 * （柱子透明那条），这次不重复用 DOM 断言假装验过。
 *
 * 判据都是**取值**而不是「有没有」：
 * - 字号：每一条作用在 input/textarea/select 自身上的 `font-size` 声明，换算成 px 后必须 ≥ 16；
 * - rem↔px 的换算前提是根字号 16px ⇒ 同时断言手机端 CSS 链里**没有**给
 *   `:root` / `html` / `body` 改过 `font-size`（改小了这条守卫就会假绿）。
 * - 安全区：变量必须写成 `env(safe-area-inset-left/right, 0px)`（**回落到 0px 是无刘海设备
 *   「不多出空白」的结构性保证**），且每一层铺满视口的固定覆盖层都要真的用到它。
 */
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

/** vitest 的 root 在 frontend/，也兼容从仓库根跑（与 reused-pc-styles.test.ts 同一套解析）。 */
function resolveSrcDir(): string {
  for (const candidate of [join(process.cwd(), 'src'), join(process.cwd(), 'frontend', 'src')]) {
    try {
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

/** 手机端入口 `mobile/main.ts` 真正加载的 CSS（其余 css 在手机上不生效）。 */
const MOBILE_CSS_FILES = [
  join(SRC_DIR, 'theme', 'tokens.css'),
  join(MOBILE_DIR, 'styles', 'mobile.css'),
  join(MOBILE_DIR, 'styles', 'panels.css'),
];

interface Rule {
  file: string;
  selector: string;
  body: string;
  /** 原始文本里的序号，仅用于报错定位 */
  index: number;
}

function walkFiles(dir: string, out: string[] = []): string[] {
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) {
      if (entry !== '__tests__') {
        walkFiles(full, out);
      }
      continue;
    }
    if (entry.endsWith('.vue') || entry.endsWith('.css')) {
      out.push(full);
    }
  }
  return out;
}

/** 剥掉注释：注释里的示例写法（如 `/* font-size: 1rem *` 或变量名）会骗过文本断言。 */
function stripComments(text: string): string {
  return text.replace(/\/\*[\s\S]*?\*\//g, '');
}

function styleBlocks(vue: string): string {
  const blocks = [...vue.matchAll(/<style[^>]*>([\s\S]*?)<\/style>/g)].map((m) => m[1]);
  return blocks.join('\n');
}

/**
 * 抓 `选择器 { 声明 }`。不展开 `@media`：`[^{}]*` 匹配不到嵌套块，外层 at-rule 自然被跳过，
 * 里面的规则会以自己的选择器单独命中——本文件只用它找「作用在控件上的 font-size」，
 * 不需要知道媒体查询上下文（媒体查询里的字号一样要 ≥16px）。
 */
function parseRules(file: string, css: string): Rule[] {
  const clean = stripComments(css);
  const rules: Rule[] = [];
  for (const match of clean.matchAll(/([^{}/]+)\{([^{}]*)\}/g)) {
    const selector = match[1].trim();
    if (!selector || selector.startsWith('@')) {
      continue;
    }
    rules.push({ file, selector, body: match[2], index: match.index ?? 0 });
  }
  return rules;
}

/** 模板里挂在这些控件上的静态 class（动态 `:class` 里的类名由下面的显式清单兜住）。 */
function collectControlClasses(vue: string): Set<string> {
  const classes = new Set<string>();
  const template = vue.slice(0, vue.indexOf('<style'));
  for (const match of template.matchAll(/<(input|textarea|select)\b[^>]*?class="([^"]+)"/g)) {
    for (const cls of match[2].split(/\s+/)) {
      if (cls) {
        classes.add(cls);
      }
    }
  }
  return classes;
}

/** 选择器最后一个复合选择器上的类名（`.a .b:focus` → [b]；只看「作用在谁身上」）。 */
function lastCompoundClasses(selector: string): string[] {
  const last = selector.split(/[\s>+~]+/).filter(Boolean).pop() ?? '';
  return [...last.matchAll(/\.([A-Za-z0-9_-]+)/g)].map((m) => m[1]);
}

function fontSizesIn(body: string): Array<{ raw: string; px: number }> {
  return [...body.matchAll(/font-size\s*:\s*([0-9.]+)(rem|px)/g)].map((m) => {
    const value = Number(m[1]);
    return { raw: `${m[1]}${m[2]}`, px: m[2] === 'rem' ? value * 16 : value };
  });
}

const VUE_FILES = walkFiles(MOBILE_DIR).filter((file) => file.endsWith('.vue'));

describe('#522 ①输入框字号 ≥ 16px（iOS 聚焦不会整页放大）', () => {
  it('手机端 CSS 链没有改根字号，1rem 恒等于 16px（否则下面的换算与守卫都会假绿）', () => {
    const offenders: string[] = [];
    for (const file of MOBILE_CSS_FILES) {
      for (const rule of parseRules(file, readFileSync(file, 'utf8'))) {
        const targetsRoot = rule.selector
          .split(',')
          .some((part) => /^(html|body|:root)\b/.test(part.trim()));
        if (targetsRoot && /font-size\s*:/.test(rule.body)) {
          offenders.push(`${file.split('/src/')[1]} → ${rule.selector} 改了 font-size`);
        }
      }
    }
    expect(offenders).toEqual([]);
  });

  it('作用在 input/textarea/select 自身上的 font-size 全部 ≥ 16px', () => {
    const violations: string[] = [];
    for (const file of VUE_FILES) {
      const source = readFileSync(file, 'utf8');
      const controlClasses = collectControlClasses(source);
      if (controlClasses.size === 0) {
        continue;
      }
      for (const rule of parseRules(file, styleBlocks(source))) {
        const hits = lastCompoundClasses(rule.selector).filter((cls) => controlClasses.has(cls));
        if (hits.length === 0) {
          continue;
        }
        const sizes = fontSizesIn(rule.body);
        if (sizes.length === 0) {
          // 没写 font-size 就走继承：由基类 `.mx-input`（1rem）或父级决定，不在本源文本可判范围内。
          continue;
        }
        for (const size of sizes) {
          if (size.px < 16) {
            violations.push(
              `${file.split('/src/mobile/')[1]} → ${rule.selector} 的 ${size.raw}（= ${size.px}px）`,
            );
          }
        }
      }
    }
    expect(violations).toEqual([]);
  });

  it('#522 点名的 5 处选择器都还在，且字号都是 1rem（防「把规则整条删掉」当修复）', () => {
    const expected: Array<[string, string]> = [
      ['components/chat/MobileChatComposer.vue', '.mx-composer__input'],
      ['components/settings/panels/models/ModelForm.vue', '.mx-kv-row__input'],
      ['components/settings/panels/ThirdPartyPanel.vue', '.mx-kv-row__input'],
      ['components/settings/panels/teams/TeamOrgTree.vue', '.mx-kv-row__select'],
      ['components/settings/panels/teams/TeamOrgTree.vue', '.mx-org-textarea'],
    ];
    for (const [relative, selector] of expected) {
      const file = join(MOBILE_DIR, relative);
      const rule = parseRules(file, styleBlocks(readFileSync(file, 'utf8'))).find(
        (item) => item.selector === selector,
      );
      expect(rule, `${relative} 里找不到 ${selector}`).toBeDefined();
      expect(fontSizesIn(rule!.body).map((size) => size.raw), `${relative} ${selector}`).toEqual([
        '1rem',
      ]);
    }
  });
});

describe('#522 ②横屏左右安全区', () => {
  const mobileCss = readFileSync(join(MOBILE_DIR, 'styles', 'mobile.css'), 'utf8');

  it('--mx-safe-left / --mx-safe-right 取自 env()，且回落值必须是 0px（无刘海设备不多出空白）', () => {
    expect(stripComments(mobileCss)).toContain('--mx-safe-left: env(safe-area-inset-left, 0px);');
    expect(stripComments(mobileCss)).toContain('--mx-safe-right: env(safe-area-inset-right, 0px);');
  });

  it('应用壳 .mx-app 用这两个变量内缩（顶栏/页面/底栏/输入区都在正常流里，一处覆盖全部）', () => {
    const app = parseRules(join(MOBILE_DIR, 'MobileApp.vue'), styleBlocks(
      readFileSync(join(MOBILE_DIR, 'MobileApp.vue'), 'utf8'),
    )).find((rule) => rule.selector === '.mx-app');
    expect(app, 'MobileApp.vue 里找不到 .mx-app').toBeDefined();
    expect(app!.body).toMatch(/padding-left:\s*var\(--mx-safe-left\)/);
    expect(app!.body).toMatch(/padding-right:\s*var\(--mx-safe-right\)/);
  });

  it('每一个铺满视口的固定覆盖层（position:fixed + inset:0 / 其底部面板）都让开了左右安全区', () => {
    // 固定层不在 .mx-app 这个盒子里（fixed 相对视口），必须各自处理：
    // 覆盖层本身（背景/蒙版要铺满，内容靠 padding 内缩）或它内部那块全宽面板。
    const overlays: Array<[string, string]> = [
      ['components/MobileNewRoomSheet.vue', '.mx-sheet__panel'],
      ['components/settings/panels/ResourcesPanel.vue', '.mx-preview-overlay'],
      ['pages/MobileChatPage.vue', '.mx-chat-drawer-overlay'],
    ];
    for (const [relative, selector] of overlays) {
      const file = join(MOBILE_DIR, relative);
      const rule = parseRules(file, styleBlocks(readFileSync(file, 'utf8'))).find(
        (item) => item.selector === selector,
      );
      expect(rule, `${relative} 里找不到 ${selector}`).toBeDefined();
      expect(rule!.body, `${relative} ${selector}`).toMatch(/padding-left:\s*(calc\()?[^;]*--mx-safe-left/);
      expect(rule!.body, `${relative} ${selector}`).toMatch(/padding-right:\s*(calc\()?[^;]*--mx-safe-right/);
    }
  });

  it('viewfinder：mobile.html 必须带 viewport-fit=cover，否则 env() 恒为 0（横屏仍是黑边）', () => {
    const html = readFileSync(join(SRC_DIR, '..', 'mobile.html'), 'utf8');
    expect(html).toMatch(/name="viewport"[^>]*viewport-fit=cover/);
  });
});
