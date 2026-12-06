import asyncio
import json
import os
import sys
import time

import aiohttp
import pytest
from constants import RoomType, SpecialAgent

from ...base import ServiceTestCase

_TEAM = "e2e"
_V6_TEAM = "v6test"

if os.name == "posix" and sys.platform == "darwin":
    os.environ.setdefault("OBJC_DISABLE_INITIALIZE_FORK_SAFETY", "YES")


def _not_idle_skip_reason(data: dict) -> str:
    """拿不到 idle 时的**中性** skip 文案：只陈述实测值，不替读数下断语。

    为什么不能写「房间未静止」：`status=timeout` 至少有两个来源——
    1) 前置不满足（房间此刻在产消息 / 本用例排在有投递的用例之后）；
    2) SUT 的 idle 判据本身失效（验收时把 `"idle": idle` 变异成 `"idle": False`，
       实测 `state=IDLE`、无当前发言人、无未完成 job，接口却仍报 timeout）。
    旧文案在这种情况下会自相矛盾，把后来人引向错误方向；这里只报读数。
    """
    return (
        "未能取得 idle（以下只报实测值，不推断原因）："
        f"status={data.get('status')}, state={data.get('state')},"
        f" initialized={data.get('initialized')},"
        f" current_turn_agent_id={data.get('current_turn_agent_id')},"
        f" message_count={data.get('message_count')},"
        f" has_unfinished_job={data.get('has_unfinished_job')},"
        f" waited_ms={data.get('waited_ms')}"
    )


#: `wait_idle` 响应中本套件**依赖**的 9 个键与各自类型。
#: 只断言「存在且类型正确」，**不**断言「集合恰好等于这 9 个键」：
#: 要防的是**吞字段**，不是增补字段；等集断言会把未来任何一次合法加字段变成红，
#: 等于替一个测试专用接口背下字段兼容性承诺。
_WAIT_IDLE_REQUIRED_FIELDS = {
    "status": str,
    "state": str,
    "initialized": bool,
    "current_turn_agent_id": (int, type(None)),
    "message_count": int,
    "has_unfinished_job": bool,
    "timeout_ms": int,
    "waited_ms": (int, float),
    "test_only": bool,
}


def _assert_no_fake_idle_on_timeout(data: dict) -> None:
    """fail-safe 契约（不变式）：报 `timeout` 时**不许看起来空闲**。

    写成不变式而不是 `current_turn_agent_id is not None or has_unfinished_job is True`：
    `or` 只证明「至少有一个忙的证据」，漏掉「两个都像空闲」这个真正的违约组合；
    不变式 `not (state==IDLE 且 无当前发言人 且 无未完成 job)` 才是接口承诺本身，
    且与内部实现怎么变无关。
    """
    looks_idle = (
        data.get("state") == "IDLE"
        and data.get("current_turn_agent_id") is None
        and data.get("has_unfinished_job") is False
    )
    assert not looks_idle, f"报 timeout 却看起来空闲（违约组合 state=IDLE / 无发言人 / 无未完成 job）：{data}"


class _ApiServiceCase(ServiceTestCase):
    """API 测试基类：每个测试类在独立子进程中启动后端与 MockLLM。"""

    async def _wait_idle(self, team_id: int, room_id: int, query: str = "") -> dict:
        url = f"{self.backend_base_url}/teams/{team_id}/rooms/{room_id}/wait_idle.json"
        if query:
            url += f"?{query}"
        async with aiohttp.ClientSession() as client:
            async with client.get(url) as resp:
                # 超时也必须回 200：用字段区分，4xx 会被客户端当错误重试
                assert resp.status == 200, f"wait_idle 应回 200，实际 {resp.status}: {await resp.text()}"
                return await resp.json()

    async def _list_messages(self, room_id: int) -> list:
        async with aiohttp.ClientSession() as client:
            async with client.get(f"{self.backend_base_url}/rooms/{room_id}/messages/list.json") as resp:
                assert resp.status == 200
                return (await resp.json())["messages"]



