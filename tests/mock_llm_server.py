"""
本地 mock LLM API 服务，用 Tornado 实现。
支持配置响应队列，可在测试中按需设置不同响应。
队列为空时使用默认响应（send_chat_msg tool call）。
支持 OpenAI 和 Anthropic 两种格式。
在独立线程中运行 IOLoop，与 pytest-asyncio 的事件循环互不干扰。
"""
import asyncio
import json
import os
import re
import threading
import time
import uuid
from typing import Any, Dict, Optional

import tornado.httpserver
import tornado.ioloop
import tornado.web

MOCK_LLM_HOST = "127.0.0.1"
MOCK_LLM_API_PATH = "/v1/chat/completions"
MOCK_LLM_ANTHROPIC_PATH = "/v1/messages"
MOCK_LLM_PORT = 19876
MOCK_LLM_RESPONSE_DELAY_SEC = 0.05

# ── 消费侧量具（旁路，仅记录；**默认开启**，显式置 MOCK_LLM_CONSUME_LOG=0/false 才关）──
# 判据 b1 依赖它，默认关 ⇒ 默认配置下判据失效（CI 没有自定义 env）⇒ 这里必须默认开。
_CONSUME_LOG_ENABLED = os.environ.get("MOCK_LLM_CONSUME_LOG", "1").strip().lower() not in ("0", "false", "off")
_CONSUME_LOG: list[dict] = []
_CONSUME_SEQ = 0
# 候选房间名（逗号分隔）：用于在**原始请求体文本**里做字面匹配，避免依赖 _infer_room_name
_ROOM_CANDIDATES = [n.strip() for n in os.environ.get("MOCK_LLM_ROOM_NAMES", "").split(",") if n.strip()]


def _record_consume(app, room_name, source: str, response, payload_text: str = "",
                    exhausted: str | None = None) -> None:
    """记录「这次请求取了哪条预置 / 用了默认响应」。只写内存，不参与任何取值决策。"""
    global _CONSUME_SEQ
    if not _CONSUME_LOG_ENABLED:
        return
    _CONSUME_SEQ += 1
    try:
        preset_id = (response or {}).get("id")
    except Exception:
        preset_id = None
    _CONSUME_LOG.append({
        "seq": _CONSUME_SEQ,
        "room": room_name,  # 参与取值决策的房间名（可能不准，仅留证）
        "payload_rooms": [n for n in _ROOM_CANDIDATES if n in payload_text],  # 字面命中（归属依据）
        "source": source,  # room / global / default（default = 该房间已注册但队列已耗尽）
        "exhausted": exhausted,
        "preset_id": preset_id,
    })


class ConsumeLogHandler(tornado.web.RequestHandler):
    """GET /consume_log —— 只读返回消费侧记录（量具读数出口）。"""

    async def get(self):
        self.set_header("Content-Type", "application/json")
        rejected = [r for r in _CONSUME_LOG if r.get("source") == "reject"]
        self.write(json.dumps({"enabled": _CONSUME_LOG_ENABLED, "rejected_count": len(rejected),
                               "records": list(_CONSUME_LOG)}, ensure_ascii=False))


class RoomQueuesHandler(tornado.web.RequestHandler):
    """GET 注册表（房间→剩几条）/ DELETE 反注册并清空。teardown 靠它撤销隔离。"""

    async def get(self):
        queues = _get_room_queues(self.application)
        self.set_header("Content-Type", "application/json")
        self.write(json.dumps({"rooms": {n: q.qsize() for n, q in queues.items()}}, ensure_ascii=False))

    async def delete(self):
        global _CONSUME_SEQ
        room_name = (self.get_argument("room", "") or "").strip()
        queues = _get_room_queues(self.application)
        queue = queues.pop(room_name, None)
        # 消费记录随之清空（**用生命周期而非容量上限**：上限会把 b1 要查的记录挤掉 ⇒ 假红）
        _CONSUME_LOG.clear()
        _CONSUME_SEQ = 0
        while queue is not None and not queue.empty():
            queue.get_nowait()
        self.set_header("Content-Type", "application/json")
        self.write(json.dumps({"removed": room_name, "rooms": list(queues)}, ensure_ascii=False))


