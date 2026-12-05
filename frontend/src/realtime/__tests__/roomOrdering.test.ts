import { describe, expect, it } from 'vitest';
import { applyPinnedChange, controlRoomAgentId, sortRoomsForSidebar } from '../roomOrdering';
import type { AgentInfo, RoomState } from '../../types';

type AgentStub = Pick<AgentInfo, 'id' | 'status'>;

function room(overrides: Partial<RoomState> & { room_id: number }): RoomState {
  return {
    room_name: `room-${overrides.room_id}`,
    i18n: {},
    room_type: 'group',
    state: 'idle',
    need_scheduling: false,
    current_turn_agent_id: null,
    agents: [-1, 1],
    preview: '',
    unread: 0,
    ...overrides,
  };
}

function controlRoom(roomId: number, agentId: number, extra: Partial<RoomState> = {}): RoomState {
  return room({ room_id: roomId, room_type: 'private', agents: [-1, agentId], ...extra });
}

function agent(id: number, status: AgentStub['status']): AgentStub {
  return { id, status };
}

function ids(rooms: RoomState[]): number[] {
  return rooms.map((item) => item.room_id);
}

describe('sortRoomsForSidebar 三段排序', () => {
  it('段1 置顶房间在最上，且按 pin_order 升序（不限房间类型）', () => {
    const rooms = [
      room({ room_id: 1, pin_order: 1 }),
      room({ room_id: 2, pin_order: 0 }),
      controlRoom(3, 1, { pin_order: 2 }),
      room({ room_id: 4, last_message_time: '2025-12-05 10:00:00' }),
    ];

    expect(ids(sortRoomsForSidebar(rooms, [agent(1, 'idle')]))).toEqual([2, 1, 3, 4]);
  });

  it('段2 只有「非置顶的控制房 + 该 Agent 忙碌」，按 last_message_time 倒序', () => {
    const rooms = [
      controlRoom(1, 11, { last_message_time: '2025-12-01 10:00:00' }),
      controlRoom(2, 12, { last_message_time: '2025-12-04 10:00:00' }),
      controlRoom(3, 13, { last_message_time: '2025-12-03 10:00:00' }),
      room({ room_id: 4, type: undefined, last_message_time: '2025-12-05 10:00:00' } as Partial<RoomState> & { room_id: number }),
    ];

    const sorted = sortRoomsForSidebar(rooms, [
      agent(11, 'active'),
      agent(12, 'active'),
      agent(13, 'idle'), // 不忙碌 ⇒ 落段 3
    ]);

    expect(ids(sorted)).toEqual([2, 1, 4, 3]);
  });

  it('段3 里空闲控制房 / 群聊 / 部门房混排，按 last_message_time 倒序', () => {
    const rooms = [
      controlRoom(1, 11, { last_message_time: '2025-12-01 10:00:00' }),
      room({ room_id: 2, room_type: 'group', tags: ['DEPT'], last_message_time: '2025-12-03 10:00:00' }),
      room({ room_id: 3, room_type: 'group', last_message_time: '2025-12-02 10:00:00' }),
    ];

    expect(ids(sortRoomsForSidebar(rooms, [agent(11, 'idle')]))).toEqual([2, 3, 1]);
  });

  it('段内无消息的排段末，并按 room_id 升序兜底', () => {
    const rooms = [
      room({ room_id: 5 }),
      room({ room_id: 3, last_message_time: '2025-12-01 10:00:00' }),
      room({ room_id: 9 }),
      room({ room_id: 1, last_message_time: '2025-12-02 10:00:00' }),
      // 运行时可能收到 null（后端 `last_message_time` 是「该房最后一条消息的时间」，
      // 没有消息时可以是 null）；公共类型当前声明为 `string | undefined`，这里刻意注入
      // null 验证排序对「无值」的容错。不改公共类型：那会扩散到所有消费方，影响面大于收益。
      room({ room_id: 7, last_message_time: null as unknown as string }),
    ];

    expect(ids(sortRoomsForSidebar(rooms, []))).toEqual([1, 3, 5, 7, 9]);
  });

  it('段1 内按 pin_order 排，消息时间与新近度都不参与（手工顺序优先）', () => {
    // 刻意让「序号靠前的那间房消息更旧、且无未读」：如果实现还在拿 last_message_time 排段 1，
    // 结果会变成 [9, 5, 1]；只有真按 pin_order 升序才得到 [1, 5, 9]。
    const rooms = [
      room({ room_id: 1, pin_order: 2, last_message_time: '2025-12-01 10:00:00' }),
      room({ room_id: 5, pin_order: 1, last_message_time: '2025-12-04 10:00:00' }),
      room({ room_id: 9, pin_order: 0 }),
    ];

    expect(ids(sortRoomsForSidebar(rooms, []))).toEqual([9, 5, 1]);
  });

  it('段1 内 pin_order 相同（脏数据）时按 room_id 升序兜底，结果稳定', () => {
    const rooms = [
      room({ room_id: 9, pin_order: 0 }),
      room({ room_id: 1, pin_order: 0 }),
      room({ room_id: 5, pin_order: 0 }),
    ];

    expect(ids(sortRoomsForSidebar(rooms, []))).toEqual([1, 5, 9]);
  });

  it('pin_order = 0 也算置顶（不能用真值判断，0 是合法序号）', () => {
    // 这是 #472 最容易翻车的一处：`if (room.pin_order)` 会把段首那间房当未置顶漏掉。
    const rooms = [
      room({ room_id: 1, pin_order: 0 }),
      room({ room_id: 2, last_message_time: '2025-12-05 10:00:00' }),
    ];

    expect(ids(sortRoomsForSidebar(rooms, []))).toEqual([1, 2]);
  });

  it('取消置顶（pin_order 变 null）后回落，不再占据段 1', () => {
    const pinned = controlRoom(1, 11, { pin_order: 0, last_message_time: '2025-12-01 10:00:00' });
    const other = room({ room_id: 2, last_message_time: '2025-12-04 10:00:00' });

    expect(ids(sortRoomsForSidebar([pinned, other], []))).toEqual([1, 2]);

    const unpinned = { ...pinned, pin_order: null };
    expect(ids(sortRoomsForSidebar([unpinned, other], []))).toEqual([2, 1]);
  });

  it('agent 与 agent 的私聊房（不含 Operator）即使成员忙碌也不进段 2', () => {
    const rooms = [
      room({ room_id: 1, room_type: 'private', agents: [11, 12], last_message_time: '2025-12-01 10:00:00' }),
      room({ room_id: 2, last_message_time: '2025-12-02 10:00:00' }),
    ];

    // 11/12 都 active，但这不是控制房 ⇒ 两间都留在段 3，按消息时间排
    expect(ids(sortRoomsForSidebar(rooms, [agent(11, 'active'), agent(12, 'active')]))).toEqual([2, 1]);
  });

  it('控制房对应的 Agent 不在 agents 列表里 ⇒ 视为不忙碌（宁可不上浮）', () => {
    const rooms = [
      controlRoom(1, 99, { last_message_time: '2025-12-01 10:00:00' }),
      room({ room_id: 2, last_message_time: '2025-12-02 10:00:00' }),
    ];

    expect(ids(sortRoomsForSidebar(rooms, [agent(11, 'active')]))).toEqual([2, 1]);
  });

  it('status 大小写不敏感（后端枚举名 / 前端小写两种都可能出现）', () => {
    const rooms = [
      controlRoom(1, 11, { last_message_time: '2025-12-01 10:00:00' }),
      room({ room_id: 2, last_message_time: '2025-12-02 10:00:00' }),
    ];

    expect(ids(sortRoomsForSidebar(rooms, [{ id: 11, status: 'ACTIVE' as AgentStub['status'] }]))).toEqual([1, 2]);
  });

  it('不修改入参数组与元素', () => {
    const a = room({ room_id: 2, last_message_time: '2025-12-02 10:00:00' });
    const b = room({ room_id: 1, last_message_time: '2025-12-01 10:00:00' });
    const input = [a, b];
    const snapshot = JSON.parse(JSON.stringify(input));

    const sorted = sortRoomsForSidebar(input, []);

    expect(sorted).not.toBe(input);
    expect(ids(input)).toEqual([2, 1]);
    expect(JSON.parse(JSON.stringify(input))).toEqual(snapshot);
  });

  it('空列表返回空列表', () => {
    expect(sortRoomsForSidebar([], [])).toEqual([]);
  });
});

