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
| 与请求历史无关的队列/默认应答 | **按 `output_count` 选 round，超出 25 轮即 422 `mock_round_not_found`** |

## 已知脆点（原型自述，不掩盖）

1. **轮次上限 25**：`llm_mock_server` 用「请求历史里已有几轮模型输出」定位 round，且
   **明确不支持 YAML anchor**（`YAML anchor is not supported; scripts must be self-contained`），
   所以同一份应答只能字面复制 N 份；超出即 `422 mock_round_not_found`（不回落、不静默）。
2. **房间名固定 `general`**：动态房名（`turn_status_<uuid>`、`new_room_<ts>`）无法进入响应体。

## 重新生成

```python
ROUNDS = 25
# 把同一个 round 块字面复制 ROUNDS 份，写进 scripts/api.yaml（保持 header 注释不变）
```

## 跑法

见仓库根 `#446` 交付说明（容器跑法）；本机跑法只作补充：

```bash
TEAMAGENT_LLM_MOCK_BIN=$(which mock-server) PYTHONPATH=src STORAGE_ROOT=/tmp/iso \
  python3 -m pytest tests/api -q -p no:cacheprovider -n 4 --dist loadscope --timeout=120
```
