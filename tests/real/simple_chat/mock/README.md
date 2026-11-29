# real 测试的 Go mock 二进制：从 CI 产物下载（不本地构建）

`tests/real/` 的 LLM mock 由 Go `llm_mock_server` 驱动，二进制**不在本地/容器内编译**，
而是从 `alexazhou/llm_mock_server` 的 GitHub Actions 产物下载。

## 来源（本次交付 pin 的产物）

- 仓库：`alexazhou/llm_mock_server`
- 工作流：`Go CI`（`.github/workflows/go-ci.yml`），`build` job 的 `linux/amd64` 矩阵项
- run id：**`46288104703`**（master `feed416`，`ci: Release 仅在 tag 严格匹配 v<整数>.<整数>.<整数> 时创建`）
- 产物名：**`mock-server-linux-amd64`**（静态链接 ELF x86-64，`CGO_ENABLED=0`）
- sha256：`7934864d1c4bf7139b3a55ca64943637ba16e7a445837b3ac94b7d4d91691831`

> 注意：矩阵只出 `linux/amd64`、`darwin/arm64`、`windows/amd64`，**没有 `linux/arm64`**。
> 在 Apple Silicon 上跑容器要用 `--platform linux/amd64`（模拟执行），否则下到的产物跑不了。

## 下载与安装

```bash
gh run download 46288104703 -R alexazhou/llm_mock_server \
  -n mock-server-linux-amd64 -D /tmp/mock-artifact
install -m 0755 /tmp/mock-artifact/mock-server-linux-amd64 /usr/local/bin/mock-server
sha256sum /tmp/mock-artifact/mock-server-linux-amd64 /usr/local/bin/mock-server   # 两行必须一致
```

## 跑测试时用到的环境变量

| 变量 | 必填 | 含义 |
|---|---|---|
| `TEAMAGENT_LLM_MOCK_BIN` | 是 | 产物二进制的路径（找不到 `mock-server` 时驱动会给下载指引） |
| `TEAMAGENT_LLM_MOCK_SHA256` | 否 | pin 期望 sha256；设了就必须与产物一致，否则直接报错 |
| `TEAMAGENT_LLM_MOCK_RUN_ID` | 否 | 报错提示里用的 run id；不设则用代码里 pin 的 `46288104703` |

```bash
TEAMAGENT_LLM_MOCK_BIN=/usr/local/bin/mock-server \
TEAMAGENT_LLM_MOCK_SHA256=7934864d1c4bf7139b3a55ca64943637ba16e7a445837b3ac94b7d4d91691831 \
PYTHONPATH=src python -m pytest tests/real -q -s -p no:cacheprovider
```

启动时驱动会打印并在代码里**断言**三件事（任一不符即报错）：
1. 二进制的 sha256（与 `TEAMAGENT_LLM_MOCK_SHA256` 比对，若设置）；
2. 目标端口的 LISTEN owner pid == 本次拉起的子进程 pid；
3. `/proc/<pid>/exe` 的 sha256 == 二进制的 sha256（防「容器里有旧二进制、跑的其实是它」）。

## 产物 14 天后过期怎么办

Actions artifact 保留期 **14 天**（`upload-artifact` 的 `retention-days: 14`），过期后
`gh run download` 会 404。重新定位最新成功 run：

```bash
gh run list -R alexazhou/llm_mock_server --branch master --limit 5 \
  --json databaseId,headSha,conclusion,createdAt
# 或人眼版： gh run list -R alexazhou/llm_mock_server --branch master --limit 5
gh run view <run_id> -R alexazhou/llm_mock_server    # 确认结论 success 且含 mock-server-linux-amd64
gh run download <run_id> -R alexazhou/llm_mock_server -n mock-server-linux-amd64 -D /tmp/mock-artifact
```

拿到新产物后把 `tests/go_mock.py` 里的 `_PINNED_RUN_ID` 和本文件的 run id / sha256 一起更新
（或用 `TEAMAGENT_LLM_MOCK_RUN_ID` / `TEAMAGENT_LLM_MOCK_SHA256` 临时覆盖）。
