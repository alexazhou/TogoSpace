"""#516：房间持久化 Operator 的读游标（刷新页面不丢未读）。

口径：
- 存储复用 `rooms.agent_read_index`，Operator 的键是 `"-1"`（= `SpecialAgent.OPERATOR`），
  值语义与 Agent 游标一致：「下一条待读的 seq」。
- 未读 = 房间内 `seq >= 游标` 的消息条数；无游标的房间一律算 0（不点亮历史）。
- Agent 侧（排队 / 注入 / 游标推进）零变化：Operator 游标不进 `RoomMessageStore`。
"""
import os
import sys

import service.agentService as agentService
import service.ormService as ormService
import service.persistenceService as persistenceService
import service.roomService as roomService
from constants import OPERATOR_READ_INDEX_KEY, SpecialAgent
from controller import roomController
from dal.db import gtAgentManager, gtRoomManager, gtRoomMessageManager, gtTeamManager
from model.dbModel.gtAgent import GtAgent
from model.dbModel.gtTeam import GtTeam
from ...base import ServiceTestCase

TEAM = "test_team_516"
OPERATOR_ID = int(SpecialAgent.OPERATOR.value)

if os.name == "posix" and sys.platform == "darwin":
    os.environ.setdefault("OBJC_DISABLE_INITIALIZE_FORK_SAFETY", "YES")


