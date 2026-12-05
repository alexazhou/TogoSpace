"""#376 B4 判据（第二步）：九类 69 处（#467 前为 70）的最终错误码映射（按 message 文本钉，不按行号）。

为什么用 **AST 扫源码**而不是逐条调函数：
1. 66 处散在两个文件、分布在几十个函数里，逐条调需要各自的 DB/上下文替身，
   成本高且判据会淹没在 mock 里；
2. 这里要钉的是**映射本身**（这段文案 ⇒ 这个码）与**处数读数**（每批多少处），
   AST 正好逐处可复算，且**按 message 文本匹配，行号漂移不会假红**；
3. 判据强度并不因此变弱：任何一处退化成手写字典、或码被换掉，本文件立刻红。
   真入口的行为另由 `test_b4_scenarios_376.py` 逐场景实测。

口径（小马哥 2026-11-27 01:10 裁定）：
- 按「最终错误码」算，不按场景名算；
- 二义文案「不存在或不属于当前团队」**不泄漏存在性**，因此那两处保留既有的
  `invalid_stage_owner` / `invalid_reviewer`（比 `not_found` 更具体且同样不泄漏），
  **不降级**——这条与"给 not_found"的差异在报告里单列说明；
- 已有具体码的 4 处一律不动。
"""

from __future__ import annotations

import ast
from collections import Counter
from pathlib import Path

SRC = Path(__file__).resolve().parents[4] / "src"
TASK_SERVICE = SRC / "service" / "taskService.py"
TOOLS = SRC / "service" / "funcToolService" / "tools.py"

#: 九类 69 处的最终码分布（4 处已有具体码的记在 `KEPT_SPECIFIC` 里）
#: #467：删掉「`tag=CONTROL` 无身份」出口后总处数 70 → 69，`MISSING_CONTEXT` 25 → 24。
# 键是 `toolResult.<CONST>` 的常量名（判据按常量名收集，不必 import 常量，
# 这样常量值改了也不会让判据假绿）。
EXPECTED_CODES = {
    # #453：`room ls --member` 的成员名解析不到 ⇒ 29 → 30（成员名未命中，指路 `agent ls`）
    "NOT_FOUND": 30,  # 任务/事件 6 + 成员 11 + 部门 4 + 房间 6 + 角色模板 3
    "PERMISSION_DENIED": 9,  # 跨团队 5 + SYSTEM 只读 4
    # #464：+1（`tag=CONTROL` 但上下文无 agent_id —— 显式失败，不退化成「列出全部控制房」）
    # #467：−1（该报错点随「`tag=CONTROL` 自动锁定」一起删除 ⇒ 回到 24；
    #        缺身份不再是 `get_room_info` 的失败条件，见 #467 判据 B）
    "MISSING_CONTEXT": 24,
    # #453：+2（`--match` 非法值、`--member-id` 非正整数）
    # #464：+1（非法 tag）⇒ 5 → 6
    "INVALID_TOOL_ARGS": 6,  # 角色模板 type 非法 + driver 非法 + 优先级非法 + match / member_ids / tag 非法
    "INVALID_STATE": 1,  # 房间成员不足 2 人
    # #453：新增码。成员名多命中 ⇒ 换通道（`--member-id`），与 `NOT_FOUND`（去找名字）
    # 是两种不同的自纠动作，所以独立成码（改善文档 §5 / #376「一码一动作」口径）。
    "AMBIGUOUS_MEMBER": 1,
}

#: 九类里**原本就有具体码**的 4 处：更具体的码优于通用码，不许降级
KEPT_SPECIFIC = {
    "依赖任务不存在（可能已删除）": "task_depends_on_invalid_target",
    # #417：`invalid_reviewer` 随「验收人」兼容层删除（设计 §6 清理清单），
    # 只剩节点负责人这一处二义文案，码仍是更具体的 `invalid_stage_owner`。
    "不存在或不属于当前团队": ("invalid_stage_owner",),
    "只更新已存在的模板": "invalid_tool_args",
}


def _parse(path: Path) -> ast.AST:
    return ast.parse(path.read_text(encoding="utf-8"))