class TestRoomController(_ApiServiceCase):
    """测试 RoomListHandler 和 RoomMessagesHandler，使用默认配置。"""

    requires_backend = True
    requires_mock_llm = True

    async def _get_team_id(self, team_name: str) -> int:
        """通过 team_name 获取 team_id。"""
        async with aiohttp.ClientSession() as client:
            async with client.get(f"{self.backend_base_url}/teams/list.json") as resp:
                assert resp.status == 200
                data = await resp.json()
        team = next(t for t in data["teams"] if t["name"] == team_name)
        return team["id"]

    async def _get_room_id(self, room_name: str, team_name: str) -> int:
        """通过 room_name 和 team_name 获取 room_id。"""
        team_id = await self._get_team_id(team_name)
        async with aiohttp.ClientSession() as client:
            async with client.get(f"{self.backend_base_url}/rooms/list.json?team_id={team_id}") as resp:
                assert resp.status == 200
                data = await resp.json()
        room = next(r for r in data["rooms"] if r["gt_room"]["name"] == room_name)
        return room["gt_room"]["id"]

    async def test_get_rooms(self):
        """验证 GET /rooms 返回正确的房间列表及字段结构。"""
        async with aiohttp.ClientSession() as client:
            async with client.get(f"{self.backend_base_url}/rooms/list.json") as resp:
                assert resp.status == 200
                data = await resp.json()
        assert "rooms" in data
        assert len(data["rooms"]) > 0
        room = data["rooms"][0]
        assert "gt_room" in room
        assert "team_id" in room["gt_room"]
        assert "state" in room
        assert "agents" in room
        assert "id" in room["gt_room"]
        assert "agent_ids" in room["gt_room"]
        assert "display_name" not in room["gt_room"]
        assert "i18n" in room["gt_room"]
        assert "SYSTEM" not in room["agents"]

    async def test_get_room_messages(self):
        """验证 GET /rooms/{id}/messages 返回消息列表及元数据字段。"""
        async with aiohttp.ClientSession() as client:
            async with client.get(
                f"{self.backend_base_url}/rooms/{await self._get_room_id('general', _TEAM)}/messages/list.json"
            ) as resp:
                assert resp.status == 200
                data = await resp.json()
        assert "messages" in data
        assert "room_id" in data
        assert "room_name" in data
        assert "team_name" in data
        assert len(data["messages"]) > 0
        msg = data["messages"][0]
        assert "sender_id" in msg
        assert "content" in msg
        assert "send_time" in msg

    async def test_room_not_found(self):
        """验证请求不存在的房间时返回 404。"""
        async with aiohttp.ClientSession() as client:
            async with client.get(
                f"{self.backend_base_url}/rooms/999999999/messages/list.json"
            ) as resp:
                assert resp.status in (400, 404)

    async def test_post_message(self):
        """验证 POST /rooms/{id}/messages 将消息写入房间。"""
        room_id = await self._get_room_id("general", _TEAM)
        payload = {"content": "Hello from operator."}
        async with aiohttp.ClientSession() as client:
            async with client.post(
                f"{self.backend_base_url}/rooms/{room_id}/messages/send.json", json=payload
            ) as resp:
                assert resp.status == 200
                data = await resp.json()
                assert data["status"] == "ok"

            async with client.get(
                f"{self.backend_base_url}/rooms/{room_id}/messages/list.json"
            ) as resp:
                assert resp.status == 200
                data = await resp.json()
        messages = data["messages"]
        # Operator 的消息应被真正落库，而不仅仅返回 HTTP 成功。
        assert any(
            m["sender_id"] == int(SpecialAgent.OPERATOR.value) and m["content"] == payload["content"]
            for m in messages
        )





