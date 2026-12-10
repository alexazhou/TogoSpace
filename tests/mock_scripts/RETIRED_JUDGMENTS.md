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

---

## 更新（2026-12-11）：换二进制到 CI 产物 run `47619767488` + 三步读数

### 1) 产物

- run `47619767488`（head `b3b80181`，2026-12-06，conclusion `success`），四平台产物齐全、未过期；
- 容器内实际用的是 `mock-server-linux-arm64`：sha256 `bc22f1e44477c491331a43bf14f8c74aa2cab26fa72f683d2c3ae1a20ba0996f`，9,552,727 B；
- `tests/go_mock.py`（`_PINNED_RUN_ID`）、`.github/workflows/test.yml`（`MOCK_SERVER_RUN_ID`）、
  `tests/real/simple_chat/mock/README.md` 的 run id 同步改到 `47619767488`。
  换的理由不是"最新"，是旧 pin `46288104703` **早于 mock 仓的 linux/arm64 矩阵项**，arm64 容器只能走 QEMU 模拟。

### 2) 新能力实测（不是"改了字符串"，是实跑）

同一份最小剧本（`range: 0` + `default: true` + `input.capture`）在宿主 `darwin-arm64` 与容器 `linux-arm64`
两个产物上各跑一遍，读数一致：

| 请求 | 载荷 | 结果 |
|---|---|---|
| 1 | body 含 `"roomName": "turn_status_ab12cd34"`、`"sessionId": "s-7f3a"` | `arguments={"room_name":"turn_status_ab12cd34","session_id":"s-7f3a"}`；诊断 `matched_by=range`、`vars={"room":…,"room_pair":…,"session":…}` |
| 2 | 5 个 assistant 输出（`output_count=5`） | 命中 `default: true` 兜底轮，`matched_by=default` |
| 3 | 无房名/会话字段 | 用**使用处**的 default：`{"room_name":"general","session_id":"unknown"}` |

- `validate`：合法剧本 `ok: 1 scripts`；`vars` 数量与捕获组不符（1 组配 2 个名字）→
  `regex "roomName: (\S+)" has 1 capture groups but vars lists 2 names`，退出码 1 ⇒ 加载期校验真的在跑。
- **必须知道的边界**：变量是**原文替换**进 `arguments` 的 JSON 字符串，值里含 `"` 会把 JSON 打断
  （实测用 `(\S+)` 抓到 `s-7f3a"}]}` 时，返回的 `arguments` 不是合法 JSON）。
  抓引号内的值要用排除引号的正则（如 `"([^"]+)"`）。
- ⇒ **第 5 条（动态房名）不再是"无替代"**：`input.capture` + `{var: …}` 能把任意房名抓回来回填 `room_name`。
  本原型 `api.yaml` 尚未改用（属下一步，不在本轮三步内）。

### 3) 稳定性（同容器、同命令、串行 `-p no:cacheprovider`）

容器 `ta446b`（镜像 `ta446base:py311`，`uname -m`=aarch64，pytest 9.0.3），worktree 挂载到 `/work`，
每跑新建 `STORAGE_ROOT`。命令对象都是 `tests/api/test_ws_controller/test.py`（5 用例）。

| 组合 | 驱动/文件 | 10 跑读数 |
|---|---|---|
| 基线 | **原文件**（`git show 44d5e5fb:…`）+ **python 驱动** | **10/10 绿**（8.31–9.18s） |
| 本分支 | 同文件 + **go 驱动** | **8/10**（红 2 次，均为 `test_ws_room_status_contains_current_turn_agent_id`，`TimeoutError`，16.6s） |
| 本分支 | 同文件 + go 驱动，**只跑**那条红用例 | **10/10 绿** |

- 紧接着复跑整文件 6 次 → **6/6 绿**：红不是每次都出现。当前样本 **16 跑 2 红**，量不足以定率，
  但足以定性：**红出现在"整文件按序跑"，单跑不红** ⇒ 类内序列/时序依赖，
  不是该用例本身不稳（对应第 4 条"按房间预置 4 条 finish"被移除后，前序用例烘热状态不再被预置量钉住）。
- **补样本（同日再跑 12 次整文件）**：11 绿 / 1 红（时间与红的用例同上：`test_ws_room_status...`，
  15.97s）。累计 **28 跑 3 红 ≈ 10.7%**。
- 红轮的 mock 侧证据（`/tmp/runs/run12.log`，38 次请求）：
  - `mock_round_not_found` = **0**，HTTP 4xx/5xx = **0**，38 次全部 `matched_by=default`；
  - 最后一次请求 `result=client_cancel / end_reason=client_disconnect`（用例 8s 窗口到点、关 WS 所致，不是 mock 主动断）；
  - 红点是被测断言等的那个 8s 窗口：`async_timeout.timeout(8)` 到期抛 `TimeoutError`（b2「`agent_read_index >= POST seq` 的 status 帧」没等到）。
  ⇒ 红是**产品侧时序**（窗口内没产出合格 status 帧），不是 mock 报错。