def _const_code(node: ast.AST) -> str | None:
    """`toolResult.NOT_FOUND` → "NOT_FOUND"；其它形态返回 None。"""
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _failure_calls() -> list[tuple[str, str, str]]:
    """收集 `toolResult.failure(<msg>, toolResult.<CONST>)`：(文件, 文案源码, 码常量)。"""
    calls: list[tuple[str, str, str]] = []
    for path in (TASK_SERVICE, TOOLS):
        tree = _parse(path)
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
                continue
            if node.func.attr != "failure" or node.func.value.__dict__.get("id") != "toolResult":
                continue
            if len(node.args) < 2:
                continue
            code = _const_code(node.args[1])
            if code is None:
                continue
            msg = ast.get_source_segment(path.read_text(encoding="utf-8"), node.args[0]) or ""
            calls.append((path.name, msg, code))
    return calls


def _bare_failure_dicts() -> list[tuple[str, str]]:
    """仍手写的 `{"success": False, "message": ...}`（不含 error_code）——即 backlog 读数。"""
    bare: list[tuple[str, str]] = []
    for path in (TASK_SERVICE, TOOLS):
        text = path.read_text(encoding="utf-8")
        for node in ast.walk(_parse(path)):
            if not isinstance(node, ast.Dict):
                continue
            keys = [k.value if isinstance(k, ast.Constant) else None for k in node.keys]
            if "success" not in keys or "error_code" in keys:
                continue
            first = node.values[keys.index("success")]
            if not (isinstance(first, ast.Constant) and first.value is False):
                continue
            bare.append((path.name, ast.get_source_segment(text, node) or ""))
    return bare


# --------------------------------------------------------------------------- #
# 1. 处数读数（每批多少处）
# --------------------------------------------------------------------------- #


def test_converged_code_distribution() -> None:
    """九类已收敛的 65 处（#467 前为 66），按最终码分组后的处数必须与裁定一致。

    `AGENT_NOT_FAILED` **不计入九类分布**：它是 B5 专项（wake 对非 FAILED 成员），
    不属于 §二 B4 点名的那九类场景；混进来会让"九类 69 处"这个口径说不清。
    """
    counter = Counter(
        code for _, _, code in _failure_calls() if code != "AGENT_NOT_FAILED"
    )

    assert dict(counter) == EXPECTED_CODES, (
        "九类码分布与裁定不一致：\n"
        f"实际={dict(counter)}\n期望={EXPECTED_CODES}\n"
        "（若确实要调整归类，先改报告里的口径说明，再改这里的期望值）"
    )


def test_backlog_count_is_40() -> None:
    """九类之外仍有 40 处手写失败字典，本批**不动**。

    #417 读数 43 → 40（−3），逐条来历（对 `0a20b575` 现算差集，可复算）：
      - `taskService` −2：`create_task` 的「无效的初始状态」与 `update_task` 的
        「无效的状态」两个出口随 `status` / `new_status` 参数一起删除；
      - `tools` −2 +1：`finish_action` 的「你负责执行的任务…」与「你负责验收的任务…」
        两条 v2 分支合并成一条「接力棒当前仍在你手上」。
    其余 40 处（成员/部门/房间/角色/容器等与本单无关的失败字典）一字未动。

    读数为什么放判据里：`156 处 backlog` 是「226 − 70」算出来的，
    而无码字典数是「110 − 66（九类收敛）− 1（B5 的 wake，属九类之外的专项）」= 43——
    两个口径必须能对上，否则报告里的"只做了九类"就会被处数悄悄推翻。
    （#467 删掉一处九类出口后同步为：九类 69、收敛 65、「226 − 69 = 157」/「110 − 65 − 1 = 44」；
      backlog 仍 **40**——本单只删带 `toolResult` 的失败出口，没动任何手写失败字典。）

    这条读到 44 就该红：本批 B5 收掉的那处（`wake_up_agent` 非 FAILED 分支）
    不在九类里，没算进来时这里会多一个（第一版就是 44，被四目录全量跑到才暴露）。
    """
    bare = _bare_failure_dicts()

    assert len(bare) == 40, f"backlog 处数变了：{len(bare)}（期望 40）"
    # 顺手钉住"没有越界"：backlog 里若混入九类文案，说明有处漏收敛
    nine_marks = ("未找到成员", "未找到部门", "未找到房间", "未找到角色模板", "当前没有可用的团队上下文")
    leaked = [seg for _, seg in bare if any(m in seg for m in nine_marks)]
    assert leaked == [], f"九类文案仍有手写失败字典（漏收敛）：{leaked[:3]}"


