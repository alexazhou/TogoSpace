"""测试基座的存储隔离（#438）——**验值**，确定性、不依赖时间窗口。

为什么单独一条：`logs/` `resources/` `workspace/` 都是 `STORAGE_ROOT` 的派生项，
只要隔离真的覆盖到 `STORAGE_ROOT`，它们自动跟着走。所以先钉「测试进程拿到的根在哪」，
再去测「真实目录有没有新增」——后者会被常驻进程 / 正常使用污染，前者不会。

这条同时挡住两种回归：
1. `tests/conftest.py` 里那行 `os.environ["STORAGE_ROOT"]` 被删 / 被挪到 `import appPaths`
   之后（后者是**静默无效**，正好会长成「删掉兜底也不红」的假绿）；
2. 有人把 `appPaths` 的派生项改成从别处取值。
"""
from __future__ import annotations

import os
import tempfile

import pytest

import appPaths


def _is_under(path: str, parent: str) -> bool:
    return os.path.commonpath([os.path.realpath(path), os.path.realpath(parent)]) == os.path.realpath(
        parent
    )


def test_pytest_process_storage_root_is_a_temp_dir() -> None:
    """pytest 进程自身的 `STORAGE_ROOT` 必须落在系统临时目录下的测试专用根。"""
    root = appPaths.STORAGE_ROOT
    assert _is_under(root, tempfile.gettempdir()), f"测试进程的根不在临时目录下: {root}"
    assert os.path.basename(os.path.normpath(root)).startswith(
        "teamagent-tests-storage-"
    ), f"根目录不是 conftest 建的测试专用根: {root}"


def test_storage_root_is_not_the_real_data_dir() -> None:
    """绝不能是真实数据目录（`~/.togospace` 或它指向的 `dev_storage_root`）。"""
    root = os.path.realpath(appPaths.STORAGE_ROOT)
    banned = {os.path.realpath(os.path.expanduser("~/.togospace"))}
    banned.add(os.path.realpath(os.path.join(os.path.dirname(appPaths.__file__), "..", "dev_storage_root")))
    assert root not in banned, f"测试写进了真实数据目录: {root}"


def test_derived_dirs_follow_storage_root() -> None:
    """`logs/` `resources/` `workspace/` 及其下的 `gtsp` 日志目录都必须跟着走。"""
    assert appPaths.RESOURCES_ROOT == os.path.join(appPaths.STORAGE_ROOT, "resources")
    assert appPaths.LOGS_DIR == os.path.join(appPaths.STORAGE_ROOT, "logs", "backend")
    assert appPaths.WORKSPACE_ROOT == os.path.join(appPaths.STORAGE_ROOT, "workspace")

    # gtsp 的 `--log-path` 是后端 / 测试进程自己算的（`os.path.join(appPaths.LOGS_DIR, "gtsp")`），
    # 不是从环境变量直接读 ⇒ 单独钉一次，避免「env 里设了、实际没跟过去」这一层留洞。
    gtsp_log_dir = os.path.join(appPaths.LOGS_DIR, "gtsp")
    assert _is_under(gtsp_log_dir, tempfile.gettempdir())


def test_each_test_class_gets_its_own_backend_storage_root(monkeypatch):
    """两个不同测试类的**后端子进程** `STORAGE_ROOT` 必须不同，且都不是 pytest 会话根（`#438` base 层判据）。

    为什么需要这条：`tests/conftest.py` 那层只兜住 pytest 进程；若 `_start_backend` 不给每类
    各自的根，两类后端会退化成继承同一个会话根 ⇒ 又回到「全仓后端共享同一个
    `resources/.staging/`」（`#436` 的根因）。没有这条，**摘掉 `_start_backend` 的兜底不会红**。

    实现上不真起后端：把 `subprocess.Popen` 换成「记下 env 再抛」，只验 env 装配这一层。
    """
    import subprocess as _subprocess
    import shutil as _shutil

    from tests.base import ServiceTestCase

    captured: list[dict] = []

    class _StopBeforeSpawn(Exception):
        """拦在真正拉起后端之前。"""

    def _fake_popen(cmd, cwd=None, env=None, **kwargs):  # noqa: ANN001, ANN202
        captured.append(env)
        raise _StopBeforeSpawn()

    monkeypatch.setattr(_subprocess, "Popen", _fake_popen)

    class _ClassA(ServiceTestCase):
        pass

    class _ClassB(ServiceTestCase):
        pass

    roots: list[str] = []
    try:
        for cls in (_ClassA, _ClassB):
            with pytest.raises(_StopBeforeSpawn):
                cls._start_backend()
            roots.append(captured[-1]["STORAGE_ROOT"])

        assert roots[0] != roots[1], (
            "两个测试类的后端拿到了同一个 STORAGE_ROOT —— `_start_backend` 的兜底被摘掉了？"
            f"（{roots}）"
        )
        session_root = os.environ["STORAGE_ROOT"]
        for root in roots:
            assert root != session_root, f"后端直接继承了 pytest 会话根，没有独立根: {root}"
            assert _is_under(root, tempfile.gettempdir()), f"不是临时根: {root}"
    finally:
        for cls in (_ClassA, _ClassB):
            if getattr(cls, "_owns_storage_root", False) and cls._storage_root:
                _shutil.rmtree(cls._storage_root, ignore_errors=True)
            cls._storage_root = ""
            cls._owns_storage_root = False
