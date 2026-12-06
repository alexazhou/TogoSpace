"""`tests/mock_llm_server.py` 的 `tool_call.id` 唯一性单测（#504）。

**为什么必须单钉这一格**：产品侧 `AgentHistoryStore.find_tool_result_by_call_id()` 是
**全历史**按 id 匹配（不按 turn 划域），而回合循环只无条件执行 `tool_calls[0]`，其余靠
`get_first_pending_tool_call()` 按 id 判断是否待执行。mock 只要跨轮复用 id，第二轮起的
`finish_action` 就会被判「已执行」⇒ 回合永不结束 ⇒ 房间不收尾（#498 实测：12.8s 62 条
消息仍在涨、从未 IDLE；id 唯一后 1s 内 IDLE）。

所以这条断言的价值是**单独可打红**：把 `_new_tool_call_id` 换回字面量
`"call_mock_001"` / `"call_mock_002"`，下面的用例必须红（而不是靠 api 层「房间不收敛」
这种多跳、慢、还依赖回合进度的现象去间接暴露）。
"""

from __future__ import annotations

import json

from mock_llm_server import (
    _default_anthropic_response,
    _default_openai_response,
    _new_tool_call_id,
)


def test_new_tool_call_id_is_unique_and_prefixed():
    """工厂产出：非空、带前缀、连续多次互不相同。"""
    ids = [_new_tool_call_id("call_mock") for _ in range(200)]

    assert all(i.startswith("call_mock_") for i in ids)
    assert all(len(i) > len("call_mock_") for i in ids)
    assert len(set(ids)) == len(ids), "同一进程内出现重复 tool_call.id"


def test_openai_default_response_ids_differ_across_rounds():
    """**核心格**：同一剧本、同一房间，连续两轮默认响应的 tool_call.id 不得相同。

    这正是 #498 的根因：旧实现每轮都回 `call_mock_001` / `call_mock_002`。
    """
    first = _default_openai_response("alice_private", with_send=True)
    second = _default_openai_response("alice_private", with_send=True)

    first_ids = [tc["id"] for tc in first["choices"][0]["message"]["tool_calls"]]
    second_ids = [tc["id"] for tc in second["choices"][0]["message"]["tool_calls"]]

    assert len(first_ids) == 2, first_ids  # send_chat_msg + finish_action
    assert not (set(first_ids) & set(second_ids)), f"跨轮复用 id：{first_ids} vs {second_ids}"
    # 同一轮内的两个 id 也必须互不相同（否则产品会把 finish 当成 send 的重复）
    assert len(set(first_ids)) == 2, first_ids
    # 工具名与参数保持原样：唯一化的只是 id，不许顺手改行为
    names = [tc["function"]["name"] for tc in first["choices"][0]["message"]["tool_calls"]]
    assert names == ["send_chat_msg", "finish_action"], names
    args = json.loads(first["choices"][0]["message"]["tool_calls"][1]["function"]["arguments"])
    assert args == {"confirm_no_need_talk": False}, args


def test_openai_finish_only_response_ids_also_unique():
    """只有 `finish_action` 的那一支（无 Operator 消息时）同样唯一。"""
    first = _default_openai_response("alice_private", with_send=False)
    second = _default_openai_response("alice_private", with_send=False)

    first_ids = [tc["id"] for tc in first["choices"][0]["message"]["tool_calls"]]
    second_ids = [tc["id"] for tc in second["choices"][0]["message"]["tool_calls"]]

    assert len(first_ids) == 1, first_ids
    assert not (set(first_ids) & set(second_ids))


def test_anthropic_default_response_ids_differ_across_rounds():
    """Anthropic 协议的 `tool_use.id` 同样不得跨轮复用（口径一致，避免另一条协议复发）。"""
    first = _default_anthropic_response("alice_private")
    second = _default_anthropic_response("alice_private")

    first_ids = [block["id"] for block in first["content"] if block.get("type") == "tool_use"]
    second_ids = [block["id"] for block in second["content"] if block.get("type") == "tool_use"]

    assert first_ids and second_ids
    assert not (set(first_ids) & set(second_ids)), f"跨轮复用 id：{first_ids} vs {second_ids}"
