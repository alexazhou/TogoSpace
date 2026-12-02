import atexit
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../src"))
sys.path.insert(0, os.path.dirname(__file__))

# 测试进程自身也必须隔离 `STORAGE_ROOT`（#438）。
#
# 为什么必须在**这里**、在 import `appPaths` 之前设：`appPaths` 的 `DATA_DIR` / `LOGS_DIR` /
# `RESOURCES_ROOT` / `WORKSPACE_ROOT` 都是**模块级**从 `STORAGE_ROOT` 派生、import 时一次定型。
# 宿主环境（agent 运行时 / 开发机）的 `STORAGE_ROOT` 指向真实数据目录（`~/.togospace` 是
# `dev_storage_root` 的 symlink，被 `.gitignore` 挡住 ⇒ `git status` 看不见污染）。晚于 import
# 再改 `os.environ` 是**静默无效**，正好会验出「删掉兜底也不红」的假绿。
#
# 为什么只兜 `ServiceTestCase._start_backend` 不够：那只管**后端子进程**。in-process 用例
# （integration 里的 agent 会话）直接在 pytest 进程里起 gtsp，gtsp 的 `--log-path` 派生自
# `appPaths.LOGS_DIR` ⇒ 不在这里隔离就会往真实 `logs/backend/gtsp/` 里灌 `gt-agent-*.log`
# （实测一轮 integration 就 +71 个）。两层都兜住：本处管 pytest 进程，`_start_backend` 管
# 每个测试类的后端子进程（各自的临时根，互不共享）。
_TESTS_STORAGE_ROOT = tempfile.mkdtemp(prefix="teamagent-tests-storage-")
os.environ["STORAGE_ROOT"] = _TESTS_STORAGE_ROOT
atexit.register(shutil.rmtree, _TESTS_STORAGE_ROOT, ignore_errors=True)

# Ensure coverage output directory exists for pytest-cov (.coveragerc data_file/xml output).
os.makedirs(os.path.join(os.path.dirname(__file__), "../test_data/coverage"), exist_ok=True)
