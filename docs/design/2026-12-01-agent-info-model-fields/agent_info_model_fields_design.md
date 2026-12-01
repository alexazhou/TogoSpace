# `get_agent_info` 详情模式补充模型字段方案

> **状态**：方案设计已确认，待实施  
> **涉及模块**：
> - `src/service/funcToolService/tools.py`（`get_agent_info` / `agent get <id>`）
> - `src/service/llmService/core.py`（复用 `resolve_model`）
> - `tests/fixtures/tool_schema_snapshot.json`（工具 docstring 快照）

---

## 1. 背景与目标

### 1.1 现状问题

当前获取团队成员信息的工具 `get_agent_info`（同时对应 `console` 命令 `agent ls` 与 `agent get <id>`）返回结构如下：

- **列表模式**（`detail=False`，无参 `get_agent_info()` / `agent ls`）：`id`、`name`、`display_name`、`status`、`departments`，以及 `FAILED` 状态下的可选 `error_summary`。
- **详情模式**（`detail=True`，按 `agent_id` 或 `name` 单查 / `agent get <id>`）：在列表字段基础上，仅追加 `rooms` 与 `can_wake_up`。

返回体完全不包含模型信息，导致管理团队的 Leader Agent 或协作排查时面临两个盲区：
1. **不知道成员当前实际使用哪个模型**：无法确认某成员推理跑在哪款模型/提供商上。
2. **分不清是“显式覆盖”还是“跟随系统默认”**：在 TogoSpace 中，成员数据库字段 `GtAgent.model` 为空串 `""` 表示跟随系统默认槽位 `primary@system`；若需要把某个被单独钉死模型的成员恢复回跟随默认，需要使用 `update_agent(..., clear_fields=["model"])`。缺少配置层信息时无法判断该成员是否有独立覆盖。

### 1.2 设计目标

1. **仅在详情模式（`detail=True` / `agent get <id>`）补充模型信息**：列表模式（`agent ls`）保持现有字段不变，不增加列表输出体积与批量解析开销。
2. **同时返回“成员配置值”与“实际生效模型”**：
   - `model`：成员自身配置的模型覆盖值；**未单独配置时为 `null`**（而非数据库底层存储的空字符串 `""`）。
   - `effective_model`：当前运行时经系统槽位与提供商配置解析后的实际生效 `"<model>@<provider>"`；无法解析或不走本地 `llmService` 时为 `null`。

---

## 2. 接口契约设计

### 2.1 字段定义与取值矩阵

仅当 `detail=True`（单查分支）时，在 `get_agent_info` 返回的 `agent` 字典中新增以下两个键：

| 字段名 | JSON 类型 | 含义 | 取值规则 |
| --- | --- | --- | --- |
| `model` | `string \| null` | 成员显式配置的模型覆盖值（对应 `update_agent.model`） | 取 `agent.gt_agent.model.strip() or None`：<br>- 未配置覆盖（DB 为 `""`，含新建省略或 `clear_fields=["model"]` 清除后）$\rightarrow$ `null`<br>- 显式配置了具体模型（如 `"claude-sonnet-4-5@anthropic"`）或系统槽位（如 `"primary@system"`）$\rightarrow$ 原样返回配置字符串 |
| `effective_model` | `string \| null` | 运行时实际用于 LLM 推理的模型标识（`<model>@<provider>`） | 见 §2.2 解析规则；解析成功返回 `"{model_cfg.name}@{provider_cfg.name}"`，否则返回 `null` |

### 2.2 `effective_model` 的完整解析规则

假设系统默认槽位 `default_models.primary = "deepseek-chat@deepseek"`，各场景下的双字段取值如下：

