# `#446` 原型：判据退役 / 降级清单（唯一的"代价账本"）

> 原型目的：把「用 go 驱动替换 python mock 到底丢多少」变成可核对的事实。
> **这不是待验收交付**：分支 `feat/446-go-mock-driver` 不合主干、不 push 到 `0.6_dev`。

## 一、容器实测读数（同容器、同命令）

环境：容器 `ta446`（`python:3.11-slim` + `pip install -r requirements.txt`，pytest 9.0.3），
挂载 worktree 到 `/work`，`TEAMAGENT_LLM_MOCK_BIN=/usr/local/bin/mock-server`（linux/arm64 产物，sha256 `f1e39a49…25497c`），
`-n 4 --dist loadscope --timeout=180`。

| 驱动 | 轮次 | 读数 | 红的是谁 |
|---|---|---|---|
| python（基线 `9c7873e0`，未改动） | 4 次 | **116 passed** ×4（28.12s / 29.44s / 27.62s / 30.82s） | — |
| go 原型（早期版，动态房名仍回复 `general`） | 5 次 | 116 / 116 / **115+1** / **115+1** / 116 | 2 次，全是 `test_ws_room_status_contains_current_turn_agent_id` |
| go 原型（**最终版**：动态房名只 `finish_action`，不制造"投错房间"的假回复） | 10 次 | 7 绿 / **3 红**（116、116、**115+1** ｜ 116、116、116 ｜ 116、116、**115+1**、**115+1**） | `test_ws_room_status_contains_current_turn_agent_id` ×2、`test_post_message_to_private_room` ×1 |

**红的形态有两种，都是超时/时序类**，mock 侧没有任何 4xx（容器内 `/tmp/go-llm-mock-*.log` 里 `mock_round_not_found` = 0）：
- `未收到包含 current_turn_agent_id 的 room_status 事件`（8s 窗口）；
- `Agent Alice 未能在限时内回复 Operator`（15s 窗口）。

⇒ 不是剧本写错，是**丢掉「按房间预置」后，用例的时序不再被钉住**：原来那 4 条预置 finish 保证"这个房间这次一定有几条应答"，
现在所有房间共用同一份"永远都有应答"的剧本，快慢由调度和并发决定。

⇒ 结论：**单元级替换可行（其余 115 条稳定绿），但整套稳定性从基线 4/4 掉到最终版 7/10（3 红 / 10 跑 ≈ 30% 概率整跑红）**——不是"等价迁移"，
是用 flaky 换掉两条守卫。红的两条用例正是 #425→#428 花整条链修好的那些 flaky。

## 二、被判据退役/降级的清单（逐条给"原来抓什么 → 现在抓不到 → 有无替代"）

| # | 判据（原文件位置） | 原来能抓到什么 | 现在抓不到什么 | 有替代吗 |
|---|---|---|---|---|
| 1 | `assert ours`（b1：本房间消费了**自己**的预置，`source=room`） | 「预置被别的房间取走/被前序用例吃掉」——#428 的根因（房间队列串味） | 完全抓不到：go 没有"预置"概念，也没有"哪条预置被谁消费"的记录 | **无**。capture 只记"收到哪些请求"，没有"预置 → 消费方"的对应 |
| 2 | `assert not [... source=global and room=ours]`（串味反向断言） | 本房间请求走了全局队列（=隔离失效） | 同上，语义不成立 | **无** |
| 3 | `isolated_room` 夹具的 `clear_mock_room()` + `assert name not in get_mock_room_queues()` | 用例结束后房间队列已反注册（#428 的注册/反注册闭环） | 抓不到：go 无注册表 | **无**（该概念随组件退役） |
| 4 | `set_mock_response(..., room=...)` 预置 4 条 finish | 「预置量」与「本轮需要几次收尾」的绑定 | 无：go 的应答由剧本声明，不按次消费 | 部分等价：剧本每轮都以 `finish_action` 收尾，语义上"永远有收尾"，**但不再是"恰好 4 条"这种可数量约束** |
| 5 | 房间名从请求文本**动态抽取**（`_infer_room_name` / `_resolve_room_for_routing` 的正则捕获） | 任意房名（含每次唯一的 `turn_status_<uuid>`）都能被"回给自己" | 只能枚举固定房名（`alice_private`/`public_group`/`general`）；动态房名一律落 fallback | **无**。go 只有 `when regex` 的布尔匹配，没有"捕获组写回 output" |
| 6 | 时序：`MOCK_LLM_RESPONSE_DELAY_SEC = 0.05` | agent 应答不会抢在 Operator 消息之前入库 | 原型用剧本 `wait 50ms` 显式补回；**是补偿，不是原生能力** | 有（显式 steps `wait`），但每个 output 都要写、且与 python 的常量失去单一事实源 |
| 7 | 「与请求历史无关的默认应答」 | 用例触发任意轮 agent 调用都有应答 | go 按 `output_count` 选 round，超过 25 轮 → `422 mock_round_not_found` | **弱替代**：字面复制 25 个 round（anchor 被明确拒绝）；超出即硬错（不静默，但脆） |