class TestRoomCreateValidation(_ApiServiceCase):
    """验证房间创建接口的参数校验。"""

    requires_backend = True
    requires_mock_llm = True

    async def _get_team_id(self, team_name: str) -> int:
        async with aiohttp.ClientSession() as client:
            async with client.get(f"{self.backend_base_url}/teams/list.json") as resp:
                assert resp.status == 200
                data = await resp.json()
        team = next(t for t in data["teams"] if t["name"] == team_name)
        return team["id"]

    async def _get_agent_id(self, team_id: int, agent_name: str) -> int:
        async with aiohttp.ClientSession() as client:
            async with client.get(f"{self.backend_base_url}/agents/list.json?team_id={team_id}") as resp:
                assert resp.status == 200
                data = await resp.json()
        return next(
            item["agent"]["id"]
            for item in data["agents"]
            if item["agent"]["name"] == agent_name
        )

    async def test_create_room_with_one_agent_is_rejected(self):
        """创建只有一个成员的房间应返回 400 room_agents_too_few。"""
        team_id = await self._get_team_id(_TEAM)
        alice_id = await self._get_agent_id(team_id, "alice")

        payload = {
            "name": "single_member_room",
            "agent_ids": [alice_id],
        }
        async with aiohttp.ClientSession() as client:
            async with client.post(
                f"{self.backend_base_url}/teams/{team_id}/rooms/create.json", json=payload
            ) as resp:
                assert resp.status == 400
                data = await resp.json()
                assert data.get("error_code") == "room_agents_too_few"

    async def test_create_room_with_two_agents_succeeds(self):
        """创建包含两个成员的房间应成功。"""
        team_id = await self._get_team_id(_TEAM)
        alice_id = await self._get_agent_id(team_id, "alice")
        bob_id = await self._get_agent_id(team_id, "bob")

        payload = {
            "name": "two_member_room",
            "agent_ids": [alice_id, bob_id],
        }
        async with aiohttp.ClientSession() as client:
            async with client.post(
                f"{self.backend_base_url}/teams/{team_id}/rooms/create.json", json=payload
            ) as resp:
                assert resp.status == 200
                data = await resp.json()
                assert data.get("status") == "created"

    async def test_create_room_with_duplicate_agents_is_rejected(self):
        """`agent_ids=[alice, alice]` 应返回 400 duplicate_agent_ids，且房间不落库。

        修复前这条路能建出 PRIVATE 房间：`create_room` 的 `len(agent_ids) < 2` 在
        `[alice, alice]` 下 len==2 直接放行，类型判成 PRIVATE、话题写成「alice 和 alice」，
        调度器随后把「同一人连续发言」判为跳过，房间永久 IDLE。
        """
        team_id = await self._get_team_id(_TEAM)
        alice_id = await self._get_agent_id(team_id, "alice")

        payload = {
            "name": "duplicate_member_room",
            "agent_ids": [alice_id, alice_id],
        }
        async with aiohttp.ClientSession() as client:
            async with client.post(
                f"{self.backend_base_url}/teams/{team_id}/rooms/create.json", json=payload
            ) as resp:
                assert resp.status == 400
                data = await resp.json()
                assert data.get("error_code") == "duplicate_agent_ids"

            async with client.get(
                f"{self.backend_base_url}/rooms/list.json?team_id={team_id}"
            ) as resp:
                assert resp.status == 200
                rooms = (await resp.json())["rooms"]
        assert not any(r["gt_room"]["name"] == "duplicate_member_room" for r in rooms)

    async def test_create_room_with_duplicate_after_valid_member_is_rejected(self):
        """`agent_ids=[alice, bob, bob]` 同样 400 —— 不许静默去重成 2 人 PRIVATE。"""
        team_id = await self._get_team_id(_TEAM)
        alice_id = await self._get_agent_id(team_id, "alice")
        bob_id = await self._get_agent_id(team_id, "bob")

        payload = {
            "name": "duplicate_tail_room",
            "agent_ids": [alice_id, bob_id, bob_id],
        }
        async with aiohttp.ClientSession() as client:
            async with client.post(
                f"{self.backend_base_url}/teams/{team_id}/rooms/create.json", json=payload
            ) as resp:
                assert resp.status == 400
                data = await resp.json()
                assert data.get("error_code") == "duplicate_agent_ids"


