import { describe, expect, it, vi, afterEach } from 'vitest';
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils';
import i18n from '../../../i18n';
import QuickInitModal from '../../layout/QuickInitModal.vue';
import AgentTaskDetailModal from '../../agent/AgentTaskDetailModal.vue';
import ThirdPartyServicesSection from '../../settings/ThirdPartyServicesSection.vue';
import type { AgentTask } from '../../../types';

/**
 * #398 阶段二-4：3 个手写 `position: fixed; inset: 0` 遮罩迁到 ui/ModalDialog 后的行为等价性。
 *
 * 判据沿用 modalMigrationContract.test.ts（#213）那 6 项：遮罩自点击 / 点面板不关闭 /
 * 不多渲染 dialog 包裹层与 head / Esc 不关闭 / 不抢焦点 / 不锁 body 滚动，并逐弹窗核对
 * 迁移前写死在各自 CSS 里的遮罩视觉参数（padding / 底色 / blur / z-index）。
 *
 * 视觉参数对照（迁移前 → 迁移后）：
 * | 弹窗 | padding | background | blur | z-index |
 * |---|---|---|---|---|
 * | ThirdPartyServicesSection `.test-dialog-overlay` | 20px（各宽度都是 20px；ModalDialog 的 ≤640px 12px 用 !important 压回） | rgba(6, 10, 16, 0.56) | blur(10px) | 80 |
 * | QuickInitModal `.quick-init-overlay` | 28px（≤640px 为 12px，同样用 !important 覆盖 inline） | rgba(6, 10, 16, 0.62) | blur(10px) | 70 |
 * | AgentTaskDetailModal `.task-detail-overlay` | 28px（≤640px 为 12px，同上） | rgba(112, 133, 160, 0.16) | blur(4px) | 60 |
 *
 * 窄屏那两条 `:global(...) { padding: … !important }` 是 jsdom 咬不到的（不跑媒体查询），
 * 因此下面另有一个「源级」用例直接读 .vue 源码断言这三条规则仍在——删掉任何一条都会红。
 */

const { getTaskDetailMock, getTaskEventsPageMock, getThirdPartyServicesConfigMock } = vi.hoisted(() => ({
  getTaskDetailMock: vi.fn(),
  getTaskEventsPageMock: vi.fn(),
  getThirdPartyServicesConfigMock: vi.fn(),
}));

vi.mock('../../../api', () => ({
  getTaskDetail: getTaskDetailMock,
  getTaskEventsPage: getTaskEventsPageMock,
  getProviderPresets: vi.fn(async () => ({})),
  testLlmProvider: vi.fn(async () => ({})),
  quickInit: vi.fn(async () => ({})),
  getThirdPartyServicesConfig: getThirdPartyServicesConfigMock,
  saveThirdPartyServicesConfig: vi.fn(async () => ({})),
  testDeepSeekSearchService: vi.fn(async () => ({})),
  testXiaomiMimoSearchService: vi.fn(async () => ({})),
}));

vi.mock('../../../realtime/wsClient', () => ({
  subscribeRealtimeEvents: () => () => {},
}));

function task(overrides: Partial<AgentTask> = {}): AgentTask {
  return {
    id: 398,
    team_id: 1,
    title: '重构任务',
    description: '',
    assignee_id: 2,
    creator_id: 1,
    reviewer_id: null,
    status: 'IN_PROGRESS',
    priority: 'HIGH',
    parent_id: null,
    depends_on: [],
    room_id: null,
    created_at: '2026-11-29 00:00:00',
    updated_at: '2026-11-29 00:00:00',
    depends_on_details: [],
    ...overrides,
  };
}

function queryOverlay(): HTMLElement | null {
  return document.body.querySelector('.ui-modal__overlay');
}

async function mountQuickInit(): Promise<VueWrapper> {
  const wrapper = mount(QuickInitModal, { global: { plugins: [i18n] }, attachTo: document.body });
  await flushPromises();
  return wrapper;
}

