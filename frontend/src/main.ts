import { createApp } from 'vue';
import App from './App.vue';
import router from './router';
import i18n, { syncLanguageFromBackend } from './i18n';
import { setApiBaseUrl } from './api';
import { setToken } from './authStore';
import {
  hasOverlayTitlebar,
  hasWindowsCustomTitlebar,
  isTauri,
  syncWindowsTitlebarTheme,
} from './utils/platform';
import { logDesktopMountedState, setupDesktopLogging } from './utils/desktopLog';
import { readStorageItem } from './utils/storage';
import {
  frontendLogBridgeEnabledFromRuntimeConfig,
  setFrontendLogBridgeEnabled,
  setupFrontendLogBridge,
} from './utils/frontendLogBridge';
import '@fortawesome/fontawesome-free/css/fontawesome.min.css';
import '@fortawesome/fontawesome-free/css/solid.min.css';
import './theme/tokens.css';
import './style.css';

// macOS 覆盖式标题栏：尽早打标，避免首帧先按原生标题栏布局再跳变。
if (hasOverlayTitlebar()) {
  document.documentElement.classList.add('macos-overlay-titlebar');
}

// Windows 无边框窗口：尽早打标并同步主题色，避免首帧出现布局跳变和系统默认边框色。
if (hasWindowsCustomTitlebar()) {
  const mode = readStorageItem('theme-mode') === 'light' ? 'light' : 'dark';
  document.documentElement.classList.add('windows-custom-titlebar');
  document.documentElement.dataset.theme = mode;
  syncWindowsTitlebarTheme(mode);
}

/** 桌面模式：挂载前注入后端地址与内存态 token。 */
async function loadDesktopRuntime(): Promise<void> {
  const { invoke } = await import('@tauri-apps/api/core');
  const [url, token] = await Promise.all([
    invoke<string>('get_backend_url'),
    invoke<string>('get_auth_token'),
  ]);
  if (url) {
    setApiBaseUrl(url);
  }
  if (token) {
    setToken(token, { persist: false });
  }
}

async function bootstrap(): Promise<void> {
  // 最先装前端日志桥：白屏类问题最需要的就是启动最早期那几行，任何 await 之后
  // 再装都会漏掉它们。此时开关通常还没答案（浏览器要等 /system/status.json），
  // 桥会先攒队列不发报文。
  setupFrontendLogBridge();
  // 桌面形态 Rust 已在页面脚本前注入 frontendDebug，可提前定态；浏览器返回 null。
  setFrontendLogBridgeEnabled(frontendLogBridgeEnabledFromRuntimeConfig());

  if (isTauri()) {
    setupDesktopLogging();
    try {
      await loadDesktopRuntime();
    } catch (error) {
      console.error('Failed to load desktop runtime config:', error);
    }
  }

  // 必须在 base 注入之后：内部会请求 /system/status.json
  await syncLanguageFromBackend();
  createApp(App).use(router).use(i18n).mount('#app');

  if (isTauri()) {
    logDesktopMountedState();
  }
}

void bootstrap().catch((error) => {
  console.error('[boot] bootstrap failed', error);
});