def get_mock_llm_port() -> int:
    return MOCK_LLM_PORT


def get_mock_llm_api_url(port: int | None = None) -> str:
    return f"http://{MOCK_LLM_HOST}:{port or get_mock_llm_port()}{MOCK_LLM_API_PATH}"


def get_mock_llm_anthropic_url(port: int | None = None) -> str:
    return f"http://{MOCK_LLM_HOST}:{port or get_mock_llm_port()}{MOCK_LLM_ANTHROPIC_PATH}"


def _new_tool_call_id(prefix: str) -> str:
    """生成**每次响应都不重复**的 `tool_call.id`。

    为什么必须唯一：产品侧 `AgentHistoryStore.find_tool_result_by_call_id()` 是
    **全历史**按 id 匹配（不按 turn 划域），而 `agentTurnRunner._advance_step()` 在
    ASSISTANT 回合里只无条件执行 `tool_calls[0]`，其余靠 `get_first_pending_tool_call()`
    按 id 判断是否待执行。id 若跨轮复用，第一轮已闭合的同名 id 会让后续轮次的第二个
    工具调用永远被判「已执行」⇒ 回合不结束、房间不收尾（#498 实测：12.8s 62 条消息
    仍在涨；改唯一 id 后 1s 内 IDLE）。
    """
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _default_openai_response(room_name: str = "general", with_send: bool = True) -> Dict[str, Any]:
    """返回 OpenAI 格式的默认响应。

    with_send=True：send_chat_msg + finish_action（有 Operator 消息时）
    with_send=False：finish_action only（仅 SYSTEM 初始化消息时，避免污染房间历史）
    """
    tool_calls: list[Dict[str, Any]] = []
    if with_send:
        tool_calls.append({
            "id": _new_tool_call_id("call_mock"),
            "type": "function",
            "function": {
                "name": "send_chat_msg",
                "arguments": json.dumps({
                    "room_name": room_name,
                    "msg": f"Mock LLM 在 {room_name} 的回复",
                }, ensure_ascii=False),
            },
        })
    tool_calls.append({
        "id": _new_tool_call_id("call_mock"),
        "type": "function",
        "function": {
            "name": "finish_action",
            "arguments": json.dumps({"confirm_no_need_talk": not with_send}),
        },
    })
    return {
        "id": "mock-response-id",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": "mock-model",
        "choices": [
            {
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": tool_calls,
                },
                "finish_reason": "tool_calls",
            }
        ],
        "usage": {
            "prompt_tokens": 10,
            "completion_tokens": 20,
            "total_tokens": 30,
        },
    }


def _has_operator_message(messages: list[Dict[str, Any]] | None) -> bool:
    """检查消息历史中是否包含来自 Operator 的消息（即人类操作员主动发言）。

    兼容两类 prompt 结构：
    - 当前 YAML 格式：`sender: OPERATOR` / `sender: 操作者`
    """
    markers = (
        "sender: OPERATOR",
        "sender: 操作者",
    )
    for msg in (messages or []):
        content = msg.get("content") or ""
        if any(marker in content for marker in markers):
            return True
    return False


def _default_anthropic_response(room_name: str = "general") -> Dict[str, Any]:
    """返回 Anthropic 格式的默认 send_chat_msg tool use 响应。"""
    return {
        "id": "msg_mock_001",
        "type": "message",
        "role": "assistant",
        "content": [
            {
                "type": "tool_use",
                "id": _new_tool_call_id("toolu_mock"),
                "name": "send_chat_msg",
                "input": {
                    "room_name": room_name,
                    "msg": f"Mock LLM 在 {room_name} 的回复",
                },
            }
        ],
        "model": "mock-model",
        "stop_reason": "tool_use",
        "usage": {
            "input_tokens": 10,
            "output_tokens": 20,
        },
    }