class TestOperatorReadIndex(ServiceTestCase):
    @classmethod
    async def async_setup_class(cls):
        db_path = cls._get_test_db_path()
        await ormService.startup(db_path)
        await persistenceService.startup()
        await agentService.startup()
        await roomService.startup()

        team = await gtTeamManager.save_team(GtTeam(name=TEAM))
        await gtAgentManager.batch_save_agents(
            team.id,
            [
                GtAgent(team_id=team.id, name="alice", role_template_id=0),
                GtAgent(team_id=team.id, name="bob", role_template_id=0),
            ],
        )
        cls.team_id = team.id

    @classmethod
    async def async_teardown_class(cls):
        roomService.shutdown()
        await agentService.shutdown()
        await persistenceService.shutdown()
        await ormService.shutdown()

    # ── 辅助 ────────────────────────────────────────────────

    async def _prepare_room(self, room_name: str, agent_names: tuple[str, ...] = ("alice", "bob")):
        """建一个含 Operator 成员的房间并激活（否则 Operator 无权发消息）。"""
        await self.create_room(TEAM, room_name, list(agent_names))
        agents = await gtAgentManager.get_team_agents_by_names(self.team_id, list(agent_names))
        gt_room = await gtRoomManager.get_room_by_team_and_name(self.team_id, room_name)
        assert gt_room is not None
        gt_room.agent_ids = [OPERATOR_ID, *[agent.id for agent in agents]]
        await gtRoomManager.save_room(gt_room)
        await roomService.load_all_rooms()
        room = roomService.get_room(gt_room.id)
        assert room is not None
        await room.activate_scheduling()
        return room

    @staticmethod
    async def _send(room, count: int, prefix: str = "m") -> int:
        """连发 count 条 Operator 消息，返回最后一条的 seq。"""
        last_seq = -1
        for index in range(count):
            await room.add_message(OPERATOR_ID, f"{prefix}{index}")
            last_seq = room.messages[-1].seq
        return last_seq

    # ── 用例 ────────────────────────────────────────────────

    async def test_cursor_persists_and_unread_survives_reload(self):
        """核心需求：读到最新 → 再来 2 条 → 重新装载（等价刷新）后未读仍是 2。"""
        room = await self._prepare_room("r_persist")
        last_seq = await self._send(room, 3)
        read_index = last_seq + 1

        assert room.mark_operator_read(read_index) is True
        assert room.mark_operator_read(read_index) is False, "同一游标重复标记不应再前进"
        await room.persist_state()

        persisted, _ = await gtRoomManager.get_room_state(room.room_id)
        assert persisted is not None
        assert persisted[OPERATOR_READ_INDEX_KEY] == read_index

        await self._send(room, 2, prefix="after")
        assert await gtRoomMessageManager.count_room_messages_since(room.room_id, read_index) == 2

        # 模拟刷新页面：丢掉内存房间，从 DB 重新装载
        await roomService.load_all_rooms()
        reloaded = roomService.get_room(room.room_id)
        assert reloaded is not None
        assert reloaded.operator_read_index == read_index
        assert roomController._resolve_operator_read_index(reloaded.gt_room, reloaded) == read_index
        assert await roomController._resolve_operator_unread(reloaded.gt_room, reloaded) == 2

    async def test_room_without_cursor_reports_zero_unread(self):
        """存量/新房间没有游标时不许把历史一次性点亮（升级后刷新应与旧行为一致）。"""
        room = await self._prepare_room("r_no_cursor")
        await self._send(room, 3)

        gt_room = await gtRoomManager.get_room_by_id(room.room_id)
        assert gt_room is not None
        reloaded = roomService.get_room(room.room_id)
        assert reloaded is not None
        assert reloaded.operator_read_index is None
        assert roomController._resolve_operator_read_index(gt_room, reloaded) is None
        assert await roomController._resolve_operator_unread(gt_room, reloaded) == 0

    async def test_persist_only_moves_forward(self):
        """乱序/延迟的标记已读不能把游标写回旧值（否则已清掉的未读会重新点亮）。"""
        room = await self._prepare_room("r_monotonic")
        last_seq = await self._send(room, 3)
        read_index = last_seq + 1

        assert await roomController._persist_operator_read_index(room.gt_room, read_index) == read_index
        # 一个更小的目标（例如切房间后才到达的旧请求）不得回退
        assert await roomController._persist_operator_read_index(room.gt_room, 1) == read_index
        persisted, _ = await gtRoomManager.get_room_state(room.room_id)
        assert persisted is not None
        assert persisted[OPERATOR_READ_INDEX_KEY] == read_index

    async def test_persist_only_moves_forward_without_runtime_room(self):
        """房间不在内存时（只有 DB 路径）也必须只增不减。"""
        room = await self._prepare_room("r_monotonic_db")
        last_seq = await self._send(room, 3)
        read_index = last_seq + 1
        room_id = room.room_id
        await roomController._persist_operator_read_index(room.gt_room, read_index)

        # 把房间从内存摘掉：此后只能走「读 DB → 合并 → 写 DB」这条路径
        await roomService.close_team_rooms(self.team_id)
        assert roomService.get_room(room_id) is None
        gt_room = await gtRoomManager.get_room_by_id(room_id)
        assert gt_room is not None

        assert await roomController._persist_operator_read_index(gt_room, 1) == read_index
        persisted, _ = await gtRoomManager.get_room_state(room_id)
        assert persisted is not None
        assert persisted[OPERATOR_READ_INDEX_KEY] == read_index

        await roomService.load_all_rooms()

    async def test_target_resolution(self):
        """`read_seq` 缺省 = 按服务端最新推进；显式值 = 该 seq 的下一条。"""
        room = await self._prepare_room("r_target")
        last_seq = await self._send(room, 2)

        assert await roomController._resolve_operator_read_target(room.room_id, last_seq) == last_seq + 1
        assert await roomController._resolve_operator_read_target(room.room_id, None) == last_seq + 1
        assert await roomController._resolve_operator_read_target(room.room_id, -5) == 0

    async def test_agent_cursor_untouched_by_operator_mark(self):
        """Operator 游标不污染 Agent 读游标：Agent 未读推进与 Operator 标记互不干扰。"""
        room = await self._prepare_room("r_agent_isolation")
        alice = (await gtAgentManager.get_team_agents_by_names(self.team_id, ["alice"]))[0]

        await room.get_unread_messages(alice.id)          # alice 读完开场消息
        agent_cursor_before = room._store.get_read_index()[alice.id]

        last_seq = await self._send(room, 2)
        read_index = last_seq + 1
        await roomController._persist_operator_read_index(room.gt_room, read_index)

        index_int = room._store.get_read_index()
        assert OPERATOR_ID not in index_int, "Operator 游标不得进入 Agent 读游标字典"
        assert index_int[alice.id] == agent_cursor_before, "Operator 标记不应推进 Agent 游标"

        exported = room.export_agent_read_index_str()
        assert exported[OPERATOR_READ_INDEX_KEY] == read_index
        assert exported[str(alice.id)] == agent_cursor_before

        # Agent 侧读未读仍然照旧推进
        unread = await room.get_unread_messages(alice.id)
        assert unread, "Agent 应仍能看到 Operator 刚发的消息"
        assert room._store.get_read_index()[alice.id] == read_index

    async def test_inject_splits_operator_key(self):
        """装载时把 `-1` 拆到 ChatRoom 层，store 只收 Agent 键。"""
        room = await self._prepare_room("r_inject")
        alice = (await gtAgentManager.get_team_agents_by_names(self.team_id, ["alice"]))[0]

        room.inject_runtime_state(
            messages=room.messages,
            agent_read_index={str(alice.id): 4, OPERATOR_READ_INDEX_KEY: 7},
            speaker_index=None,
        )
        assert room.operator_read_index == 7
        assert room._store.get_read_index() == {alice.id: 4}

    async def test_update_room_agents_keeps_operator_cursor(self):
        """改成员时不得把 Operator 游标抹掉（否则刷新后未读又回到 0）。"""
        room = await self._prepare_room("r_members")
        last_seq = await self._send(room, 2)
        read_index = last_seq + 1
        await roomController._persist_operator_read_index(room.gt_room, read_index)

        agents = await gtAgentManager.get_team_agents_by_names(self.team_id, ["alice", "bob"])
        await roomService.update_room_agents(room.room_id, [agent.id for agent in agents])

        persisted, _ = await gtRoomManager.get_room_state(room.room_id)
        assert persisted is not None
        assert persisted[OPERATOR_READ_INDEX_KEY] == read_index
        for agent in agents:
            assert str(agent.id) in persisted, "Agent 键仍应保留"

    async def test_batch_count_matches_single_room_count(self):
        """房间列表走批量 SQL：结果必须与逐房间 `COUNT(*)` 完全一致。

        **两个房间都要有未读**：否则「批量条件退化成只有第一个房间」时，
        未覆盖的房间会静默返回 0 而判据仍然通过（变异验证实测过）。
        """
        room_a = await self._prepare_room("r_batch_a")
        room_b = await self._prepare_room("r_batch_b")
        await self._send(room_a, 4, prefix="a")
        await self._send(room_b, 3, prefix="b")

        thresholds = {room_a.room_id: 2, room_b.room_id: 3}

        batch = await gtRoomMessageManager.count_room_messages_since_by_room_ids(thresholds)
        expected_a = await gtRoomMessageManager.count_room_messages_since(room_a.room_id, 2)
        expected_b = await gtRoomMessageManager.count_room_messages_since(room_b.room_id, 3)

        assert expected_a > 0 and expected_b > 0
        assert batch.get(room_a.room_id, 0) == expected_a
        assert batch.get(room_b.room_id, 0) == expected_b

        # 游标越过后没有剩余消息的房间不出现在结果里（调用方按 0 处理）
        empty = await gtRoomMessageManager.count_room_messages_since_by_room_ids(
            {room_a.room_id: 999, room_b.room_id: 999},
        )
        assert empty.get(room_a.room_id, 0) == 0
        assert empty.get(room_b.room_id, 0) == 0

    async def test_room_api_payload_carries_operator_unread(self):
        """房间列表响应带上 operator_unread / operator_read_index。"""
        room = await self._prepare_room("r_payload")
        last_seq = await self._send(room, 3)
        read_index = last_seq + 1
        await roomController._persist_operator_read_index(room.gt_room, read_index)
        await self._send(room, 2, prefix="after")

        gt_rooms = [gt_room for gt_room in [await gtRoomManager.get_room_by_id(room.room_id)] if gt_room]
        unread_by_room = await roomController._collect_operator_unread(gt_rooms)
        payload = roomController._build_room_api_response(gt_rooms[0], unread_by_room)

        assert payload["operator_read_index"] == read_index
        assert payload["operator_unread"] == 2
        assert payload["agent_read_index"][OPERATOR_READ_INDEX_KEY] == read_index
