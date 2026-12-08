import { createApp } from 'vue';
import MobileApp from './MobileApp.vue';
import mobileRouter from './router';
import i18n, { syncLanguageFromBackend } from '../i18n';
import {
  frontendLogBridgeEnabledFromRuntimeConfig,
  setFrontendLogBridgeEnabled,
  setupFrontendLogBridge,
} from '../utils/frontendLogBridge';
import { installThemeColorSync } from './utils/themeColor';
import { resolveStoredTheme } from './composables/useMobileTheme';
import '../theme/tokens.css';
import './styles/mobile.css';
// #512：设置分区面板共用控件样式（.mx-btn / .mx-field / .mx-metric …），
// 与 mobile.css 同一条边界（只放控件级别，分区排版在各面板 scoped style 里）。
import './styles/panels.css';

// 主题：读手机端自己的键（`mobile-theme-mode`，三态），首次没有该键时继承 PC 的 `theme-mode`；
// 解析规则与 `useMobileTheme` 是同一份实现（`resolveStoredTheme`），避免两处各写一套。
// 只影响 data-theme，不引入 PC 的 style.css，避免两套样式互相污染。
document.documentElement.dataset.theme = resolveStoredTheme();
// 让 `<meta name="theme-color">` 跟随 data-theme（#494）：PWA standalone 下这条决定
// 状态栏那条区域的颜色；装成 standalone 后「切主题 → 顶部系统区同色」靠它。
installThemeColorSync();

async function bootstrap(): Promise<void> {
  // 与 PC 一致：日志桥先装，白屏类问题才能留下启动早期日志。
  setupFrontendLogBridge();
  setFrontendLogBridgeEnabled(frontendLogBridgeEnabledFromRuntimeConfig());

  // 语言来自后端 /system/status.json（复用同一个 api 层与 i18n 实例）。
  await syncLanguageFromBackend();

  createApp(MobileApp).use(mobileRouter).use(i18n).mount('#app');
}

void bootstrap().catch((error) => {
  console.error('[mobile][boot] bootstrap failed', error);
});