| 场景 | 成员 `driver` | DB `gt_agent.model` | 返回 `model` | 返回 `effective_model` | 说明 |
| --- | --- | --- | --- | --- | --- |
| 1. 默认未覆盖 | `tsp` / `native` | `""` | `null` | `"deepseek-chat@deepseek"` | 跟随 `primary@system` 槽位解析出最终模型 |
| 2. 显式配置系统槽位 | `tsp` / `native` | `"primary@system"` | `"primary@system"` | `"deepseek-chat@deepseek"` | 显式绑定槽位，解析出槽位指向的模型 |
| 3. 显式指定同款模型 | `tsp` / `native` | `"deepseek-chat@deepseek"` | `"deepseek-chat@deepseek"` | `"deepseek-chat@deepseek"` | 与场景 1 的 `effective_model` 相同，但 `model != null` 明确表明已被单独钉死 |
| 4. 显式指定其他模型 | `tsp` / `native` | `"claude-sonnet-4-5@anthropic"` | `"claude-sonnet-4-5@anthropic"` | `"claude-sonnet-4-5@anthropic"` | 校验提供商与模型均已启用后返回规范标识 |
| 5. LLM 未初始化 / 引用失效 | `tsp` / `native` | `""` 或 `"bad@disabled"` | `null` 或 `"bad@disabled"` | `null` | 系统未配 LLM、Provider/Model 被禁用或不存在时，`resolve_model` 失败降级为 `null`，**不让详情查询报错** |
| 6. `claude_sdk` 驱动 | `claude_sdk` | `""` 或任意值 | `null` 或配置值 | `null` | `ClaudeSdkAgentDriver` 直接委托外部 Claude Agent SDK 会话，不走本地 `llmService`（见 `claudeSdkDriver.py`）；返回本地默认模型会造成误导，故固定为 `null` |

### 2.3 返回体示例

- **列表模式（`get_agent_info()` / `console: agent ls`）——保持不变**：
  ```json
  {
    "success": true,
    "agents": [
      {
        "id": 2,
        "name": "bob",
        "display_name": "Bob",
        "status": "IDLE",
        "departments": [{"name": "ops", "position": "member"}]
      }
    ]
  }
  ```

- **详情模式（`get_agent_info(agent_id=2)` / `console: agent get 2`）——新增 `model` 与 `effective_model`**：
  ```json
  {
    "success": true,
    "agent": {
      "id": 2,
      "name": "bob",
      "display_name": "Bob",
      "status": "IDLE",
      "departments": [{"name": "ops", "position": "member"}],
      "model": null,
      "effective_model": "deepseek-chat@deepseek",
      "rooms": ["ops_general", "alice_bob"],
      "can_wake_up": false
    }
  }
  ```

---

## 3. 技术实现方案

### 3.1 代码改动点（`src/service/funcToolService/tools.py`）

1. **提取单点辅助函数 `_resolve_agent_models(gt_agent: GtAgent) -> tuple[str | None, str | None]`**：
   - **只读 `gt_agent`（不碰 `agent.driver` 运行时属性）**：
     - `gt_agent.driver` 已持有 `DriverType` 枚举，与 `_init_and_start_agent` 构造 Driver 的来源一致；
     - 既有单测/集成测试中的轻量替身（如 `test_tool_functions.py` 的 `_FakeRuntimeAgent`）只挂载 `gt_agent` 与 `status`，不挂载 `driver` 属性，直接读 `gt_agent.driver` 可零改动兼容所有测试替身。
   - **异常降级边界**：
     - 复用 `llmService.resolve_model(configured_model)`（遵循四层架构规范：`service -> service` 同层调用，不重复实现槽位与启用态校验逻辑）；
     - 同时捕获 `(ValueError, RuntimeError)`：
       - `ValueError`：覆盖未配置默认槽位、模型格式错误、Provider/Model 未找到或已禁用（与 `contextUsage.calc_context_usage` 同口径）；
       - `RuntimeError`：覆盖纯单元测试环境下 `configUtil.get_app_config()` 尚未初始化（`AppConfig 未初始化`）的情形，同时仍允许单元测试直接 `monkeypatch` `llmService.resolve_model` 而无需加载整套配置文件。

   ```python
   def _resolve_agent_models(gt_agent: GtAgent) -> tuple[str | None, str | None]:
       """返回 (model, effective_model)；仅用于详情展示，解析失败降级为 None。"""
       configured = (gt_agent.model or "").strip() or None
       if gt_agent.driver == DriverType.CLAUDE_SDK:
           return configured, None

       from service import llmService

       try:
           provider_cfg, model_cfg = llmService.resolve_model(configured)
       except (ValueError, RuntimeError):
           return configured, None
       return configured, f"{model_cfg.name}@{provider_cfg.name}"
   ```

