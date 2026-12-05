"""API 测试：置顶 / 置顶段内移动（#465 首版 → #472 单字段 `pin_order`）。

为什么需要这一层：service 层的判据（`tests/integration/test_room_service/test_room_pin.py`）
证明的是「`set_room_pinned` / `move_room_pin` 会写库」，但 Operator 真实路径是**这两个 HTTP 接口**。
路由注册、请求体解析（`{"pinned": bool}` / `{"to_index": int}`）、回显形状三者任一出错，
service 层都发现不了 —— 例如 `route.py` 少一行，前端会拿到 405 而所有集成测试全绿。

判据（#472 口径：`pin_order` 是唯一真相源，`pinned_at` 已彻底删除）：

- pin 后回显 `status="pinned"`、`pin_order=0`（新置顶项插到段内**最前**），列表接口里同一房间读到同一个值；
- **`pinned_at` 不存在**（回显与列表两处都断言 key 缺失，而不是断言它为 null ——
  为 null 的写法在「字段还在、只是没写值」的树上也会绿）；
- 新置顶挤掉原首位：先 pin A、再 pin B ⇒ B=0、A=1；
- 重复 pin 幂等且**不动位置**（A 在 1 位时再点置顶，仍是 1）；
- unpin 后 `pin_order` 回 None，其余项重编号为 0..n-1（不留空洞）；
- move：末位→首位、越界钳到首/尾（负数 / 超长）都得到预期顺序，且编号连续；
- move 对**未置顶**房间明确拒绝（HTTP 400 + `error_code=room_not_pinned`），不是静默成功；
- 不存在的房间 ⇒ HTTP 400 + `error_code=room_not_found`（断言具体状态码：路由缺失时 tornado 回
  405，「!= 200」那种写法在「接口根本没实现」的树上也会绿）。

状态隔离：同一测试类的用例共用同一个后端进程与库，所以每个用例前后都用 `_reset_pins` 把全团队
的房间清回未置顶 —— 否则前一个用例留下的 `pin_order` 会让后一个用例的期望位置整体偏移。
"""

import os
import sys

import aiohttp

from ...base import ServiceTestCase

_TEAM = "e2e"

if os.name == "posix" and sys.platform == "darwin":
    os.environ.setdefault("OBJC_DISABLE_INITIALIZE_FORK_SAFETY", "YES")


