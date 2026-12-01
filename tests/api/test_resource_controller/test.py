"""团队资源 HTTP 接口端到端（真后端子进程 + 真 multipart + 真文件流）。

**为什么放在 `tests/api`**：本单的最高风险不在「函数返回了什么」，而在「真实 HTTP 上
回给浏览器的头与字节是什么」——降级 mime、`nosniff`、RFC 5987 文件名、鉴权 401
都只有走一遍 tornado 才能真正验证。`tests/unit/controller/test_resource_controller.py`
只覆盖纯函数与委托，两者互补。

**配置**：`config/` 复制自 `test_auth_controller`（`auth.enabled=true`，
token `test_access_token`，预置 e2e 团队）。因此本类的**每个**请求都必须带
`Authorization`，顺带把「不带头就 401」当判据。
"""

from __future__ import annotations

import hashlib
import os
import tempfile
import time

import aiohttp

from ...base import ServiceTestCase

AUTH_HEADERS = {"Authorization": "Bearer test_access_token"}

#: 判据用的文件名都带时间戳，避免同一后端进程内的多次运行互相干扰。
_STAMP = str(int(time.time() * 1000))


def _name(base: str) -> str:
    return f"{_STAMP}_{base}"


class TestResourceApi(ServiceTestCase):
    requires_backend = True
    use_custom_config = True

    @classmethod
    def _start_backend(cls):
        """给本类的后端一个**独立 `STORAGE_ROOT`**（资源物理文件根目录）。

        为什么必须隔离：`resources_root()` 恒等于 `STORAGE_ROOT/resources`，而测试进程
        继承的是 agent 运行时的真实 `STORAGE_ROOT`（`~/.togospace`）—— 于是**全仓所有
        api 测试类的后端共享同一个 `resources/.staging/`**。每个后端启动时都会执行
        `resourceService.startup()` → `_clean_staging()` **无条件删掉 `.staging` 下所有
        条目**（包括别的进程正在写的上传临时文件）。实测证据（并行全量门那次）：
        `POST /resources/upload.json` 500，后端栈里是
        `FileNotFoundError: ~/.togospace/resources/.staging/<uuid>.tmp`（`_ingest` 的
        `os.replace` 那一步）—— 上传临时文件被另一个后端的启动清扫删了。

        隔离后本类的上传只落在自己的临时目录，任何并发启动都清不到它；
        顺带也不再往真实 `~/.togospace/resources/team_<id>` 里写测试残留。
        """
        storage_root = os.path.join(tempfile.gettempdir(), "teamagent_resource_api_storage")
        os.makedirs(storage_root, exist_ok=True)
        previous = os.environ.get("STORAGE_ROOT")
        os.environ["STORAGE_ROOT"] = storage_root
        try:
            super()._start_backend()
        finally:
            # 后端子进程在 Popen 时已复制过 env，这里只恢复父进程环境，避免污染同进程的其它测试类
            if previous is None:
                os.environ.pop("STORAGE_ROOT", None)
            else:
                os.environ["STORAGE_ROOT"] = previous

    # ------------------------------------------------------------------ #
    # 辅助
    # ------------------------------------------------------------------ #
    async def _team_id(self, client: aiohttp.ClientSession) -> int:
        async with client.get(f"{self.backend_base_url}/teams/list.json", headers=AUTH_HEADERS) as resp:
            assert resp.status == 200, await resp.text()
            data = await resp.json()
        team = next(item for item in data["teams"] if item["name"] == "e2e")
        return team["id"]

    async def _upload(
        self,
        client: aiohttp.ClientSession,
        team_id: int,
        *,
        filename: str,
        content: bytes,
        part_content_type: str = "application/octet-stream",
        resource_path: str | None = None,
        description: str | None = None,
    ) -> dict:
        form = aiohttp.FormData()
        form.add_field("file", content, filename=filename, content_type=part_content_type)
        if resource_path is not None:
            form.add_field("resource_path", resource_path)
        if description is not None:
            form.add_field("description", description)

        async with client.post(
            f"{self.backend_base_url}/teams/{team_id}/resources/upload.json",
            data=form,
            headers=AUTH_HEADERS,
        ) as resp:
            assert resp.status == 200, await resp.text()
            return await resp.json()

    # ------------------------------------------------------------------ #
    # 上传 → 列表（筛选）→ 详情 → 内容流 → 删除
    # ------------------------------------------------------------------ #
    async def test_resource_lifecycle(self):
        content = "名称,数量\n苹果,3\n".encode()
        async with aiohttp.ClientSession() as client:
            team_id = await self._team_id(client)
            path = f"/reports/{_name('q4.csv')}"

            created = await self._upload(
                client,
                team_id,
                filename=_name("q4.csv"),
                content=content,
                part_content_type="text/csv",
                resource_path=path,
                description="季度报表",
            )

            # 1. 上传返回体 = GtResource 序列化（不含 storage_rel_path）
            assert created["resource_path"] == path
            assert created["size_bytes"] == len(content)
            assert created["sha256"] == hashlib.sha256(content).hexdigest()
            assert created["mime_type"] == "text/csv"
            assert created["description"] == "季度报表"
            assert created["creator_id"] == -1, "管理后台上传的创建者是 Operator"
            assert "storage_rel_path" not in created
            resource_id = created["id"]

            # 2. 列表：形状是 {resources, total}，且能看到刚上传的这条
            async with client.get(
                f"{self.backend_base_url}/teams/{team_id}/resources/list.json?prefix=/reports/",
                headers=AUTH_HEADERS,
            ) as resp:
                assert resp.status == 200, await resp.text()
                page = await resp.json()
            assert set(page) == {"resources", "total"}, page.keys()
            assert page["total"] >= 1
            assert any(item["id"] == resource_id for item in page["resources"])

            # 2b. 筛选：关键词命中 / 不命中；mime 前缀；creator_id
            async with client.get(
                f"{self.backend_base_url}/teams/{team_id}/resources/list.json"
                f"?keyword={_STAMP}&mime_type=text/",
                headers=AUTH_HEADERS,
            ) as resp:
                hit = await resp.json()
            assert any(item["id"] == resource_id for item in hit["resources"])

            async with client.get(
                f"{self.backend_base_url}/teams/{team_id}/resources/list.json?keyword=no-such-keyword-xyz",
                headers=AUTH_HEADERS,
            ) as resp:
                miss = await resp.json()
            assert miss == {"resources": [], "total": 0}

            async with client.get(
                f"{self.backend_base_url}/teams/{team_id}/resources/list.json?creator_id=-1",
                headers=AUTH_HEADERS,
            ) as resp:
                by_creator = await resp.json()
            assert by_creator["total"] >= 1

            # 2c. 分页：limit 收敛生效，offset 跳过
            async with client.get(
                f"{self.backend_base_url}/teams/{team_id}/resources/list.json?limit=1&offset=0",
                headers=AUTH_HEADERS,
            ) as resp:
                first = await resp.json()
            assert len(first["resources"]) == 1

            # 3. 详情
            async with client.get(
                f"{self.backend_base_url}/teams/{team_id}/resources/{resource_id}.json",
                headers=AUTH_HEADERS,
            ) as resp:
                assert resp.status == 200, await resp.text()
                detail = await resp.json()
            assert detail["resource_path"] == path

            # 4. 内容流：字节一致 + 安全响应头
            async with client.get(
                f"{self.backend_base_url}/teams/{team_id}/resources/{resource_id}/content",
                headers=AUTH_HEADERS,
            ) as resp:
                assert resp.status == 200, await resp.text()
                assert resp.headers["Content-Type"] == "text/csv"
                assert resp.headers["X-Content-Type-Options"] == "nosniff"
                # 分块输出（设计 §4.2）：不设 Content-Length，走 chunked 传输
                assert resp.headers.get("Transfer-Encoding") == "chunked"
                assert "Content-Length" not in resp.headers
                assert "attachment;" in resp.headers["Content-Disposition"]
                assert await resp.read() == content

            # 5. 删除：磁盘文件与库记录一起消失，内容接口随即 400
            async with client.post(
                f"{self.backend_base_url}/teams/{team_id}/resources/{resource_id}/delete.json",
                headers=AUTH_HEADERS,
            ) as resp:
                assert resp.status == 200, await resp.text()
                deleted = await resp.json()
            assert deleted["status"] == "deleted"
            assert deleted["deleted"] == 1
            assert deleted["blob_removed"] is True

            async with client.get(
                f"{self.backend_base_url}/teams/{team_id}/resources/{resource_id}/content",
                headers=AUTH_HEADERS,
            ) as resp:
                assert resp.status == 400
                assert (await resp.json())["error_code"] == "resource_not_found"

    # ------------------------------------------------------------------ #
    # 内容安全：危险类型降级 + 客户端声明 mime 不被采信
    # ------------------------------------------------------------------ #
    async def test_dangerous_content_is_served_as_plain_text(self):
        """`.html` / `.svg` / `.js` 一律 `text/plain` + `nosniff`；安全类型作正向对照。"""
        samples = [
            ("evil.html", b"<script>alert(1)</script>", "text/html"),
            ("evil.svg", b"<svg xmlns='http://www.w3.org/2000/svg'><script/></svg>", "image/svg+xml"),
            ("evil.js", b"alert(1)", "application/javascript"),
        ]
        async with aiohttp.ClientSession() as client:
            team_id = await self._team_id(client)

            for filename, payload, part_type in samples:
                created = await self._upload(
                    client,
                    team_id,
                    filename=_name(filename),
                    content=payload,
                    part_content_type=part_type,
                    resource_path=f"/danger/{_name(filename)}",
                )
                async with client.get(
                    f"{self.backend_base_url}/teams/{team_id}/resources/{created['id']}/content",
                    headers=AUTH_HEADERS,
                ) as resp:
                    assert resp.status == 200
                    assert resp.headers["Content-Type"] == "text/plain", (
                        f"{filename} 没有被降级：{resp.headers['Content-Type']}"
                    )
                    assert resp.headers["X-Content-Type-Options"] == "nosniff"
                    assert await resp.read() == payload

            # 正向对照：安全类型不许被顺手降级（否则「全部 text/plain」也能让上面三条绿）
            png = await self._upload(
                client,
                team_id,
                filename=_name("ok.png"),
                content=b"\x89PNG\r\n\x1a\n",
                part_content_type="image/png",
                resource_path=f"/danger/{_name('ok.png')}",
            )
            async with client.get(
                f"{self.backend_base_url}/teams/{team_id}/resources/{png['id']}/content",
                headers=AUTH_HEADERS,
            ) as resp:
                assert resp.status == 200
                assert resp.headers["Content-Type"] == "image/png"

    async def test_client_declared_mime_is_ignored(self):
        """part 声明 `text/html` 但文件无扩展名 ⇒ 由扩展名判定为通用流类型。

        这条挡的是「声明值与真实内容脱钩」这一类：若把 multipart 的 content-type
        透传成入库 mime，`evil` 会以 `text/html` 入库（虽然 `content` 仍会降级，
        但「入库 mime 真实」这条独立防线就没了）。
        """
        async with aiohttp.ClientSession() as client:
            team_id = await self._team_id(client)
            created = await self._upload(
                client,
                team_id,
                filename=_name("evil_noext"),
                content=b"<script>alert(1)</script>",
                part_content_type="text/html",
                resource_path=f"/danger/{_name('evil_noext')}",
            )

        assert created["mime_type"] == "application/octet-stream", created["mime_type"]

    async def test_non_ascii_file_name_is_rfc5987_encoded(self):
        """中文文件名：`filename*` 百分号编码，ASCII 兜底只含可打印字符。"""
        async with aiohttp.ClientSession() as client:
            team_id = await self._team_id(client)
            created = await self._upload(
                client,
                team_id,
                filename=f"{_STAMP}_季度报告.csv",
                content=b"a,b\n",
                part_content_type="text/csv",
                resource_path=f"/zh/{_STAMP}_季度报告.csv",
            )
            async with client.get(
                f"{self.backend_base_url}/teams/{team_id}/resources/{created['id']}/content",
                headers=AUTH_HEADERS,
            ) as resp:
                assert resp.status == 200
                disposition = resp.headers["Content-Disposition"]
                assert "filename*=UTF-8''" in disposition
                assert "%E5%AD%A3%E5%BA%A6%E6%8A%A5%E5%91%8A" in disposition
                fallback = disposition.split('filename="', 1)[1].split('"', 1)[0]
                assert fallback.isascii(), fallback
                await resp.read()

    # ------------------------------------------------------------------ #
    # 入参与鉴权
    # ------------------------------------------------------------------ #
    async def test_upload_without_file_field_is_rejected(self):
        async with aiohttp.ClientSession() as client:
            team_id = await self._team_id(client)
            async with client.post(
                f"{self.backend_base_url}/teams/{team_id}/resources/upload.json",
                data=aiohttp.FormData(),
                headers=AUTH_HEADERS,
            ) as resp:
                assert resp.status == 400
                assert (await resp.json())["error_code"] == "resource_source_invalid"

    async def test_unknown_resource_and_team_are_reported(self):
        async with aiohttp.ClientSession() as client:
            team_id = await self._team_id(client)
            async with client.get(
                f"{self.backend_base_url}/teams/{team_id}/resources/999999.json",
                headers=AUTH_HEADERS,
            ) as resp:
                assert resp.status == 400
                assert (await resp.json())["error_code"] == "resource_not_found"

            async with client.get(
                f"{self.backend_base_url}/teams/999999/resources/list.json",
                headers=AUTH_HEADERS,
            ) as resp:
                assert resp.status == 400
                assert (await resp.json())["error_code"] == "team_not_found"

    async def test_requests_without_token_get_401(self):
        """五个接口都受 BaseHandler 鉴权保护：无 token ⇒ 401 auth_required。"""
        async with aiohttp.ClientSession() as client:
            team_id = await self._team_id(client)
            form = aiohttp.FormData()
            form.add_field("file", b"a,b\n", filename="a.csv")

            calls = [
                ("get", f"/teams/{team_id}/resources/list.json", None),
                ("get", f"/teams/{team_id}/resources/1.json", None),
                ("get", f"/teams/{team_id}/resources/1/content", None),
                ("post", f"/teams/{team_id}/resources/upload.json", form),
                ("post", f"/teams/{team_id}/resources/1/delete.json", None),
            ]
            for method, path, body in calls:
                async with client.request(
                    method.upper(), f"{self.backend_base_url}{path}", data=body
                ) as resp:
                    assert resp.status == 401, f"{method} {path} 未鉴权却返回 {resp.status}"
                    assert (await resp.json())["error_code"] == "auth_required"

            # 正向对照：同样的请求带头就是 200 / 400（证明 401 不是「路径不存在」的假象）
            async with client.get(
                f"{self.backend_base_url}/teams/{team_id}/resources/list.json",
                headers=AUTH_HEADERS,
            ) as resp:
                assert resp.status == 200
