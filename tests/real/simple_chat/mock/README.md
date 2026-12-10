# real 测试的 Go mock 二进制：从 CI 产物下载（不本地构建）

`tests/real/` 的 LLM mock 由 Go `llm_mock_server` 驱动，二进制**不在本地/容器内编译**，
而是从 `alexazhou/llm_mock_server` 的 GitHub Actions 产物下载。

## 来源（CI 用法 = 钉住某个 run）

> 本文所有 `<RUN_ID>` / `<SHA256>` 都是**占位符**，不是可直接照抄的常量。
> 下面用 run `47619767488` 举例，但**run id 与 sha256 必须成对**：换了 run 就要同时换这两个
> （sha256 是该 run 那个 artifact 的 sha，见「下载与安装」里 `sha256sum` 的输出或 CI
> `Fetch mock-server artifact` 步骤的日志）。

- 仓库：`alexazhou/llm_mock_server`
- 工作流：`Go CI`（`.github/workflows/go-ci.yml`），`build` job 的对应矩阵项
- 产物名：`mock-server-linux-amd64`（CI runner 是 amd64；静态链接 ELF x86-64，`CGO_ENABLED=0`）
- 示例（本次钉住的 run）：run id `47619767488`（head `b3b80181`，2026-12-06），其 `linux-amd64` 产物
  sha256 `9b0b0eb728e2322067d530d245d0b0e04d177e131f202587f6c4e7dde67e7e4a`（10,157,979 B）；
  同 run 其余三项：`linux-arm64` `bc22f1e44477c491331a43bf14f8c74aa2cab26fa72f683d2c3ae1a20ba0996f`（9,552,727 B）、
  `darwin-arm64` `7e7dcd2615151fec5d8db0fd6fde915a94422992bf220103240d8bc7c59c1cc0`（9,664,914 B）

> **sha256 不能当跨 run 常量**：Go 构建不是逐字节可复现，同一份代码两次 run 的
> `linux-amd64` 会得到不同大小/sha（实测 `7934864d…`/10,102,606B 与 `917abc50…`/10,102,630B）。
> 所以 sha 只对「某个 run 的某个 artifact」成立，校验也要绑 run id。

### 平台选择

矩阵现在出四个产物：`linux/amd64`、`linux/arm64`、`darwin/arm64`、`windows/amd64`。
（`linux/arm64` 自 mock 仓 `7cb89b5` 起加入，`v0.1.0` 的 release 资产里也有。）

| 场景 | 取哪个产物 |
|---|---|
| GitHub Actions（CI，ubuntu runner） | `mock-server-linux-amd64` |
| Apple Silicon 上跑 **linux/arm64** 容器 | `mock-server-linux-arm64`（**原生，别再用 `--platform linux/amd64` 走模拟**） |
| macOS 本机直接跑 | `mock-server-darwin-arm64` |

> 本文示例钉的 run `47619767488` **含** `linux/arm64` 产物（已实测下载并校验），arm64 容器可以原生跑，
> 不需要 `--platform linux/amd64` 走模拟。换 run 时同样要确认新 run 里有 arm64 产物。

## 下载与安装

```bash
gh run download <RUN_ID> -R alexazhou/llm_mock_server \
  -n mock-server-linux-amd64 -D /tmp/mock-artifact
install -m 0755 /tmp/mock-artifact/mock-server-linux-amd64 /usr/local/bin/mock-server
sha256sum /tmp/mock-artifact/mock-server-linux-amd64 /usr/local/bin/mock-server   # 两行必须一致
```

## 跑测试时用到的环境变量

| 变量 | 必填 | 含义 |
|---|---|---|
| `TEAMAGENT_LLM_MOCK_BIN` | 是 | 产物二进制的路径（找不到 `mock-server` 时驱动会给下载指引） |
| `TEAMAGENT_LLM_MOCK_SHA256` | 否 | pin 期望 sha256；设了就必须与产物一致，否则直接报错。**该值属于某一次 run，换 run 必须换 sha**（不要从本文抄字面量） |
| `TEAMAGENT_LLM_MOCK_RUN_ID` | 否 | 报错提示里用的 run id；不设则用代码里 pin 的 `47619767488` |

```bash
TEAMAGENT_LLM_MOCK_BIN=/usr/local/bin/mock-server \
TEAMAGENT_LLM_MOCK_SHA256=<上面 sha256sum 打印的实际值> \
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

拿到新产物后把 `tests/go_mock.py` 里的 `_PINNED_RUN_ID` 和本文件的 run id / sha256（**成对**）一起更新
（或用 `TEAMAGENT_LLM_MOCK_RUN_ID` / `TEAMAGENT_LLM_MOCK_SHA256` 临时覆盖；**换 run 就要换 sha**）。

> CI（`.github/workflows/test.yml`）不依赖本文的字面量：它用 `MOCK_SERVER_RUN_ID` 钉 run，
> 过期时自动回退到该仓 master 最近的成功 run 并打 `::warning`，全不可用则失败并打印修法。
> 改动那份 README 的字面量不会影响 CI 行为。
