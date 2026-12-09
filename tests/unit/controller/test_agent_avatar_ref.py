"""Agent 头像引用（#517 引入、#518 改为 `<kind>:<payload>` 字符串）的校验与三种语义。

这一组钉的是**产品硬线**：加字段/改形态不允许让存量 Agent 洗牌。所以除了「能写进去」，
更重要的是「没传这个字段时不许动它」和「清除 = NULL ≠ 空串 ≠ builtin:000」。

同时钉住 #518 的核心张力：
  * 编码空间要**能容纳未来形态**（`user:123` 解得出来）；
  * 写入路径**只放行已实现形态**（`user:123` 被拒，因为前端还渲染不出来）。
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from constants import (
    AVATAR_INDEX_MAX,
    AVATAR_INDEX_MIN,
    AVATAR_KIND_BUILTIN,
    AVATAR_REF_MAX_LEN,
)
from controller import agentController
from controller.agentController import (
    AgentModifyPropertiesRequest,
    _assert_valid_avatar_ref,
    _normalize_avatar_ref,
)
from util.assertUtil import MakeSureException


# --------------------------------------------------------------------------- #
# 1. 合法性校验
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize(
    "value",
    [
        None,
        f"{AVATAR_KIND_BUILTIN}:{AVATAR_INDEX_MIN:03d}",
        f"{AVATAR_KIND_BUILTIN}:044",
        f"{AVATAR_KIND_BUILTIN}:{AVATAR_INDEX_MAX}",
        # 非补零写法也应通过校验（入库会被规范化），这样外部调用方不必知道补零约定
        f"{AVATAR_KIND_BUILTIN}:57",
        f"{AVATAR_KIND_BUILTIN}:1",
    ],
)
def test_assert_valid_avatar_ref_accepts_none_and_builtin(value):
    """`None`（= 清除设置）与已实现 kind 的合法编号都放行。"""
    _assert_valid_avatar_ref(value)


@pytest.mark.parametrize(
    "value",
    [
        "",  # 空串不是「未设置」；NULL 才是
        "   ",
        "builtin",  # 缺载荷
        "builtin:",  # 载荷为空
        ":044",  # 缺 kind
        "BUILTIN:044",  # kind 必须小写
        "Builtin:044",
        "builtin:044x",
        "builtin:0",  # 越界
        "builtin:-1",
        f"builtin:{AVATAR_INDEX_MAX + 1}",
        "builtin:9999",
        "builtin:1.5",  # 非整数
        "builtin:abc",
        "builtin:0000",  # 长度超 3（防同义写法无限扩张）
        "builtin:٠٤٤",  # 非 ASCII 数字：isdigit() 为真但前端认不出来
    ],
)
def test_assert_valid_avatar_ref_rejects_malformed(value):
    """形态/范围不对一律拒绝；**不许**把非法值静默降级成「未设置」。"""
    with pytest.raises(MakeSureException) as excinfo:
        _assert_valid_avatar_ref(value)
    assert excinfo.value.error_code == "invalid_avatar"


@pytest.mark.parametrize("value", ["user:123", "url:https://example.com/a.png", "emoji:smile"])
def test_assert_valid_avatar_ref_rejects_unimplemented_kinds(value):
    """**#518 的核心边界**：编码空间容得下未来形态，但本版只放行 builtin。

    存进一个前端渲染不出来的形态 = 写了坏数据（用户以为设置成功，界面却回落到哈希）。
    等该形态真的实现时，往 kind 白名单加一项即可。

    ⚠️ **这一组不判别 kind 白名单**（#519 追加的说明，保留是为了记录踩过的坑）：
    下面三个值的载荷都**不合法**（`123` 越界、`https://...`/`smile` 不是十进制数字），
    所以就算把白名单整个删掉，它们也会被「载荷必须是 1..116 十进制」那一层挡住 ⇒ 仍然绿。
    真正判别白名单的是紧跟着的 `test_..._rejects_unimplemented_kind_with_valid_payload`。
    """
    with pytest.raises(MakeSureException) as excinfo:
        _assert_valid_avatar_ref(value)
    assert excinfo.value.error_code == "invalid_avatar"


@pytest.mark.parametrize(
    "value",
    [
        # 载荷本身完全合法（1..116 的十进制、形态也符合 `<kind>:<payload>`），
        # **只有 kind 不认识** —— 这一组才真正压在 kind 白名单上：
        # 删掉白名单 ⇒ 这些值会被放行 ⇒ 必须变红（#519 变异自证）。
        "user:044",
        "url:044",
        "builtin2:044",
        "user:1",          # 非补零写法，但载荷同样合法
        "user:116",        # 上界也合法
    ],
)
def test_assert_valid_avatar_ref_rejects_unimplemented_kind_with_valid_payload(value):
    """**判别性用例（#519）**：载荷合法、kind 未实现 ⇒ 必须被拒。

    与上一组的区别就是「载荷合法」：上一组的输入会先被载荷层挡住，删掉 kind 白名单也不红；
    这一组的输入**只能**被白名单挡住 —— 白名单一旦被删（或改成放行任意 kind），
    这里立刻变红。这就是「判据有没有用例承重」的判据本身。
    """
    with pytest.raises(MakeSureException) as excinfo:
        _assert_valid_avatar_ref(value)
    assert excinfo.value.error_code == "invalid_avatar"


@pytest.mark.parametrize("value", [57, 0, 116, True, False, 1.5, [], {}, b"builtin:044"])
def test_assert_valid_avatar_ref_rejects_non_string(value):
    """非字符串一律拒绝。`True` 单独也要拒 —— Python 里 `bool` 是 `int` 子类，
    虽然 HTTP 入口已被 `StrictStr` 挡住，但本函数可能被别的写入路径直接调用。"""
    with pytest.raises(MakeSureException) as excinfo:
        _assert_valid_avatar_ref(value)  # type: ignore[arg-type]
    assert excinfo.value.error_code == "invalid_avatar"


def test_assert_valid_avatar_ref_rejects_over_long_value():
    """超长串先被长度上限挡住（防御性上限，防止往列里灌垃圾）。"""
    with pytest.raises(MakeSureException) as excinfo:
        _assert_valid_avatar_ref(f"builtin:{'0' * AVATAR_REF_MAX_LEN}")
    assert excinfo.value.error_code == "invalid_avatar"


# 下面两条与上面参数化里的 `""` / `None` 是同一判据，单独点名是因为「未设置只能有一种
# 表示」是 PM 明确要求钉死的契约，验收要能直接指认到用例名。

def test_empty_string_is_rejected():
    """**未设置只能用 NULL 一种表示**：空串是非法值，不是「未设置」的第二种写法。

    为什么必须拒：`if not avatar` / `avatar or fallback` 这类写法会把 `''` 与 `None`
    当成同一件事，但库里它们是两个不同的值 ⇒「到底设置过没有」在数据层就说不清，
    两处代码各按各的理解处理，就是分叉的开始。
    """
    with pytest.raises(MakeSureException) as excinfo:
        _assert_valid_avatar_ref("")
    assert excinfo.value.error_code == "invalid_avatar"


def test_none_is_accepted_as_clear():
    """`None` = 清除设置（合法），与空串严格区分。"""
    _assert_valid_avatar_ref(None)
    assert _normalize_avatar_ref(None) is None


def test_avatar_bounds_cover_shipped_assets():
    """素材是 001–116.png；常量与目录里的张数必须对得上。"""
    from pathlib import Path

    avatars_dir = Path(__file__).resolve().parents[3] / "frontend" / "public" / "avatars"
    files = sorted(avatars_dir.glob("*.png"))
    assert AVATAR_INDEX_MIN == 1
    assert len(files) == AVATAR_INDEX_MAX, f"素材张数 {len(files)} != AVATAR_INDEX_MAX {AVATAR_INDEX_MAX}"


# --------------------------------------------------------------------------- #
# 2. 规范化（入库形态唯一）
# --------------------------------------------------------------------------- #

def test_normalize_avatar_ref_pads_index_to_three_digits():
    """`builtin:57` 与 `builtin:057` 是同一个设置 ⇒ 入库只保留补零写法。"""
    assert _normalize_avatar_ref("builtin:57") == "builtin:057"
    assert _normalize_avatar_ref("builtin:1") == "builtin:001"
    assert _normalize_avatar_ref("builtin:044") == "builtin:044"


def test_normalize_avatar_ref_keeps_none():
    assert _normalize_avatar_ref(None) is None


# --------------------------------------------------------------------------- #
# 3. 请求模型的「缺席 / 传 null」区分
# --------------------------------------------------------------------------- #

def test_request_distinguishes_absent_from_explicit_null():
    """后端靠 `model_fields_set` 区分「不改」与「清空」，这是既有的三字段同款语义。"""
    absent = AgentModifyPropertiesRequest()
    assert "avatar" not in absent.model_fields_set

    cleared = AgentModifyPropertiesRequest(avatar=None)
    assert "avatar" in cleared.model_fields_set

    changed = AgentModifyPropertiesRequest(avatar="builtin:057")
    assert "avatar" in changed.model_fields_set


@pytest.mark.parametrize("bad", [57, True, 1.5, ["builtin:044"]])
def test_request_rejects_non_string_avatar_at_parse_time(bad):
    """`StrictStr` 把类型错误挡在解析阶段（不会把 `57` 悄悄转成 `"57"`）。"""
    with pytest.raises(Exception):
        AgentModifyPropertiesRequest(avatar=bad)


# --------------------------------------------------------------------------- #
# 4. handler：写入 / 清除 / 不动
# --------------------------------------------------------------------------- #

def _make_handler(payload: dict) -> tuple[object, list]:
    handler = object.__new__(agentController.AgentModifyPropertiesHandler)
    handler.request = SimpleNamespace(body=json.dumps(payload))
    captured: list = []
    handler.return_json = captured.append
    return handler, captured


async def _run_post(monkeypatch, payload: dict, *, existing_avatar: str | None):
    agent = SimpleNamespace(
        id=5,
        name="Alice",
        model="",
        allow_tools=None,
        allow_skills=None,
        avatar=existing_avatar,
    )
    monkeypatch.setattr(
        agentController.gtAgentManager,
        "get_agent_by_id",
        AsyncMock(return_value=agent),
    )
    saved: list = []
    monkeypatch.setattr(
        agentController.gtAgentManager,
        "save_agent",
        AsyncMock(side_effect=lambda a: saved.append(a)),
    )
    monkeypatch.setattr(agentController.agentService, "hot_reload_agent", AsyncMock())
    monkeypatch.setattr(
        agentController.agentService,
        "get_agent_detail_info",
        AsyncMock(return_value={"ok": True}),
    )

    handler, captured = _make_handler(payload)
    await handler.post("5")
    return agent, saved, captured


async def test_handler_writes_normalized_avatar_ref(monkeypatch):
    """写入时落的是**规范化后**的值（`builtin:57` → `builtin:057`）。"""
    agent, saved, captured = await _run_post(monkeypatch, {"avatar": "builtin:57"}, existing_avatar=None)
    assert agent.avatar == "builtin:057"
    assert len(saved) == 1
    assert captured == [{"ok": True}]


async def test_handler_clears_avatar_with_null(monkeypatch):
    """显式 null 必须落成 NULL（回到哈希），不是空串、不是 0。"""
    agent, saved, _ = await _run_post(monkeypatch, {"avatar": None}, existing_avatar="builtin:057")
    assert agent.avatar is None
    assert len(saved) == 1


async def test_handler_keeps_existing_avatar_when_field_absent(monkeypatch):
    """只改模型的请求不许顺手把头像抹掉 —— 这是「存量不洗牌」的关键一条。"""
    agent, saved, _ = await _run_post(monkeypatch, {"model": "gpt-x"}, existing_avatar="builtin:057")
    assert agent.avatar == "builtin:057"
    assert agent.model == "gpt-x"
    assert len(saved) == 1


@pytest.mark.parametrize("bad", ["builtin:999", "user:123", "", "builtin:"])
async def test_handler_rejects_invalid_avatar_without_saving(monkeypatch, bad):
    with pytest.raises(MakeSureException) as excinfo:
        await _run_post(monkeypatch, {"avatar": bad}, existing_avatar="builtin:057")
    assert excinfo.value.error_code == "invalid_avatar"
