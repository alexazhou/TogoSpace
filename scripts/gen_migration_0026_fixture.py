#!/usr/bin/env python3
"""造「#466 迁移分流」的可复现夹具库：20 张典型老任务 + 事件，逐行核对 `0026` 的落点。

为什么要有这个脚本（而不是交一个 `.db` 二进制）：
  存量分流对不对，验收方必须能**自己重放**。二进制库既看不出造了哪些形态，也没法改一行再跑。
  所以形态、期望值、核对逻辑都写死在脚本里：本脚本既是「造数器」也是「判据」。

用法（默认值即可跑完，退出码 0 = 20 张单 + 全部事件都符合期望）：

    # 造 + 应用 0026 + 逐行核对 + 幂等自检（推荐）
    env -u TOGOSPACE_DESKTOP -u STORAGE_ROOT -u TOGOSPACE_PARENT_PID -u TOGOSPACE_DESKTOP_PORT \\
        -u TOGOSPACE_DESKTOP_TOKEN -u _PYI_ARCHIVE_FILE PYTHONPATH=src \\
      /path/to/venv/bin/python scripts/gen_migration_0026_fixture.py --db-path /tmp/fixture_0026.db

    # 只造「升级前的老库」（迁移跑到 0025 为止），不应用 0026：
    ... --db-path /tmp/legacy.db --seed-only

    # 自己动手应用迁移（用 db CLI），再用 --verify-only 核对：
    ... -m db migrate --db-path /tmp/legacy.db --migrations-dir assets/migrate
    ... --db-path /tmp/legacy.db --verify-only

覆盖的存量形态（任务表）：
  未认领（`REVIEW` 节点 `READY`/`WAITING`）⇒ 应转 `WAIT_REVIEW`；
  已认领（`REVIEW` 节点 `ACTIVE`）⇒ 保持 `REVIEWING`；
  脏行（当前节点缺行 / 游标越界 / 节点 `APPROVED`）⇒ 不动（宁可保持 `REVIEWING` 也不误标）；
  非 `REVIEWING` 的对照行（`TODO`/`PENDING`/`IN_PROGRESS`/`ON_HOLD`/`DONE`/`CANCELLED`）⇒ 一行都不改。
覆盖的事件形态（事件表）：
  `ADVANCE` 交棒到审核（`to_status` 翻待验收、`from_status` 不动）、
  `CLAIM` 认领验收（`from_status` 翻待验收、`to_status` 保持验收中）、
  审核节点之间交棒（`验收中 → 待验收`，不能被翻成「待验收 → 待验收」）、
  `REJECT` / 末节点 `ADVANCE`（`from_status` 是验收中，不动）、
  v2 历史事件（`action_type IS NULL`：`to_status` 按待验收翻、`from_status` 无从判 ⇒ 不动）、
  `RESUME`（`ON_HOLD → IN_PROGRESS`，与本迁移无关）。

**只对副本/临时库用**：脚本会写库（建表、插行、跑迁移）。真实 `data.db` 请先克隆：
    cp -c dev_storage_root/data/data.db /tmp/fixture_0026.db
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
DEFAULT_MIGRATIONS_DIR = REPO_ROOT / "assets" / "migrate"
MIGRATION_0026 = "0026_split_review_statuses.sql"

if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import db  # noqa: E402  （要在 sys.path 修好之后导入）


# ---------------------------------------------------------------------------
# 夹具定义：任务表
# ---------------------------------------------------------------------------
# (task_id, 老 status, current_stage, reviewer_id, stages, 期望 status, 这条单在验什么)
# stages: [(stage_index, node_type, owner_id, stage_status)]，空列表 = 当前节点缺行的脏行。
_TASKS: list[tuple[int, str, int, int | None, list[tuple[int, str, int, str]], str, str]] = [
    # —— 应转 WAIT_REVIEW：棒在 REVIEW 节点、审核人还没认领 ——
    (101, "REVIEWING", 1, 21, [(0, "EXECUTION", 11, "APPROVED"), (1, "REVIEW", 21, "READY")],
     "WAIT_REVIEW", "三级链交到初审、未认领（最常见的存量形态）"),
    (102, "REVIEWING", 1, 22, [(0, "EXECUTION", 12, "APPROVED"), (1, "REVIEW", 22, "WAITING")],
     "WAIT_REVIEW", "游标已到审核节点但节点还是 WAITING（历史脏游标，仍属未认领）"),
    (103, "REVIEWING", 2, 23,
     [(0, "EXECUTION", 13, "APPROVED"), (1, "REVIEW", 23, "APPROVED"), (2, "REVIEW", 24, "READY")],
     "WAIT_REVIEW", "两级审核，棒在终审（第二个 REVIEW）、未认领"),
    (104, "REVIEWING", 1, 25, [(0, "EXECUTION", 14, "APPROVED"), (1, "REVIEW", 25, "READY")],
     "WAIT_REVIEW", "审核人字段为空但节点真值说未认领 ⇒ 仍按节点分流"),
    (105, "REVIEWING", 1, 26,
     [(0, "EXECUTION", 15, "APPROVED"), (1, "REVIEW", 26, "READY"), (2, "EXECUTION", 15, "WAITING")],
     "WAIT_REVIEW", "审核节点后还有执行节点（REVIEW 中间节点，v3 允许）"),
    (106, "REVIEWING", 1, 27,
     [(0, "EXECUTION", 16, "READY"), (1, "REVIEW", 27, "READY")],
     "WAIT_REVIEW", "脏链（前序节点也 READY）：只看 `current_stage` 那一行"),
    # —— 应保持 REVIEWING：审核人已认领，正在验收 ——
    (111, "REVIEWING", 1, 31, [(0, "EXECUTION", 18, "APPROVED"), (1, "REVIEW", 31, "ACTIVE")],
     "REVIEWING", "已认领验收（一刀切会把这行改错）"),
    (112, "REVIEWING", 2, 32,
     [(0, "EXECUTION", 19, "APPROVED"), (1, "REVIEW", 32, "APPROVED"), (2, "REVIEW", 33, "ACTIVE")],
     "REVIEWING", "多级链已认领的终审"),
    (113, "REVIEWING", 0, 34, [(0, "REVIEW", 34, "ACTIVE")],
     "REVIEWING", "v2 单审核节点（0022 兜底成单节点）、已认领"),
    # —— 脏行：迁移不动（已知残余，宁可保持也不误标）——
    (121, "REVIEWING", 1, 41, [],
     "REVIEWING", "当前节点缺行（正常路径不存在，宁可不动）"),
    (122, "REVIEWING", 3, 42,
     [(0, "EXECUTION", 21, "APPROVED"), (1, "REVIEW", 42, "APPROVED")],
     "REVIEWING", "游标越界（current_stage=3 但链只有 2 个节点）"),
    (123, "REVIEWING", 1, 43, [(0, "EXECUTION", 22, "APPROVED"), (1, "REVIEW", 43, "APPROVED")],
     "REVIEWING", "当前节点 APPROVED（状态与节点错配的脏行）"),
    # —— 对照行：与 REVIEWING 无关，一个字都不许改 ——
    (131, "TODO", 0, 51, [(0, "EXECUTION", 23, "READY"), (1, "REVIEW", 51, "WAITING")],
     "TODO", "待认领：EXECUTION 节点 READY 仍是 TODO（与 REVIEW 的 READY 必须对照）"),
    (132, "PENDING", 0, 52, [(0, "EXECUTION", 24, "WAITING")],
     "PENDING", "依赖未就绪"),
    (133, "IN_PROGRESS", 0, 53, [(0, "EXECUTION", 24, "ACTIVE"), (1, "REVIEW", 53, "WAITING")],
     "IN_PROGRESS", "执行中"),
    (134, "ON_HOLD", 1, 54, [(0, "EXECUTION", 24, "APPROVED"), (1, "REVIEW", 54, "ACTIVE")],
     "ON_HOLD", "搁置（节点还是 ACTIVE，但顶层闸门是 ON_HOLD）"),
    (135, "DONE", 2, 55,
     [(0, "EXECUTION", 24, "APPROVED"), (1, "REVIEW", 55, "APPROVED"), (2, "REVIEW", 56, "APPROVED")],
     "DONE", "已完成"),
    (136, "CANCELLED", 1, 57, [(0, "EXECUTION", 24, "APPROVED"), (1, "REVIEW", 57, "WAITING")],
     "CANCELLED", "已取消"),
    (137, "IN_PROGRESS", 0, None, [(0, "EXECUTION", 25, "ACTIVE")],
     "IN_PROGRESS", "无审核人的单节点任务"),
    (138, "TODO", 0, 58, [(0, "EXECUTION", 26, "READY")],
     "TODO", "待认领的单节点任务"),
]


# ---------------------------------------------------------------------------
# 夹具定义：事件表
# ---------------------------------------------------------------------------
# (event_id, task_id, action_type, 老 from_status, 老 to_status, 期望 from, 期望 to, 这条事件在验什么)
_EVENTS: list[tuple[int, int, str | None, str | None, str | None, str | None, str | None, str]] = [
    (1001, 101, "ADVANCE", "IN_PROGRESS", "REVIEWING", "IN_PROGRESS", "WAIT_REVIEW",
     "交棒到审核节点：落点是待验收，前一状态是执行中（from 不动）"),
    (1002, 101, "CLAIM", "REVIEWING", "REVIEWING", "WAIT_REVIEW", "REVIEWING",
     "认领验收：这就是 Operator 报的「待验收 → 待验收」错句，必须还原成「待验收 → 验收中」"),
    (1003, 111, "ADVANCE", "IN_PROGRESS", "REVIEWING", "IN_PROGRESS", "WAIT_REVIEW",
     "交棒（同一时刻后来被认领了，但事件本身是交棒）"),
    (1004, 111, "CLAIM", "REVIEWING", "REVIEWING", "WAIT_REVIEW", "REVIEWING", "认领验收（多级链第一个审核）"),
    (1005, 103, "ADVANCE", "REVIEWING", "REVIEWING", "REVIEWING", "WAIT_REVIEW",
     "审核节点之间交棒：验收中 → 待验收（from_status 不许被翻成待验收，否则又造错句）"),
    (1006, 112, "ADVANCE", "IN_PROGRESS", "DONE", "IN_PROGRESS", "DONE", "与 REVIEWING 无关的完成事件"),
    (1007, 112, "ADVANCE", "REVIEWING", "DONE", "REVIEWING", "DONE",
     "末节点验收通过：前一状态是验收中 ⇒ 不动"),
    (1008, 123, "REJECT", "REVIEWING", "IN_PROGRESS", "REVIEWING", "IN_PROGRESS",
     "打回：前一状态是验收中 ⇒ 不动"),
    (1009, 121, None, "IN_PROGRESS", "REVIEWING", "IN_PROGRESS", "WAIT_REVIEW",
     "v2 历史事件（action_type IS NULL）：to 按待验收翻、from 无从判 ⇒ 不动"),
    (1010, 102, "RESUME", "ON_HOLD", "IN_PROGRESS", "ON_HOLD", "IN_PROGRESS",
     "搁置恢复（与本迁移无关的对照行）"),
    (1011, 131, "ADVANCE", "TODO", "IN_PROGRESS", "TODO", "IN_PROGRESS", "对照行：普通推进"),
    (1012, 132, None, None, "PENDING", None, "PENDING", "对照行：创建事件（评论/无状态）"),
]


def _seed(db_path: Path) -> None:
    with sqlite3.connect(str(db_path)) as conn:
        conn.executemany(
            "INSERT INTO agent_tasks"
            " (id, team_id, title, assignee_id, creator_id, reviewer_id, status, current_stage)"
            " VALUES (?, 1, ?, ?, 99, ?, ?, ?)",
            [
                (task_id, f"#466 fixture {task_id}", 10 + (task_id % 20), reviewer, status, cursor)
                for task_id, status, cursor, reviewer, _stages, _expect, _why in _TASKS
            ],
        )
        conn.executemany(
            "INSERT INTO agent_task_stages"
            " (task_id, stage_index, node_type, name, owner_id, stage_status)"
            " VALUES (?, ?, ?, '', ?, ?)",
            [
                (task_id, index, node_type, owner, stage_status)
                for task_id, _s, _c, _r, stages, _e, _w in _TASKS
                for index, node_type, owner, stage_status in stages
            ],
        )
        conn.executemany(
            "INSERT INTO agent_task_events"
            " (id, task_id, actor_id, action_type, from_status, to_status, content)"
            " VALUES (?, ?, 10, ?, ?, ?, 'fixture')",
            [
                (event_id, task_id, action_type, from_status, to_status)
                for event_id, task_id, action_type, from_status, to_status, _f, _t, _why in _EVENTS
            ],
        )


def _actual_task_statuses(db_path: Path) -> dict[int, str]:
    with sqlite3.connect(str(db_path)) as conn:
        return dict(conn.execute("SELECT id, status FROM agent_tasks"))


def _actual_events(db_path: Path) -> dict[int, tuple[str | None, str | None, str | None]]:
    with sqlite3.connect(str(db_path)) as conn:
        return {
            event_id: (action_type, from_status, to_status)
            for event_id, action_type, from_status, to_status in conn.execute(
                "SELECT id, action_type, from_status, to_status FROM agent_task_events"
            )
        }


def _print_header(title: str) -> None:
    print()
    print(title)
    print("-" * len(title))


def _report(db_path: Path) -> bool:
    ok = True

    _print_header(f"任务表分流（{db_path}）")
    actual_tasks = _actual_task_statuses(db_path)
    node_of = {
        task_id: "缺行" if not stages
        else next(
            (f"{t}/{s}" for index, t, _o, s in stages if index == cursor),
            f"越界(cursor={cursor})",
        )
        for task_id, _st, cursor, _r, stages, _e, _w in _TASKS
    }
    for task_id, old_status, _cursor, _reviewer, _stages, expect, why in _TASKS:
        got = actual_tasks.get(task_id, "<缺行>")
        passed = got == expect
        ok = ok and passed
        print(
            f"  [{'PASS' if passed else 'FAIL'}] task {task_id:>4}  老={old_status:<11}"
            f" 当前节点={node_of[task_id]:<14} 期望={expect:<11} 实测={got:<11} {why}"
        )

    _print_header("事件表语义（0026 后）")
    actual_events = _actual_events(db_path)
    for event_id, task_id, action_type, old_from, old_to, expect_from, expect_to, why in _EVENTS:
        got_action, got_from, got_to = actual_events.get(event_id, (None, None, None))
        passed = (got_action, got_from, got_to) == (action_type, expect_from, expect_to)
        ok = ok and passed
        print(
            f"  [{'PASS' if passed else 'FAIL'}] event {event_id}  task {task_id:>4}"
            f"  {str(action_type):<7} {str(old_from):<11}→{str(old_to):<11}"
            f" 期望 {str(expect_from):<11}→{str(expect_to):<11}"
            f" 实测 {str(got_from):<11}→{str(got_to):<11} {why}"
        )
    return ok


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="造 #466 迁移分流夹具库并逐行核对")
    parser.add_argument("--db-path", required=True, help="目标 SQLite 文件（会被写；真实库请先克隆）")
    parser.add_argument(
        "--migrations-dir", default=str(DEFAULT_MIGRATIONS_DIR), help="迁移目录（默认仓库 assets/migrate）"
    )
    parser.add_argument(
        "--seed-only", action="store_true", help="只造「升级前的老库」（迁移跑到 0025 为止），不应用 0026"
    )
    parser.add_argument("--verify-only", action="store_true", help="只核对（假定 0026 已被你手动应用）")
    parser.add_argument(
        "--no-idempotency-check", action="store_true", help="跳过「重放 0026 SQL 后计数不变」的自检"
    )
    args = parser.parse_args(argv)

    db_path = Path(args.db_path)
    migrations_dir = Path(args.migrations_dir)

    if not args.verify_only:
        if db_path.exists():
            print(f"目标库已存在，先删掉再造（{db_path}）")
            db_path.unlink()
        db_path.parent.mkdir(parents=True, exist_ok=True)
        db.migrate_database(db_path, migrations_dir=migrations_dir, up_to="26", verbose=False)
        _seed(db_path)
        print(f"已造 {len(_TASKS)} 张老任务 / {len(_EVENTS)} 条事件：{db_path}（迁移到 0025 为止）")
        if args.seed_only:
            print("--seed-only：停在这里。下一步用 db CLI 应用 0026，或加 --verify-only 核对。")
            return 0

        applied = db.migrate_database(db_path, migrations_dir=migrations_dir, verbose=True)
        print(f"应用迁移：{applied or ['<无待执行>']}")

    ok = _report(db_path)

    if not args.no_idempotency_check:
        _print_header("幂等自检：绕过账本重放 0026 SQL")
        before_tasks = _actual_task_statuses(db_path)
        before_events = _actual_events(db_path)
        sql = (migrations_dir / MIGRATION_0026).read_text(encoding="utf-8")
        with sqlite3.connect(str(db_path)) as conn:
            conn.executescript(sql)
        same = _actual_task_statuses(db_path) == before_tasks and _actual_events(db_path) == before_events
        ok = ok and same
        print(f"  [{'PASS' if same else 'FAIL'}] 重放后 20 张单与全部事件一字未变")

    print()
    print("结论：", "全部符合期望 ✅" if ok else "存在偏差 ❌（见上面 FAIL 行）")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