async function mountTaskDetail(): Promise<VueWrapper> {
  const t = task();
  getTaskDetailMock.mockResolvedValue(t);
  getTaskEventsPageMock.mockResolvedValue({ events: [], total: 0 });
  const wrapper = mount(AgentTaskDetailModal, {
    props: {
      taskId: t.id,
      task: t,
      creatorLabel: '创建人',
      assigneeLabel: '处理人',
      reviewerLabel: '验收人',
      roomLabel: '房间',
      actorLabel: (id: number) => `agent-${id}`,
    },
    global: { plugins: [i18n] },
    attachTo: document.body,
  });
  await flushPromises();
  return wrapper;
}

async function mountThirdParty(): Promise<VueWrapper> {
  getThirdPartyServicesConfigMock.mockResolvedValue({
    third_party_services: {
      default_service: { search: 'deepseek' },
      deepseek: { enabled: true, api_key: 'k' },
      xiaomi_mimo: { enabled: false, api_key: '' },
    },
  });
  const wrapper = mount(ThirdPartyServicesSection, {
    props: { breadcrumbItems: [], detailService: 'deepseek' },
    global: { plugins: [i18n] },
    attachTo: document.body,
  });
  await flushPromises();
  // 进入「服务详情」视图后才有测试按钮，点它才会把 showTestDialog 打开（等价于用户操作路径）
  const label = i18n.global.t('settings.thirdParty.testButton');
  const trigger = wrapper.findAll('button').find((btn) => btn.text() === label);
  expect(trigger, `找不到「${label}」按钮，无法打开测试弹窗`).toBeTruthy();
  await trigger!.trigger('click');
  await flushPromises();
  return wrapper;
}

afterEach(() => {
  document.body.innerHTML = '';
  document.body.style.overflow = '';
});

