#!/usr/bin/env bash

# TeamAgent Test Runner Script
#
# **与 CI 同口径**（`.github/workflows/test.yml:50`）：
#   PYTHONPATH=src python -m pytest tests/unit tests/lifecycle tests/api tests/integration \
#       -n auto --dist loadscope --timeout=60
#
# 为什么要对齐：以前本脚本缺 `PYTHONPATH=src`、缺 `--timeout`、并且**漏掉 `tests/api`**，
# 于是"本地按脚本跑全量"和"CI 跑全量"既不是同一套测试集合、也不是同一套环境
# （`tests/unit/service/funcToolService/test_p0_fix_guards.py` 的子进程就依赖继承的
#  `PYTHONPATH`，本地不带 ⇒ 红，CI 带 ⇒ 绿）。本地绿与 CI 绿必须能互相替代。
#
# 用法：
#   scripts/run_tests.sh                # 并行跑 unit / lifecycle / api / integration
#   scripts/run_tests.sh --cov          # 加覆盖率
#   scripts/run_tests.sh --serial       # 串行（无 xdist），排查并发问题用
#   scripts/run_tests.sh tests/unit/xxx  # 任意 pytest 透传参数

if [ -z "${PYTHON_BIN:-}" ]; then
  if [ -x ".venv/bin/python" ]; then
    PYTHON_BIN=".venv/bin/python"
  else
    PYTHON_BIN="python3"
  fi
fi

# 与 CI 一致：源码根进 PYTHONPATH（被测试起的子进程也会继承）
export PYTHONPATH="src${PYTHONPATH:+:$PYTHONPATH}"

# Default options (Fast Mode)
OPTS=("-n" "auto" "--dist" "loadscope")
COV_OPTS=()
PASSTHROUGH=()

# Parse arguments
for arg in "$@"; do
  case $arg in
    --cov)
      # Enable coverage for core source and TUI
      COV_OPTS=("--cov=src" "--cov=tui" "--cov-report=term-missing" "--cov-report=xml:test_data/coverage/coverage.xml")
      ;;
    --serial)
      # Run tests serially (no xdist)
      OPTS=()
      ;;
    *)
      PASSTHROUGH+=("$arg")
      ;;
  esac
done

# 与 CI 同样的单测超时；本地缺插件时**跳过并明说**，不静默改变口径
if "$PYTHON_BIN" -c "import pytest_timeout" >/dev/null 2>&1; then
  OPTS+=("--timeout=60")
else
  echo "⚠️  本机未安装 pytest-timeout：本次缺 --timeout=60（其余与 CI 同口径）。"
  echo "    安装：pip install 'pytest-timeout~=2.4.0'（已写入 requirements.txt）"
fi

# 与 CI 相同的默认集合（含 tests/api）
if [ ${#PASSTHROUGH[@]} -eq 0 ]; then
  PASSTHROUGH=("tests/unit" "tests/lifecycle" "tests/api" "tests/integration")
fi

echo "🚀 Running tests with: PYTHONPATH=${PYTHONPATH} ${PYTHON_BIN} -m pytest ${OPTS[*]} ${COV_OPTS[*]} ${PASSTHROUGH[*]}"

# Run pytest
"${PYTHON_BIN}" -m pytest "${OPTS[@]}" "${COV_OPTS[@]}" "${PASSTHROUGH[@]}"
EXIT_CODE=$?

if [ $EXIT_CODE -eq 0 ]; then
  echo "✅ Tests passed!"
else
  echo "❌ Tests failed with exit code $EXIT_CODE"
fi

exit $EXIT_CODE