2. **在 `get_agent_info` 的 `_build_agent_dict`（仅 `if detail:` 分支）写入字段**：
   ```python
   if detail:
       configured_model, effective_model = _resolve_agent_models(agent.gt_agent)
       info["model"] = configured_model
       info["effective_model"] = effective_model
       info["rooms"] = [
           room.name
           for room in roomService.get_all_rooms()
           if room.team_id == team_id and agent_id in room.get_agent_ids()
       ]
       info["can_wake_up"] = agent.status == AgentStatus.FAILED
   ```

3. **更新 `get_agent_info` 首段 docstring**：
   - 改前：`"""查询成员，返回 ID、name、display_name、状态与所在部门；详情另含房间与可唤醒状态。`
   - 改后：`"""查询成员，返回 ID、name、display_name、状态与所在部门；详情另含模型、房间与可唤醒状态。`
   - 说明：`consoleTool` 的 `help agent` 与 `help agent get` 均由 `consoleSchema._first_clause` 自动从该首句派生（按句号 `。` 截断），无需也不应在 `consoleTool.py` 手抄说明。

### 3.2 Schema 快照同步

由于修改了 `get_agent_info` 的 docstring 首句，`tests/unit/service/funcToolService/test_tool_schema_snapshot.py` 会检测到 `description` 变更。实施时需执行唯一合法入口更新快照：

```bash
.venv/bin/python3 scripts/tool_schema_snapshot.py --update
```

> 注：函数入参签名 `(agent_id, name, _context)` 未变，`test_tool_schema_snapshot.py` 中的 `_DECLARED_PARAMETER_ORDER["get_agent_info"]` 无需修改。

### 3.3 无需改动的上下游确认

| 模块 | 是否需要改动 | 原因 |
| --- | --- | --- |
| `consoleTool.py` / `consoleRegistry.py` | 否 | `agent get <id>` 通过 `ForwardToolCall` 直接转发 `get_agent_info(agent_id=...)` 并原样返回其结果字典 |
| `create_agent` / `update_agent` | 否 | 写接口回显的是 `GtAgent.to_json()` 落库快照，职责与只读运行态查询 `get_agent_info` 独立，不在本单改动范围内 |
| Web / TUI 前端 HTTP 接口 | 否 | 前端走 `agentController` -> `agentService.get_team_agent_list_info`（返回 `AgentRuntimeInfo`），不消费 `funcToolService.get_agent_info` |

---

## 4. 测试验证计划

1. **单元测试（`tests/unit/service/funcToolService/`）**：
   - **列表不越界**：`get_agent_info()`（无参）返回的每项**不含** `model` 与 `effective_model`。
   - **未覆盖跟随默认**：`gt_agent.model = ""` 时，详情返回 `model=None`、`effective_model="deepseek-chat@deepseek"`。
   - **显式覆盖具体模型 / 槽位**：
     - `gt_agent.model = "gpt-4.1@openai"` $\rightarrow$ `model="gpt-4.1@openai"`，`effective_model="gpt-4.1@openai"`；
     - `gt_agent.model = "primary@system"` $\rightarrow$ `model="primary@system"`，`effective_model="<槽位目标模型>"`。
   - **解析失败降级**：`resolve_model` 抛 `ValueError`（如未配 LLM 或模型已禁用）时，`success` 仍为 `True`，`effective_model` 为 `None`（`model` 仍如实保留配置值或 `None`）。
   - **`claude_sdk` 驱动隔离**：`gt_agent.driver = DriverType.CLAUDE_SDK` 时，`effective_model` 恒为 `None`，且不调用 `llmService.resolve_model`。
2. **集成测试（`tests/integration/test_funcToolService/`）**：
   - 通过 `console(command="agent get <id>")` 与直接调用 `get_agent_info(agent_id=<id>)` 验证两条入口返回一致的 `model` 与 `effective_model`。
3. **护栏回归**：
   - 运行 `./scripts/run_tests.sh` 确认工具快照护栏（`test_tool_schema_snapshot.py`）、`console` 元数据体积护栏（`test_console_meta.py`）及全量默认测试全部通过。