class TestRoomPinApi(ServiceTestCase):
    """`pin.json` / `pin/move.json` 的端到端行为（起真实后端）。"""

    requires_backend = True
    requires_mock_llm = True

    # ------------------------------------------------------------------
    # 取数 / 请求辅助
    # ------------------------------------------------------------------

    async def _get_team_id(self) -> int:
        async with aiohttp.ClientSession() as client:
            async with client.get(f"{self.backend_base_url}/teams/list.json") as resp:
                assert resp.status == 200
                data = await resp.json()
        team = next(t for t in data["teams"] if t["name"] == _TEAM)
        return team["id"]

    async def _list_rooms(self, team_id: int) -> list:
        async with aiohttp.ClientSession() as client:
            async with client.get(
                f"{self.backend_base_url}/rooms/list.json?team_id={team_id}"
            ) as resp:
                assert resp.status == 200
                data = await resp.json()
        return data["rooms"]

    async def _two_room_ids(self) -> tuple[int, int, int]:
        """返回 (team_id, room_a, room_b)；按 id 升序取前两间，保证用例内顺序稳定。"""
        team_id = await self._get_team_id()
        rooms = await self._list_rooms(team_id)
        room_ids = sorted(r["gt_room"]["id"] for r in rooms)
        assert len(room_ids) >= 2, f"测试团队 {_TEAM} 至少要有 2 个房间，实际 {len(room_ids)}"
        return team_id, room_ids[0], room_ids[1]

    async def _pin(self, team_id: int, room_id: int, pinned: bool) -> dict:
        async with aiohttp.ClientSession() as client:
            async with client.post(
                f"{self.backend_base_url}/teams/{team_id}/rooms/{room_id}/pin.json",
                json={"pinned": pinned},
            ) as resp:
                assert resp.status == 200, await resp.text()
                return await resp.json()

    async def _move(self, team_id: int, room_id: int, to_index: int, expect_status: int = 200) -> dict:
        async with aiohttp.ClientSession() as client:
            async with client.post(
                f"{self.backend_base_url}/teams/{team_id}/rooms/{room_id}/pin/move.json",
                json={"to_index": to_index},
            ) as resp:
                body = await resp.text()
                assert resp.status == expect_status, body
                return await resp.json()

    async def _pin_order_of(self, team_id: int, room_id: int):
        """从列表接口读某房间的 `pin_order`（None = 未置顶）。"""
        rooms = await self._list_rooms(team_id)
        room = next(r for r in rooms if r["gt_room"]["id"] == room_id)
        return room["gt_room"].get("pin_order")

    async def _pinned_sequence(self, team_id: int) -> list:
        """列表里已置顶房间的 id，按 `pin_order` 升序 —— 即界面上看到的置顶段顺序。"""
        rooms = await self._list_rooms(team_id)
        pinned = [
            (r["gt_room"].get("pin_order"), r["gt_room"]["id"])
            for r in rooms
            if r["gt_room"].get("pin_order") is not None
        ]
        pinned.sort()
        return [room_id for _order, room_id in pinned]

    async def _reset_pins(self, team_id: int) -> None:
        """把团队内所有房间清回未置顶（幂等空操作可重复调用）。"""
        for room in await self._list_rooms(team_id):
            if room["gt_room"].get("pin_order") is not None:
                await self._pin(team_id, room["gt_room"]["id"], False)

    # ------------------------------------------------------------------
    # B：置顶 / 取消置顶
    # ------------------------------------------------------------------

    async def test_pin_then_unpin_round_trip(self):
        """pin ⇒ 回显与列表都是 `pin_order=0` 且无 `pinned_at`；unpin ⇒ 都回 None。"""
        team_id, room_id, _room_b = await self._two_room_ids()
        await self._reset_pins(team_id)

        pinned = await self._pin(team_id, room_id, True)
        assert pinned["status"] == "pinned"
        assert pinned["room_id"] == room_id
        assert pinned["pin_order"] == 0, "新置顶项应插到置顶段最前（pin_order=0）"
        assert "pinned_at" not in pinned, "pinned_at 已随 #472 从回显中删除"
        assert await self._pin_order_of(team_id, room_id) == 0, "列表接口没读到同一个 pin_order"

        unpinned = await self._pin(team_id, room_id, False)
        assert unpinned["status"] == "unpinned"
        assert unpinned["pin_order"] is None
        assert "pinned_at" not in unpinned
        assert await self._pin_order_of(team_id, room_id) is None

    async def test_new_pin_goes_to_front(self):
        """先 pin A 再 pin B ⇒ B 在 0 位、A 顺延到 1 位（新置顶插最前，不是追加到末尾）。"""
        team_id, room_a, room_b = await self._two_room_ids()
        await self._reset_pins(team_id)

        assert (await self._pin(team_id, room_a, True))["pin_order"] == 0
        assert (await self._pin(team_id, room_b, True))["pin_order"] == 0
        assert await self._pin_order_of(team_id, room_a) == 1
        assert await self._pinned_sequence(team_id) == [room_b, room_a]

        await self._reset_pins(team_id)

    async def test_repeated_pin_keeps_position(self):
        """重复 pin 幂等且不动位置：A 已被挤到 1 位，再点一次置顶仍是 1（不会跳回首位）。"""
        team_id, room_a, room_b = await self._two_room_ids()
        await self._reset_pins(team_id)

        await self._pin(team_id, room_a, True)
        await self._pin(team_id, room_b, True)

        again = await self._pin(team_id, room_a, True)
        assert again["pin_order"] == 1, "重复置顶把已置顶房间挪了位置"
        assert await self._pinned_sequence(team_id) == [room_b, room_a]

        # 收尾：不把置顶状态留给同类的其他用例（它们读同一批房间）
        await self._reset_pins(team_id)

    async def test_unpin_leaves_no_holes(self):
        """unpin 中间项后，剩余项重新编号成 0..n-1，不留空洞。"""
        team_id, room_a, room_b = await self._two_room_ids()
        await self._reset_pins(team_id)

        await self._pin(team_id, room_a, True)   # A=0
        await self._pin(team_id, room_b, True)   # B=0, A=1

        await self._pin(team_id, room_b, False)  # 取消首位项
        assert await self._pin_order_of(team_id, room_a) == 0, "取消首位项后剩余的项没有重编号"
        assert await self._pin_order_of(team_id, room_b) is None

        await self._reset_pins(team_id)

    # ------------------------------------------------------------------
    # C：置顶段内移动
    # ------------------------------------------------------------------

    async def test_move_to_front_and_back(self):
        """末位→首位、再越界上移到末尾（超长钳到末位）、越界负数钳到首位。"""
        team_id, room_a, room_b = await self._two_room_ids()
        await self._reset_pins(team_id)

        await self._pin(team_id, room_a, True)   # A=0
        await self._pin(team_id, room_b, True)   # B=0, A=1
        assert await self._pinned_sequence(team_id) == [room_b, room_a]

        moved = await self._move(team_id, room_a, 0)
        assert moved["status"] == "moved"
        assert moved["room_id"] == room_a
        assert moved["pin_order"] == 0
        assert "pinned_at" not in moved
        assert await self._pinned_sequence(team_id) == [room_a, room_b]
        assert await self._pin_order_of(team_id, room_b) == 1

        # 超长 to_index：钳到末位，不报错、不越界写出 99
        over = await self._move(team_id, room_a, 99)
        assert over["pin_order"] == 1, "to_index 超长应钳到末位"
        assert await self._pinned_sequence(team_id) == [room_b, room_a]
        assert await self._pin_order_of(team_id, room_b) == 0

        # 负数 to_index：钳到首位
        under = await self._move(team_id, room_a, -5)
        assert under["pin_order"] == 0, "to_index 为负应钳到首位"
        assert await self._pinned_sequence(team_id) == [room_a, room_b]

        await self._reset_pins(team_id)

    async def test_move_unpinned_room_is_rejected(self):
        """移动未置顶的房间：HTTP 400 + `room_not_pinned`，不静默成功。"""
        team_id, room_id, _room_b = await self._two_room_ids()
        await self._reset_pins(team_id)

        data = await self._move(team_id, room_id, 0, expect_status=400)
        assert data.get("error_code") == "room_not_pinned", data
        assert await self._pin_order_of(team_id, room_id) is None, "被拒绝的移动不应写库"

    async def test_move_unknown_room_returns_error(self):
        """不存在的房间：HTTP 400 + `room_not_found`（断言具体状态码，不写「!= 200」）。"""
        team_id = await self._get_team_id()
        async with aiohttp.ClientSession() as client:
            async with client.post(
                f"{self.backend_base_url}/teams/{team_id}/rooms/99999999/pin/move.json",
                json={"to_index": 0},
            ) as resp:
                assert resp.status == 400, await resp.text()
                data = await resp.json()
        assert data.get("error_code") == "room_not_found", data
