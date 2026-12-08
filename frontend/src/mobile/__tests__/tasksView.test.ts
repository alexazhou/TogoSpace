import { describe, expect, it } from 'vitest';
import type { AgentTask, AgentTaskStatus } from '../../types';
import {
  FETCH_LIMIT,
  PAGE_STEP,
  TASK_FILTERS,
  filterTasks,
  groupTasks,
  isClosedStatus,
  maybeTruncated,
  nextVisibleCount,
  normalizeTaskFilter,
  remainingCount,
  resolveAgentName,
  stripMarkdownSymbols,
  taskFilterCounts,
  taskOwnerName,
  taskReviewerName,
  taskStatusTone,
  visibleSlice,
} from '../components/tasks/taskView';

/**
 * #502 标准 1（列表不丢不重、进行中/已结束可区分）与标准 2（负责人解析）的纯函数判据。
 * 只测派生逻辑，不挂组件——组件只负责把结果画出来。
 */
function task(overrides: Partial<AgentTask> & Pick<AgentTask, 'id' | 'status'>): AgentTask {
  return {
    team_id: 2,
    title: `任务 ${overrides.id}`,
    description: '',
    assignee_id: 0,
    creator_id: 0,
    reviewer_id: null,
    priority: 'NORMAL',
    parent_id: null,
    depends_on: [],
    room_id: null,
    created_at: '2026-12-06T10:00:00',
    updated_at: '2026-12-06T10:00:00',
    ...overrides,
  } as AgentTask;
}

describe('mobile 任务页 · 分组与分批', () => {
  it('只有 DONE / CANCELLED 算已结束，ON_HOLD 仍在办', () => {
    const closed: AgentTaskStatus[] = ['DONE', 'CANCELLED'];
    const open: AgentTaskStatus[] = ['TODO', 'PENDING', 'IN_PROGRESS', 'WAIT_REVIEW', 'REVIEWING', 'ON_HOLD'];
    for (const status of closed) expect(isClosedStatus(status)).toBe(true);
    for (const status of open) expect(isClosedStatus(status)).toBe(false);
  });

  it('分组保持入参顺序（排序口径由后端一份），不在这里重排', () => {
    const list = [
      task({ id: 1, status: 'IN_PROGRESS' }),
      task({ id: 2, status: 'DONE' }),
      task({ id: 3, status: 'WAIT_REVIEW' }),
      task({ id: 4, status: 'CANCELLED' }),
    ];
    const { open, closed } = groupTasks(list);
    expect(open.map((item) => item.id)).toEqual([1, 3]);
    expect(closed.map((item) => item.id)).toEqual([2, 4]);
  });

  it('分批渲染不丢不重：逐批点到底，拼起来的 id 序列恰好等于全量', () => {
    const list = Array.from({ length: 75 }, (_, index) => task({ id: index + 1, status: 'IN_PROGRESS' }));

    let shown = PAGE_STEP;
    const collected: number[] = [];
    for (;;) {
      const visible = visibleSlice(list, shown);
      collected.length = 0;
      collected.push(...visible.map((item) => item.id));
      const remaining = remainingCount(list, shown);
      if (remaining === 0) break;
      shown = nextVisibleCount(shown, list.length);
    }

    expect(collected).toHaveLength(list.length);
    expect(new Set(collected).size).toBe(list.length);
    expect(collected).toEqual(list.map((item) => item.id));
  });

  it('「显示更多」不会越过总数（最后一跳严格夹到 total）', () => {
    expect(nextVisibleCount(0, 5)).toBe(Math.min(PAGE_STEP, 5));
    expect(nextVisibleCount(PAGE_STEP, 32)).toBe(32);
    expect(nextVisibleCount(999, 999)).toBe(999);
    expect(remainingCount([], 30)).toBe(0);
  });

  it('取满后端上限视为可能被截断，没取满则不是', () => {
    expect(maybeTruncated(FETCH_LIMIT)).toBe(true);
    expect(maybeTruncated(FETCH_LIMIT - 1)).toBe(false);
    expect(FETCH_LIMIT).toBe(1000); // 后端 `limit` 夹在 [1, 1000]
  });
});