def _infer_room_name(
    messages: list[dict[str, Any]] | None,
    system_text: str = "",
) -> str:
    """优先使用最近消息判断房间，避免历史房间名误导当前响应。"""
    room_name = "general"
    messages = messages or []

    for msg in reversed(messages):
        content = msg.get("content", "")
        if not content:
            continue
        match = re.search(r"【房间《(?P<room>general|alice_private|public_group)》】", content)
        if match:
            return str(match.group("room"))
        match = re.search(r"在 (general|alice_private|public_group) 房间发言", content)
        if match:
            return match.group(1)

    if system_text:
        match = re.search(r"(general|alice_private|public_group) 房间", system_text)
        if match:
            return match.group(1)

    flattened_messages = json.dumps(messages, ensure_ascii=False)
    if "alice_private" in flattened_messages or "alice_private" in system_text:
        return "alice_private"
    if "public_group" in flattened_messages or "public_group" in system_text:
        return "public_group"
    if "general" in flattened_messages or "general" in system_text:
        return "general"

    return room_name


def _get_room_queues(app) -> Dict[str, asyncio.Queue]:
    """取（必要时创建）按房间分流的响应队列表。"""
    queues = getattr(app, "response_queues", None)
    if queues is None:
        queues = {}
        app.response_queues = queues
    return queues


def _room_queue(app, room_name: Optional[str]) -> Optional[asyncio.Queue]:
    """按房间名取专属队列；空名或未注册返回 None（= 回落全局，与分流前一致）。"""
    if not room_name:
        return None
    return _get_room_queues(app).get(room_name)


_ROOM_KEY_RE = re.compile(r"^\s*roomName:\s*(?P<room>[^\s#]+)\s*$", re.M)
# ⚠️ 措辞耦合：依赖产品 prompt 文案（`roomName: X` / `【房间《X》】`）。产品改措辞而这里
# 没跟上 ⇒ 请求「认不出」⇒ 500 `mock_room_unresolved` ⇒ 用例硬红。刻意如此：静默回落
# `general` 会让「预置被别的房间取走」原地重演（比硬红难查）。改文案必须同步改这里。
_ROOM_MARK_RES = (
    re.compile(r"【房间《(?P<room>[^》]{1,80})》】"),
    re.compile(r"在 (?P<room>[^ ，。,、\n]{1,80}) 房间发言"),
    re.compile(r"(?P<room>[^ ，。,、《》\s]{1,80}) 房间"),
)


def _resolve_room_for_routing(app, messages, system_text: str, payload_text: str) -> str | None:
    """严格解析本次请求的房间名；认不出返回 None（调用方 500，不回落 general）。"""
    texts = [payload_text or ""] + [
        m.get("content") for m in (messages or []) if isinstance(m.get("content"), str)
    ]
    for text in reversed(texts):  # 最近消息优先，避免历史房间名误导
        if not text:
            continue
        m = _ROOM_KEY_RE.search(text)
        if m:
            return m.group("room").strip("'\"")
        for pat in _ROOM_MARK_RES:
            hit = pat.search(text)
            if hit:
                return hit.group("room").strip()
    # 兜底：已注册房间名在原始请求体里字面命中（分隔符精确，避免 general 命中 general_2）
    text = payload_text or ""
    hits = [
        n for n in _get_room_queues(app)
        if re.search(r"(?<![\w\u4e00-\u9fff])" + re.escape(n) + r"(?![\w\u4e00-\u9fff])", text)
    ]
    return hits[0] if len(hits) == 1 else None


def _reject_room_unresolved(handler, app, payload_text: str = "") -> None:
    """严格模式兜底拒绝：500 + `mock_room_unresolved`（**不静默回落 general**）。

    同时记一条 `source=reject` ⇒ 500 的命中次数与来源可统计（并发下是否误伤可查）。
    """
    _record_consume(app, None, "reject", None, payload_text)
    handler.set_status(500)
    handler.set_header("Content-Type", "application/json")
    handler.write(json.dumps({
        "error_code": "mock_room_unresolved",
        "detail": "请求体里解析不出房间名（严格模式，不回落 general）",
    }, ensure_ascii=False))


