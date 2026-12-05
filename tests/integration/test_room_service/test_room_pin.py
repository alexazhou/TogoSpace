"""集成测试：房间置顶（#465 首版 → #472 单字段 `pin_order` + 段内移动）。

判据覆盖需求 B / C / D 的后端一半（A 的库结构由 `test_migration_0027.py` 钉）：

- **B 置顶 / 取消**：新置顶插到置顶段**最前**（`pin_order=0`），其余顺延；取消后回 NULL
  且其余项重编号为 0..n-1（**不留空洞**）；重复置顶不改位置、重复取消不报错；
- **C 移动**：末位→首位、首位→末位、相邻交换、`to_index` 越界（负数 / 超长）都得到预期顺序
  且编号连续；**对未置顶房间调 move 明确拒绝**（`room_not_pinned`），不是静默成功；
- **D 排序**：置顶段严格按 `pin_order` 升序（数据来源），非置顶段不参与这套序号；
- **不触发热重载**：置顶/移动都是纯展示属性，不能像 `modify` 那样调 `hot_reload_team`；
- **整段重编号是单事务**：中途写失败必须整体回滚，不留下「半新半旧」的序号；
- **E 只有 Operator 能置顶**：Agent 工具面（`update_room` / console `room update`）里
  **不存在**任何 pin 字段 —— 能力只能从 Operator 的 HTTP 接口进来。
"""

import os
import sys
from unittest.mock import patch

import pytest

from constants import RoomType
from dal.db import gtAgentManager, gtRoomManager, gtRoleTemplateManager, gtTeamManager
from exception import TogoException
from model.dbModel.gtAgent import GtAgent
from model.dbModel.gtRoleTemplate import GtRoleTemplate
from model.dbModel.gtRoom import GtRoom
from model.dbModel.gtTeam import GtTeam
from service import agentService, ormService, persistenceService, roomService
from tests.base import ServiceTestCase

TEAM = "test_room_pin_team"

if os.name == "posix" and sys.platform == "darwin":
    os.environ.setdefault("OBJC_DISABLE_INITIALIZE_FORK_SAFETY", "YES")


