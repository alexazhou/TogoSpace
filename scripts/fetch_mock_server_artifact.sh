#!/usr/bin/env bash
# 下载 real 测试用的 Go mock 二进制（alexazhou/llm_mock_server 的 CI 产物）。
#
# 为什么需要这个脚本：`tests/real` 由 Go `llm_mock_server` 驱动，按 Operator 口径
# 「不本地构建、只用 CI 产物」；而 `GITHUB_TOKEN` 不能跨仓下载 artifact，所以 CI 里
# 必须用带跨仓读权限的 `secrets.GH_PAT`。
#
# 产物保留期只有 14 天（upload-artifact retention-days: 14）：
#   - 优先用钉住的 MOCK_SERVER_RUN_ID；
#   - 钉住的 run 的产物已过期/不存在时，**回退到该仓 master 上最近几次成功 run**，
#     并打 `::warning`（不静默）；
#   - 全都不可用则失败，并打印可执行的修法。
#
# 环境变量：
#   GH_TOKEN                必填，跨仓读权限的 token（CI: ${{ secrets.GH_PAT }}）
#   MOCK_SERVER_REPO        默认 alexazhou/llm_mock_server
#   MOCK_SERVER_ARTIFACT    默认 mock-server-linux-amd64
#   MOCK_SERVER_RUN_ID      钉住的 run id（可空：空则直接用 master 最近成功 run）
#   MOCK_SERVER_DEST        默认 $HOME/.local/bin/mock-server
#   MOCK_SERVER_FALLBACK_RUNS  回退时最多看几次最近成功 run，默认 3
#   GITHUB_ENV              由 Actions 提供；存在时把 TEAMAGENT_LLM_MOCK_BIN 写进去

set -euo pipefail

REPO="${MOCK_SERVER_REPO:-alexazhou/llm_mock_server}"
ARTIFACT="${MOCK_SERVER_ARTIFACT:-mock-server-linux-amd64}"
PINNED="${MOCK_SERVER_RUN_ID:-}"
DEST="${MOCK_SERVER_DEST:-$HOME/.local/bin/mock-server}"
FALLBACK_RUNS="${MOCK_SERVER_FALLBACK_RUNS:-3}"

if [[ -z "${GH_TOKEN:-}" ]]; then
  echo "::error title=mock-server artifact::缺少 GH_TOKEN（跨仓下载产物要用带跨仓读权限的 token，CI 里应为 secrets.GH_PAT）"
  exit 1
fi

artifact_state() {  # run_id -> ok | missing | expired | unknown
  local run_id="$1" state
  if ! state=$(gh api "repos/${REPO}/actions/runs/${run_id}/artifacts" --jq \
    "[.artifacts[] | select(.name == \"${ARTIFACT}\")] | if length == 0 then \"missing\" elif (.[0].expired | tostring) == \"true\" then \"expired\" else \"ok\" end" 2>/dev/null); then
    echo "unknown"
    return 0
  fi
  echo "${state}"
}

pick_run() {  # stdout: 选中的 run id
  local -a candidates=()
  if [[ -n "${PINNED}" ]]; then
    candidates+=("${PINNED}")
  fi
  local recent
  # 只认纯数字 run id：仓没有该 workflow 时 gh api 会把 JSON 错误体打到 stdout
  recent=$(gh api "repos/${REPO}/actions/workflows/go-ci.yml/runs?branch=master&status=success&per_page=${FALLBACK_RUNS}" \
    --jq '.workflow_runs[].id' 2>/dev/null | grep -E '^[0-9]+$' || true)
  local rid
  for rid in ${recent}; do
    candidates+=("${rid}")
  done
  if [[ ${#candidates[@]} -eq 0 ]]; then
    return 1
  fi
  local seen=" "
  for rid in "${candidates[@]}"; do
    case "${seen}" in *" ${rid} "*) continue ;; esac
    seen="${seen}${rid} "
    local state
    state=$(artifact_state "${rid}")
    echo "  candidate run ${rid}: ${state}" >&2
    if [[ "${state}" == "ok" ]]; then
      if [[ -n "${PINNED}" && "${rid}" != "${PINNED}" ]]; then
        echo "::warning title=mock-server artifact::钉住的 run ${PINNED} 的产物不可用，已回退到 run ${rid}（请更新 .github/workflows/test.yml 的 MOCK_SERVER_RUN_ID）" >&2
      fi
      echo "${rid}"
      return 0
    fi
  done
  return 1
}

if ! RUN_ID=$(pick_run); then
  echo "::error title=mock-server artifact::没有可用的 ${ARTIFACT} 产物（钉住 run='${PINNED}'，且 ${REPO} master 最近 ${FALLBACK_RUNS} 次成功 run 也没有可用产物）"
  echo "修法（任选）：" >&2
  echo "  1) 重跑 mock 仓 CI 产出新产物： gh workflow run go-ci.yml -R ${REPO} --ref master" >&2
  echo "  2) 把 .github/workflows/test.yml 的 MOCK_SERVER_RUN_ID 改成一个有未过期产物、且结论 success 的 run id：" >&2
  echo "     gh run list -R ${REPO} --branch master --limit 5" >&2
  exit 1
fi

tmp_dir=$(mktemp -d)
trap 'rm -rf "${tmp_dir}"' EXIT
echo "下载 ${REPO} 的 ${ARTIFACT}（run ${RUN_ID}）"
gh run download "${RUN_ID}" -R "${REPO}" -n "${ARTIFACT}" -D "${tmp_dir}"

src="${tmp_dir}/${ARTIFACT}"
if [[ ! -f "${src}" ]]; then
  echo "::error title=mock-server artifact::下载后找不到 ${ARTIFACT}（目录内容：$(ls -1 "${tmp_dir}" | tr '\n' ' ')）"
  exit 1
fi

mkdir -p "$(dirname "${DEST}")"
install -m 0755 "${src}" "${DEST}"

size=$(wc -c < "${DEST}" | tr -d ' ')
sha=$(sha256sum "${DEST}" | awk '{print $1}')
echo "mock-server 产物: repo=${REPO} run=${RUN_ID} artifact=${ARTIFACT} size=${size}B sha256=${sha} dest=${DEST}"

# 冒烟：二进制能跑起来（不碰端口、不碰剧本）。架构不匹配/文件损坏会在这里暴露。
if ! "${DEST}" help > /dev/null; then
  echo "::error title=mock-server artifact::下载的 ${ARTIFACT} 无法执行（架构不匹配或文件损坏）"
  exit 1
fi

if [[ -n "${GITHUB_ENV:-}" ]]; then
  {
    echo "TEAMAGENT_LLM_MOCK_BIN=${DEST}"
    echo "TEAMAGENT_LLM_MOCK_RUN_ID=${RUN_ID}"
  } >> "${GITHUB_ENV}"
fi
echo "已导出 TEAMAGENT_LLM_MOCK_BIN=${DEST} TEAMAGENT_LLM_MOCK_RUN_ID=${RUN_ID}"
