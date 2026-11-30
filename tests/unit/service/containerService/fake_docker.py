"""入库假 docker 脚本的定位与 exec 位兜底（供本目录各测试模块共用）。

脚本本身在 `mock_bin/fake-docker`，**所有用例复用同一个文件（同一 inode）**：
macOS 上「新创建的可执行文件首次 exec」要付系统级验证代价（#420 实测：空载 p50 165ms、
`-n auto` 满载 p50 1.96s / p90 3.06s），而复用同一 inode 只要约 4ms。用例若每次往
`tmp_path` 现写脚本，就会撞 3s/2s 的判据预算，在并行下随机超时。

脚本入库只把「N 次新文件首次 exec」降成「1 次」——那 1 次并没有被消掉。所以在返回路径前
做一次 **session 级 warm-up exec**：全新 checkout / 新建 worktree 后首跑时，先在用例
之外把这笔验证代价付掉，避免它落在某条 3s 预算的用例上变成「我没改任何东西却红了一次」。

环境变量约定见脚本头部注释；用例各自的状态文件（`calls.jsonl` / `behavior.json`）
仍由各用例用 `tmp_path` 独享，避免并发串数据。
"""

from __future__ import annotations

import os
import subprocess
import threading
from pathlib import Path

#: 入库的假 docker 可执行文件（唯一一份）
FAKE_DOCKER = Path(__file__).resolve().parent / "mock_bin" / "fake-docker"

#: 关闭 warm-up 的开关 —— **仅用于 A/B 对照测量**（验证 warm-up 是否真的吃掉了首跑代价），
#: 不属于测试口径：正常跑测试不要设置它。
WARMUP_OPT_OUT_ENV = "TOGO_FAKE_DOCKER_NO_WARMUP"

#: 「首次 exec 验证代价」在本进程（每个 xdist worker 一个进程）里是否已经付过
_WARMED = False
_WARM_LOCK = threading.Lock()


def _warm_up(path: str) -> None:
    """在本进程内预跑一次脚本，把「首次 exec」的系统验证代价提前付掉。

    与用例状态**完全隔离**：exec 前清掉全部 `TOGO_FAKE_DOCKER_*` 环境变量，因此既不会
    往任何用例的 `calls.jsonl` 里写记录，也不会读到用例的 `behavior.json`。失败一律吞掉
    （warm-up 只是把代价前移，不能因为它的任何意外让用例变红）。
    """
    global _WARMED
    with _WARM_LOCK:
        if _WARMED:
            return
        _WARMED = True
        if os.environ.get(WARMUP_OPT_OUT_ENV):
            return
        env = {k: v for k, v in os.environ.items() if not k.startswith("TOGO_FAKE_DOCKER_")}
        try:
            subprocess.run(
                [path, "version"],
                env=env,
                timeout=120,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            pass


def fake_docker_path() -> str:
    """返回入库假 docker 的路径；缺 exec 位时补 chmod，并做一次 session 级 warm-up。

    `core.fileMode=false` 的克隆（Windows/WSL 常见）会丢掉可执行位。对**已存在**的
    文件 chmod 不会更换 inode，因此不会重新触发「首次 exec」的验证路径。
    """
    if not os.access(FAKE_DOCKER, os.X_OK):
        FAKE_DOCKER.chmod(FAKE_DOCKER.stat().st_mode | 0o111)
    _warm_up(str(FAKE_DOCKER))
    return str(FAKE_DOCKER)