describe('阶段二-4：迁到 ModalDialog 的 3 个弹窗行为等价', () => {
  it('ThirdPartyServicesSection：遮罩由 ModalDialog 提供，视觉参数与迁移前一致', async () => {
    await mountThirdParty();
    const ov = queryOverlay();
    expect(ov, '未渲染 .ui-modal__overlay').not.toBeNull();
    expect(ov!.querySelector('.ui-modal__dialog')).toBeNull();
    expect(ov!.querySelector('.ui-modal__head')).toBeNull();
    // padding 未传 ⇒ 走 .ui-modal__overlay 默认 20px（= 迁移前 .test-dialog-overlay 的值）；
    // ≤640px 时 ModalDialog 会降到 12px，靠组件样式区的 :global(.test-dialog-overlay) !important 压回 20px。
    expect(ov!.style.padding).toBe('');
    expect(ov!.classList.contains('test-dialog-overlay')).toBe(true);
    expect(ov!.style.background).toContain('rgba(6, 10, 16, 0.56)');
    expect(ov!.style.backdropFilter).toBe('blur(10px)');
    expect(ov!.style.zIndex).toBe('80');
  });

  it('ThirdPartyServicesSection：遮罩自点击关闭，点面板内容不关闭', async () => {
    await mountThirdParty();
    await (queryOverlay()!.firstElementChild as HTMLElement).click();
    expect(queryOverlay(), '点面板内容却关掉了弹窗').not.toBeNull();
    queryOverlay()!.click();
    await flushPromises();
    expect(queryOverlay(), '遮罩点击未关闭').toBeNull();
  });

  it('QuickInitModal：遮罩参数与迁移前一致，且未新增「遮罩点击关闭」', async () => {
    const wrapper = await mountQuickInit();
    const ov = queryOverlay()!;
    expect(ov.querySelector('.ui-modal__dialog')).toBeNull();
    expect(ov.style.padding).toBe('28px');
    expect(ov.style.background).toBe('rgba(6, 10, 16, 0.62)');
    expect(ov.style.backdropFilter).toBe('blur(10px)');
    expect(ov.style.zIndex).toBe('70');
    // 保留原 class 名，供 ≤640px 的 `padding: 12px !important` 媒体查询命中
    expect(ov.classList.contains('quick-init-overlay')).toBe(true);

    ov.click();
    await flushPromises();
    expect(wrapper.emitted('close'), '迁移前遮罩无点击关闭语义，不得新增').toBeFalsy();
    expect(queryOverlay(), '点击遮罩后弹窗消失，属新增行为').not.toBeNull();
  });

  it('QuickInitModal：点面板内容不关闭', async () => {
    const wrapper = await mountQuickInit();
    await (queryOverlay()!.firstElementChild as HTMLElement).click();
    expect(wrapper.emitted('close')).toBeFalsy();
  });

  it('AgentTaskDetailModal：遮罩参数与迁移前一致，遮罩自点击关闭、点面板不关闭', async () => {
    const wrapper = await mountTaskDetail();
    const ov = queryOverlay()!;
    expect(ov.querySelector('.ui-modal__dialog')).toBeNull();
    expect(ov.style.padding).toBe('28px');
    expect(ov.style.background).toBe('rgba(112, 133, 160, 0.16)');
    expect(ov.style.backdropFilter).toBe('blur(4px)');
    expect(ov.style.zIndex).toBe('60');
    expect(ov.classList.contains('task-detail-overlay')).toBe(true);

    await (ov.firstElementChild as HTMLElement).click();
    expect(wrapper.emitted('close'), '点面板内容却触发了 close').toBeFalsy();

    queryOverlay()!.click();
    await flushPromises();
    expect(wrapper.emitted('close'), '遮罩点击未触发 close').toHaveLength(1);
  });

  for (const [name, mountFn] of [
    ['QuickInitModal', mountQuickInit],
    ['AgentTaskDetailModal', mountTaskDetail],
  ] as const) {
    it(`${name}：Esc 不关闭、不抢焦点、不锁 body 滚动（迁移前后都无此行为，不得新增）`, async () => {
      const wrapper = await mountFn();
      for (const key of ['Escape', 'Esc']) {
        document.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true }));
        window.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true }));
      }
      await flushPromises();
      expect(wrapper.emitted('close'), `${name} 新增了 Esc 关闭行为`).toBeFalsy();
      expect(document.activeElement, `${name} 打开后焦点被移走`).toBe(document.body);
      expect(document.body.style.overflow, `${name} 打开后锁了 body 滚动`).toBe('');
    });
  }
});

describe('阶段二-4：窄屏遮罩内边距（jsdom 不跑媒体查询，改由源级断言守护）', () => {
  const CASES = [
    {
      file: '../../settings/ThirdPartyServicesSection.vue',
      overlayClass: 'test-dialog-overlay',
      padding: '20px',
      why: '迁移前 .test-dialog-overlay 各宽度都是 20px',
    },
    {
      file: '../../layout/QuickInitModal.vue',
      overlayClass: 'quick-init-overlay',
      padding: '12px',
      why: '迁移前 ≤640px 是 12px',
    },
    {
      file: '../../agent/AgentTaskDetailModal.vue',
      overlayClass: 'task-detail-overlay',
      padding: '12px',
      why: '迁移前 ≤640px 是 12px',
    },
  ];

  for (const c of CASES) {
    it(`${c.overlayClass}：遮罩 class 仍挂在 ModalDialog 上，且窄屏 padding 覆盖规则仍在（${c.why}）`, async () => {
      const { readFileSync } = await import('node:fs');
      const raw = readFileSync(decodeURIComponent(new URL(c.file, import.meta.url).pathname), 'utf8');

      expect(raw).toMatch(new RegExp(`overlay-class="${c.overlayClass}"`));
      // 允许声明顺序/空格差异，只咬「选择器 + padding 值 + !important」三要素
      const rule = new RegExp(
        `:global\\(\\.${c.overlayClass}\\)\\s*\\{[^}]*padding:\\s*${c.padding.replace('.', '\\.')}\\s*!important`,
      );
      expect(raw, `${c.overlayClass} 的窄屏 padding 覆盖规则被删了`).toMatch(rule);
    });
  }
});