describe('mobile 任务页 · 负责人解析', () => {
  const nameById = new Map<number, string>([
    [7, 'alice'],
    [8, 'bob'],
  ]);

  it('有 current_owner_name（详情接口才给）时优先用它', () => {
    const item = task({ id: 1, status: 'IN_PROGRESS', assignee_id: 7, current_owner_id: 8, current_owner_name: '李哥' });
    expect(taskOwnerName(item, nameById)).toBe('李哥');
  });

  it('没有 current_owner_name 时按 current_owner_id → assignee_id 依次回落', () => {
    const withOwnerId = task({ id: 2, status: 'IN_PROGRESS', assignee_id: 7, current_owner_id: 8 });
    expect(taskOwnerName(withOwnerId, nameById)).toBe('bob');

    const onlyAssignee = task({ id: 3, status: 'IN_PROGRESS', assignee_id: 7 });
    expect(taskOwnerName(onlyAssignee, nameById)).toBe('alice');
  });

  it('成员表查不到 / id 非法时返回空串（由调用方决定显示什么，不编造名字）', () => {
    expect(taskOwnerName(task({ id: 4, status: 'TODO', assignee_id: 999 }), nameById)).toBe('');
    expect(taskOwnerName(task({ id: 5, status: 'TODO', assignee_id: 0 }), nameById)).toBe('');
    expect(resolveAgentName(-1, nameById)).toBe('');
    expect(resolveAgentName(null, nameById)).toBe('');
  });

  it('审核人为 null 时返回空串（任务可以没有验收节点）', () => {
    expect(taskReviewerName(task({ id: 6, status: 'TODO', reviewer_id: null }), nameById)).toBe('');
    expect(taskReviewerName(task({ id: 7, status: 'TODO', reviewer_id: 8 }), nameById)).toBe('bob');
  });
});

describe('mobile 任务页 · 任务说明的符号清洗', () => {
  it('标题井号、加粗、反引号不会原样丢给用户（标准 2：详情要看得懂）', () => {
    const raw = '## 现状\n手机端只有 **只读列表**，没有 `详情`。\n\n## 要交付\n1. 列表可区分';
    const clean = stripMarkdownSymbols(raw);
    expect(clean).not.toContain('##');
    expect(clean).not.toContain('**');
    expect(clean).not.toContain('`');
    expect(clean).toContain('现状');
    expect(clean).toContain('只读列表');
    expect(clean).toContain('要交付');
    // 段落与换行保留（说明是多行正文，不是一行摘要）
    expect(clean.split('\n').length).toBeGreaterThan(3);
  });

  it('无序列表标记统一成圆点，正文里的普通字符不受影响', () => {
    expect(stripMarkdownSymbols('- 第一条\n- 第二条')).toBe('· 第一条\n· 第二条');
    expect(stripMarkdownSymbols('正常的一段话，含 a*b 与 a#b')).toBe('正常的一段话，含 a*b 与 a#b');
    expect(stripMarkdownSymbols('')).toBe('');
  });
});

