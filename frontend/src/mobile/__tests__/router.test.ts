import { describe, expect, it } from 'vitest';
import mobileRouter from '../router';

/**
 * 手机端路由骨架的判据（#479）：
 * 三个路由真的存在、能带参、详情页对 tab 的约定是对的。
 * 这里只解析路由表，不挂载组件 —— 组件加载另有构建与真机截图验证。
 */
describe('mobile router', () => {
  it('会话列表 / 聊天 / 设置三条路由都注册了', () => {
    const names = mobileRouter.getRoutes().map((route) => route.name);
    expect(names).toContain('mobile-rooms');
    expect(names).toContain('mobile-chat');
    expect(names).toContain('mobile-settings');
  });

  it('聊天页可通过带房间 id 的路径直达，并把 roomId 作为参数带出来', () => {
    const resolved = mobileRouter.resolve('/rooms/42');
    expect(resolved.name).toBe('mobile-chat');
    expect(resolved.params.roomId).toBe('42');
  });

  it('非数字房间 id 不吞进聊天页（回到列表兜底）', () => {
    const resolved = mobileRouter.resolve('/rooms/not-a-number');
    expect(resolved.name).not.toBe('mobile-chat');
  });

  it('聊天页隐藏底部 tab，列表/设置页显示 tab', () => {
    expect(mobileRouter.resolve('/rooms/42').meta.hideTabBar).toBe(true);
    expect(mobileRouter.resolve('/rooms').meta.hideTabBar).toBeUndefined();
    expect(mobileRouter.resolve('/settings').meta.hideTabBar).toBeUndefined();
  });

  it('tab 归属：聊天页属于 rooms 这一支', () => {
    expect(mobileRouter.resolve('/rooms/42').meta.tab).toBe('rooms');
    expect(mobileRouter.resolve('/settings').meta.tab).toBe('settings');
  });

  // #506：这一例要动态 import 整棵 PC 路由表（会 transform 大量页面组件），在受限容器里
  // 实测 5012 / 5022ms，紧贴 vitest 默认 5000ms 上限而偶发超时红（约 1/6）。
  // 此处**只放宽等待上限**：断言内容、断言数量、被测对象一字未改；
  // 真实卡死（永不 resolve）仍会在 15000ms 处变红，不会被吞成绿。
  it('PC 路由表不会被手机端复用（两条独立定义）', async () => {
    const pcRouter = (await import('../../router')).default;
    const pcNames = pcRouter.getRoutes().map((route) => route.name);
    expect(pcNames).not.toContain('mobile-rooms');
    expect(mobileRouter.getRoutes().map((route) => route.name)).not.toContain('console');
  }, 15000);
});