describe('applyPinnedChange（本地按服务端同一规则重排置顶段）', () => {
  function ordersById(rooms: RoomState[]): Record<number, number | null | undefined> {
    return Object.fromEntries(rooms.map((room) => [room.room_id, room.pin_order ?? null]));
  }

  it('新置顶插到段首，其余项顺延（pin_order 0..n-1 密集）', () => {
    const rooms = [
      room({ room_id: 1, pin_order: 0 }),
      room({ room_id: 2, pin_order: 1 }),
      room({ room_id: 3 }),
    ];

    const next = applyPinnedChange(rooms, 3, 0);

    expect(ordersById(next)).toEqual({ 1: 1, 2: 2, 3: 0 });
    // 不修改入参
    expect(ordersById(rooms)).toEqual({ 1: 0, 2: 1, 3: null });
  });

  it('移动：末位搬到首位，整段重编号且不留空洞', () => {
    const rooms = [
      room({ room_id: 1, pin_order: 0 }),
      room({ room_id: 2, pin_order: 1 }),
      room({ room_id: 3, pin_order: 2 }),
    ];

    const next = applyPinnedChange(rooms, 3, 0);

    expect(ids(sortRoomsForSidebar(next, []))).toEqual([3, 1, 2]);
    expect(ordersById(next)).toEqual({ 1: 1, 2: 2, 3: 0 });
  });

  it('移动越界：toIndex 超过段长时钳到末位', () => {
    const rooms = [
      room({ room_id: 1, pin_order: 0 }),
      room({ room_id: 2, pin_order: 1 }),
    ];

    expect(ordersById(applyPinnedChange(rooms, 1, 99))).toEqual({ 1: 1, 2: 0 });
  });

  it('取消置顶：目标回 null，剩余项重编号成 0..n-1', () => {
    const rooms = [
      room({ room_id: 1, pin_order: 0 }),
      room({ room_id: 2, pin_order: 1 }),
      room({ room_id: 3, pin_order: 2 }),
      room({ room_id: 4 }),
    ];

    const next = applyPinnedChange(rooms, 1, null);

    expect(ordersById(next)).toEqual({ 1: null, 2: 0, 3: 1, 4: null });
    // 取消置顶的 1 号房回落段 3（无消息 ⇒ 按 id 升序，排在同样无消息的 4 号之前）
    expect(ids(sortRoomsForSidebar(next, []))).toEqual([2, 3, 1, 4]);
  });
});

describe('controlRoomAgentId', () => {
  it('私聊房 + 含 Operator 才认定为控制房，并返回那个真实 Agent', () => {
    expect(controlRoomAgentId({ room_type: 'private', agents: [-1, 7] })).toBe(7);
  });

  it('群聊 / 缺 Operator / 只有 Operator 都不算控制房', () => {
    expect(controlRoomAgentId({ room_type: 'group', agents: [-1, 7] })).toBeNull();
    expect(controlRoomAgentId({ room_type: 'private', agents: [7, 8] })).toBeNull();
    expect(controlRoomAgentId({ room_type: 'private', agents: [-1] })).toBeNull();
  });
});