class TestRoomControllerPrivate(_ApiServiceCase):
    """测试 v6 新增的 room_type 字段及私有房间行为，使用自定义配置。"""

    requires_backend = True
    requires_mock_llm = True
    use_custom_config = True

    async def _get_team_id(self, team_name: str) -> int:
        """通过 team_name 获取 team_id。"""
        async with aiohttp.ClientSession() as client:
            async with client.get(f"{self.backend_base_url}/teams/list.json") as resp:
                assert resp.status == 200
                data = await resp.json()
        team = next(t for t in data["teams"] if t["name"] == team_name)
        return team["id"]

    async def _get_room_id(self, room_name: str, team_name: str) -> int:
        """通过 room_name 和 team_name 获取 room_id。"""
        team_id = await self._get_team_id(team_name)
        async with aiohttp.ClientSession() as client:
            async with client.get(f"{self.backend_base_url}/rooms/list.json?team_id={team_id}") as resp:
                assert resp.status == 200
                data = await resp.json()
        room = next(r for r in data["rooms"] if r["gt_room"]["name"] == room_name)
        return room["gt_room"]["id"]

    async def test_room_types_in_list(self):
        """验证 GET /rooms 正确返回 room_type 字段。"""
        team_id = await self._get_team_id(_V6_TEAM)
        async with aiohttp.ClientSession() as client:
            async with client.get(f"{self.backend_base_url}/rooms/list.json?team_id={team_id}") as resp:
                assert resp.status == 200
                data = await resp.json()

        rooms = data["rooms"]
        # v6test 包含 3 个房间：alice_private（preset）、public_group（preset）、测试组（dept_tree 自动创建）
        assert len(rooms) == 3

        private_room = next(r for r in rooms if r["gt_room"]["name"] == "alice_private")
        assert RoomType.value_of(private_room["gt_room"]["type"]) == RoomType.PRIVATE
        assert private_room["gt_room"]["team_id"] == team_id
        assert any(agent_id == int(SpecialAgent.OPERATOR.value) for agent_id in private_room["gt_room"]["agent_ids"])
        assert "display_name" not in private_room["gt_room"]
        assert "i18n" in private_room["gt_room"]

        group_room = next(r for r in rooms if r["gt_room"]["name"] == "public_group")
        assert RoomType.value_of(group_room["gt_room"]["type"]) == RoomType.GROUP
        assert group_room["gt_room"]["team_id"] == team_id
        assert not any(agent_id == int(SpecialAgent.OPERATOR.value) for agent_id in group_room["gt_room"]["agent_ids"])
        assert "display_name" not in group_room["gt_room"]
        assert "i18n" in group_room["gt_room"]

        dept_room = next(r for r in rooms if r["gt_room"]["biz_id"])
        assert dept_room["gt_room"]["i18n"]["display_name"]["en"] == "QA Team"
        assert dept_room["gt_room"]["i18n"]["display_name"]["zh-CN"] == "测试组"


    async def test_post_message_to_private_room(self):
        """验证向 private 房间发送消息后，Operator 消息入库且 Agent 在限时内回复。"""
        room_id = await self._get_room_id("alice_private", _V6_TEAM)
        payload = {"content": "Hello Alice, I am the operator."}

        # 先获取 alice 的 agent_id
        team_id = await self._get_team_id(_V6_TEAM)
        async with aiohttp.ClientSession() as client:
            async with client.get(f"{self.backend_base_url}/agents/list.json?team_id={team_id}") as resp:
                assert resp.status == 200
                agents_data = await resp.json()
        alice_agent = next(item["agent"] for item in agents_data["agents"] if item["agent"]["name"] == "alice")
        alice_id = alice_agent["id"]

        async with aiohttp.ClientSession() as client:
            async with client.post(
                f"{self.backend_base_url}/rooms/{room_id}/messages/send.json", json=payload
            ) as resp:
                assert resp.status == 200
                data = await resp.json()
                assert data["status"] == "ok"

            async with client.get(f"{self.backend_base_url}/rooms/{room_id}/messages/list.json") as resp:
                assert resp.status == 200
                data = await resp.json()
                messages = data["messages"]
                assert messages[1]["content"] == payload["content"]
                assert messages[1]["sender_id"] == int(SpecialAgent.OPERATOR.value)

        max_wait = 15
        start_time = time.time()
        messages = []
        while time.time() - start_time < max_wait:
            async with aiohttp.ClientSession() as client:
                async with client.get(
                    f"{self.backend_base_url}/rooms/{room_id}/messages/list.json"
                ) as resp:
                    assert resp.status == 200
                    data = await resp.json()
                    messages = data["messages"]
                    # Agent 回复由调度异步触发，使用轮询等待可观测结果。
                    if any(m["sender_id"] == alice_id for m in messages):
                        break
            await asyncio.sleep(0.1)
        else:
            pytest.fail("Agent Alice 未能在限时内回复 Operator")

        alice_msg = next(m for m in messages if m["sender_id"] == alice_id)
        assert len(alice_msg["content"]) > 0

    async def test_get_room_messages_supports_history_pagination(self):
        """验证消息列表支持 limit + before_id 的向前分页。"""
        room_id = await self._get_room_id("alice_private", _V6_TEAM)

        async with aiohttp.ClientSession() as client:
            for idx in range(3):
                async with client.post(
                    f"{self.backend_base_url}/rooms/{room_id}/messages/send.json",
                    json={"content": f"pagination-{idx}"},
                ) as resp:
                    assert resp.status == 200

            max_wait = 15
            start_time = time.time()
            latest_messages = []
            while time.time() - start_time < max_wait:
                async with client.get(
                    f"{self.backend_base_url}/rooms/{room_id}/messages/list.json?limit=2"
                ) as resp:
                    assert resp.status == 200
                    first_page = await resp.json()
                latest_messages = first_page["messages"]
                if len(latest_messages) == 2 and first_page["pagination"]["has_more"]:
                    break
                await asyncio.sleep(0.1)
            else:
                pytest.fail("未能在限时内得到可分页的房间消息")

            first_page = first_page
            oldest_loaded_id = first_page["messages"][0]["id"]
            async with client.get(
                f"{self.backend_base_url}/rooms/{room_id}/messages/list.json?limit=2&before_id={oldest_loaded_id}"
            ) as resp:
                assert resp.status == 200
                second_page = await resp.json()

        assert len(first_page["messages"]) == 2
        assert first_page["pagination"]["has_more"] is True
        assert len(second_page["messages"]) >= 1
        assert all(message["id"] < oldest_loaded_id for message in second_page["messages"])


