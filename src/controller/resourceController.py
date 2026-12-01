"""团队资源（Team Resource）管理后台接口。

四个 JSON 接口 + 一个内容流接口，全部继承 `BaseHandler`（自动获得 CORS 白名单、
演示模式只读拦截、Token 鉴权）。业务逻辑一律委托 `service.resourceService`，
本层只做「HTTP 形状」的事：multipart 解析、查询参数收敛、响应头与分块输出。

**为什么不采信 multipart 的 part content-type**：`resourceUtil.detect_mime_type`
的优先级是「具体声明值 > 扩展名」，而声明值完全由调用方控制 —— 传
`evil.html` + `Content-Type: image/png` 就能让入库 mime 与真实内容脱钩。
所以上传时一律 `mime_type=None`，由扩展名判定（设计 §2.1「结合扩展名准确识别」）。
`content` 接口另有按扩展名的二次降级，两层互不依赖。

**`content` 的三条安全约定**（设计 §4.2）：
1. HTML / XHTML / SVG / 脚本类一律降级为 `text/plain`，任何声明值都不采信；
2. 恒发 `X-Content-Type-Options: nosniff`：即使 mime 判断失误，浏览器也不做嗅探升级；
3. `Content-Disposition` 用 RFC 5987（`filename*=UTF-8''…`）+ ASCII 兜底文件名，
   中文文件名不会因为响应头编码问题变成乱码或被截断。
"""

from __future__ import annotations

import logging
import mimetypes
import os
from typing import Optional
from urllib.parse import quote

from constants import SpecialAgent
from controller.baseController import BaseHandler
from dal.db import gtTeamManager
from exception import TogoException
from service import resourceService
from util import assertUtil

logger = logging.getLogger(__name__)

#: 分块读盘的大小（只影响内存占用与 flush 频率，不影响响应语义）。
CONTENT_CHUNK_SIZE = 256 * 1024

#: 同源内联渲染会造成脚本执行的 MIME（**精确匹配**，大小写不敏感）。
_UNSAFE_INLINE_MIME: frozenset[str] = frozenset(
    {
        "text/html",
        "application/xhtml+xml",
        "image/svg+xml",
        "text/javascript",
        "application/javascript",
        "application/x-javascript",
        "text/ecmascript",
        "application/ecmascript",
        "text/javascript1.0",
    }
)

#: 危险扩展名（**兜底**：入库 mime 与扩展名不一致时按扩展名降级）。
_UNSAFE_INLINE_EXT: frozenset[str] = frozenset(
    {".html", ".htm", ".xhtml", ".xht", ".svg", ".svgz", ".js", ".mjs", ".cjs"}
)

#: 降级后的 MIME（浏览器按纯文本展示，不会被当页面执行）。
DOWNGRADED_MIME = "text/plain"

#: 列表接口 limit 的默认值与上限（与工具层一致，避免两处口径漂移）。
DEFAULT_LIST_LIMIT = 50
MAX_LIST_LIMIT = 200


def resolve_content_mime(mime_type: Optional[str], resource_path: str) -> str:
    """`content` 接口实际回给浏览器的 MIME（危险类型降级为 `text/plain`）。

    判据是**两个来源任一命中即降级**：
    - 入库 `mime_type` 落在危险集合里（含 `; charset=` 参数，先剥参数再比）；
    - `resource_path` 的扩展名落在危险扩展名集合里。

    第二条不能省：`detect_mime_type` 尊重调用方声明的具体类型，而声明值来自
    不受信任的输入，`evil.html` 完全可以带着 `image/png` 入库。
    """
    declared = (mime_type or "").split(";", 1)[0].strip().lower()
    ext = os.path.splitext(resource_path or "")[1].lower()

    if declared in _UNSAFE_INLINE_MIME or ext in _UNSAFE_INLINE_EXT:
        return DOWNGRADED_MIME

    if declared:
        return declared

    guessed, _encoding = mimetypes.guess_type(resource_path or "")
    return guessed or "application/octet-stream"


def build_content_disposition(resource_path: str) -> str:
    """构造 `Content-Disposition`：RFC 5987 的 `filename*` + ASCII 兜底 `filename`。

    兜底名只保留可打印 ASCII，其余字符换成 `_`；只要有任何非 ASCII 字符，
    `filename` 就加 `?` 前缀（RFC 6266 §4.3 的惯例），避免老客户端把
    `filename=` 里的半截 UTF-8 当文件名。
    """
    name = (resource_path or "").rsplit("/", 1)[-1] or "resource"
    name = name.replace("\\", "_").replace('"', "_")

    ascii_name = "".join(ch if 0x20 <= ord(ch) < 0x7F else "_" for ch in name)
    if ascii_name != name:
        # RFC 6266 §4.3：`filename` 里出现非 ASCII 的替代写法时加 `?` 前缀，
        # 让按老规范实现的客户端知道「这个名字不是原样」。
        ascii_name = f"?{ascii_name}"

    encoded = quote(name, safe="")
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{encoded}"


def _parse_int(raw: Optional[str], *, default: Optional[int] = None) -> Optional[int]:
    """把查询参数解析成整数；空串当未传，非法数字直接报 400（不静默吞掉）。"""
    if raw is None or str(raw).strip() == "":
        return default
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        raise TogoException(
            error_message=f"参数必须是整数：{raw!r}",
            error_code="invalid_query_argument",
        )


