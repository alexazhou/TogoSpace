"""集成测试：房间置顶（#465）—— 持久化语义与「只有 Operator 能置顶」的边界。

判据覆盖需求 A / E 的后端一半：

- **A 置顶可持久**：`set_room_pinned` 落库后，从库里重新读出的房间带着 `pinned_at`；
  取消置顶后两列都回到 NULL；
- **幂等**：重复置顶不刷新时间（否则「多点一次就飘到最上」），重复取消不报错；
- **不触发热重载**：置顶是纯展示属性，不能像 `modify` 那样调 `teamService.hot_reload_team`；
- **E 只有 Operator 能置顶**：Agent 侧工具面（`update_room` / console `room update`）
  的参数里**不存在**任何 pin 字段 —— 能力只能从 Operator 的 HTTP 接口进来。
"""

import os
import sys
from unittest.mock import patch

from constants import RoomType
from dal.db import gtAgentManager, gtRoomManager, gtRoleTemplateManager, gtTeamManager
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
    """`set_room_pinned` 的持久化语义与调用边界。"""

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
        """建一间「存量房」：全新插入，两列都是 NULL（= 未置顶）。"""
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

    async def test_pin_persists_and_survives_reload(self):
        """A：置顶写库后，从库里重新读出的房间带着 `pinned_at`。"""
        room = await self._make_room("pin_basic")
        assert room.pinned_at is None

        await roomService.set_room_pinned(room, True)

        reloaded = await gtRoomManager.get_room_by_id(room.id)
        assert reloaded is not None
        assert reloaded.pinned_at is not None, "置顶后 pinned_at 应落库"
        assert reloaded.pin_order is None, "pin_order 本期不写值"

    async def test_unpin_clears_both_columns(self):
        """A：取消置顶后 `pinned_at` 与 `pin_order` 都回 NULL（不残留旧序号）。"""
        room = await self._make_room("pin_unpin")
        await roomService.set_room_pinned(room, True)

        saved = await roomService.set_room_pinned(
            await gtRoomManager.get_room_by_id(room.id), False
        )

        assert saved.pinned_at is None
        assert saved.pin_order is None
        reloaded = await gtRoomManager.get_room_by_id(room.id)
        assert reloaded.pinned_at is None

    async def test_repeated_pin_keeps_original_time(self):
        """幂等：重复置顶**不刷新** `pinned_at`，否则多点一次就把房间顶到最上。"""
        room = await self._make_room("pin_repeat")
        first = await roomService.set_room_pinned(room, True)
        first_time = first.pinned_at
        assert first_time is not None

        # 中间隔一会儿，确保「若实现是 now()」一定能看出差别
        import asyncio
        await asyncio.sleep(0.01)
        second = await roomService.set_room_pinned(first, True)

        assert second.pinned_at == first_time, "重复置顶改变了置顶时间"

    async def test_unpin_without_pin_is_noop(self):
        """取消一个从未置顶的房间：不报错，两列仍为 NULL。"""
        room = await self._make_room("pin_never")

        saved = await roomService.set_room_pinned(room, False)

        assert saved.pinned_at is None
        assert saved.pin_order is None

    async def test_pin_does_not_trigger_team_hot_reload(self):
        """置顶不调 `hot_reload_team`：纯展示属性不值得整团队热重载。"""
        room = await self._make_room("pin_no_reload")

        import service.teamService as team_service

        with patch.object(team_service, "hot_reload_team") as hot_reload:
            await roomService.set_room_pinned(room, True)
            await roomService.set_room_pinned(room, False)

        hot_reload.assert_not_called()

    async def test_pin_visible_in_team_room_list(self):
        """A：置顶后的房间在团队房间列表里能读到 `pinned_at`（前端排序的数据来源）。"""
        room = await self._make_room("pin_listed")
        await roomService.set_room_pinned(room, True)

        rooms = await gtRoomManager.get_rooms_by_team(self.team_id)

        target = next(item for item in rooms if item.id == room.id)
        assert target.pinned_at is not None
        # `to_json()` 是列表接口的序列化入口，前端读的就是它
        payload = target.to_json()
        assert payload.get("pinned_at") is not None, payload
        assert "pin_order" in payload, "预留列也应在序列化结果里（前端只读不写）"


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