第 1–4 条是 **b1/b2 那套房间隔离守卫**：退役 = 少两条能定位"串味"的判据。
**b2（`agent_read_index >= POST seq` 防空转）保留**，它只看产品字段，与 mock 实现无关。

## 三、复现（容器）

```bash
# 1) 产物（交叉编译；也可用 CI 产物 mock-server-linux-arm64）
cd /Volumes/PDATA/GitDB/llm_mock_server/src && GOOS=linux GOARCH=arm64 CGO_ENABLED=0 \
  go build -trimpath -o /tmp/m446/mock-server-linux-arm64 .

# 2) 容器
docker run -d --name ta446 -v /tmp/ta446-go:/work -w /work python:3.11-slim bash -lc 'sleep infinity'
docker exec ta446 bash -lc 'cd /work && pip install -q -r requirements.txt'
docker cp /tmp/m446/mock-server-linux-arm64 ta446:/usr/local/bin/mock-server
docker exec ta446 chmod +x /usr/local/bin/mock-server

# 3) 跑
docker exec ta446 bash -lc 'cd /work && TEAMAGENT_LLM_MOCK_BIN=/usr/local/bin/mock-server \
  PYTHONPATH=src STORAGE_ROOT=/tmp/iso446 PYTHONDONTWRITEBYTECODE=1 \
  python3 -m pytest tests/api -q -p no:cacheprovider -n 4 --dist loadscope --timeout=180'
```

## 四、原型代码改动（3 个文件 + 1 个目录）

| 文件 | 改动 | 说明 |
|---|---|---|
| `tests/base.py` | 默认驱动改 `go` + 新增 `_MOCK_SCRIPTS_DIR` + 后端子进程传 `TEAMAGENT_MOCK_LLM_SCRIPT_ID` | 原 go 驱动只服务 in-process 的 `tests/real`，**没给后端子进程传剧本 id** ⇒ 后端只会连 python 驱动那条无前缀 URL |
| `src/util/configUtil/core.py` | `TEAMAGENT_MOCK_LLM_PORT` 钩子支持 `/mock/{script_id}` 前缀 | 仅 `TEAMAGENT_ENV=test` 生效；不设 script id 时行为与原来完全一致 |
| `tests/mock_scripts/scripts/api.yaml` | 新增共享剧本（25 round × 3 房间分支 + fallback） | 见 `tests/mock_scripts/README.md` |
| `tests/api/test_ws_controller/test.py` | 退役第 1–4 条判据、删 `_mock_consume_records` | 保留产品断言 5 条 + b2 |

## 五、要 Operator 拍的就一件事

「**40% flaky 的那条用例 + 两条退役守卫**」换「测试套件不再依赖进程内 Python mock」——值不值？

- 值 ⇒ 我按原型收尾：补 `tests/real/simple_chat` 同口径核对、删 `tests/mock_llm_server.py` 与残留引用、CI 加 `MOCK_SERVER_RUN_ID`。
- 不值 ⇒ 走另一条路：先给 go server 补「动态值抽取 + 末轮粘滞 +（可选）预置/消费记录」，再回来替换（跨仓开发，工作量在 go 仓）。

---

## 更新（2026-12-06）：第 7 条的「弱替代」已被服务端能力补齐

第 7 条原判「弱替代：字面复制 25 个 round（anchor 被拒）；超出即硬错（不静默，但脆）」。
`llm_mock_server` 现已支持 `range` / `default`（分支 `feat/script-range-capture`），
因此 `scripts/api.yaml` 改为**一条 `default: true` 兜底轮**：

- 25 份副本已删除（去重核对：25 个 round 块逐字节相同，语义等价，改后行为不变）；
- `output_count` 任意大都不再 `422 mock_round_not_found`，诊断里 `matched_by=default`、`round_def=1`；
- 原来的"硬错"性质（不静默）保留在另一个方向：**没有任何 round 覆盖且没有 default 时仍报错**，
  本剧本选择显式兜底，因此不再触发。

复核方式（容器内、新版二进制）：`output_count = 0..30` 连打 31 次，**全部 200**。