class TestRoomPin(ServiceTestCase):
    """`set_room_pinned` / `move_room_pin` 的持久化语义与调用边界。"""

    @classmethod
    async def async_setup_class(cls):
        db_path = cls._get_test_db_path()
        await ormService.startup(db_path)
        await persistenceService.startup()
        await agentService.startup()
        await roomService.startup()

        team = await gtTeamManager.save_team(GtTeam(name=TEAM))
        template = await gtRoleTemplateManager.save_role_template(
            GtRoleTemplate(name="pin_role", soul="test")
        )
        await gtAgentManager.batch_save_agents(
            team.id,
            [GtAgent(team_id=team.id, name="pin_alice", role_template_id=template.id)],
        )
        cls.team_id = team.id

    @classmethod
    async def async_teardown_class(cls):
        roomService.shutdown()
        await agentService.shutdown()
        await persistenceService.shutdown()
        await ormService.shutdown()

    async def _make_room(self, name: str) -> GtRoom:
        """建一间「存量房」：全新插入，`pin_order` 为 NULL（= 未置顶）。"""
        agent = await gtAgentManager.get_agent(self.team_id, "pin_alice")
        assert agent is not None
        return await gtRoomManager.save_room(
            GtRoom(
                team_id=self.team_id,
                name=name,
                type=RoomType.GROUP,
                initial_topic="",
                max_rounds=-1,
                agent_ids=[agent.id],
            )
        )

    async def _pin_sequence(self) -> list[tuple[str, int]]:
        """当前该团队置顶段的真实顺序：[(房间名, pin_order)]，按 pin_order 升序。

        只取 `pin_order` 非 NULL 的行 —— 这就是前端排序的唯一数据来源（判据 D 的落点）。
        """
        rooms = await gtRoomManager.get_rooms_by_team(self.team_id)
        pinned = [room for room in rooms if room.pin_order is not None]
        pinned.sort(key=lambda room: (room.pin_order, room.id))
        return [(room.name, room.pin_order) for room in pinned]

    async def _reset_pins(self) -> None:
        """清空该团队所有房间的置顶（用例级隔离）。

        本文件断言的是「置顶段内的真实顺序」，而 `_apply_pin_order` 是对**整段**重编号 ——
        前一个用例留下的置顶房会占住 0..k，让后一个用例的「新置顶应在 0」变成 k+1。
        `ServiceTestCase` 是 pytest 风格的普通类（实例不按用例重建），所以必须显式清。
        """
        for room in await gtRoomManager.get_rooms_by_team(self.team_id):
            if room.pin_order is not None:
                room.pin_order = None
                await gtRoomManager.save_room(room)

    async def _fresh(self, room: GtRoom) -> GtRoom:
        reloaded = await gtRoomManager.get_room_by_id(room.id)
        assert reloaded is not None
        return reloaded

    # ------------------------------------------------------------------ B ##

    async def test_pin_persists_and_assigns_slot_zero(self):
        """B：置顶写库后 `pin_order` 落库为段内 0（段内第一个位置）。"""
        await self._reset_pins()
        room = await self._make_room("pin_basic")
        assert room.pin_order is None

        await roomService.set_room_pinned(room, True)

        reloaded = await self._fresh(room)
        assert reloaded.pin_order == 0, "首次置顶应落到置顶段最前（0）"

    async def test_new_pin_goes_to_front_and_others_shift(self):
        """B：再置顶另一间 ⇒ 新的在最前（0），旧的整体顺延成 1..n-1。"""
        await self._reset_pins()
        first = await self._make_room("pin_first")
        second = await self._make_room("pin_second")

        await roomService.set_room_pinned(first, True)
        await roomService.set_room_pinned(second, True)

        assert await self._pin_sequence() == [("pin_second", 0), ("pin_first", 1)]

    async def test_unpin_reindexes_without_holes(self):
        """B：取消中间那间后，其余项重编号成 0..n-1 —— **不留空洞**。"""
        await self._reset_pins()
        rooms = [await self._make_room(f"pin_mid_{i}") for i in range(3)]
        for room in rooms:
            await roomService.set_room_pinned(room, True)
        # 置顶顺序（后置顶在前）：pin_mid_2(0), pin_mid_1(1), pin_mid_0(2)
        assert [name for name, _ in await self._pin_sequence()] == [
            "pin_mid_2", "pin_mid_1", "pin_mid_0",
        ]

        middle = await self._fresh(rooms[1])
        await roomService.set_room_pinned(middle, False)

        seq = await self._pin_sequence()
        assert [name for name, _ in seq] == ["pin_mid_2", "pin_mid_0"], seq
        assert [order for _, order in seq] == [0, 1], f"重编号后必须连续无空洞：{seq}"

    async def test_repeated_pin_keeps_position(self):
        """B：重复置顶已置顶的房间 ⇒ 位置不动（否则会打乱用户刚调好的顺序）。"""
        await self._reset_pins()
        rooms = [await self._make_room(f"pin_rep_{i}") for i in range(3)]
        for room in rooms:
            await roomService.set_room_pinned(room, True)
        before = await self._pin_sequence()

        await roomService.set_room_pinned(await self._fresh(rooms[0]), True)

        assert await self._pin_sequence() == before

    async def test_unpin_without_pin_is_noop(self):
        """取消一个从未置顶的房间：不报错，仍为 NULL。"""
        await self._reset_pins()
        room = await self._make_room("pin_never")

        saved = await roomService.set_room_pinned(room, False)

        assert saved.pin_order is None

    # ------------------------------------------------------------------ C ##

    async def test_move_last_to_front(self):
        """C：末位移到首位。"""
        await self._reset_pins()
        rooms = [await self._make_room(f"pin_move_a_{i}") for i in range(3)]
        for room in rooms:
            await roomService.set_room_pinned(room, True)
        assert [name for name, _ in await self._pin_sequence()] == [
            "pin_move_a_2", "pin_move_a_1", "pin_move_a_0",
        ]

        target = await self._fresh(rooms[0])  # 当前位于末位（2）
        await roomService.move_room_pin(target, 0)

        seq = await self._pin_sequence()
        assert [name for name, _ in seq] == ["pin_move_a_0", "pin_move_a_2", "pin_move_a_1"], seq
        assert [order for _, order in seq] == [0, 1, 2], f"编号必须连续：{seq}"

    async def test_move_front_to_last(self):
        """C：首位移到末位（`to_index` 超过段长 ⇒ 钳到末位）。"""
        await self._reset_pins()
        rooms = [await self._make_room(f"pin_move_b_{i}") for i in range(3)]
        for room in rooms:
            await roomService.set_room_pinned(room, True)

        head = await self._fresh(rooms[2])  # 当前位于首位（0）
        await roomService.move_room_pin(head, 999)

        seq = await self._pin_sequence()
        assert [name for name, _ in seq] == ["pin_move_b_1", "pin_move_b_0", "pin_move_b_2"], seq
        assert [order for _, order in seq] == [0, 1, 2], seq

    async def test_move_swaps_adjacent(self):
        """C：相邻两项交换。"""
        await self._reset_pins()
        rooms = [await self._make_room(f"pin_move_c_{i}") for i in range(3)]
        for room in rooms:
            await roomService.set_room_pinned(room, True)
        # pin_move_c_2(0), pin_move_c_1(1), pin_move_c_0(2)
        middle = await self._fresh(rooms[1])  # 位于 1
        await roomService.move_room_pin(middle, 0)

        seq = await self._pin_sequence()
        assert [name for name, _ in seq] == ["pin_move_c_1", "pin_move_c_2", "pin_move_c_0"], seq

    async def test_move_negative_index_clamps_to_front(self):
        """C：`to_index` 为负数 ⇒ 钳到首位（不是报错，也不是原地不动）。"""
        await self._reset_pins()
        rooms = [await self._make_room(f"pin_move_d_{i}") for i in range(3)]
        for room in rooms:
            await roomService.set_room_pinned(room, True)

        last = await self._fresh(rooms[0])  # 位于末位
        await roomService.move_room_pin(last, -5)

        seq = await self._pin_sequence()
        assert [name for name, _ in seq][0] == "pin_move_d_0", seq

    async def test_move_unpinned_room_is_rejected(self):
        """C：未置顶的房间不能调整顺序 —— 明确拒绝（`room_not_pinned`），不是静默成功。"""
        await self._reset_pins()
        room = await self._make_room("pin_move_unpinned")

        with pytest.raises(TogoException) as caught:
            await roomService.move_room_pin(room, 0)

        assert caught.value.error_code == "room_not_pinned", caught.value
        assert (await self._fresh(room)).pin_order is None, "被拒绝时不该写任何值"

    async def test_move_does_not_touch_unpinned_rooms(self):
        """C：移动只重排置顶段，未置顶的房间 `pin_order` 必须始终为 NULL。"""
        await self._reset_pins()
        pinned = await self._make_room("pin_touch_pinned")
        unpinned = await self._make_room("pin_touch_unpinned")
        await roomService.set_room_pinned(pinned, True)

        await roomService.move_room_pin(await self._fresh(pinned), 0)

        assert (await self._fresh(unpinned)).pin_order is None

    # ------------------------------------------------------------------ D ##

    async def test_sequence_is_the_sort_source_for_list(self):
        """D：列表接口的序列化结果里带着 `pin_order`，且与段内顺序一致（前端的排序来源）。"""
        await self._reset_pins()
        room = await self._make_room("pin_listed")
        await roomService.set_room_pinned(room, True)

        rooms = await gtRoomManager.get_rooms_by_team(self.team_id)
        target = next(item for item in rooms if item.id == room.id)
        payload = target.to_json()

        assert payload.get("pin_order") == 0, payload
        assert "pinned_at" not in payload, "`pinned_at` 已删除，不该再出现在序列化结果里"

    async def test_pin_and_move_do_not_trigger_team_hot_reload(self):
        """置顶与移动都不调 `hot_reload_team`：纯展示属性不值得整团队热重载。"""
        await self._reset_pins()
        rooms = [await self._make_room(f"pin_noreload_{i}") for i in range(2)]

        import service.teamService as team_service

        with patch.object(team_service, "hot_reload_team") as hot_reload:
            await roomService.set_room_pinned(rooms[0], True)
            await roomService.set_room_pinned(rooms[1], True)
            await roomService.move_room_pin(await self._fresh(rooms[0]), 0)
            await roomService.set_room_pinned(await self._fresh(rooms[0]), False)

        hot_reload.assert_not_called()

    async def test_move_reindex_is_atomic(self):
        """整段重编号是单事务：中途写失败必须整体回滚，不留下半新半旧的序号。

        为什么值得单独钉：`_apply_pin_order` 是「逐行 UPDATE」，一旦不包事务，中途异常会把
        前几行改成新序号、后几行留在旧序号 —— 库里出现两间房抢同一个位置，
        而下次置顶又会把这份脏数据当合法顺序继续排。判据只看「失败前后置顶段完全一致」。
        """
        await self._reset_pins()
        rooms = [await self._make_room(f"pin_atomic_{i}") for i in range(3)]
        for room in rooms:
            await roomService.set_room_pinned(room, True)
        before = await self._pin_sequence()
        assert len(before) == 3

        target = await self._fresh(rooms[0])  # 最早置顶的那间，位于段尾
        original_save = gtRoomManager.save_room
        calls = {"count": 0}

        async def flaky_save(room_obj):
            calls["count"] += 1
            if calls["count"] >= 2:
                raise RuntimeError("injected db failure")
            return await original_save(room_obj)

        with patch.object(gtRoomManager, "save_room", side_effect=flaky_save):
            with pytest.raises(RuntimeError):
                await roomService.move_room_pin(target, 0)

        assert calls["count"] >= 2, "注入点没被走到，这条用例就什么都没验证"
        assert await self._pin_sequence() == before, "写失败后序号没有回滚，留下了半成品"


