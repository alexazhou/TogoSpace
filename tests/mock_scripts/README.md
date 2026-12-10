# `#446` 原型：go mock server 剧本目录

## 这是什么

`tests/mock_scripts/scripts/api.yaml` 是 **api / integration 用例共用的 go 驱动剧本**
（`mock_llm_driver = "go"`、`mock_llm_script_id = "api"`，由 `tests/base.py` 默认给出）。
原先由 `tests/mock_llm_server.py`（进程内 Tornado + `set_mock_response()` 队列）提供的默认应答，
改为由这份声明式 YAML 表达：

| python mock 的行为 | 剧本里的对应表达 |
|---|---|
| 有 Operator 消息 ⇒ `send_chat_msg` + `finish_action` | `outputs[0].when: request.body regex 'sender: (OPERATOR\|操作者)'` |
| 只有初始化消息 ⇒ 只 `finish_action`（不污染房间历史） | `outputs` 的 fallback 项 |
| 房间名从请求文本推断 | **固定 `general`**（go 只能枚举、不能抽子串，见交付说明的缺口 G4） |
| 与请求历史无关的队列/默认应答 | **一条 `default: true` 兜底轮覆盖所有 `output_count`**（含 0 与任意大；诊断里 `matched_by=default`） |

## 已知脆点（原型自述，不掩盖）

1. ~~轮次上限 25~~ **已解决**（2026-12-06）：服务端已支持 `range` / `default`，
   剧本改为**一条 `default: true` 兜底轮**覆盖全部 `output_count`，历史版本「超出 25 轮即
   422 `mock_round_not_found`」不再出现。仍**不支持 YAML anchor**（`scripts must be self-contained`）。
   - 原来的 25 份副本是同一份 round 的字面复制（去重后只有 1 种块），语义完全等价；
   - 需要「前 N 轮专门剧本、之后兜底」时用 `range: 0-(N-1)` + `default: true`（二者不能同写一条）。
2. ~~**房间名固定 `general` / 固定三个房名**~~ **已解决（2026-12-11）**：动态房名改用
   `input.capture` 抓回（正则 `(turn_status_[0-9a-f]{8})`），动态房名分支回**它自己**的房间。
   真实用例跑的诊断里可核对：`vars={"room": "turn_status_230b540a"}`。
   注意变量是**原文替换**进 `arguments` 的字符串：值里含 `"` 会把 JSON 打断，正则须排除引号。
3. **回复判定（A3，2026-12-11）**：所有回复分支都要求 `request.json_body` 的
   `$.messages[-1].content` 命中 `sender: (OPERATOR|操作者)`，即**只看最后一条消息**；
   房间分支也带同一条门（`when` 列表是 AND 语义）。历史上出现过 Operator 消息不再触发回复
   ⇒ 不会自我繁殖，也不需要数字上界。stuck（只发不收尾）场景无法表达，见 RBIRED 清单。
   ~~（A2 曾用 `range: '0-1'` 上界，已废弃）~~
3b. ~~**`general` 可能无界自我繁殖**~~ **已解决（2026-12-11，A2）**：`when: regex 'sender: (OPERATOR|操作者)'`
   会永久命中历史里的 Operator 消息，单一 `default` 轮会让 general 一直回复到 `max_rounds`，把调度占满。
   改为两轮：`range: '0-1'` 按房间回复 + `default: true` 只 `finish_action`（复刻 python「有限预置、耗尽即停」）。
   实测：单跑 mock 请求数 37–39 → 3–9（中位 6），红率 11.5%（9/78）→ **0/40**。

## 剧本维护

不再需要"复制 N 份"。改应答只需改那一条 round 的 `outputs` 块；要分层就用 `range` + `default`。

## 跑法

见仓库根 `#446` 交付说明（容器跑法）；本机跑法只作补充：

```bash
TEAMAGENT_LLM_MOCK_BIN=$(which mock-server) PYTHONPATH=src STORAGE_ROOT=/tmp/iso \
  python3 -m pytest tests/api -q -p no:cacheprovider -n 4 --dist loadscope --timeout=120
```
