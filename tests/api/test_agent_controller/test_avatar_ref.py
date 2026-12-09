"""头像引用（#517 引入、#518 改为 `<kind>:<payload>` 字符串）的端到端 API 行为。

为什么要一组走真后端 + 真 SQLite 的用例（而不是只测 controller 纯逻辑）：

1. `avatar` 要能从 DB 字段一路流到 `GET /agents/<id>.json` 的 JSON 里，中间经过
   peewee 的 `to_json()` 与 pydantic 的 `AgentRuntimeInfo`。**任何一环漏字段，功能就是
   「点了没反应」**，纯逻辑单测发现不了（单测里 agent 是 SimpleNamespace，天然带该属性）。
2. 迁移是否真的在这条链上跑过（测试基座建库走的就是 `migrate_database`），且列是文本形态。
3. 「不洗牌」的落点：没传该字段的请求不许把它抹掉。
4. #518 的边界：**编码空间容纳未来形态，但写入只放行已实现 kind**。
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
        status, _ = await self._modify(agent_id, {"avatar": None})
        assert status == 200

    async def _disable_team(self, team_id: int) -> None:
        """停用团队（修改 agents/dept_tree 前必须停用）。"""
        async with aiohttp.ClientSession() as client:
            async with client.post(
                f"{self.backend_base_url}/teams/{team_id}/set_enabled.json",
                json={"enabled": False},
            ) as resp:
                assert resp.status == 200


class TestAgentAvatarRefApi(_AvatarApiCase):
    """`POST /agents/<id>/modify_properties.json` 的 `avatar` 字段。"""

    async def test_detail_exposes_avatar_and_defaults_to_null(self):
        """详情里必须有这个字段，且新装/存量 Agent 默认是 null（= 沿用名字哈希）。"""
        team_id = await self._get_team_id("e2e")
        agent_id = await self._get_agent_id(team_id, "alice")

        await self._reset_avatar(agent_id)
        detail = await self._detail(agent_id)

        assert "avatar" in detail, f"详情缺 avatar，前端会永远回落到哈希：{sorted(detail)}"
        assert detail["avatar"] is None
        assert "avatar_index" not in detail, "首版的整数列不应再出现"

    async def test_list_exposes_avatar(self):
        """列表（消息流 / 成员抽屉 / Agent 卡片的数据源）也要带这个字段。"""
        team_id = await self._get_team_id("e2e")
        async with aiohttp.ClientSession() as client:
            async with client.get(f"{self.backend_base_url}/agents/list.json?team_id={team_id}") as resp:
                assert resp.status == 200
                data = await resp.json()

        assert data["agents"], "e2e 团队应有成员"
        for item in data["agents"]:
            assert "avatar" in item["agent"], sorted(item["agent"])

    async def test_set_persists_and_survives_reread(self):
        """设置后重新读详情仍是同一个引用（真持久化，不是前端状态）。"""
        team_id = await self._get_team_id("e2e")
        agent_id = await self._get_agent_id(team_id, "alice")

        try:
            status, body = await self._modify(agent_id, {"avatar": "builtin:057"})
            assert status == 200, body
            assert body["agent"]["avatar"] == "builtin:057"

            assert (await self._detail(agent_id))["avatar"] == "builtin:057"
        finally:
            await self._reset_avatar(agent_id)

    async def test_non_padded_input_is_stored_normalized(self):
        """`builtin:57` 与 `builtin:057` 是同一个设置 ⇒ 入库只保留补零写法。

        这样库里同一语义只有一种表现（读侧、`LIKE` 筛选、后续 diff 都不会因为
        「同值多形」而变复杂）。
        """
        team_id = await self._get_team_id("e2e")
        agent_id = await self._get_agent_id(team_id, "alice")

        try:
            status, body = await self._modify(agent_id, {"avatar": "builtin:57"})
            assert status == 200, body
            assert body["agent"]["avatar"] == "builtin:057"
            assert (await self._detail(agent_id))["avatar"] == "builtin:057"
        finally:
            await self._reset_avatar(agent_id)

    async def test_clear_with_explicit_null(self):
        """显式 `null` = 清除设置（回到哈希），不是空串、不是「保持原值」。"""
        team_id = await self._get_team_id("e2e")
        agent_id = await self._get_agent_id(team_id, "alice")

        status, _ = await self._modify(agent_id, {"avatar": "builtin:012"})
        assert status == 200

        status, body = await self._modify(agent_id, {"avatar": None})
        assert status == 200, body
        assert body["agent"]["avatar"] is None
        assert (await self._detail(agent_id))["avatar"] is None

    async def test_absent_field_keeps_existing_value(self):
        """**不洗牌的关键一条**：只改模型的请求不许把已设置的头像抹掉。"""
        team_id = await self._get_team_id("e2e")
        agent_id = await self._get_agent_id(team_id, "alice")

        try:
            assert (await self._modify(agent_id, {"avatar": "builtin:057"}))[0] == 200
            status, body = await self._modify(agent_id, {"model": ""})
            assert status == 200, body
            assert body["agent"]["avatar"] == "builtin:057"
        finally:
            await self._reset_avatar(agent_id)

    async def test_rejects_out_of_range_without_writing(self):
        """编号越界必须被拒，且库里原值不变（不是「先写后报错」）。"""
        team_id = await self._get_team_id("e2e")
        agent_id = await self._get_agent_id(team_id, "alice")

        try:
            assert (await self._modify(agent_id, {"avatar": "builtin:057"}))[0] == 200

            for bad in ("builtin:0", "builtin:117", "builtin:9999", "builtin:-1"):
                status, body = await self._modify(agent_id, {"avatar": bad})
                assert status != 200, f"{bad} 应被拒：{body}"
                assert body.get("error_code") == "invalid_avatar", body

            assert (await self._detail(agent_id))["avatar"] == "builtin:057"
        finally:
            await self._reset_avatar(agent_id)

    async def test_rejects_unimplemented_kind(self):
        """**#518 的核心边界**：编码空间容得下未来形态，但本版只放行 builtin。

        `user:123` 形态合法、未来会实现，现在写进去等于写坏数据（前端渲染不出来、
        会回落到哈希），所以必须拒。

        ⚠️ **这一组不判别 kind 白名单**（#519 追加的说明）：三个值的载荷都不合法
        （`123` 越界、`https://...`/`smile` 不是十进制数字），删掉白名单它们也会被载荷层挡住。
        真正判别白名单的是紧跟着的 `test_rejects_unimplemented_kind_with_valid_payload`。
        """
        team_id = await self._get_team_id("e2e")
        agent_id = await self._get_agent_id(team_id, "alice")

        try:
            assert (await self._modify(agent_id, {"avatar": "builtin:057"}))[0] == 200

            for bad in ("user:123", "url:https://example.com/a.png", "emoji:smile"):
                status, body = await self._modify(agent_id, {"avatar": bad})
                assert status != 200, f"{bad} 应被拒：{body}"
                assert body.get("error_code") == "invalid_avatar", body

            assert (await self._detail(agent_id))["avatar"] == "builtin:057"
        finally:
            await self._reset_avatar(agent_id)

    async def test_rejects_unimplemented_kind_with_valid_payload(self):
        """**判别性用例（#519）**：载荷合法、kind 未实现 ⇒ 拒，且**库里的值不变**。

        为什么必须单独一组：上面那组的载荷本身就非法，删掉 kind 白名单也不红 ——
        判据被上游层「顺手挡住」，等于白名单没有测试承重。这一组的输入**只能**被白名单挡住：

            user:044 / url:044 / builtin2:044

        三者的载荷 `044` 都在 1..116 内、形态也符合 `<kind>:<payload>`，唯一的「错」是
        kind 不在白名单里。删掉白名单 ⇒ 这些值会被接受并写进库 ⇒ 这里必须变红。

        断言两件事：①被拒且 `error_code=invalid_avatar`；②**拒绝要写不进**（库里仍是原值）。
        """
        team_id = await self._get_team_id("e2e")
        agent_id = await self._get_agent_id(team_id, "alice")

        try:
            assert (await self._modify(agent_id, {"avatar": "builtin:057"}))[0] == 200

            for bad in ("user:044", "url:044", "builtin2:044"):
                status, body = await self._modify(agent_id, {"avatar": bad})
                assert status != 200, f"{bad} 的载荷合法、但 kind 未实现，必须拒：{body}"
                assert body.get("error_code") == "invalid_avatar", body
                # 拒绝必须是「没写进去」，不是「先写后报错」
                assert (await self._detail(agent_id))["avatar"] == "builtin:057", bad

            # 收尾再确认一次：三次非法写入之后，库里仍是那个合法值
            assert (await self._detail(agent_id))["avatar"] == "builtin:057"
        finally:
            await self._reset_avatar(agent_id)

    async def test_rejects_wrong_type_without_writing(self):
        """类型不对（数字 / 布尔 / 浮点 / 数组）在请求解析阶段就被拒。

        这一档由请求模型的 `StrictStr` 拦下，走 pydantic 的统一校验错误（`error_code`
        为 None、`error_desc` 里带字段名），所以这里只钉「被拒 + 没写库」。
        重点是 `57` / `true` 不会被悄悄转成字符串写进库。
        """
        team_id = await self._get_team_id("e2e")
        agent_id = await self._get_agent_id(team_id, "alice")

        try:
            assert (await self._modify(agent_id, {"avatar": "builtin:057"}))[0] == 200

            for bad in (57, True, 1.5, ["builtin:057"]):
                status, body = await self._modify(agent_id, {"avatar": bad})
                assert status != 200, f"{bad!r} 应被拒：{body}"

            assert (await self._detail(agent_id))["avatar"] == "builtin:057"
        finally:
            await self._reset_avatar(agent_id)

    async def test_team_save_keeps_avatar(self):
        """团队「全量保存成员」不许把已设置的头像冲掉（存量不洗牌的另一条入口）。

        团队管理后台保存走的是 `PUT /teams/<id>/agents/save.json` 全量覆盖；
        `overwrite_team_agents` 对已有 Agent 复用原对象、只覆盖 name/模板/模型等字段，
        所以 `avatar` 应当原样保留 —— 这条用真库验，不靠读代码推断。
        """
        team_id = await self._get_team_id("e2e")
        alice_id = await self._get_agent_id(team_id, "alice")

        try:
            assert (await self._modify(alice_id, {"avatar": "builtin:044"}))[0] == 200
            await self._disable_team(team_id)

            async with aiohttp.ClientSession() as client:
                async with client.get(
                    f"{self.backend_base_url}/agents/list.json?team_id={team_id}"
                ) as resp:
                    agents = [item["agent"] for item in (await resp.json())["agents"]]

                # 原样回填每个成员（全员在列表里 ⇒ 不会有成员被顺带设为离职）。
                # `avatar` **故意不在 payload 里**：全量保存的 payload 没有这个字段，
                # 正是要验的那条路径。
                payload = {
                    "agents": [
                        {
                            "id": agent["id"],
                            "name": agent["name"],
                            "role_template_id": agent["role_template_id"],
                            "model": agent.get("model") or "",
                            "driver": agent.get("driver") or "native",
                        }
                        for agent in agents
                    ]
                }
                async with client.put(
                    f"{self.backend_base_url}/teams/{team_id}/agents/save.json",
                    json=payload,
                ) as resp:
                    assert resp.status == 200, await resp.text()

            assert (await self._detail(alice_id))["avatar"] == "builtin:044"
        finally:
            await self._reset_avatar(alice_id)