def _route_queue(app, room_name: Optional[str]) -> tuple[Optional[asyncio.Queue], str]:
    """取值四分：有货⇒(房间队列,"room") / 已注册但空⇒(None,"default") / 其他⇒(全局,"global")。"""
    if room_name:
        queue = _get_room_queues(app).get(room_name)
        if queue is not None:
            return (queue, "room") if not queue.empty() else (None, "default")
    return app.response_queue, "global"


class SetResponseHandler(tornado.web.RequestHandler):
    """接收响应并推入队列。可选 `room`：推入该房间专属队列并开启房间隔离。"""

    async def post(self):
        body = json.loads(self.request.body)
        response = self._normalize_response(body.get("response"))
        room_name = (body.get("room") or "").strip() or None
        if room_name:
            queues = _get_room_queues(self.application)
            queue = queues.get(room_name)
            if queue is None:
                queue = asyncio.Queue()
                queues[room_name] = queue
            await queue.put(response)
        else:
            await self.application.response_queue.put(response)
        self.set_header("Content-Type", "application/json")
        self.write(json.dumps({"status": "ok", "room": room_name}))

    def _normalize_response(self, response: Dict[str, Any]) -> Dict[str, Any]:
        """将简化格式的响应转换为完整的 OpenAI 格式。

        支持的简化格式：
        - {"tool_calls": [{"name": "xxx", "arguments": "..."}]}
        - {"content": "text"}
        - {"reasoning_content": "思考内容"}
        """
        # 如果已经包含完整字段，直接返回
        if "id" in response and "choices" in response:
            return response

        tool_calls = response.get("tool_calls", [])
        content = response.get("content")
        reasoning_content = response.get("reasoning_content")

        # 如果 tool_calls 是简化的格式（只包含 name 和 arguments），转换为完整格式
        if tool_calls:
            normalized_calls = []
            for i, tc in enumerate(tool_calls):
                normalized_calls.append({
                    "id": _new_tool_call_id("call"),
                    "type": "function",
                    "function": {
                        "name": tc.get("name"),
                        "arguments": tc.get("arguments", ""),
                    }
                })
            tool_calls = normalized_calls

        # 自动补全完整响应
        message = {
            "role": "assistant",
            "content": content,
            "tool_calls": tool_calls if tool_calls else None,
        }
        if reasoning_content:
            message["reasoning_content"] = reasoning_content

        return {
            "id": f"msg_{int(time.time() * 1000)}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": "mock-model",
            "choices": [{
                "index": 0,
                "message": message,
                "finish_reason": "tool_calls" if tool_calls else "stop"
            }],
            "usage": {
                "prompt_tokens": 10,
                "completion_tokens": 20,
                "total_tokens": 30,
            },
        }


class GetResponseHandler(tornado.web.RequestHandler):
    """从队列弹出下一个响应；`?room=X` 时只取该房间队列（不误取全局）。"""

    async def get(self):
        room_name = (self.get_argument("room", "") or "").strip() or None
        if room_name:
            queue = _room_queue(self.application, room_name)
        else:
            queue = self.application.response_queue
        if queue is None or queue.empty():
            response = None
        else:
            response = await queue.get()
        self.set_header("Content-Type", "application/json")
        self.write(json.dumps({"response": response, "room": room_name}))


