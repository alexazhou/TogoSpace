import { createRouter, createWebHashHistory } from 'vue-router';
import MobileRoomListPage from './pages/MobileRoomListPage.vue';

/**
 * 手机端自己的路由表 —— 与 PC 的 `src/router.ts` 是两套定义，只共享底层模块。
 *
 * 为什么用 hash 路由：`mobile.html` 可能被直接以静态文件方式打开（file:// 或
 * 任意子路径），history 模式在那种场景下刷新会 404；PC 侧出于 Tauri 自定义协议
 * 也是同样的选择。
 *
 * 层级：列表 / 任务 / 设置（三个平级 tab）→ 聊天（叠在列表之上的详情页，隐藏 tab，可返回）。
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
      path: '/tasks',
      name: 'mobile-tasks',
      // 与设置页一样按需加载：列表页首屏不必带上任务页代码。
      component: () => import('./pages/MobileTasksPage.vue'),
      meta: { tab: 'tasks' },
    },
    {
      // #502：任务详情。与列表同一组件（`taskId` 由路由 prop 传入），只是多一层路由级别，
      // 才能用 `hideTabBar` 把底部 tab 隐掉——`MobileApp.vue` 只认 route meta 这一个通道。
      path: '/tasks/:taskId(\\d+)',
      name: 'mobile-task-detail',
      component: () => import('./pages/MobileTasksPage.vue'),
      props: (route) => ({ taskId: Number(route.params.taskId) }),
      meta: { tab: 'tasks', hideTabBar: true },
    },
    {
      path: '/settings',
      name: 'mobile-settings',
      component: () => import('./pages/MobileSettingsPage.vue'),
      meta: { tab: 'settings' },
    },
    {
      // #514：Agent 活动卡片。叠在当前 tab 之上的一层（隐藏底部 tab），
      // 从聊天页点发送者头像进入，`router.back()` 回到原房间。
      // `tab: 'rooms'` 只是兜底值——`hideTabBar` 为真时底部 tab 不渲染，不影响高亮。
      path: '/agents/:agentId(\\d+)',
      name: 'mobile-agent-card',
      component: () => import('./pages/MobileAgentCardPage.vue'),
      props: (route) => ({ agentId: Number(route.params.agentId) }),
      meta: { tab: 'rooms', hideTabBar: true },
    },
    {
      // 未知路径回到列表，避免深链把用户留在空屏。
      path: '/:pathMatch(.*)*',
      redirect: () => ({ name: 'mobile-rooms' }),
    },
  ],
});

export default mobileRouter;