class TestPinNotExposedToAgents:
    """E 的后端一半：置顶能力**不进 Agent 工具面**。

    这不是「没人会去调」的口头约定 —— 工具 schema 是模型能看到的全部能力面，
    只要参数里没有 pin 字段，Agent 就无从置顶；本类把这一点钉在 schema 上。
    """

    def test_update_room_tool_has_no_pin_params(self):
        from service.funcToolService.funcToolType import get_function_metadata
        from service.funcToolService import core as funcCore

        funcCore.load_func_tools()
        func_tool = funcCore.get_func_tool("update_room")
        assert func_tool is not None, "找不到 update_room 工具"

        params = get_function_metadata("update_room", func_tool.callable)["parameters"]
        names = set((params.get("properties") or {}).keys())

        offenders = sorted(name for name in names if "pin" in name.lower())
        assert not offenders, f"Agent 工具面出现了置顶参数：{offenders}"

    def test_console_room_update_has_no_pin_options(self):
        from service.funcToolService import consoleTool as ct

        detail = ct.HELP_DETAIL["room update"]
        option_lines = [
            line.strip() for line in detail.splitlines() if line.strip().startswith("--")
        ]
        offenders = [line for line in option_lines if "pin" in line.lower()]
        assert not offenders, f"console `room update` 出现了置顶选项：{offenders}"