class _TeamResourceBase(BaseHandler):
    """三个 team 子资源 handler 共用的团队存在性校验。"""

    async def _require_team(self, team_id_str: str) -> int:
        team_id = _parse_int(team_id_str, default=0) or 0
        if team_id <= 0:
            raise TogoException(
                error_message=f"Team ID 不合法：{team_id_str!r}",
                error_code="team_not_found",
            )
        assertUtil.assertNotNull(
            await gtTeamManager.get_team_by_id(team_id),
            error_message=f"Team ID '{team_id}' not found",
            error_code="team_not_found",
        )
        return team_id


class TeamResourceListHandler(_TeamResourceBase):
    """GET /teams/<id>/resources/list.json - 资源列表（最新在前，带同口径 total）"""

    async def get(self, team_id_str: str) -> None:
        team_id = await self._require_team(team_id_str)

        limit = _parse_int(self.get_query_argument("limit", None), default=DEFAULT_LIST_LIMIT)
        offset = _parse_int(self.get_query_argument("offset", None), default=0)
        # 收敛而不是报错（与工具层 `list_resources` 同口径）：超界落到边界值，
        # 前端不必为翻页参数做二次校验；非法数字仍由 `_parse_int` 报 400。
        limit = max(1, min(MAX_LIST_LIMIT, limit if limit is not None else DEFAULT_LIST_LIMIT))
        offset = max(0, offset or 0)

        page = await resourceService.list_resources(
            team_id,
            prefix=self.get_query_argument("prefix", None),
            mime_type=self.get_query_argument("mime_type", None),
            creator_id=_parse_int(self.get_query_argument("creator_id", None)),
            keyword=self.get_query_argument("keyword", None),
            limit=limit,
            offset=offset,
        )
        # 前端契约（#434 群里定死）：`resources` + `total`。`total` 是**筛选后**的
        # 总数，不是本页条数 —— 分页控件靠它，少给会让前端只能「加载更多」。
        self.return_json({"resources": page["items"], "total": page["total"]})


class TeamResourceUploadHandler(_TeamResourceBase):
    """POST /teams/<id>/resources/upload.json - multipart 上传（`file` 必填）"""

    async def post(self, team_id_str: str) -> None:
        team_id = await self._require_team(team_id_str)

        uploads = self.request.files.get("file") or []
        if not uploads:
            raise TogoException(
                error_message="上传缺少 `file` 字段（multipart/form-data）",
                error_code="resource_source_invalid",
            )
        upload = uploads[0]
        source_name = upload.get("filename") or ""

        resource = await resourceService.upload_from_bytes(
            team_id=team_id,
            creator_id=SpecialAgent.OPERATOR.value,
            data=upload.get("body") or b"",
            source_name=source_name,
            resource_path=self.get_body_argument("resource_path", None),
            description=self.get_body_argument("description", "") or "",
            # 见模块 docstring：part 的 content-type 不可信，一律交给扩展名判定。
            mime_type=None,
        )
        self.return_json(resource.to_json())


class TeamResourceDetailHandler(_TeamResourceBase):
    """GET /teams/<id>/resources/<resource_id>.json - 单条资源元数据"""

    async def get(self, team_id_str: str, resource_id_str: str) -> None:
        team_id = await self._require_team(team_id_str)
        resource_id = _parse_int(resource_id_str, default=0) or 0
        self.return_json(await resourceService.get_resource(team_id, resource_id))


class TeamResourceContentHandler(_TeamResourceBase):
    """GET /teams/<id>/resources/<resource_id>/content - 文件内容流

    分块读盘 → 逐块 `flush()`，大文件不会整份进内存；响应头按 `resolve_content_mime`
    与 `build_content_disposition` 的安全口径下发。
    """

    async def get(self, team_id_str: str, resource_id_str: str) -> None:
        team_id = await self._require_team(team_id_str)
        resource_id = _parse_int(resource_id_str, default=0) or 0

        resource, abs_path = await resourceService.open_content(team_id, resource_id)
        self.set_header("Content-Type", resolve_content_mime(resource.mime_type, resource.resource_path))
        self.set_header("X-Content-Type-Options", "nosniff")
        self.set_header("Content-Disposition", build_content_disposition(resource.resource_path))
        # 不设 `Content-Length`：逐块 `flush()` 走 chunked（分块下发，大文件不进内存）。
        # 资源内容随删除即时失效，缓存会让「已删」的资源继续可取。
        self.set_header("Cache-Control", "no-store")

        with open(abs_path, "rb") as fh:
            while True:
                chunk = fh.read(CONTENT_CHUNK_SIZE)
                if not chunk:
                    break
                self.write(chunk)
                await self.flush()


class TeamResourceDeleteHandler(_TeamResourceBase):
    """POST /teams/<id>/resources/<resource_id>/delete.json - 物理删除

    管理后台的调用者是 Operator（`SpecialAgent.OPERATOR.value`），因此可以删任意
    成员上传的资源；Agent 侧的「只能删自己」由 `resourceService` 的 `actor_id` 判定。
    """

    async def post(self, team_id_str: str, resource_id_str: str) -> None:
        team_id = await self._require_team(team_id_str)
        resource_id = _parse_int(resource_id_str, default=0) or 0
        result = await resourceService.delete_resource(
            team_id=team_id,
            resource_id=resource_id,
            actor_id=SpecialAgent.OPERATOR.value,
        )
        self.return_json({"status": "deleted", **result})