describe('mobile 任务页 · 筛选档（#508 定三档，#515 第二档改为「在办」）', () => {
  const sample: AgentTask[] = [
    task({ id: 1, status: 'IN_PROGRESS' }),
    task({ id: 2, status: 'IN_PROGRESS' }),
    task({ id: 3, status: 'WAIT_REVIEW' }),
    task({ id: 4, status: 'REVIEWING' }),
    task({ id: 5, status: 'TODO' }),
    task({ id: 6, status: 'PENDING' }),
    task({ id: 7, status: 'ON_HOLD' }),
    task({ id: 8, status: 'DONE' }),
    task({ id: 9, status: 'CANCELLED' }),
  ];

  it('三档固定、无第四档（加档＝改需求，不在本单自增）', () => {
    expect(TASK_FILTERS).toEqual(['all', 'open', 'review']);
  });

  /**
   * #515 的核心判据：第二档必须与**分组标题**同一口径（未结束）。
   *
   * 修前这里是 `status === 'IN_PROGRESS'`，于是只有 `ON_HOLD`/`TODO`/`PENDING` 任务时，
   * chips 显示 0、分组却写「在办 1 个」——两个数各自真、合起来是矛盾（参考图就是这个形态）。
   */
  it('open = 未结束（含 ON_HOLD/TODO/PENDING）；review = 验收两态；已结束只在 all 里出现', () => {
    expect(filterTasks(sample, 'open').map((item) => item.id)).toEqual([1, 2, 3, 4, 5, 6, 7]);
    expect(filterTasks(sample, 'review').map((item) => item.id)).toEqual([3, 4]);
    expect(filterTasks(sample, 'all')).toHaveLength(sample.length);
    const ids = new Set(filterTasks(sample, 'open').map((i) => i.id));
    expect(ids.has(8) || ids.has(9)).toBe(false);
  });

  it('「在办」档的条数与 groupTasks().open 完全一致（chips 与分组标题不会各算一套）', () => {
    expect(filterTasks(sample, 'open').length).toBe(groupTasks(sample).open.length);
    // 单条 ON_HOLD（参考图 #446 的形态）：旧口径 0 条，新口径 1 条
    const onlyHold = [task({ id: 446, status: 'ON_HOLD' })];
    expect(filterTasks(onlyHold, 'open').map((i) => i.id)).toEqual([446]);
    expect(groupTasks(onlyHold).open).toHaveLength(1);
  });

  it('chip 上的数字与切档后列表条数一致（同一处判定，不会各算一套）', () => {
    const counts = taskFilterCounts(sample);
    for (const filter of TASK_FILTERS) {
      expect(counts[filter], filter).toBe(filterTasks(sample, filter).length);
    }
    expect(counts).toEqual({ all: 9, open: 7, review: 2 });
  });

  it('all 返回浅拷贝：过滤结果被就地排序/裁剪也不会改到入参顺序', () => {
    const original = sample.map((item) => item.id);
    const copy = filterTasks(sample, 'all');
    copy.reverse();
    expect(sample.map((item) => item.id)).toEqual(original);
  });

  it('空列表时三档都是 0，不出现负值或 NaN', () => {
    expect(taskFilterCounts([])).toEqual({ all: 0, open: 0, review: 0 });
    for (const filter of TASK_FILTERS) {
      expect(filterTasks([], filter)).toEqual([]);
    }
  });

  it('query 里的脏值一律收敛到 all；`in_progress` 作为 #508 旧值保留为 open 的别名', () => {
    expect(normalizeTaskFilter(undefined)).toBe('all');
    expect(normalizeTaskFilter('')).toBe('all');
    expect(normalizeTaskFilter('done')).toBe('all');
    expect(normalizeTaskFilter(['review', 'all'])).toBe('review');
    expect(normalizeTaskFilter('open')).toBe('open');
    // 老链接/老书签写的是 in_progress，改名后不能掉回「全部任务」
    expect(normalizeTaskFilter('in_progress')).toBe('open');
    expect(normalizeTaskFilter('review')).toBe('review');
  });

  it('状态 → 视觉档：8 个状态都有档，且颜色语义不共用错档（验收两态同档但文案不同）', () => {
    const tones: Record<AgentTaskStatus, string> = {
      TODO: 'todo',
      PENDING: 'todo',
      IN_PROGRESS: 'running',
      WAIT_REVIEW: 'review',
      REVIEWING: 'review',
      ON_HOLD: 'paused',
      DONE: 'done',
      CANCELLED: 'cancelled',
    };
    for (const [status, tone] of Object.entries(tones)) {
      expect(taskStatusTone(status as AgentTaskStatus), status).toBe(tone);
    }
  });
});