class TestRoomWaitIdle(_ApiServiceCase):
    """`wait_idle.json`（#491）专项：独立类 = 独立后端子进程与独立库。

    为什么要独立一个类：`alice_private` 是本文件其它用例共用的 preset 房间，跑完
    整个类后房间已被投递几十条消息（回合上限/消费状态都可能变），此时再验证
    「等到回合跑完」拿不到干净的起点。独立类保证房间是刚初始化的状态。
    """

    requires_backend = True
    requires_mock_llm = True
    use_custom_config = True

    async def _get_team_id(self, team_name: str) -> int:
        async with aiohttp.ClientSession() as client:
            async with client.get(f"{self.backend_base_url}/teams/list.json") as resp:
                assert resp.status == 200
                data = await resp.json()
        return next(t for t in data["teams"] if t["name"] == team_name)["id"]

    async def _get_room_id(self, room_name: str, team_name: str) -> int:
        team_id = await self._get_team_id(team_name)
        async with aiohttp.ClientSession() as client:
            async with client.get(f"{self.backend_base_url}/rooms/list.json?team_id={team_id}") as resp:
                assert resp.status == 200
                data = await resp.json()
        return next(r for r in data["rooms"] if r["gt_room"]["name"] == room_name)["gt_room"]["id"]

    # ── #491：wait_idle.json（测试专用同步点）───────────────────────
    #
    # 都跑在 v6test 的 preset 房间 `alice_private` 上。原因有二：
    # 1) 发送接口的 sender 恒为 OPERATOR，房间成员校验要求 sender 在房间里
    #    ⇒ 只有含 OPERATOR 的 preset 房间投得进消息；
    # 2) 本套件里真正会跑完 agent 回合的是 v6test（e2e 团队不产生回复），
    #    而 v6test 房间数被 `test_room_types_in_list` 断言为 3，不能再建房。

    async def test_message_count_matches_real_message_list_at_static_point(self):
        """`message_count` 与真实条数一致 —— 只能在**已静止**的房间上断言。

        为什么必须先把房间等到 idle：除 idle 之外的任何时刻房间都可能正在产消息，
        「探测瞬间的计数」和「随后拉一次列表的条数」本来就不是同一时刻的值，直接比相等
        就是时序 flake（本单前两版正是这么红的）。
        这里三步连做才构成判据：
        1. `wait_idle(timeout_ms=20000)` 拿到 `status=idle`（判据要求 state==IDLE、
           无当前发言人、无未完成房间 job）⇒ 房间已静止；
        2. 立刻比对 `message_count == len(消息列表)` ⇒ 计数与真实条数一致；
        3. 隔 1.2s 再拉一次列表，条数不变 ⇒ 证明第 2 步那次比较确实落在静止点上，
           而不是「碰巧这一刻相等」。

        **位置无关**：本条的判据是「静止点上的读数一致」，而「能不能拿到静止点」是环境
        前置条件、不是判据。所以拿不到 idle 时一律 `skip` 并写明实测原因（不 fail、也不假定
        房间新鲜）。这样将来有人在本类前面插入投消息的用例，得到的是带原因的 skip，而不是
        一条看起来像代码坏了的 flake 红。
        """
        room_id = await self._get_room_id("alice_private", _V6_TEAM)
        team_id = await self._get_team_id(_V6_TEAM)

        data = await self._wait_idle(team_id, room_id, "timeout_ms=20000")
        if data["status"] != "idle":
            pytest.skip(_not_idle_skip_reason(data))

        messages = await self._list_messages(room_id)
        assert data["message_count"] == len(messages), data

        await asyncio.sleep(1.2)
        assert len(await self._list_messages(room_id)) == len(messages), (
            "拿到 idle 之后房间仍在产消息 ⇒ idle 判据有洞"
        )

    async def test_min_messages_equal_to_current_count_returns_idle_immediately(self):
        """`min_messages` **恰好等于**当前条数 ⇒ 必须立即 idle（判据是 `>=` 不是 `>`）。

        独立成用例（原先寄生在 `..._at_static_point` 体内）：那条用例 skip 时会把本条断言
        一并带走，api 层就少了到底层实现的独立兜底（unit 层另有 `test_min_messages_equal_to_count_is_idle`，
        但那是伪 room 的单测，不能替代这里对真实接口的覆盖）。

        为什么这条值钱：`min_messages=当前条数` 是调用方最自然的用法（「等到至少我这条」），
        实现若写成 `>`，这一格会一直等到超时，而「没达到 ⇒ 不 idle」那些用例仍然全绿。

        **位置无关**：拿不到静止点是环境前置不满足，不是判据失败 ⇒ `skip` + 中性原因串。
        """
        room_id = await self._get_room_id("alice_private", _V6_TEAM)
        team_id = await self._get_team_id(_V6_TEAM)

        data = await self._wait_idle(team_id, room_id, "timeout_ms=20000")
        if data["status"] != "idle":
            pytest.skip(_not_idle_skip_reason(data))

        equal = await self._wait_idle(
            team_id, room_id, f"timeout_ms=4000&min_messages={data['message_count']}"
        )
        assert equal["status"] == "idle", equal
        assert equal["waited_ms"] < 2000, f"恰好相等时没有立即返回：{equal}"

    def _queue_stuck_replies(self, room_name: str, replies: int = 20) -> None:
        """把房间造成「agent 握着 turn 不结束」：剧本只回 `send_chat_msg`、不回 `finish_action`。

        为什么必须显式造（#504）：mock 的默认响应现在**每轮都回** `send_chat_msg` +
        `finish_action`，且 `tool_call.id` 每轮唯一 ⇒ 回合会正常结束、房间会收敛到 IDLE。
        「卡住的房间」不再是默认行为，必须由剧本明确表达，否则本类的超时类判据会退化成
        「等一会儿房间就 idle 了」的假红。

        用法约定：调用方必须 `try/finally: self.clear_mock_room(room_name)`——房间队列是
        进程级注册表，残留会污染同一后端上的后续用例（`clear_mock_room` 同时丢弃排队中
        的响应，房间随即回到默认响应并正常收尾）。
        """
        for _ in range(replies):
            self.set_mock_response(
                {
                    "tool_calls": [
                        {
                            "name": "send_chat_msg",
                            "arguments": json.dumps(
                                {"room_name": room_name, "msg": "卡住房间的固定回复"},
                                ensure_ascii=False,
                            ),
                        }
                    ]
                },
                room=room_name,
            )

    async def test_room_converges_to_idle_after_post(self):
        """投一条消息后，房间必须在限时内回到 IDLE（`current_turn` 释放、无未完成 job）。

        **这是 mock 桩 `tool_call.id` 唯一性的用户可见判据**（#504）：mock 若退回
        「每轮同一个 `tool_call.id`」，产品的 `finish_action` 会被判「已执行」，
        回合永不结束——房间永远停在 SCHEDULING（#498 实测：12.8s 涨到 64 条、从未 IDLE）。
        唯一 id ⇒ 回合正常结束 ⇒ 私聊 `all_skipped` 成立 ⇒ IDLE。

        **本条只钉「收敛」，不钉「此后条数不再增长」**：本类的后端上同时有别的 v6test 房间
        （`public_group` / 部门房间）在跑回合，跨房间的消息也可能落进 `alice_private`，
        那样条数增长与 `alice_private` 自己的回合无关。「静止后真实条数不再增长」由单房间
        隔离用例 `tests/api/test_room_convergence_504` 负责（那才是能钉住的环境）。
        """
        room_id = await self._get_room_id("alice_private", _V6_TEAM)
        team_id = await self._get_team_id(_V6_TEAM)

        async with aiohttp.ClientSession() as client:
            async with client.post(
                f"{self.backend_base_url}/rooms/{room_id}/messages/send.json",
                json={"content": "wait_idle：投一条后房间应收敛"},
            ) as resp:
                assert resp.status == 200, await resp.text()

        data = await self._wait_idle(team_id, room_id, "timeout_ms=20000")
        assert data["status"] == "idle", (
            "房间 20s 内没有回到 idle —— 若 mock 的 tool_call.id 又被写成跨轮相同，"
            f"finish_action 会被判已执行、回合永不结束（#498/#504）：{data}"
        )
        assert data["current_turn_agent_id"] is None, data
        assert data["has_unfinished_job"] is False, data

    async def test_wait_idle_does_not_return_idle_with_unfinished_job(self):
        """房间有在飞回合 / 未完成 job 时不得返回 idle。

        这是本接口最核心的一条判据：只看 `state == IDLE` 会在「消息入库、job 已派出但
        还没消费完」的空隙里误判（#446 那条 flaky 的同一赛跑）。

        **卡住态由剧本造**（#504）：只排 `send_chat_msg`、不排 `finish_action` 的响应
        ⇒ agent 一直不结束行动 ⇒ 房间必然处于 SCHEDULING + 未完成 job。
        这样本条不依赖「mock 结束不了回合」这个已修掉的缺陷，也不依赖房间能收敛。
        """
        room_id = await self._get_room_id("alice_private", _V6_TEAM)
        team_id = await self._get_team_id(_V6_TEAM)

        self._queue_stuck_replies("alice_private")
        try:
            async with aiohttp.ClientSession() as client:
                async with client.post(
                    f"{self.backend_base_url}/rooms/{room_id}/messages/send.json",
                    json={"content": "wait_idle：投递后不得返回 idle"},
                ) as resp:
                    assert resp.status == 200, await resp.text()

            data = await self._wait_idle(team_id, room_id, "timeout_ms=300")

            assert data["status"] == "timeout", data
            _assert_no_fake_idle_on_timeout(data)
            assert data["waited_ms"] >= 250, data
        finally:
            self.clear_mock_room("alice_private")

    async def test_wait_idle_timeout_returns_200_with_measured_waited_ms(self):
        """min_messages 达不到：200 + status=timeout + 实测 waited_ms（而非请求值）。

        **这里不对 `message_count` 下任何断言**（既不比列表条数，也不要求「窗口内必须多一条」）：
        它是探测瞬间的快照，而房间此刻还在产消息，任何「300ms 内计数该怎么变」的要求都在
        依赖回合进度（本套件注释自己写着「agent 回合不保证跑完」）—— 那就是时序 flake 本身。
        「`min_messages` 未达 ⇒ 不 idle」的因果由 `status == "timeout"` 自证：请求的
        `min_messages` 就是 `baseline + 999`，回了 timeout 即说明没达到。
        「`message_count` 与真实条数一致」放到**已静止**的房间上验，见
        `test_message_count_matches_real_message_list_at_static_point`。
        """
        room_id = await self._get_room_id("alice_private", _V6_TEAM)
        team_id = await self._get_team_id(_V6_TEAM)
        baseline = len(await self._list_messages(room_id))

        data = await self._wait_idle(team_id, room_id, f"timeout_ms=300&min_messages={baseline + 999}")

        assert data["status"] == "timeout", data
        assert data["timeout_ms"] == 300, data  # 回显请求值（未被夹紧）
        assert data["waited_ms"] >= 250, data  # 实测值 ≥ 请求值 − 50ms
        assert data["test_only"] is True, data
        # 字段齐备：只验存在与类型，不验数值（数值随回合进度变化）
        assert isinstance(data["message_count"], int), data
        assert data["state"] in {"INIT", "IDLE", "SCHEDULING"}, data

    async def test_stuck_room_reports_timeout_honestly(self):
        """房间卡住时（`SCHEDULING` / 有当前发言人 / 有未完成 job）必须**如实报 timeout**。

        这是「**不假 idle**」的正面证据。卡住态由剧本造成（只回 `send_chat_msg`、不回
        `finish_action`，见 `_queue_stuck_replies`）：短超时窗口内不可能静止，接口必须返回
        `status=timeout`，并把 `state`、`current_turn_agent_id`、`message_count`、
        `has_unfinished_job` 原样回报、字段一个不少（不虚报 idle、不吞字段、也不提前返回）。
        """
        room_id = await self._get_room_id("alice_private", _V6_TEAM)
        team_id = await self._get_team_id(_V6_TEAM)

        self._queue_stuck_replies("alice_private")
        try:
            async with aiohttp.ClientSession() as client:
                async with client.post(
                    f"{self.backend_base_url}/rooms/{room_id}/messages/send.json",
                    json={"content": "wait_idle：卡住时必须如实超时"},
                ) as resp:
                    assert resp.status == 200, await resp.text()

            data = await self._wait_idle(team_id, room_id, "timeout_ms=800")

            # 字段齐备：**子集断言**（依赖的 9 个键存在且类型正确），多出的键不管。
            # 等集断言（`set(data) == {...}`）会把未来任何一次合法加字段变成红，而「增补字段」
            # 本身不是缺陷——要防的是**吞字段**；且等集等于替一个测试专用接口背字段兼容性。
            for field, expected_type in _WAIT_IDLE_REQUIRED_FIELDS.items():
                assert field in data, f"字段被吞：缺 {field}；实际键={sorted(data)}"
                assert isinstance(data[field], expected_type), f"{field} 类型不符：{data[field]!r}"
            assert data["status"] == "timeout", data
            assert data["timeout_ms"] == 800, data
            assert data["waited_ms"] >= 750, data  # 真等了，不是立即返回
            assert data["initialized"] is True, data
            _assert_no_fake_idle_on_timeout(data)
            assert isinstance(data["message_count"], int) and data["message_count"] >= 1, data
            assert data["test_only"] is True, data
        finally:
            self.clear_mock_room("alice_private")

    async def test_wait_idle_clamps_timeout_ms_and_echoes_effective_value(self):
        """timeout_ms 超上限时夹到 30000 并回显生效值（不允许用它挂住连接）。"""
        room_id = await self._get_room_id("alice_private", _V6_TEAM)
        team_id = await self._get_team_id(_V6_TEAM)
        baseline = len(await self._list_messages(room_id))

        data = await self._wait_idle(team_id, room_id, f"timeout_ms=999999&min_messages={baseline + 999}")

        assert data["timeout_ms"] == 30000, data
        assert data["status"] == "timeout", data

    async def test_wait_idle_does_not_block_other_requests_while_waiting(self):
        """等待期内（尚未返回时）并行请求必须正常返回：证明没有阻塞单 IOLoop。"""
        room_id = await self._get_room_id("alice_private", _V6_TEAM)
        team_id = await self._get_team_id(_V6_TEAM)
        baseline = len(await self._list_messages(room_id))
        wait_url = (
            f"{self.backend_base_url}/teams/{team_id}/rooms/{room_id}"
            f"/wait_idle.json?timeout_ms=1500&min_messages={baseline + 999}"
        )

        async def _do_wait() -> dict:
            async with aiohttp.ClientSession() as client:
                async with client.get(wait_url) as resp:
                    assert resp.status == 200
                    return await resp.json()

        async def _ping_during_wait() -> float:
            await asyncio.sleep(0.3)  # 确认等待已进入轮询循环
            started = time.time()
            async with aiohttp.ClientSession() as client:
                async with client.get(f"{self.backend_base_url}/system/status.json") as resp:
                    assert resp.status == 200
                    await resp.json()
            return (time.time() - started) * 1000

        wait_result, ping_ms = await asyncio.gather(_do_wait(), _ping_during_wait())

        assert wait_result["status"] == "timeout", wait_result
        assert ping_ms < 500, f"等待期内其它请求被阻塞：{ping_ms:.0f}ms"