- 基线口径说明：基线是**原文件 + python 驱动**（原文件取自 `44d5e5fb`，用一个 pytest 小插件把
  类属性 `mock_llm_driver` 强制回 `python`），不是"本分支文件 + python 驱动"——后者已删掉预置调用，不是同一对象。

## 更新（2026-12-11 第二轮）：样本做厚、换序实验、A1 改用 capture

### 1) B 步：样本做厚（默认序，整文件串行，同容器同命令）

| 组合 | 样本 | 红 |
|---|---|---|
| 基线：`44d5e5fb` 原文件 + python 驱动 | **35 跑** | **0** |
| 本分支 + go（原剧本 A0） | **78 跑** | **9**（≈11.5%） |

红的用例恒为 `test_ws_room_status_contains_current_turn_agent_id`（该文件第 3 个用例），形态恒为 8s 窗口 `TimeoutError`。

### 2) 换序实验：「序列依赖」假设成立

把上面那条用例移到文件最前（20 跑）：

- **15 绿 / 5 红**，5 次红**全部**是当时位于第 3 位的 `test_ws_agent_status_contains_real_team_id`；
- 原"必红"的用例挪到第 1 位后 **0/20 红**。

⇒ 红**跟着序位走，不跟用例走**。A0 的 78 跑里 9 次红也全部落在第 3 位，与换序结果一致。

### 3) 红轮证据（WS 全帧 + mock 日志，`/tmp/b2/go`、`/tmp/b3/order`）

- **A0 默认序红轮**：8.2s 窗口内 341–365 帧，`general`（room 1）**自我繁殖**——`sender=1` 每 ~0.23s
  插一条 `Mock LLM 在 general 的回复`，seq 从 4 涨到 36 不停；被测房间 **0 条** `room_status`；
  mock 侧 37–39 次请求全部 `matched_by=default`、**0 个 4xx、0 个 `round_not_found`**。
- **换序红轮（第 3 位是 agent_status）**：窗口内只有 1 帧（自己的 POST），`agent_activity=0`，
  整跑 mock 只有 4–6 次请求 ⇒ 那一轮 agent 根本没被调度。
- **根因（可指认）**：剧本 `when: regex 'sender: (OPERATOR|操作者)'` 会**永久命中历史里的 Operator 消息**，
  于是 general 的回复一轮接一轮（直到 `max_rounds`），调度被占满时其它房间排不上；
  python mock 是"有限条预置、耗尽即停"，故无此现象。
  ⇒ 红的性质是**剧本语义 + 驱动表达力**，不是产品侧报错（更正第一轮"产品侧时序"的说法）。

### 4) A1：动态房名改用 `input.capture`（按 PM 口径，只改这一个变量）

- 兜底轮加 `input.capture`：`regex: '(turn_status_[0-9a-f]{8})'` → `name: room`；
  动态房名分支从"只结束不发送"改为 `send_chat_msg(room_name: {var: room, default: general})` + `finish_action`。
- 真实用例实跑核对：诊断里 `vars={"room": "turn_status_230b540a"}`（正是该用例的房名）⇒ capture 抓对人。
- 同口径 **25 跑 → 23 绿 / 2 红**（A0 为 22/25）。两次红仍在第 3 位、形态与 A0 相同
  （general 34–36 条自我繁殖、本房间 0 条 `room_status`）。
- ⇒ **A1 对该红无可辨识改善**（2/25 vs 3/25 属噪音），与根因一致：抢占调度的是 general 的无界循环，
  不是"动态房名回不了家"。A1 保留（能力确有进步、红率未变差）。

### 5) 待办（未做，等 PM 拍）

**A2 候选**：用 `range` 给回复设上界（`range: '0-1'` 回复 + `default: true` 只 `finish_action`），
复刻 python"有限预置"语义，再同口径 25 跑。这是唯一与已定位根因直接对应的改法。

### 6) 踩坑记录

host 改完剧本文件后，容器内 bind mount 可能看到**旧内容**：第一次 `validate` 报了假的
`expected must not be null`，用 md5 复核两份文件一致后重跑即通过。⇒ **每次跑前先核 md5**。

## 更新（2026-12-11 第三轮）：A2 —— 给回复设上界（**改前先写预测**）

### 0) 预测（2026-12-11 03:33 写下，测前不改）

改法：把唯一 `default: true` 轮拆成两轮——
`range: '0-1'`（保留全部 5 个 when 分支 + capture，output_count=0/1 时按房间回复）
+ `default: true`（只有一条 `finish_action`，不再回复）。

预测（每条都可被读数打掉）：

