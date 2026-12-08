"""头像编号（#517）的端到端 API 行为：写入 / 清除 / 非法拒绝 / 不误伤。

为什么要一组走真后端 + 真 SQLite 的用例（而不是只测 controller 纯逻辑）：

1. `avatar_index` 要能从 DB 字段一路流到 `GET /agents/<id>.json` 的 JSON 里，中间经过
   peewee 的 `to_json()` 与 pydantic 的 `AgentRuntimeInfo`。**任何一环漏字段，功能就是「点了
   没反应」**，纯逻辑单测发现不了（单测里 agent 是 SimpleNamespace，天然带这个属性）。
2. 迁移是否真的在这条链上跑过（测试基座建库走的就是 `migrate_database`）。
3. 「不洗牌」的落点：没传该字段的请求不许把它抹掉。
"""

from __future__ import annotations

import os
import sys

import aiohttp

from ...base import ServiceTestCase

if os.name == "posix" and sys.platform == "darwin":
    os.environ.setdefault("OBJC_DISABLE_INITIALIZE_FORK_SAFETY", "YES")


class _AvatarApiCase(ServiceTestCase):
    """API 测试基类：每个测试类在独立子进程中启动后端与 MockLLM。"""

    requires_backend = True
    requires_mock_llm = True

    async def _get_team_id(self, team_name: str) -> int:
        async with aiohttp.ClientSession() as client:
            async with client.get(f"{self.backend_base_url}/teams/list.json") as resp:
                assert resp.status == 200
                data = await resp.json()
        return next(team["id"] for team in data["teams"] if team["name"] == team_name)

    async def _get_agent_id(self, team_id: int, agent_name: str) -> int:
        async with aiohttp.ClientSession() as client:
            async with client.get(f"{self.backend_base_url}/agents/list.json?team_id={team_id}") as resp:
                assert resp.status == 200
                data = await resp.json()
        return next(item["agent"]["id"] for item in data["agents"] if item["agent"]["name"] == agent_name)

    async def _detail(self, agent_id: int) -> dict:
        async with aiohttp.ClientSession() as client:
            async with client.get(f"{self.backend_base_url}/agents/{agent_id}.json") as resp:
                assert resp.status == 200
                return (await resp.json())["agent"]

    async def _modify(self, agent_id: int, payload: dict) -> tuple[int, dict]:
        async with aiohttp.ClientSession() as client:
            async with client.post(
                f"{self.backend_base_url}/agents/{agent_id}/modify_properties.json",
                json=payload,
            ) as resp:
                return resp.status, await resp.json()

    async def _reset_avatar(self, agent_id: int) -> None:
        """把头像清回「未设置」，避免用例间互相污染（同类内共享一个 DB）。"""
        status, _ = await self._modify(agent_id, {"avatar_index": None})
        assert status == 200


