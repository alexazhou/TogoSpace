import { describe, expect, it } from 'vitest';
import mobileRouter from '../router';

/**
 * #502 详情页的路由级判据（单独成文件：只解析路由表，不挂载页面）。
 *
 * 为什么单独放：页面测试要挂载真组件、加载 api/selectors/页面依赖树，
 * 再顺带 import 一份路由表依赖树，会让并行跑全量时的峰值负载明显上升
 * （实测把既有 `router.test.ts` 里「PC 路由表动态 import」那例顶过 5s 阈值）。
 * 这里只做纯解析，代价最小。
 */
describe('mobile router · 任务详情', () => {
  it('详情路由带 hideTabBar（详情页全屏，不留底部 tab），列表路由不受影响', () => {
    const routes = mobileRouter.getRoutes();
    const detail = routes.find((route) => route.name === 'mobile-task-detail');
    expect(detail).toBeTruthy();
    expect(detail?.path).toBe('/tasks/:taskId(\\d+)');
    expect(detail?.meta.hideTabBar).toBe(true);
    expect(detail?.meta.tab).toBe('tasks');

    const list = routes.find((route) => route.name === 'mobile-tasks');
    expect(list?.meta.hideTabBar).toBeUndefined();
  });

  it('`/tasks/<数字>` 真能解析到详情路由，非数字不会误命中（用路由解析互校 path 写法，避免断言与实现同错）', () => {
    const hit = mobileRouter.resolve('/tasks/101');
    expect(hit.name).toBe('mobile-task-detail');
    expect(hit.params.taskId).toBe('101');
    expect(hit.meta.hideTabBar).toBe(true);

    expect(mobileRouter.resolve('/tasks/abc').name).not.toBe('mobile-task-detail');
  });

  it('路由级 props 把路径参数转成数字 taskId（页面本身不解析路径）', () => {
    const detail = mobileRouter.getRoutes().find((route) => route.name === 'mobile-task-detail');
    // `getRoutes()` 是规范化后的记录：命名视图缺省时 props 被收成 `{ default: fn }`
    const raw = detail?.props as unknown;
    const propsFn = typeof raw === 'function'
      ? (raw as (route: { params: Record<string, string> }) => { taskId: number })
      : (raw as { default?: (route: { params: Record<string, string> }) => { taskId: number } })?.default;
    expect(typeof propsFn).toBe('function');
    expect(propsFn!({ params: { taskId: '7' } })).toEqual({ taskId: 7 });
  });

  it('列表路由保持原样，仍可解析', () => {
    expect(mobileRouter.resolve('/tasks').name).toBe('mobile-tasks');
  });
});
