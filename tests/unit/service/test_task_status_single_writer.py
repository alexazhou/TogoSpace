"""#444 机检判据：顶层 `TaskStatus` 只有一个写入点。

为什么需要它：改造的核心承诺是「顶层状态是物化缓存，由节点状态单向计算、**统一由一个
sync 方法写入**」。如果只在 PR 说明里写「已收口」，下一个人随手加一行 `task.status = …`
就能把散写带回来，而且没有任何用例会红——那这条承诺就是名义收口。

判据口径（**扫源码 AST，不靠人眼**）：
1. `src/service/taskService.py` 里对 `task.status` 的**属性赋值**只允许出现在
   `_sync_task_status` 内；
2. `src/` 下**其它模块**不得对 `task.status` 赋值（任务状态只能由 service 的 sync 写）；
3. 正向对照：`_sync_task_status` 里确实存在一处赋值（否则「集合为空」也能让 1、2 恒绿）。

变异自检方式：在 `_advance`/`_apply_task_action` 里随手加一行 `task.status = TaskStatus.TODO`，
本文件必须红（判据 1），删掉后恢复绿。
"""

from __future__ import annotations

import ast
from pathlib import Path

from service import taskService

SRC_ROOT = Path(taskService.__file__).resolve().parents[1]  # …/src
TASK_SERVICE = Path(taskService.__file__).resolve()

ALLOWED_WRITER = "_sync_task_status"


def _assigned_status_functions(tree: ast.AST) -> list[tuple[str, int]]:
    """返回所有「给 `task.status` 赋值」的 (所在函数名, 行号)。

    只认 `task.status = ...` 这种**属性赋值**；`status=...` 传关键字（事件入参、模型构造、
    `save_task(only=...)`）不算写入点。
    """
    hits: list[tuple[str, int]] = []

    class Visitor(ast.NodeVisitor):
        def __init__(self) -> None:
            self.stack: list[str] = []

        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:  # noqa: N802
            self.stack.append(node.name)
            self.generic_visit(node)
            self.stack.pop()

        visit_AsyncFunctionDef = visit_FunctionDef  # type: ignore[assignment]

        def visit_Assign(self, node: ast.Assign) -> None:  # noqa: N802
            for target in node.targets:
                if (
                    isinstance(target, ast.Attribute)
                    and target.attr == "status"
                    and isinstance(target.value, ast.Name)
                    and target.value.id == "task"
                ):
                    hits.append((self.stack[-1] if self.stack else "<module>", node.lineno))
            self.generic_visit(node)

        def visit_AnnAssign(self, node: ast.AnnAssign) -> None:  # noqa: N802
            target = node.target
            if (
                isinstance(target, ast.Attribute)
                and target.attr == "status"
                and isinstance(target.value, ast.Name)
                and target.value.id == "task"
            ):
                hits.append((self.stack[-1] if self.stack else "<module>", node.lineno))
            self.generic_visit(node)

    Visitor().visit(tree)
    return hits


def test_task_service_has_exactly_one_status_writer():
    """判据 1：`taskService.py` 里给 `task.status` 赋值的地方只有 `_sync_task_status`。"""
    tree = ast.parse(TASK_SERVICE.read_text(encoding="utf-8"))
    hits = _assigned_status_functions(tree)

    # 正向对照：sync 方法本身必须真的在写（否则下面「集合相等」会因空集合而失去意义）
    assert any(name == ALLOWED_WRITER for name, _ in hits), (
        f"{ALLOWED_WRITER} 里找不到 `task.status = …` ⇒ 判据不成立（正向对照失败）"
    )

    offenders = [(name, line) for name, line in hits if name != ALLOWED_WRITER]
    assert offenders == [], (
        "顶层 TaskStatus 出现了第二个写入点（#444 已收口为单一 sync）："
        f"{offenders}；请改为构造 stage_updates + 走 `_transition_with_event`"
    )


def test_no_other_module_assigns_task_status():
    """判据 2：`src/` 下除 `taskService.py` 之外的模块不得给 `task.status` 赋值。"""
    offenders: list[tuple[str, str, int]] = []
    for path in SRC_ROOT.rglob("*.py"):
        if path.resolve() == TASK_SERVICE:
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:  # 编译期不该出现；真出现也不是本判据的职责
            continue
        for name, line in _assigned_status_functions(tree):
            offenders.append((str(path.relative_to(SRC_ROOT)), name, line))

    assert offenders == [], f"任务状态在 service 之外被写入（散写复发）：{offenders}"