def _to_sse_chunks(response_data: Dict[str, Any]) -> list[str]:
    """将 chat.completion 响应转换为 SSE 流格式的 chunk 列表。"""
    resp_id = response_data.get("id", f"mock-{int(time.time() * 1000)}")
    created = response_data.get("created", int(time.time()))
    model = response_data.get("model", "mock-model")
    choices = response_data.get("choices", [{}])
    choice = choices[0] if choices else {}
    message = choice.get("message", {})
    finish_reason = choice.get("finish_reason", "stop")
    tool_calls = message.get("tool_calls") or []
    content = message.get("content")
    reasoning_content = message.get("reasoning_content")

    base = {"id": resp_id, "object": "chat.completion.chunk", "created": created, "model": model}
    chunks = []

    # 首个 delta：角色
    first_delta: Dict[str, Any] = {"role": "assistant", "content": None}
    chunks.append({**base, "choices": [{"index": 0, "delta": first_delta, "finish_reason": None}]})

    # reasoning_content chunk（如有）
    if reasoning_content:
        chunks.append({**base, "choices": [{"index": 0, "delta": {"reasoning_content": reasoning_content}, "finish_reason": None}]})

    if tool_calls:
        for tc in tool_calls:
            tc_index = tc.get("index", 0) if "index" in tc else tool_calls.index(tc)
            fn = tc.get("function", {})
            # 工具名称 chunk
            chunks.append({**base, "choices": [{"index": 0, "delta": {"tool_calls": [{
                "index": tc_index,
                "id": tc.get("id") or _new_tool_call_id("call_mock"),
                "type": "function",
                "function": {"name": fn.get("name", ""), "arguments": ""},
            }]}, "finish_reason": None}]})
            # arguments chunk
            args = fn.get("arguments", "")
            if isinstance(args, dict):
                args = json.dumps(args, ensure_ascii=False)
            if args:
                chunks.append({**base, "choices": [{"index": 0, "delta": {"tool_calls": [{
                    "index": tc_index,
                    "function": {"arguments": args},
                }]}, "finish_reason": None}]})
    elif content:
        chunks.append({**base, "choices": [{"index": 0, "delta": {"content": content}, "finish_reason": None}]})

    # 结束 chunk
    chunks.append({**base, "choices": [{"index": 0, "delta": {}, "finish_reason": finish_reason}],
                   "usage": response_data.get("usage", {})})
    return [f"data: {json.dumps(c, ensure_ascii=False)}\n\n" for c in chunks] + ["data: [DONE]\n\n"]


class ChatCompletionsHandler(tornado.web.RequestHandler):
    """OpenAI 格式的 chat/completions 端点。"""

    async def post(self):
        await asyncio.sleep(MOCK_LLM_RESPONSE_DELAY_SEC)

        body_text = self.request.body.decode("utf-8", "ignore")
        room_name = "general"
        is_stream = False
        messages = []
        system_prompt = ""
        try:
            body = json.loads(self.request.body)
            messages = body.get("messages", [])
            system_prompt = body.get("system_prompt", "")
            room_name = _infer_room_name(messages, system_prompt)
            is_stream = bool(body.get("stream", False))
        except Exception:
            pass

        # 注册表非空 = 本用例声明了房间隔离：此时房间名必须解析出来，认不出即 500
        if _get_room_queues(self.application):
            resolved = _resolve_room_for_routing(self.application, messages, system_prompt, body_text)
            if resolved is None:
                _reject_room_unresolved(self, self.application, body_text)
                return
            room_name = resolved

        # 从队列获取响应，队列为空时使用默认响应（取值四分见 _route_queue）
        queue, source = _route_queue(self.application, room_name)
        if queue is not None and not queue.empty():
            response_data = await queue.get()
            _record_consume(self.application, room_name, source, response_data, body_text)
        else:
            _record_consume(self.application, room_name, source, None, body_text,
                            exhausted=room_name if source == "default" else None)
            with_send = _has_operator_message(messages)
            response_data = _default_openai_response(room_name, with_send=with_send)

        if is_stream:
            self.set_header("Content-Type", "text/event-stream")
            self.set_header("Cache-Control", "no-cache")
            for chunk in _to_sse_chunks(response_data):
                self.write(chunk)
                self.flush()
        else:
            self.set_header("Content-Type", "application/json")
            self.write(json.dumps(response_data, ensure_ascii=False))