class TestAgentAvatarIndexApi(_AvatarApiCase):
    """`POST /agents/<id>/modify_properties.json` 的 `avatar_index` 字段。"""

    async def test_detail_exposes_avatar_index_and_defaults_to_null(self):
        """详情里必须有这个字段，且新装/存量 Agent 默认是 null（= 沿用名字哈希）。"""
        team_id = await self._get_team_id("e2e")
        agent_id = await self._get_agent_id(team_id, "alice")

        await self._reset_avatar(agent_id)
        detail = await self._detail(agent_id)

        assert "avatar_index" in detail, f"详情缺 avatar_index，前端会永远回落到哈希：{sorted(detail)}"
        assert detail["avatar_index"] is None

    async def test_list_exposes_avatar_index(self):
        """列表（消息流 / 成员抽屉 / Agent 卡片的数据源）也要带这个字段。"""
        team_id = await self._get_team_id("e2e")
        async with aiohttp.ClientSession() as client:
            async with client.get(f"{self.backend_base_url}/agents/list.json?team_id={team_id}") as resp:
                assert resp.status == 200
                data = await resp.json()

        assert data["agents"], "e2e 团队应有成员"
        for item in data["agents"]:
            assert "avatar_index" in item["agent"], sorted(item["agent"])

    async def test_set_persists_and_survives_reread(self):
        """设置后重新读详情仍是同一个编号（真持久化，不是前端状态）。"""
        team_id = await self._get_team_id("e2e")
        agent_id = await self._get_agent_id(team_id, "alice")

        try:
            status, body = await self._modify(agent_id, {"avatar_index": 57})
            assert status == 200, body
            assert body["agent"]["avatar_index"] == 57

            assert (await self._detail(agent_id))["avatar_index"] == 57
        finally:
            await self._reset_avatar(agent_id)

    async def test_clear_with_explicit_null(self):
        """显式 `null` = 清除设置（回到哈希），不是 0、不是「保持原值」。"""
        team_id = await self._get_team_id("e2e")
        agent_id = await self._get_agent_id(team_id, "alice")

        status, _ = await self._modify(agent_id, {"avatar_index": 12})
        assert status == 200

        status, body = await self._modify(agent_id, {"avatar_index": None})
        assert status == 200, body
        assert body["agent"]["avatar_index"] is None
        assert (await self._detail(agent_id))["avatar_index"] is None

    async def test_absent_field_keeps_existing_value(self):
        """**不洗牌的关键一条**：只改模型的请求不许把已设置的头像抹掉。"""
        team_id = await self._get_team_id("e2e")
        agent_id = await self._get_agent_id(team_id, "alice")

        try:
            assert (await self._modify(agent_id, {"avatar_index": 57}))[0] == 200
            status, body = await self._modify(agent_id, {"model": ""})
            assert status == 200, body
            assert body["agent"]["avatar_index"] == 57
        finally:
            await self._reset_avatar(agent_id)

    async def test_rejects_out_of_range_without_writing(self):
        """整数越界必须被拒，且库里原值不变（不是「先写后报错」）。

        这两种是**取值范围**问题，走本接口自己的校验，因此有明确的 `error_code`。
        """
        team_id = await self._get_team_id("e2e")
        agent_id = await self._get_agent_id(team_id, "alice")

        try:
            assert (await self._modify(agent_id, {"avatar_index": 57}))[0] == 200

            for bad in (0, 117, -1, 9999):
                status, body = await self._modify(agent_id, {"avatar_index": bad})
                assert status != 200, f"{bad} 应被拒：{body}"
                assert body.get("error_code") == "invalid_avatar_index", body

            assert (await self._detail(agent_id))["avatar_index"] == 57
        finally:
            await self._reset_avatar(agent_id)

    async def test_team_save_keeps_avatar_index(self):
        """团队「全量保存成员」不许把已设置的头像冲掉（存量不洗牌的另一条入口）。

        团队管理后台保存走的是 `PUT /teams/<id>/agents/save.json` 全量覆盖；
        `overwrite_team_agents` 对已有 Agent 复用原对象、只覆盖 name/模板/模型等字段，
        所以 `avatar_index` 应当原样保留 —— 这条用真库验，不靠读代码推断。
        """
        team_id = await self._get_team_id("e2e")
        alice_id = await self._get_agent_id(team_id, "alice")

        try:
            assert (await self._modify(alice_id, {"avatar_index": 57}))[0] == 200

            async with aiohttp.ClientSession() as client:
                async with client.get(f"{self.backend_base_url}/role_templates/list.json") as resp:
                    templates = (await resp.json())["role_templates"]
                template_id = next(
                    item["id"] for item in templates
                    if item["name"] in {"alice", "bob", templates[0]["name"]}
                )

                # 修改 agents 前必须停用团队（与既有 save.json 用例同规）
                async with client.post(
                    f"{self.backend_base_url}/teams/{team_id}/set_enabled.json",
                    json={"enabled": False},
                ) as resp:
                    assert resp.status == 200

                async with client.get(
                    f"{self.backend_base_url}/agents/list.json?team_id={team_id}"
                ) as resp:
                    agents = [item["agent"] for item in (await resp.json())["agents"]]

                payload = {
                    "agents": [
                        {
                            "id": agent["id"],
                            "name": agent["name"],
                            "role_template_id": agent.get("role_template_id") or template_id,
                            "model": agent.get("model") or "",
                            "driver": "native",
                        }
                        for agent in agents
                    ]
                }
                async with client.put(
                    f"{self.backend_base_url}/teams/{team_id}/agents/save.json",
                    json=payload,
                ) as resp:
                    assert resp.status == 200, await resp.text()

            assert (await self._detail(alice_id))["avatar_index"] == 57
        finally:
            await self._reset_avatar(alice_id)

    async def test_rejects_wrong_type_without_writing(self):
        """类型不对（布尔 / 浮点 / 字符串）在请求解析阶段就被拒。

        这一档由请求模型的 `StrictInt` 拦下，走 pydantic 的统一校验错误（`error_code`
        为 None、`error_desc` 里带字段名），所以这里只钉「被拒 + 没写库」。
        重点是 `true` 不能变成 1 号头像 —— 宽松模式下 pydantic 会做这个转换。
        """
        team_id = await self._get_team_id("e2e")
        agent_id = await self._get_agent_id(team_id, "alice")

        try:
            assert (await self._modify(agent_id, {"avatar_index": 57}))[0] == 200

            for bad in (True, 1.5, "57", [57]):
                status, body = await self._modify(agent_id, {"avatar_index": bad})
                assert status != 200, f"{bad!r} 应被拒：{body}"

            assert (await self._detail(agent_id))["avatar_index"] == 57
        finally:
            await self._reset_avatar(agent_id)