1. general 的回复轮数从「无界（到 `max_rounds=50`）」降到「每个房间最多 2 轮」；
2. 第 3 位用例在 8s 窗口内不再被 general 占满 ⇒ 红率从 11.5%（9/78）显著下降；
   **40 跑期望 0–2 红**。（PM 口径：25 跑 0 红不算数；30 跑 0 红勉强；40 跑 0 红才算显著下降。）
3. 若仍红，两种形态可辨，不许混着说：
   a. 红轮窗口内 general 仍有 30+ 条 `message` ⇒ **上界没生效**（表达力不足），按缺口报；
   b. 红轮窗口内 general 已经安静、但被测房间仍无帧 ⇒ **红另有原因**（新事实），不硬套 A2。
4. 附带可观察量：整跑耗时下降（循环提前终止），单跑 mock 请求数从 37–39 降到 ~10 以内。

**打掉假设的条件**：40 跑红率仍 ≥10%（≥4 红）⇒ A2 未解决，红另有来源。

### 1) A2 结果：40 跑 **40 绿 / 0 红**（预测命中）

容器 `ta446b`、同命令、同口径（整文件串行 `-p no:cacheprovider`）：

| 组合 | 样本 | 红 | 单跑耗时 |
|---|---|---|---|
| 基线（`44d5e5fb` 原文件 + python） | 35 跑 | 0 | 8.3–9.2s |
| A0（单一 default 轮，无上界） | 78 跑 | **9**（11.5%） | 绿 7.9–9.4s / 红 16s |
| A1（capture 回自己房间） | 25 跑 | 2（8%） | 8.2–9.2s |
| **A2（`range: '0-1'` 上界 + `default` 只 finish）** | **40 跑** | **0** | 7.78–9.22s（中位 8.35s） |

- **上界确实生效**（预测第 1、4 条命中）：单跑 mock 请求数从 37–39 降到 **3–9（中位 6）**；
  40 跑累计 `matched_by` = `range` 154 / `default` 92；无 4xx、无 `round_not_found`。
- **红率**：A0 9/78 = 11.5% → A2 0/40。按 p=0.115 算，40 跑全绿概率 ≈ 0.75%（`0.885^40 ≈ 0.0075`），
  ⇒「红率显著下降」站得住（PM 口径：40 跑 0 红才算数）。
- 预测第 3 条的两种"仍红形态"都未出现（没有红轮可查）；`client_cancel` 累计 31 次，均为用例结束关 WS 时
  在途请求被客户端取消，不是红。

### 2) A2 之后，判据 1–3 的结论（不因 A2 而改变）

| # | 判据 | A2 之后 |
|---|---|---|
| 1 | 本房间消费了**自己**的预置（`source=room`） | **仍无替代**：A2 只给"每房间最多 2 轮回复"的**数量上界**，不产生「哪条预置被哪个请求消费」的记录，无法证"预置没被别的房间吃掉" |
| 2 | 本房间请求**没走全局队列**（串味反向断言） | **仍无替代**：go 没有全局/房间队列的概念，语义无处落 |
| 3 | `clear_mock_room()` + 队列反注册断言 | **仍无替代**：没有"房间注册表"，概念随组件退役 |
| 4 | `set_mock_response()` 预置 4 条 finish 的**数量绑定** | **部分等价性提升**：A2 让回复变成有限上界（每房间 2 轮后只 `finish`），与 python「有限预置」同类；但**数量不同（2 vs 4）、且不能按用例定制**（没有 per-test 预置） |

## 更新（2026-12-11 第四轮）：A3 —— 只看"最后一条消息是不是 Operator"，去掉数字上界

### 0) 预测（改前写下，2026-12-11 04:0x）

改法：`has_operator_message` 判据从 `request.body`（全量历史）换成
`request.json_body` + `path: '$.messages[-1].content'`；**并且四个房间分支全部加上同一条门**
（`when` 列表是 AND，已用独立探针证实：一真一假 → 落 fallback；两真 → 命中）。
理由：房间分支原先只按"请求体里出现该房名"命中，agent 自己的回复会让它再命中一次 ⇒ 也会自我繁殖。

预测：
1. general / alice_private / public_group / 动态房名 都变成「一条 Operator 消息 ↔ 一条回复」，不再自我繁殖；
2. 去掉 `range` 上界后，复用房间不会再出现"第 3 轮起永远不回复" ⇒ `test_room_convergence_504` 转绿；
3. ws 文件红率显著下降（预测 40 跑 0 红）；
4. `TestRoomWaitIdle` 里「拿到 idle 后仍产消息」那条应转绿（它本就是"永远有新回复"造成的）；
   剩下两条依赖 `set_mock_response` 的 stuck 用例仍红（python 专属端点）。

### 1) 探针（改前，独立目录 /tmp/ri、/tmp/and）

