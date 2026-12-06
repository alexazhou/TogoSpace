import { createApp } from 'vue';
import MobileApp from './MobileApp.vue';
import mobileRouter from './router';
import i18n, { syncLanguageFromBackend } from '../i18n';
import {
  frontendLogBridgeEnabledFromRuntimeConfig,
  setFrontendLogBridgeEnabled,
  setupFrontendLogBridge,
} from '../utils/frontendLogBridge';
import { readStorageItem } from '../utils/storage';
import { installThemeColorSync } from './utils/themeColor';
import '../theme/tokens.css';
import './styles/mobile.css';

// 主题跟随 PC 用的同一个存储键（'theme-mode'），默认暗色；只影响 data-theme，
// 不引入 PC 的 style.css，避免两套样式互相污染。
const themeMode = readStorageItem('theme-mode') === 'light' ? 'light' : 'dark';
document.documentElement.dataset.theme = themeMode;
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
