"""资源控制器：内容流的安全口径 + handler 委托（不启动后端）。

本文件盯三件事：
1. `resolve_content_mime` 对危险类型**两个来源任一命中即降级**（mime / 扩展名）——
   扩展名那条不能省：入库 mime 可以被「具体声明值」污染，见控制器模块 docstring。
2. `build_content_disposition` 的 RFC 5987 形态与 ASCII 兜底。
3. 五个 handler 各自只做「解析入参 → 委托 service → 返回」，不自己拼业务：

   `content` 的分块与响应头真实行为由 `tests/api/test_resource_controller` 端到端覆盖，
   这里只测纯函数与委托点 —— 全量门里两类判据互补。
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from controller import resourceController
from exception import TogoException


# --------------------------------------------------------------------------- #
# resolve_content_mime：危险类型降级
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("mime_type", "resource_path"),
    [
        ("text/html", "/reports/a.html"),
        ("text/html; charset=utf-8", "/reports/a.txt"),
        ("application/xhtml+xml", "/reports/a.xhtml"),
        ("image/svg+xml", "/icons/a.svg"),
        # 入库 mime 被声明值污染成 image/png，扩展名仍是 html ⇒ 必须降级
        ("image/png", "/reports/evil.html"),
        ("image/png", "/reports/evil.svg"),
        # mime 空白，只能靠扩展名兜底
        ("", "/reports/evil.htm"),
        (None, "/reports/evil.js"),
    ],
)
def test_dangerous_content_is_downgraded(mime_type, resource_path):
    """危险类型（html / svg / 脚本）一律降级为 text/plain。"""
    assert resourceController.resolve_content_mime(mime_type, resource_path) == "text/plain"


@pytest.mark.parametrize(
    ("mime_type", "resource_path", "expected"),
    [
        # 正向对照：安全类型不许被顺手降级（判据不能靠「一律 text/plain」蒙对）
        ("image/png", "/reports/a.png", "image/png"),
        ("text/csv", "/reports/a.csv", "text/csv"),
        ("text/csv; charset=utf-8", "/reports/a.csv", "text/csv"),
        ("application/pdf", "/reports/a.pdf", "application/pdf"),
        ("application/json", "/reports/a.json", "application/json"),
        # 文本类只要 mime 是具体类型就原样保留（`.md` 的 mime 由入库时扩展名判定给出，
        # 不依赖 `mimetypes` 的版本差异 —— 见下一条用例）
        ("text/markdown", "/reports/a.md", "text/markdown"),
        # mime 缺失时按扩展名推断
        (None, "/reports/a.png", "image/png"),
        # 既无 mime 又猜不出扩展名 ⇒ 通用流类型（浏览器不会内联执行）
        (None, "/reports/noext", "application/octet-stream"),
    ],
)
def test_safe_content_keeps_its_mime(mime_type, resource_path, expected):
    """安全类型必须原样返回（含 `; charset=` 参数剥离）。"""
    assert resourceController.resolve_content_mime(mime_type, resource_path) == expected


# --------------------------------------------------------------------------- #
# build_content_disposition：RFC 5987
# --------------------------------------------------------------------------- #
def test_content_disposition_keeps_ascii_name_plain():
    header = resourceController.build_content_disposition("/reports/q4/sales.csv")
    assert header.startswith("attachment; ")
    assert 'filename="sales.csv"' in header
    assert "filename*=UTF-8''sales.csv" in header


def test_content_disposition_pct_encodes_non_ascii_name():
    """中文文件名：`filename*` 走百分号编码，ASCII 兜底只留可打印字符。"""
    header = resourceController.build_content_disposition("/reports/季度报告.csv")
    assert "filename*=UTF-8''%E5%AD%A3%E5%BA%A6%E6%8A%A5%E5%91%8A.csv" in header
    fallback = header.split('filename="', 1)[1].split('"', 1)[0]
    assert fallback.isascii(), fallback
    assert fallback.endswith(".csv"), fallback


def test_content_disposition_sanitizes_quotes():
    """引号 / 反斜杠不能原样进响应头（会提前闭合 filename 值）。"""
    header = resourceController.build_content_disposition('/reports/a"b\\c.csv')
    assert 'a"b' not in header.split("filename*=", 1)[0]
    assert "\\" not in header.split("filename*=", 1)[0]


def test_content_disposition_defaults_when_path_is_empty():
    header = resourceController.build_content_disposition("")
    assert 'filename="resource"' in header


# --------------------------------------------------------------------------- #
# handler 委托
# --------------------------------------------------------------------------- #
def _make_handler(handler_cls, *, query: dict[str, str] | None = None, body: dict[str, str] | None = None):
    """构造一个不经过 tornado 初始化的 handler，只保留 return_json / 参数读取。"""
    handler = object.__new__(handler_cls)
    captured: list = []
    handler.return_json = captured.append
    handler.get_query_argument = lambda name, default=None: (query or {}).get(name, default)
    handler.get_body_argument = lambda name, default=None: (body or {}).get(name, default)
    return handler, captured


def _patch_team(monkeypatch, team_id: int = 7):
    monkeypatch.setattr(
        resourceController.gtTeamManager,
        "get_team_by_id",
        AsyncMock(return_value=SimpleNamespace(id=team_id)),
    )


async def test_list_handler_returns_resources_and_total(monkeypatch):
    """列表返回形状是前端契约：`{resources, total}`（total 是筛选后总数）。"""
    _patch_team(monkeypatch)
    monkeypatch.setattr(
        resourceController.resourceService,
        "list_resources",
        AsyncMock(return_value={"items": [{"id": 1}], "total": 9, "limit": 50, "offset": 0}),
    )
    handler, captured = _make_handler(resourceController.TeamResourceListHandler, query={"limit": "20"})

    await handler.get("7")

    assert captured == [{"resources": [{"id": 1}], "total": 9}]


async def test_list_handler_clamps_limit_and_offset(monkeypatch):
    """`limit` 收敛到 [1, 200]、`offset` 不小于 0；非法值直接报错而非静默取默认。"""
    _patch_team(monkeypatch)
    service = AsyncMock(return_value={"items": [], "total": 0, "limit": 200, "offset": 0})
    monkeypatch.setattr(resourceController.resourceService, "list_resources", service)

    handler, _ = _make_handler(
        resourceController.TeamResourceListHandler,
        query={"limit": "9999", "offset": "-5"},
    )
    await handler.get("7")
    assert service.await_args.kwargs["limit"] == 200
    assert service.await_args.kwargs["offset"] == 0

    handler, _ = _make_handler(
        resourceController.TeamResourceListHandler,
        query={"limit": "0"},
    )
    await handler.get("7")
    assert service.await_args.kwargs["limit"] == 1

    handler, _ = _make_handler(
        resourceController.TeamResourceListHandler,
        query={"creator_id": "abc"},
    )
    with pytest.raises(TogoException) as exc_info:
        await handler.get("7")
    assert exc_info.value.error_code == "invalid_query_argument"


async def test_upload_handler_rejects_missing_file(monkeypatch):
    """缺 `file` 字段直接拒，不产生任何入库动作。"""
    _patch_team(monkeypatch)
    service = AsyncMock()
    monkeypatch.setattr(resourceController.resourceService, "upload_from_bytes", service)

    handler, _ = _make_handler(resourceController.TeamResourceUploadHandler)
    handler.request = SimpleNamespace(files={})

    with pytest.raises(TogoException) as exc_info:
        await handler.post("7")
    assert exc_info.value.error_code == "resource_source_invalid"
    service.assert_not_awaited()


async def test_upload_handler_ignores_client_declared_mime(monkeypatch):
    """multipart part 的 content-type 不进 service（由扩展名判定 mime）。"""
    _patch_team(monkeypatch)
    service = AsyncMock(return_value=SimpleNamespace(to_json=lambda: {"id": 3}))
    monkeypatch.setattr(resourceController.resourceService, "upload_from_bytes", service)

    handler, captured = _make_handler(
        resourceController.TeamResourceUploadHandler,
        body={"resource_path": "/reports/a.csv", "description": "季度"},
    )
    handler.request = SimpleNamespace(
        files={"file": [{"filename": "a.csv", "body": b"a,b\n", "content_type": "text/html"}]}
    )

    await handler.post("7")

    kwargs = service.await_args.kwargs
    assert kwargs["mime_type"] is None, "part 的 content-type 不可信，不许透传"
    assert kwargs["source_name"] == "a.csv"
    assert kwargs["resource_path"] == "/reports/a.csv"
    assert kwargs["data"] == b"a,b\n"
    assert captured == [{"id": 3}]


async def test_detail_handler_rejects_unknown_team(monkeypatch):
    """团队不存在时报 `team_not_found`，不查资源。"""
    monkeypatch.setattr(
        resourceController.gtTeamManager,
        "get_team_by_id",
        AsyncMock(return_value=None),
    )
    service = AsyncMock()
    monkeypatch.setattr(resourceController.resourceService, "get_resource", service)

    handler, _ = _make_handler(resourceController.TeamResourceDetailHandler)
    with pytest.raises(TogoException) as exc_info:
        await handler.get("7", "1")
    assert exc_info.value.error_code == "team_not_found"
    service.assert_not_awaited()


async def test_delete_handler_passes_operator_as_actor(monkeypatch):
    """管理后台删除以 Operator（-1）身份执行 —— 因此可删任意成员的资源。"""
    _patch_team(monkeypatch)
    service = AsyncMock(return_value={"deleted": 1, "blob_removed": True})
    monkeypatch.setattr(resourceController.resourceService, "delete_resource", service)

    handler, captured = _make_handler(resourceController.TeamResourceDeleteHandler)
    await handler.post("7", "42")

    assert service.await_args.kwargs["actor_id"] == -1
    assert service.await_args.kwargs["resource_id"] == 42
    assert captured == [{"status": "deleted", "deleted": 1, "blob_removed": True}]