# --------------------------------------------------------------------------- #
# 2. 逐类映射（按 message 文本）
# --------------------------------------------------------------------------- #


def _codes_of(*msg_fragments: str) -> set[str]:
    """给定文案片段，返回命中处的码集合。"""
    return {code for _, msg, code in _failure_calls() if all(f in msg for f in msg_fragments)}


def test_not_found_covers_existing_object_lookups() -> None:
    """任务/事件/成员/部门/房间/角色模板"不存在"，最终码都是 `not_found`。"""
    assert _codes_of("任务不存在") == {"NOT_FOUND"}
    assert _codes_of("事件不存在") == {"NOT_FOUND"}
    assert _codes_of("未找到成员") == {"NOT_FOUND"}
    assert _codes_of("未找到部门") == {"NOT_FOUND"}
    assert _codes_of("未找到房间") == {"NOT_FOUND"}
    assert _codes_of("未找到组织") == {"NOT_FOUND"}
    assert _codes_of("未找到角色模板") == {"NOT_FOUND"}


def test_cross_team_is_permission_denied() -> None:
    """「不属于当前团队」= 身份不够 ⇒ `permission_denied`（**明确的两义文案除外**）。"""
    assert _codes_of("任务不属于当前团队") == {"PERMISSION_DENIED"}
    assert _codes_of("事件不属于当前团队") == {"PERMISSION_DENIED"}
    assert _codes_of("依赖任务不属于当前团队") == {"PERMISSION_DENIED"}


def test_missing_context_maps_to_missing_context() -> None:
    """各种"没有上下文"的文案统一到 `missing_context`。"""
    for fragment in (
        "当前没有可用的团队上下文",
        "当前没有可用的房间上下文",
        "当前没有激活的上下文",
        "当前没有激活的房间上下文",
        "无法获取团队上下文",
        "无法获取当前 Agent 上下文",
    ):
        assert _codes_of(fragment) == {"MISSING_CONTEXT"}, fragment


def test_system_template_is_permission_denied() -> None:
    """SYSTEM 内置模板的增改删一律 `permission_denied`（不是 not_found：它明明存在）。"""
    assert _codes_of("SYSTEM 角色模板") == {"PERMISSION_DENIED"}
    assert _codes_of("不允许将角色模板") == {"PERMISSION_DENIED"}


def test_enum_illegal_args_map_to_invalid_tool_args() -> None:
    """枚举/取值非法是**参数**问题，走 `invalid_tool_args`（不是 invalid_state）。"""
    assert _codes_of("角色模板 type 只允许") == {"INVALID_TOOL_ARGS"}
    assert _codes_of("成员 driver 只允许") == {"INVALID_TOOL_ARGS"}
    assert _codes_of("无效的优先级") == {"INVALID_TOOL_ARGS"}


def test_room_members_insufficient_is_invalid_state() -> None:
    """房间已存在但成员不足 ⇒ **状态**不允许，不是参数错也不是不存在。"""
    assert _codes_of("房间成员不足 2 人") == {"INVALID_STATE"}


# --------------------------------------------------------------------------- #
# 3. 四类特判：已有具体码不降级（含二义文案的存证）
# --------------------------------------------------------------------------- #


def test_existing_specific_codes_are_not_downgraded() -> None:
    """九类里原本带具体码的 4 处保持原码——降级成通用码是**信息量损失**。

    这 4 处不在本轮改写清单里（`failure(...)` 清单里不该有它们的文案）；
    有人"顺手收敛"成通用码时，会在这里暴露。
    """
    for fragment in KEPT_SPECIFIC:
        codes = {code for _, msg, code in _failure_calls() if fragment in msg}
        assert codes == set(), f"{fragment!r} 被改写成通用码，原具体码丢失：{codes}"