- `request.json_body` + `path: '$.messages[-1].content'`：最后一条是 Operator → 命中；Operator 在历史、
  最后一条是 assistant → 落 fallback；新的 Operator 进来 → 又命中。
- `request.round_input` 上写 `op: regex` **不生效**（不是字符串），只能走 `json_body` 的 path。
- `when` 列表语义 = **AND**（两条一真一假 → fallback；两真 → 命中）。

### 2) A3 实跑（容器 ta446b，go 驱动）

- `tests/api/test_ws_controller/test.py`：**5 passed**（8.99s）
- `tests/api/test_room_convergence_504/test.py`：**4 passed**（8.60s，A2 时是 1 failed / 3 passed）
- `tests/api/test_room_controller/test.py`：**2 failed / 17 passed**（48.98s；A2 时 3 failed / 16 passed）
  剩的 2 条：`test_wait_idle_does_not_return_idle_with_unfinished_job`、`test_stuck_room_reports_timeout_honestly`，
  都栽在 `urllib.error.HTTPError: 404` —— 即 `set_mock_response()` / `clear_mock_room()` 打的
  python mock 专属端点（`/set_response`、`/room_queues`），Go server 没有。

### 3) stuck 场景为什么表达不了（结论：记判据退役）

要表达的语义是「agent 握着 turn 不结束，且测试结束后能解除」。python mock 靠的是
**per-room 可变队列**（预置 20 条 send-only + `clear_mock_room` 丢弃残留）。声明式剧本没有 per-room 可变状态：

- **不加上界**：剧本只能靠"最后一条消息含卡住标记"自持循环（agent 自己的回复也带标记）⇒ 循环永不结束；
  想解除就得再投一条释放消息，但房间卡在同一个 turn 里，释放消息排不进来 ⇒ **死锁**，后续用例全被污染。
- **加 `range` 上界**：上界按 `output_count` 计，而 `output_count` 是该房间**累计**模型输出数 ⇒
  同一类里第二次使用卡住态时，房间早已越过上界，卡不住（A2 的 `room_convergence_504` 红就是同一机制的实证）。
- 中间没有第三种表达：剧本没有 per-room 计数器/开关，也没有"丢弃排队响应"的动作。

⇒ 这两条判据（"卡住时如实超时"、"有未完成 job 时不得返回 idle"）**随 python mock 的队列一起退役**，
交付说明里按「判据退役」显式记账（失去的保护：无法再用可控手段制造"在飞回合"来验证 wait_idle 不虚报 idle）。

### 4) A3 定稿读数（容器 ta446b，同口径）

**13 个文件逐个单跑（每个文件独立 STORAGE_ROOT，跑前清孤儿进程）**

| # | 文件 | 读数 |
|---|---|---|
| 1 | `test_agent_controller/test_avatar_ref.py` | 11 passed (7.05s) |
| 2 | `test_agent_controller/test.py` | 16 passed (14.91s) |
| 3 | `test_config_api.py` | 5 passed (7.52s) |
| 4 | `test_config_controller/test.py` | 1 passed (4.53s) |
| 5 | `test_dept_controller/test.py` | 2 passed (5.04s) |
| 6 | `test_role_template_controller/test.py` | 4 passed (4.60s) |
| 7 | `test_room_controller/test_pin.py` | 7 passed (5.90s) |
| 8 | `test_room_controller/test.py` | **2 failed / 17 passed** (50.16s) —— 仅剩 stuck 两条（404，见 §3） |
| 9 | `test_room_convergence_504/test.py` | 4 passed (8.68s) |
| 10 | `test_task_controller/test.py` | 8 passed (5.33s) |
| 11 | `test_team_controller/test.py` | 10 passed (5.76s) |
| 12 | `test_ws_controller/test.py` | 5 passed (8.47s) |
| 13 | `tests/real/simple_chat/test_simple_chat.py` | 1 passed (3.21s) |

合计 **91 passed / 2 failed**（19 个 `requires_mock_llm` 类全部有单文件读数；2 红即待退役的 stuck 两条）。

**稳定性 40 跑（`tests/api/test_ws_controller/test.py`，整文件串行）**：**40/40 绿**。

- mock 请求数 min/median/max = **3 / 7 / 9**（A0 是 37–39）；`matched_by` 全部 `default`（单一兜底轮，无 range 上界）；
- 耗时 min/median/max = 7.91 / 8.62 / 13.68s（13.68s 是唯一一次慢轮，仍绿）；
- `client_cancel` 32 次，均为用例结束关 WS 时在途请求被客户端取消，不是红。
- 与 A2 的 40/40 的差别：A2 靠 `range: '0-1'` 限流（代价：复用房间第 3 轮起不回复，`room_convergence_504` 红），
  A3 是语义修正（只看最后一条消息），同口径 40 跑仍 0 红，且收敛文件转绿。
