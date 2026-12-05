import { createRouter, createWebHashHistory } from 'vue-router';
import MobileRoomListPage from './pages/MobileRoomListPage.vue';

/**
 * 手机端自己的路由表 —— 与 PC 的 `src/router.ts` 是两套定义，只共享底层模块。
 *
 * 为什么用 hash 路由：`mobile.html` 可能被直接以静态文件方式打开（file:// 或
 * 任意子路径），history 模式在那种场景下刷新会 404；PC 侧出于 Tauri 自定义协议
 * 也是同样的选择。
 *
 * 层级：列表（tab）→ 聊天（叠在列表之上的详情页，隐藏 tab，可返回）｜设置（tab）。
 */
const mobileRouter = createRouter({
  history: createWebHashHistory(),
  routes: [
    {
      path: '/',
      redirect: () => ({ name: 'mobile-rooms' }),
    },
    {
      path: '/rooms',
      name: 'mobile-rooms',
      component: MobileRoomListPage,
      meta: { tab: 'rooms' },
    },
    {
      path: '/rooms/:roomId(\\d+)',
      name: 'mobile-chat',
      // 按需加载：进列表页时不必先把聊天页的代码下载下来。
      component: () => import('./pages/MobileChatPage.vue'),
      // 直接把路由参数当 prop 传给页面，页面内不依赖 useRoute 取参，便于单测。
      props: (route) => ({ roomId: Number(route.params.roomId) }),
      meta: { tab: 'rooms', hideTabBar: true },
    },
    {
      path: '/settings',
      name: 'mobile-settings',
      component: () => import('./pages/MobileSettingsPage.vue'),
      meta: { tab: 'settings' },
    },
    {
      // 未知路径回到列表，避免深链把用户留在空屏。
      path: '/:pathMatch(.*)*',
      redirect: () => ({ name: 'mobile-rooms' }),
    },
  ],
});

export default mobileRouter;
