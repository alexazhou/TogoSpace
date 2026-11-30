"""入库假 docker 脚本的定位与 exec 位兜底（供本目录各测试模块共用）。

脚本本身在 `mock_bin/fake-docker`，**所有用例复用同一个文件（同一 inode）**：
macOS 上「新创建的可执行文件首次 exec」要付系统级验证代价（#420 实测：空载 p50 165ms、
`-n auto` 满载 p50 1.96s / p90 3.06s），而复用同一 inode 只要约 4ms。用例若每次往
`tmp_path` 现写脚本，就会撞 3s/2s 的判据预算，在并行下随机超时。

环境变量约定见脚本头部注释；用例各自的状态文件（`calls.jsonl` / `behavior.json`）
仍由各用例用 `tmp_path` 独享，避免并发串数据。
"""

from __future__ import annotations

import os
from pathlib import Path

#: 入库的假 docker 可执行文件（唯一一份）
FAKE_DOCKER = Path(__file__).resolve().parent / "mock_bin" / "fake-docker"


def fake_docker_path() -> str:
    """返回入库假 docker 的路径；缺 exec 位时补 chmod。

    `core.fileMode=false` 的克隆（Windows/WSL 常见）会丢掉可执行位。对**已存在**的
    文件 chmod 不会更换 inode，因此不会重新触发「首次 exec」的验证路径。
    """
    if not os.access(FAKE_DOCKER, os.X_OK):
        FAKE_DOCKER.chmod(FAKE_DOCKER.stat().st_mode | 0o111)
    return str(FAKE_DOCKER)