class MessagesHandler(tornado.web.RequestHandler):
    """Anthropic 格式的 messages 端点。"""

    async def post(self):
        await asyncio.sleep(MOCK_LLM_RESPONSE_DELAY_SEC)

        body_text = self.request.body.decode("utf-8", "ignore")
        room_name = "general"
        messages = []
        system = ""
        try:
            body = json.loads(self.request.body)
            messages = body.get("messages", [])
            system = body.get("system", "")
            room_name = _infer_room_name(messages, system)
        except Exception:
            pass

        # 注册表非空 = 声明了房间隔离：房间名必须解析出来，认不出即 500
        if _get_room_queues(self.application):
            resolved = _resolve_room_for_routing(self.application, messages, system, body_text)
            if resolved is None:
                _reject_room_unresolved(self, self.application, body_text)
                return
            room_name = resolved

        # 从队列获取响应，队列为空时使用默认响应（取值四分见 _route_queue）
        queue, source = _route_queue(self.application, room_name)
        if queue is not None and not queue.empty():
            response_data = await queue.get()
            _record_consume(self.application, room_name, source, response_data, body_text)
        else:
            _record_consume(self.application, room_name, source, None, body_text,
                            exhausted=room_name if source == "default" else None)
            response_data = _default_anthropic_response(room_name)

        self.set_header("Content-Type", "application/json")
        self.write(json.dumps(response_data, ensure_ascii=False))


class MockLLMServer:
    """Mock LLM API server using a fixed port for testing.

    支持动态响应队列：
    - POST /set_response - 设置响应，推入队列
    - GET /get_response - 获取下一个响应
    - POST /v1/chat/completions - OpenAI 格式的 LLM 推理端点
    - POST /v1/messages - Anthropic 格式的 LLM 推理端点
    """

    def __init__(self, port: int = MOCK_LLM_PORT):
        self.port: int = port
        self._ioloop: tornado.ioloop.IOLoop = None
        self._thread: threading.Thread = None
        self._started = threading.Event()
        self._server: tornado.httpserver.HTTPServer = None
        self._start_error: Optional[Exception] = None
        self._response_queue: asyncio.Queue = asyncio.Queue()
        # 按房间分流的响应队列：room -> asyncio.Queue。为空/未注册时全部回落全局队列。
        self._response_queues: Dict[str, asyncio.Queue] = {}

    def start(self) -> None:
        self._started.clear()
        self._start_error = None

        def _run():
            try:
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                self._ioloop = tornado.ioloop.IOLoop.current()
                app = tornado.web.Application([
                    (MOCK_LLM_API_PATH, ChatCompletionsHandler),
                    (MOCK_LLM_ANTHROPIC_PATH, MessagesHandler),
                    ("/set_response", SetResponseHandler),
                    ("/get_response", GetResponseHandler),
                    ("/consume_log", ConsumeLogHandler),
                    ("/room_queues", RoomQueuesHandler),
                ])
                app.response_queue = self._response_queue
                app.response_queues = self._response_queues
                self._server = tornado.httpserver.HTTPServer(app)
                self._server.listen(self.port, MOCK_LLM_HOST)
                self._ioloop.add_callback(self._started.set)
                self._ioloop.start()
            except Exception as exc:  # pragma: no cover - 仅在异常启动场景触发
                self._start_error = exc
                self._started.set()

        self._thread = threading.Thread(target=_run, daemon=True)
        self._thread.start()
        if not self._started.wait(timeout=5):
            raise RuntimeError(f"MockLLM 启动超时（{self.port}）")
        if self._start_error is not None:
            raise RuntimeError(f"MockLLM 启动失败（{self.port}）: {self._start_error}") from self._start_error

    def stop(self) -> None:
        if self._ioloop is not None:
            def _shutdown():
                if self._server:
                    self._server.stop()
                self._ioloop.stop()
            self._ioloop.add_callback(_shutdown)
            self._thread.join(timeout=5)
            self._ioloop = None
            self._server = None
        self._thread = None
        self._started.clear()
        self._start_error = None
