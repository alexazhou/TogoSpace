import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';

/**
 * #523：iOS HIG P1 的**静态口径**断言。
 *
 * 这里断言的是「样式规则确实写成了那样」——为什么不用 DOM 尺寸：happy-dom 没有布局引擎，
 * `getBoundingClientRect` 全是 0，拿它断言 44×44 只会写出一条永远为真的假判据。
 * 「命中区到底多大」由浏览器里的 hit-test 取证（见交付报告），本文件守的是规则不被人
 * 顺手改回去（比如删掉 `::after`、把 gap 改回 2px）。
 *
 * 规则散在两处：尺寸在各自组件（`.vue` 的 scoped style），命中区扩张在
 * `styles/mobile.css` 的公共规则里——所以查声明时要跨文件并集，只查一个文件会漏。
 */
function parseRules(css: string): Array<{ selectors: string[]; body: string }> {
  // 必须先去掉注释：本单在注释里写了「原来写的是 overscroll-behavior: none」，
  // 不去注释会让「页面级不再一刀切」那条断言被自己的注释判红。
  const stripped = css.replace(/\/\*[\s\S]*?\*\//g, '');
  const rules: Array<{ selectors: string[]; body: string }> = [];
  const pattern = /([^{}]+)\{([^{}]*)\}/g;
  let matched = pattern.exec(stripped);
  while (matched) {
    rules.push({
      selectors: matched[1].split(',').map((item) => item.trim()).filter(Boolean),
      body: matched[2],
    });
    matched = pattern.exec(stripped);
  }
  return rules;
}

/**
 * `.vue` 里只有 `<style>` 段是 CSS；模板里的 `{ ... }`（插值、对象字面量）会让
 * 朴素的花括号切分器切出假规则，表现为「规则明明存在却查不到」。
 */
function styleBlockOf(file: string): string {
  const raw = readFileSync(file, 'utf8');
  const matched = raw.match(/<style[^>]*>([\s\S]*?)<\/style>/);
  return matched ? matched[1] : '';
}

const SOURCES: Record<string, string> = {
  'mobile.css': readFileSync('src/mobile/styles/mobile.css', 'utf8'),
  'MobileTopBar.vue': styleBlockOf('src/mobile/components/MobileTopBar.vue'),
  'MobileNewRoomSheet.vue': styleBlockOf('src/mobile/components/MobileNewRoomSheet.vue'),
  'MobileThemeButton.vue': styleBlockOf('src/mobile/components/MobileThemeButton.vue'),
  'MobileTabBar.vue': styleBlockOf('src/mobile/components/MobileTabBar.vue'),
  'MobileChatPage.vue': styleBlockOf('src/mobile/pages/MobileChatPage.vue'),
  'ThirdPartyPanel.vue': styleBlockOf('src/mobile/components/settings/panels/ThirdPartyPanel.vue'),
  'SettingsToggle.vue': styleBlockOf('src/mobile/components/settings/SettingsToggle.vue'),
};

/** 跨所有来源取「选择器**正好是** selector」的声明块并集。 */
function declarationsOf(selector: string, files = Object.keys(SOURCES)): string {
  return files
    .flatMap((file) => parseRules(SOURCES[file]))
    .filter((rule) => rule.selectors.includes(selector))
    .map((rule) => rule.body)
    .join('\n');
}

const HIT_TARGET_SELECTORS = [
  '.mx-topbar__icon-btn',
  '.mx-back',
  '.mx-theme-btn',
  '.mx-chat__members-btn',
  '.mx-sheet__close',
  '.mx-eye-btn',
];

describe('iOS HIG 触控命中区（#523）', () => {
  it('六类小按钮都用「伪元素撑命中区」而不是放大视觉尺寸', () => {
    for (const selector of HIT_TARGET_SELECTORS) {
      expect(declarationsOf(selector), `${selector} 缺少 position: relative`).toContain('position: relative');
      const slop = declarationsOf(`${selector}::after`);
      expect(slop, `${selector}::after 未撑到 44×44`).toMatch(/width:\s*44px/);
      expect(slop, `${selector}::after 未撑到 44×44`).toMatch(/height:\s*44px/);
      // 居中放大：左右各外扩到 44，不是单向偏到一侧
      expect(slop).toContain('translate(-50%, -50%)');
    }
  });

  it('视觉尺寸没有被顺手放大（顶栏 38 / 关闭 34 / eye 32 / back 40）', () => {
    expect(declarationsOf('.mx-topbar__icon-btn')).toMatch(/width:\s*38px/);
    expect(declarationsOf('.mx-theme-btn')).toMatch(/width:\s*38px/);
    expect(declarationsOf('.mx-chat__members-btn')).toMatch(/width:\s*38px/);
    expect(declarationsOf('.mx-sheet__close')).toMatch(/width:\s*34px/);
    expect(declarationsOf('.mx-eye-btn')).toMatch(/width:\s*32px/);
    expect(declarationsOf('.mx-back')).toMatch(/width:\s*40px/);
  });

  it('顶栏图标之间留出 44px 中心距，避免两个命中区重叠', () => {
    expect(declarationsOf('.mx-topbar__actions')).toMatch(/gap:\s*6px/);
  });

  it('UISwitch 规格的 .mx-toggle 未被改动（31px 高是对的）', () => {
    expect(declarationsOf('.mx-toggle', ['SettingsToggle.vue'])).toMatch(/height:\s*31px/);
  });
});

describe('Tab 标签字号（#523）', () => {
  it('标签 0.7rem → 0.8rem，badge 0.62rem → 0.68rem', () => {
    const item = declarationsOf('.mx-tabbar__item', ['MobileTabBar.vue']);
    const badge = declarationsOf('.mx-tabbar__badge', ['MobileTabBar.vue']);
    expect(item).toMatch(/font-size:\s*0\.8rem/);
    expect(badge).toMatch(/font-size:\s*0\.68rem/);
    // 旧值必须消失，否则「改了但没生效」会被误判成通过
    expect(item).not.toMatch(/font-size:\s*0\.7rem/);
    expect(badge).not.toMatch(/font-size:\s*0\.62rem/);
  });
});

describe('滚动与动效口径（#523 P2）', () => {
  it('页面级不再一刀切 overscroll-behavior: none（回弹手感交回系统）', () => {
    expect(declarationsOf('body', ['mobile.css']), 'html/body 规则里不该再有 overscroll-behavior')
      .not.toContain('overscroll-behavior');
    // 反向对照：整张 mobile.css 里不存在任何 overscroll-behavior: none 的声明
    const noneRules = parseRules(SOURCES['mobile.css'])
      .filter((rule) => /overscroll-behavior:\s*none/.test(rule.body));
    expect(noneRules).toHaveLength(0);
  });

  it('需要锁定的容器各自 contain：列表滚动体 / 弹层面板', () => {
    expect(declarationsOf('.mx-page__body', ['mobile.css'])).toContain('overscroll-behavior-y: contain');
    expect(declarationsOf('.mx-sheet__panel', ['MobileNewRoomSheet.vue'])).toContain('overscroll-behavior: contain');
  });

  it('prefers-reduced-motion 覆盖手机端整棵树，而不是只降级 2 处', () => {
    const css = SOURCES['mobile.css'];
    const reduced = css.match(/@media\s*\(prefers-reduced-motion:\s*reduce\)\s*\{([\s\S]*)$/);
    expect(reduced, '没有 prefers-reduced-motion 块').not.toBeNull();
    const block = reduced![1];
    expect(block).toContain('#app *');
    expect(block).toContain('animation-duration: 0.01ms !important');
    expect(block).toContain('transition-duration: 0.01ms !important');
    // 无限循环动画（骨架屏、连接点脉冲）必须停
    expect(block).toContain('animation-iteration-count: 1 !important');
  });
});
