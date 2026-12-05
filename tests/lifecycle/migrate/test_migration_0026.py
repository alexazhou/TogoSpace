"""0026 迁移（REVIEWING 拆成 WAIT_REVIEW / REVIEWING 的存量分流）生命周期测试（#466 判据 D）。

本迁移把顶层状态 `REVIEWING` 按**当前节点的真值**分成两态，并订正事件时间线的历史语义。
本文件钉住 5 件事：

1. **任务表按节点分流**：当前节点 `READY` / `WAITING`（未认领）⇒ `WAIT_REVIEW`；
   当前节点 `ACTIVE`（已认领）⇒ **保持** `REVIEWING`；拿不到节点（缺行）⇒ 不动
   —— 一刀切会把「正在验收」的单误标成「待验收」，权限与待办口径随之错位；
2. **事件表两列口径不同**：`to_status` 除 `CLAIM` 外全翻 `WAIT_REVIEW`（旧语义都是待验收）；
   `from_status` **只**翻 `CLAIM`（认领的前一状态必然是待验收）—— 否则「交棒给下一个审核节点」
   会从 `验收中 → 待验收` 被写成 `待验收 → 待验收`，正是本单要修掉的错句；
3. **幂等**：迁移记账后再跑 `applied == []`；**手工重跑同一条 SQL** 计数一个不变
   （本仓要求「脚本需自行保证幂等」，账本只是第一层）；
4. **升级路径**：老库（迁移到 0025 为止、存量 `REVIEWING` 单）跑完整迁移后自动归位，
   无人工步骤；期望的应用清单按当前迁移目录推导「0026 及其之后的迁移」（#469：不写死只有 0026）；
5. **全新库**：空库一次迁完不报错（没有存量行时迁移是空操作，不能因此炸）。

已知残余（与迁移文件头一致，这里用对照行钉住「不改」而不是「改错」）：
当前节点缺行 / 游标越界的脏行保持 `REVIEWING`，`action_type IS NULL` 的历史事件
`to_status` 按待验收翻、`from_status` 不动。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

import db

MIGRATIONS_DIR = Path(__file__).resolve().parents[3] / "assets/migrate"
MIGRATION_0026 = "0026_split_review_statuses.sql"


def _migrate_up_to_0025(db_path: Path) -> None:
    """迁移到 0025 为止（`up_to` 是前缀开区间，26 表示 < 0026）。"""
    db.migrate_database(db_path, migrations_dir=MIGRATIONS_DIR, up_to="26")


def _apply_0026_sql_directly(db_path: Path) -> None:
    """绕过账本，直接重放迁移 SQL —— 验证脚本自身幂等。"""
    sql = (MIGRATIONS_DIR / MIGRATION_0026).read_text(encoding="utf-8")
    with sqlite3.connect(str(db_path)) as conn:
        conn.executescript(sql)


#: `(id, status, current_stage)`。id 1-4 是待分流行，5-7 是绝不能被改动的对照行。
_TASK_SEEDS = [
    (1, "REVIEWING", 1),  # 节点 READY（轮到、未认领）⇒ 应转 WAIT_REVIEW
    (2, "REVIEWING", 1),  # 节点 WAITING（轮不到）⇒ 应转 WAIT_REVIEW
    (3, "REVIEWING", 1),  # 节点 ACTIVE（已认领）⇒ 保持 REVIEWING
    (4, "REVIEWING", 1),  # 当前节点缺行（脏行）⇒ 不动，保持 REVIEWING
    (5, "IN_PROGRESS", 0),  # 对照：执行中
    (6, "DONE", 2),  # 对照：已完成
    (7, "TODO", 0),  # 对照：待开工
]

#: `(task_id, stage_index, node_type, owner_id, stage_status)`；task 4 刻意不给节点行。
_STAGE_SEEDS = [
    (1, 0, "EXECUTION", 11, "APPROVED"),
    (1, 1, "REVIEW", 21, "READY"),
    (2, 0, "EXECUTION", 12, "APPROVED"),
    (2, 1, "REVIEW", 22, "WAITING"),
    (3, 0, "EXECUTION", 13, "APPROVED"),
    (3, 1, "REVIEW", 23, "ACTIVE"),
    (5, 0, "EXECUTION", 15, "ACTIVE"),
    (6, 0, "EXECUTION", 16, "APPROVED"),
    (6, 1, "REVIEW", 26, "APPROVED"),
    (7, 0, "EXECUTION", 17, "READY"),
]

#: `(id, task_id, action_type, from_status, to_status)`，覆盖事件两列的每条口径。
_EVENT_SEEDS = [
    (101, 1, "ADVANCE", "IN_PROGRESS", "REVIEWING"),  # 交棒到审核：to 翻待验收、from 不动
    (102, 1, "CLAIM", "REVIEWING", "REVIEWING"),      # 认领验收：from 翻待验收、to 保持验收中
    (103, 2, "ADVANCE", "REVIEWING", "REVIEWING"),    # 审核节点间交棒：验收中 → 待验收
    (104, 3, "ADVANCE", "REVIEWING", "DONE"),         # 验收通过：只 from 是 REVIEWING，不翻
    (105, 3, "REJECT", "REVIEWING", "IN_PROGRESS"),   # 打回：from 是验收中，不翻
    (106, 1, None, "IN_PROGRESS", "REVIEWING"),       # v2 历史事件（无 action_type）
    (107, 5, "ADVANCE", "TODO", "IN_PROGRESS"),       # 对照：与 REVIEWING 无关
]


def _seed(db_path: Path) -> None:
    with sqlite3.connect(str(db_path)) as conn:
        conn.executemany(
            "INSERT INTO agent_tasks (id, team_id, title, assignee_id, creator_id, status, current_stage)"
            " VALUES (?, 1, ?, 11, 99, ?, ?)",
            [(task_id, f"t{task_id}", status, cursor) for task_id, status, cursor in _TASK_SEEDS],
        )
        conn.executemany(
            "INSERT INTO agent_task_stages (task_id, stage_index, node_type, owner_id, stage_status)"
            " VALUES (?, ?, ?, ?, ?)",
            _STAGE_SEEDS,
        )
        conn.executemany(
            "INSERT INTO agent_task_events (id, task_id, actor_id, action_type, from_status, to_status, content)"
            " VALUES (?, ?, 11, ?, ?, ?, 'x')",
            _EVENT_SEEDS,
        )


def _statuses(db_path: Path) -> dict[int, str]:
    with sqlite3.connect(str(db_path)) as conn:
        return {task_id: status for task_id, status in conn.execute("SELECT id, status FROM agent_tasks")}


def _events(db_path: Path) -> dict[int, tuple]:
    with sqlite3.connect(str(db_path)) as conn:
        return {
            event_id: (action_type, from_status, to_status)
            for event_id, action_type, from_status, to_status in conn.execute(
                "SELECT id, action_type, from_status, to_status FROM agent_task_events"
            )
        }


def _table_exists(db_path: Path, name: str) -> bool:
    with sqlite3.connect(str(db_path)) as conn:
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
        ).fetchone()
    return row is not None


def test_0026_splits_task_status_by_current_stage(tmp_path: Path) -> None:
    """任务表只按「当前节点能否证明未认领」分流，脏行与对照行一条不动。"""
    db_path = tmp_path / "test.db"
    _migrate_up_to_0025(db_path)
    _seed(db_path)

    applied = db.migrate_database(db_path, migrations_dir=MIGRATIONS_DIR)

    assert MIGRATION_0026 in applied
    assert _statuses(db_path) == {
        1: "WAIT_REVIEW",   # READY 节点、没人认领 ⇒ 待验收
        2: "WAIT_REVIEW",   # WAITING 节点 ⇒ 同上
        3: "REVIEWING",     # ACTIVE 节点、正在验收 ⇒ 保持（一刀切会在这里改错）
        4: "REVIEWING",     # 当前节点缺行 ⇒ 不猜
        5: "IN_PROGRESS",
        6: "DONE",
        7: "TODO",
    }


def test_0026_fixes_event_timeline_semantics(tmp_path: Path) -> None:
    """事件两列口径不同：`to_status` 除认领外全翻，`from_status` 只翻认领。"""
    db_path = tmp_path / "test.db"
    _migrate_up_to_0025(db_path)
    _seed(db_path)

    db.migrate_database(db_path, migrations_dir=MIGRATIONS_DIR)

    events = _events(db_path)
    # 交棒到审核节点：待验收是**落点**（from 仍是 IN_PROGRESS）
    assert events[101] == ("ADVANCE", "IN_PROGRESS", "WAIT_REVIEW")
    # 认领验收：这就是「待验收 → 验收中」的来源，改前会渲染成「待验收 → 待验收」
    assert events[102] == ("CLAIM", "WAIT_REVIEW", "REVIEWING")
    # 审核节点间交棒：前一状态是验收中、落点是待验收（不能被翻成「待验收 → 待验收」）
    assert events[103] == ("ADVANCE", "REVIEWING", "WAIT_REVIEW")
    # 验收通过 / 打回：from 是验收中，不是待验收 ⇒ 一个字都不改
    assert events[104] == ("ADVANCE", "REVIEWING", "DONE")
    assert events[105] == ("REJECT", "REVIEWING", "IN_PROGRESS")
    # v2 历史事件（无 action_type）：to 按待验收翻，from 无可判信息 ⇒ 不动
    assert events[106] == (None, "IN_PROGRESS", "WAIT_REVIEW")
    # 对照行：与 REVIEWING 无关的事件不受影响
    assert events[107] == ("ADVANCE", "TODO", "IN_PROGRESS")


def test_0026_is_idempotent_even_when_replayed_manually(tmp_path: Path) -> None:
    """记账后再跑 `applied == []`；绕过账本手工重放同一条 SQL 也不改一个字节。"""
    db_path = tmp_path / "test.db"
    _migrate_up_to_0025(db_path)
    _seed(db_path)
    db.migrate_database(db_path, migrations_dir=MIGRATIONS_DIR)

    before_statuses = _statuses(db_path)
    before_events = _events(db_path)

    assert db.migrate_database(db_path, migrations_dir=MIGRATIONS_DIR) == []
    _apply_0026_sql_directly(db_path)

    assert _statuses(db_path) == before_statuses
    assert _events(db_path) == before_events


def test_0026_applies_on_legacy_database_without_manual_steps(tmp_path: Path) -> None:
    """升级路径：老库停在 0025、带存量 `REVIEWING` 单 ⇒ 跑一次完整迁移即归位。

    **断言口径（#469）**：不能写死 `applied == [MIGRATION_0026]` —— 迁移目录一旦新增更晚编号的
    迁移（如实测到的 #465 `0027_add_room_pin.sql`），「老库跑到最新」必然把 0026 与 0027 一起应用，
    写死就必红（`feat/room-pin-465` rebase 到含 0027 的基之后就是这样）。

    但也不能退化成 `MIGRATION_0026 in applied`：那会丢掉「0025 及以前的迁移一条都不重放」这条保护，
    等于把断言改成只查一件事。这里按**当前迁移目录里的真实文件名**推导期望：
    「0026 及其之后编号的迁移，按文件名顺序各应用一次」。于是
      - 0026 缺失 / 不被应用 ⇒ 红；
      - 有更早编号的迁移被重放 ⇒ 红（`in` 写法抓不到）；
      - 迁移目录新增 0027、0028… ⇒ 期望自动跟着走，不会因为「多了个更晚的迁移」假红。
    """
    db_path = tmp_path / "test.db"
    _migrate_up_to_0025(db_path)
    _seed(db_path)
    assert _statuses(db_path)[1] == "REVIEWING"  # 迁移前：旧值

    applied = db.migrate_database(db_path, migrations_dir=MIGRATIONS_DIR)

    expected = [
        path.name
        for path in db.list_migration_files(MIGRATIONS_DIR)
        if path.name >= MIGRATION_0026
    ]
    # 自检：期望里必须有 0026 本身，否则这条判据会退化成「什么都不检查」
    assert MIGRATION_0026 in expected, f"迁移目录里找不到 0026：{expected}"
    assert applied == expected, (
        f"老库跑到最新应当恰好应用「0026 及其之后的迁移」，实际 {applied}，期望 {expected}"
    )
    assert _statuses(db_path)[1] == "WAIT_REVIEW"
    assert _statuses(db_path)[3] == "REVIEWING"


def test_0026_fresh_database_migrates_in_one_pass(tmp_path: Path) -> None:
    """全新库：空库一次迁完既有节点表也有 0026 的挂账，迁移本身是空操作。"""
    db_path = tmp_path / "test.db"

    applied = db.migrate_database(db_path, migrations_dir=MIGRATIONS_DIR)

    assert MIGRATION_0026 in applied
    assert _table_exists(db_path, "agent_task_stages")
    assert _statuses(db_path) == {}
    assert _events(db_path) == {}


@pytest.mark.parametrize("seeded", [True, False])
def test_0026_rerun_after_full_migration(tmp_path: Path, seeded: bool) -> None:
    """完整迁移后再触发一次（模拟后端每次启动的 `migrate_database`）：不报错、不重复记账。"""
    db_path = tmp_path / "test.db"
    db.migrate_database(db_path, migrations_dir=MIGRATIONS_DIR)
    if seeded:
        _seed(db_path)

    assert db.migrate_database(db_path, migrations_dir=MIGRATIONS_DIR) == []
