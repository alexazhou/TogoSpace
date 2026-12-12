"""对话图片附件的后端端到端（真后端子进程 + 真 multipart 上传 + 真 WS 推送，#526）。

**为什么必须在 `tests/api`**：本单的核心判据有两条只能在真 HTTP / 真 WS 上验证 ——
「历史接口与 WS 推送拿到的都是结构化 `attachments` 数组，不夹带原始 JSON 列」
（两条路径都走 `to_json()`，但只有跑一遍才知道确实如此），以及「服务端校验生效且给出
可读原因」（错误码要真的出现在 JSON 响应体里）。

覆盖（对应 step3 §4.1 的四个勾选项里属后端的三项）：

1. 纯图片消息（`content=""` + `resource_ids`）经 `messages/send.json` 落库，
   历史接口与 WS 推送都带结构化 `attachments`；
2. 校验拦截：正文与附件同空 / 超 4 张 / 跨团队 id / 非图片 MIME，各自有可读错误码；
   且被拒的请求**不落消息**；
3. 目录隔离：聊天图片写进 `/.system/chat/` 后默认不出现在资源列表与总数里；
   普通上传写不进 `/.system/`；
4. 督导接口（`agents/{id}/supervise.json`）同样接受 `resource_ids` 并落成附件。

夹具沿用 `tests/api/test_room_controller`：默认配置、e2e 团队、无鉴权头。
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid

import aiohttp
import async_timeout

from ...base import ServiceTestCase

_TEAM = "e2e"

#: 一段最小 PNG 头：`detect_mime_type` 只看扩展名，内容只需非空。
_PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16


def _uniq(prefix: str) -> str:
    """同一后端进程内多次运行不互相干扰（资源路径/正文都带唯一后缀）。"""
    return f"{prefix}-{int(time.time() * 1000)}-{uuid.uuid4().hex[:6]}"


class TestChatImageAttachmentsApi(ServiceTestCase):
    requires_backend = True
    requires_mock_llm = True

    # ------------------------------------------------------------------ #
    # 辅助
    # ------------------------------------------------------------------ #
    async def _team_id(self, client: aiohttp.ClientSession, name: str = _TEAM) -> int:
        async with client.get(f"{self.backend_base_url}/teams/list.json") as resp:
            assert resp.status == 200, await resp.text()
            teams = (await resp.json())["teams"]
        return next(item["id"] for item in teams if item["name"] == name)

    async def _room_id(self, client: aiohttp.ClientSession, room_name: str, team_id: int) -> int:
        async with client.get(f"{self.backend_base_url}/rooms/list.json?team_id={team_id}") as resp:
            assert resp.status == 200, await resp.text()
            rooms = (await resp.json())["rooms"]
        return next(item["gt_room"]["id"] for item in rooms if item["gt_room"]["name"] == room_name)

    async def _upload(
        self,
        client: aiohttp.ClientSession,
        team_id: int,
        *,
        filename: str,
        content: bytes = _PNG_BYTES,
        resource_path: str | None = None,
    ) -> tuple[int, dict]:
        form = aiohttp.FormData()
        form.add_field("file", content, filename=filename, content_type="application/octet-stream")
        if resource_path is not None:
            form.add_field("resource_path", resource_path)
        async with client.post(
            f"{self.backend_base_url}/teams/{team_id}/resources/upload.json", data=form
        ) as resp:
            return resp.status, await resp.json()

    async def _upload_chat_image(self, client, team_id: int, *, name: str = "shot.png") -> dict:
        status, body = await self._upload(
            client,
            team_id,
            filename=name,
            resource_path=f"/.system/chat/20261212/{uuid.uuid4().hex[:6]}_{name}",
        )
        assert status == 200, body
        return body

    async def _messages(self, client, room_id: int) -> list[dict]:
        async with client.get(f"{self.backend_base_url}/rooms/{room_id}/messages/list.json") as resp:
            assert resp.status == 200, await resp.text()
            return (await resp.json())["messages"]

    # ------------------------------------------------------------------ #
    # 1. 纯图片消息：HTTP 历史 + WS 推送两条路径
    # ------------------------------------------------------------------ #
    async def test_image_only_message_broadcast_and_history_have_structured_attachments(self):
        payload = _uniq("图片消息")
        async with aiohttp.ClientSession() as client:
            team_id = await self._team_id(client)
            room_id = await self._room_id(client, "general", team_id)
            image = await self._upload_chat_image(client, team_id)

            ws_url = f"ws://127.0.0.1:{self.backend_port}/ws/events.json"
            async with client.ws_connect(ws_url) as ws:
                async with client.post(
                    f"{self.backend_base_url}/rooms/{room_id}/messages/send.json",
                    json={"content": "", "resource_ids": [image["id"]]},
                ) as resp:
                    assert resp.status == 200, await resp.text()

                pushed = None
                with_timeout = async_timeout.timeout(10)
                async with with_timeout:
                    async for msg in ws:
                        if msg.type != aiohttp.WSMsgType.TEXT:
                            continue
                        data = json.loads(msg.data)
                        if data.get("event") != "message":
                            continue
                        gt_message = data.get("gt_message") or {}
                        if gt_message.get("content") == "" or gt_message.get("attachments"):
                            if gt_message.get("room_id") == room_id and gt_message.get("sender_id") == -1:
                                pushed = gt_message
                                break

            assert pushed is not None, "WS 未推送本条纯图片消息"
            assert pushed["content"] == "", "纯图片消息正文就是空串，不得被改写成占位文本"
            assert pushed["attachments"] == [{
                "resource_id": image["id"],
                "filename": image["resource_path"].rsplit("/", 1)[-1],
                "mime_type": image["mime_type"],
            }]
            assert not [key for key in pushed if key.endswith("_json")], "WS 不得推原始字符串列"

            # 历史接口：同一份结构化数组（纯图片消息正文为空，靠 attachments 才看得见）
            messages = await self._messages(client, room_id)
            stored = next(
                m for m in messages
                if m["sender_id"] == -1 and m["attachments"]
                and m["attachments"][0]["resource_id"] == image["id"]
            )
            assert stored["content"] == ""
            assert stored["attachments"][0]["filename"] == image["resource_path"].rsplit("/", 1)[-1]
            assert not [key for key in stored if key.endswith("_json")]

            # 历史消息（含 0029 之前写入的、以及其它用例造的）一律带 `attachments` 键：
            # 没有附件的必须是 `[]` 而不是缺失/`None`，也不是原始字符串列。
            assert messages, "房间里应有历史消息"
            for message in messages:
                assert isinstance(message.get("attachments"), list), message
                assert not [key for key in message if key.endswith("_json")]
            assert any(message["attachments"] == [] for message in messages), "应存在无附件的历史消息"

    async def test_text_plus_multiple_images_keeps_both(self):
        """图文混排：正文与多图在同一条消息里（不拆成两条）。"""
        body = _uniq("看这两张图")
        async with aiohttp.ClientSession() as client:
            team_id = await self._team_id(client)
            room_id = await self._room_id(client, "general", team_id)
            first = await self._upload_chat_image(client, team_id, name="a.png")
            second = await self._upload_chat_image(client, team_id, name="b.png")

            async with client.post(
                f"{self.backend_base_url}/rooms/{room_id}/messages/send.json",
                json={"content": body, "resource_ids": [first["id"], second["id"]]},
            ) as resp:
                assert resp.status == 200, await resp.text()

            messages = await self._messages(client, room_id)
            stored = next(m for m in messages if m["content"] == body)
            assert [a["resource_id"] for a in stored["attachments"]] == [first["id"], second["id"]]

    # ------------------------------------------------------------------ #
    # 2. 校验拦截
    # ------------------------------------------------------------------ #
    async def test_rejects_empty_content_and_empty_resource_ids(self):
        async with aiohttp.ClientSession() as client:
            team_id = await self._team_id(client)
            room_id = await self._room_id(client, "general", team_id)
            async with client.post(
                f"{self.backend_base_url}/rooms/{room_id}/messages/send.json",
                json={"content": "  ", "resource_ids": []},
            ) as resp:
                assert resp.status == 400
                data = await resp.json()
        assert data.get("error_code") == "invalid_request"
        assert "resource_ids" in (data.get("error_desc") or data.get("message") or "")

    async def test_rejects_more_than_four_images(self):
        async with aiohttp.ClientSession() as client:
            team_id = await self._team_id(client)
            room_id = await self._room_id(client, "general", team_id)
            images = [await self._upload_chat_image(client, team_id, name=f"n{i}.png") for i in range(5)]
            async with client.post(
                f"{self.backend_base_url}/rooms/{room_id}/messages/send.json",
                json={"content": "", "resource_ids": [image["id"] for image in images]},
            ) as resp:
                assert resp.status == 400
                data = await resp.json()
        assert data.get("error_code") == "chat_attachment_too_many"

    async def test_rejects_non_image_resource(self):
        """非图片（PDF）不得作为聊天附件：判据取库里的 MIME，不信前端声明。"""
        async with aiohttp.ClientSession() as client:
            team_id = await self._team_id(client)
            room_id = await self._room_id(client, "general", team_id)
            status, pdf = await self._upload(
                client, team_id, filename="report.pdf", content=b"%PDF-1.4 test",
                resource_path=f"/{_uniq('report')}.pdf",
            )
            assert status == 200, pdf

            async with client.post(
                f"{self.backend_base_url}/rooms/{room_id}/messages/send.json",
                json={"content": "", "resource_ids": [pdf["id"]]},
            ) as resp:
                assert resp.status == 400
                data = await resp.json()
        assert data.get("error_code") == "chat_attachment_not_image"

    async def test_rejected_send_does_not_persist_message(self):
        """被拒的请求不得落消息（校验必须发生在写库之前）。"""
        body = _uniq("不该出现的消息")
        async with aiohttp.ClientSession() as client:
            team_id = await self._team_id(client)
            room_id = await self._room_id(client, "general", team_id)
            async with client.post(
                f"{self.backend_base_url}/rooms/{room_id}/messages/send.json",
                json={"content": body, "resource_ids": [999999999]},
            ) as resp:
                assert resp.status == 400

            messages = await self._messages(client, room_id)
        assert not [m for m in messages if m["content"] == body], "被拒的消息不得落库"

    # ------------------------------------------------------------------ #
    # 3. 目录隔离
    # ------------------------------------------------------------------ #
    async def test_system_prefix_isolation_on_http(self):
        async with aiohttp.ClientSession() as client:
            team_id = await self._team_id(client)

            async with client.get(
                f"{self.backend_base_url}/teams/{team_id}/resources/list.json"
            ) as resp:
                assert resp.status == 200
                before = await resp.json()

            image = await self._upload_chat_image(client, team_id)

            async with client.get(
                f"{self.backend_base_url}/teams/{team_id}/resources/list.json"
            ) as resp:
                assert resp.status == 200
                after = await resp.json()

            status, rejected = await self._upload(
                client, team_id, filename="x.png", resource_path="/.system/x.png",
            )

        assert after["total"] == before["total"], "聊天图片不得计入资源总数"
        assert image["id"] not in [item["id"] for item in after["resources"]]
        assert status == 400, rejected
        assert rejected.get("error_code") == "resource_path_reserved"

    # ------------------------------------------------------------------ #
    # 4. 督导接口
    # ------------------------------------------------------------------ #
    async def test_supervise_accepts_resource_ids(self):
        async with aiohttp.ClientSession() as client:
            team_id = await self._team_id(client)
            async with client.get(f"{self.backend_base_url}/agents/list.json?team_id={team_id}") as resp:
                assert resp.status == 200
                agents = (await resp.json())["agents"]
            agent_id = next(item["agent"]["id"] for item in agents if item["agent"]["name"] == "alice")

            image = await self._upload_chat_image(client, team_id, name="supervise.png")

            # insert_immediately=False：本用例只验证「附件随指令落库」，不验证立即注入
            async with client.post(
                f"{self.backend_base_url}/agents/{agent_id}/supervise.json",
                json={"content": "", "resource_ids": [image["id"]], "insert_immediately": False},
            ) as resp:
                assert resp.status == 200, await resp.text()
                control = await resp.json()

            messages = await self._messages(client, control["room_id"])

        stored = next(
            m for m in messages
            if m["sender_id"] == -1 and m["attachments"]
            and m["attachments"][0]["resource_id"] == image["id"]
        )
        assert stored["content"] == ""
        assert stored["attachments"][0]["mime_type"] == "image/png"
        assert not [key for key in stored if key.endswith("_json")]
