import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import MobileNewRoomSheet from '../components/MobileNewRoomSheet.vue';
import i18n from '../../i18n';
import type { AgentInfo } from '../../types';

/**
 * #523：底部弹层的 iOS sheet 范式。
 *
 * 断言的是**可复现的交互结果**，不是「我加了哪些属性」：
 * Escape 关、下滑够距离关、下拉不够不关、焦点进得来出不去（Tab 循环）、关掉后焦点回原位。
 * 同时守一条边界：原有的两个关闭路径（关闭按钮 / scrim）不能被新范式挤掉。
 */
vi.mock('../../api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api')>()),
  createTeamRoom: vi.fn().mockResolvedValue({ room_name: '新房间' }),
}));

const agents: AgentInfo[] = [
  { id: 6, name: 'mock_dev', i18n: { 'zh-CN': { display_name: '小马哥' } }, model: 'primary@system', status: 'active' },
  { id: 8, name: 'gtsp_test', i18n: { 'zh-CN': { display_name: 'gtsp 测试' } }, model: 'primary@system', status: 'active' },
];

function mountSheet() {
  return mount(MobileNewRoomSheet, {
    props: { teamId: 2, agents },
    global: { plugins: [i18n] },
    attachTo: document.body,
  });
}

/** happy-dom 没有 TouchEvent 构造器，手工造事件并挂 `touches`。 */
function touch(element: Element, type: string, clientY: number): Event {
  const event = new Event(type, { bubbles: true, cancelable: true });
  Object.defineProperty(event, 'touches', {
    value: type === 'touchend' || type === 'touchcancel' ? [] : [{ clientY }],
  });
  element.dispatchEvent(event);
  return event;
}

beforeEach(() => {
  document.body.innerHTML = '';
});

describe('弹层 iOS sheet 范式（#523）', () => {
  it('对话框语义 + 拖拽条 + 打开即把焦点放进面板', async () => {
    const sheet = mountSheet();
    await flushPromises();

    const dialog = sheet.find('[role="dialog"]');
    expect(dialog.exists()).toBe(true);
    expect(dialog.attributes('aria-modal')).toBe('true');
    expect(sheet.find('.mx-sheet__grabber').exists()).toBe(true);

    // 焦点落在面板自身（tabindex=-1），**不**自动聚焦输入框：
    // iOS 上聚焦输入框会立刻弹键盘，而键盘遮挡不在本单范围。
    const active = document.activeElement as HTMLElement | null;
    const panel = sheet.find('.mx-sheet__panel').element;
    expect(active).toBe(panel);
    expect(panel.getAttribute('tabindex')).toBe('-1');

    sheet.unmount();
  });

  it('Escape 关闭；焦点不会逃到面板外（Tab 循环）', async () => {
    const sheet = mountSheet();
    await flushPromises();
    const panel = sheet.find('.mx-sheet__panel').element;

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(sheet.emitted('close')).toHaveLength(1);

    // 从最后一个可聚焦元素 Tab → 回到第一个
    // 与 composable 同一套判据（不按布局判可见：happy-dom 里 offsetParent 恒为 null）
    const focusables = Array.from(
      panel.querySelectorAll<HTMLElement>('button, input, [tabindex]:not([tabindex="-1"])'),
    ).filter((element) => !element.hasAttribute('disabled') && element.closest('[aria-hidden="true"]') === null);
    expect(focusables.length).toBeGreaterThan(2);
    const first = focusables[0];
    const last = focusables[focusables.length - 1];

    last.focus();
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true }));
    expect(document.activeElement).toBe(first);

    // Shift+Tab 从第一个 → 最后一个
    window.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'Tab', shiftKey: true, bubbles: true, cancelable: true }),
    );
    expect(document.activeElement).toBe(last);

    // 焦点被外部抢走时，Tab 会把焦点拉回面板内（否则会逃到背后的页面）
    (document.body as HTMLElement).focus();
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true }));
    expect(panel.contains(document.activeElement)).toBe(true);

    sheet.unmount();
  });

  it('下滑超过阈值才关；不够则回弹、不误关', async () => {
    const sheet = mountSheet();
    await flushPromises();
    const panel = sheet.find('.mx-sheet__panel').element;

    // 不够：40px
    touch(panel, 'touchstart', 100);
    touch(panel, 'touchmove', 140);
    touch(panel, 'touchend', 140);
    expect(sheet.emitted('close')).toBeUndefined();

    // 够：120px
    touch(panel, 'touchstart', 100);
    touch(panel, 'touchmove', 220);
    touch(panel, 'touchend', 220);
    expect(sheet.emitted('close')).toHaveLength(1);

    sheet.unmount();
  });

  it('内层已经滚起来时不接管手势（不能把「往回翻列表」当成关闭）', async () => {
    const sheet = mountSheet();
    await flushPromises();
    const panel = sheet.find('.mx-sheet__panel').element;
    Object.defineProperty(panel, 'scrollTop', { value: 120, configurable: true, writable: true });

    touch(panel, 'touchstart', 100);
    const move = touch(panel, 'touchmove', 260);
    touch(panel, 'touchend', 260);

    expect(sheet.emitted('close')).toBeUndefined();
    // 没接管 ⇒ 不能 preventDefault，否则内层滚动会被吃掉
    expect(move.defaultPrevented).toBe(false);

    sheet.unmount();
  });

  it('原有的两个关闭路径仍在（关闭按钮 / scrim）', async () => {
    const sheet = mountSheet();
    await flushPromises();

    await sheet.find('.mx-sheet__close').trigger('click');
    expect(sheet.emitted('close')).toHaveLength(1);

    await sheet.find('.mx-sheet__scrim').trigger('click');
    expect(sheet.emitted('close')).toHaveLength(2);

    sheet.unmount();
  });

  it('关闭后焦点回到打开前的元素（不是 body）', async () => {
    const trigger = document.createElement('button');
    trigger.textContent = '新建对话';
    document.body.appendChild(trigger);
    trigger.focus();
    expect(document.activeElement).toBe(trigger);

    const sheet = mountSheet();
    await flushPromises();
    expect(document.activeElement).not.toBe(trigger);

    sheet.unmount();
    expect(document.activeElement).toBe(trigger);
  });
});