def test_ambiguous_message_keeps_specific_code_and_no_leak() -> None:
    """二义文案「不存在或不属于当前团队」：保留既有具体码，**不新增存在性信息**。

    为什么这条要单独钉：裁定要求"码给 not_found、不给 permission_denied"，
    实测这两处的**既有码更具体**（`invalid_stage_owner` / `invalid_reviewer`），
    既不泄漏存在性、又能区分"缺的是节点负责人还是验收人"，
    因此保留而不降级；本条断言两个具体码仍在、且没有被追加 `not_found`。
    """
    text = TASK_SERVICE.read_text(encoding="utf-8")
    tree = _parse(TASK_SERVICE)
    found: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Dict):
            continue
        keys = [k.value if isinstance(k, ast.Constant) else None for k in node.keys]
        if "error_code" not in keys:
            continue
        msg = node.values[keys.index("message")]
        msg_text = ast.get_source_segment(text, msg) or ""
        if "不存在或不属于当前团队" in msg_text:
            code = node.values[keys.index("error_code")]
            found.append(getattr(code, "value", "?"))

    # #417：`invalid_reviewer`（验收人成员校验）随 v2 兼容层删除，只剩节点负责人一处
    assert sorted(found) == ["invalid_stage_owner"], (
        f"二义文案的码变了：{sorted(found)}（期望既有的具体码原样保留）"
    )


def test_agent_not_failed_is_the_only_b5_code() -> None:
    """B5 的 `agent_not_failed` 恰好 1 处（wake 非 FAILED 分支），且不在九类分布里。"""
    codes = [code for _, _, code in _failure_calls() if code == "AGENT_NOT_FAILED"]

    assert len(codes) == 1, f"agent_not_failed 处数异常：{len(codes)}"


#: 二义文案的「同一成因恒定同码同文」判据（小马哥 01:55 追加）：
#: 每处都用**同一段文案 + 同一个码**覆盖"不存在"与"不属于当前团队"两个成因，
#: 外部无法据此推断存在性；两处各自再区分"缺的是节点负责人还是验收人"。
AMBIGUOUS_SITES = {
    # #417：`验收人必须是本团队成员` 这一处随 `reviewer_id` 入参删除而消失
    # （审核人现在只是节点负责人，统一走 `invalid_stage_owner`）。
    "节点负责人必须是本团队成员": ("invalid_stage_owner", "agent_id"),
}


def _dicts_with_code(path: Path) -> list[tuple[str, list[str], str]]:
    """返回文件里所有带 `error_code` 的字典：(文案源码, 键列表, 码字面量)。"""
    text = path.read_text(encoding="utf-8")
    out: list[tuple[str, list[str], str]] = []
    for node in ast.walk(_parse(path)):
        if not isinstance(node, ast.Dict):
            continue
        keys = [k.value if isinstance(k, ast.Constant) else None for k in node.keys]
        if "error_code" not in keys or "message" not in keys:
            continue
        out.append(
            (
                ast.get_source_segment(text, node.values[keys.index("message")]) or "",
                [k for k in keys if isinstance(k, str)],
                getattr(node.values[keys.index("error_code")], "value", "?"),
            )
        )
    return out


def test_ambiguous_sites_merge_two_causes_into_one_code_and_text() -> None:
    """二义成因必须"同码同文"：一段文案 + 一个码同时覆盖「不存在」与「不属于当前团队」。

    这条是**机检**版的"不泄漏存在性"：只要有人把它拆成两个分支（哪怕码相同、只是文案
    分成"不存在"/"不属于本团队"），外部就能从返回文案反推对象是否存在，判据立刻红。
    也防后来人把它当 bug「顺手拆开」再改一遍。
    """
    dicts = _dicts_with_code(TASK_SERVICE)

    for fragment, (expected_code, extra_token) in AMBIGUOUS_SITES.items():
        hits = [item for item in dicts if fragment in item[0]]
        assert len(hits) == 1, f"{fragment!r} 应当只有一处合并文案，实际 {len(hits)} 处"

        msg_src, keys, code = hits[0]
        assert code == expected_code, f"{fragment!r} 的码变了：{code}"
        # 两个成因写在同一段文案里（"不存在" + "不属于当前团队"），没有第二条分支
        assert "不存在" in msg_src and "不属于当前团队" in msg_src, (
            f"{fragment!r} 的文案被拆开了（外部可据此推断存在性）：{msg_src}"
        )
        assert extra_token in msg_src, f"{fragment!r} 丢了定位信息：{msg_src}"
        # 字典只有这两个键，没有按成因分叉的附加字段
        assert sorted(keys) == ["error_code", "message", "success"], f"{fragment!r} 多了键：{keys}"
