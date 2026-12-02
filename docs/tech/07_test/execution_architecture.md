# 测试执行架构文档

本文档记录了 Togobot 项目的测试体系架构、Mock 逻辑、目录拆分原则以及配置加载机制。

---

## 1. 测试分层设计

项目采用分层测试策略，根据测试粒度和依赖范围，将测试分为五个核心类别：

### 1.1 单元测试 (Unit Tests)
- **目录**: `tests/unit/`
- **目标**: 验证纯逻辑函数、工具函数、算法逻辑。
- **特点**: 不依赖外部服务，不启动后台进程，运行速度极快。
- **边界**: 不得调用 `xxxService.startup()`、不得建立真实数据库连接、不得改写模块级可变全局。
- **示例**: 配置归一化逻辑、时间格式化、计算器工具函数。

> 需要真实 Service / 数据库 / 全局状态的测试属于集成测试。具体判据、全局状态清单与常见污染模式见 [unit_integration_boundary.md](./unit_integration_boundary.md)。

### 1.2 生命周期测试 (Lifecycle Tests)
- **目录**: `tests/lifecycle/`
- **目标**: 验证**应用生命周期行为本身**——数据库迁移的存量数据搬迁、Service 的启动/关闭契约、`backend_main` 的启停与运行环境探测。
- **特点**:
    - 需要真实建库并`migrate_database(up_to=...)`（构造"停在某个版本"的存量库），或起/停真实 Service，或装配应用级进程资源（数据库连接、Service 实例）。
    - **不能用** `ServiceTestCase`：它每次删库重建、只跑到"最新"，表达不出"停在 `0015` 造存量 → 再上 `0016`"这类场景。这正是它们此前被迫落在 `tests/unit/` 的结构性原因。
- **判据**: 需要真实建库 / 起真实服务 / 装配应用级进程资源（数据库连接、Service 实例），但验证对象是**生命周期行为**，不属于"多服务协同业务"（那是集成测试）、也不是纯逻辑（那是单元测试）。
- **现状文件**:
    - `tests/lifecycle/migrate/`：`0011` nullable 迁移、`0015` 历史结转、`0015` 数据订正
    - `tests/lifecycle/dal/test_db_migration_tool.py`：迁移 runner 本身（按序应用 / 幂等 / `up_to` 归一）
    - `tests/lifecycle/service/test_service_lifecycle.py`：Service 生命周期注解回归检查（结构 + 6 态契约 + 回滚）
    - `tests/lifecycle/backend/test_backend_main_shutdown.py`：`backend_main` 启停与 `_detect_run_env`
- **运行**: 已纳入默认测试门（`scripts/run_tests.sh` 默认范围 = `tests/unit tests/integration tests/lifecycle`）。

### 1.3 集成测试 (Integration Tests)
- **目录**: `tests/integration/`
- **目标**: 验证 Service 层之间的协同工作、状态机流转和消息总线行为。
- **特点**: 
    - 通常在进程内运行（In-Process）。
    - 涉及 `agentService`、`roomService`、`scheduler` 的交互。
    - 频繁使用 `patch_infer` 注入剧本式 Mock 响应。
- **示例**: 多 Agent 对话轮次推进、持久化状态恢复、Tool Call 执行链路。

### 1.4 API 测试 (API Tests)
- **目录**: `tests/api/`
- **目标**: 验证 HTTP/WebSocket 接口的协议正确性、序列化与反序列化逻辑。
- **特点**: 
    - 启动真实的后端子进程 (`main.py`)。
    - 启动外部 Mock LLM 服务。
    - 使用 `aiohttp` 作为真实客户端发起请求。
- **示例**: `GET /rooms` 返回值结构、WebSocket 实时推送、POST 消息入库验证。

### 1.5 场景测试 (Real/E2E Tests)
- **目录**: `tests/real/`
- **目标**: 验证完整的端到端业务剧本。
- **特点**: 通常基于真实的 service 组合，使用 Mock LLM 控制对话内容，模拟用户真实使用场景。

---

## 2. Mock 策略

项目提供了两种层级的 Mock 方案，以平衡开发效率与验证深度：

### 2.1 进程内拦截 (In-Process Mocking)
主要用于 **集成测试**。通过基类 `ServiceTestCase.patch_infer` 接口实现。

- **原理**: 使用 `unittest.mock.patch` 拦截 `llmService.infer` 的底层调用。
- **优势**: 
    - **极简数据结构**: 允许传入简化字典 `{"content": "..."}` 或 `{"tool_calls": [...]}`，基类自动转换为复杂的 `LlmApiMessage` 对象。
    - **逻辑灵活**: 支持按顺序返回响应序列，或传入自定义 `handler` 函数根据 Agent 身份动态决定回复。
    - **性能高**: 无网络开销，不启动额外进程。

### 2.2 协议级模拟 (Out-of-Process Mocking)
主要用于 **API 测试** 和 **后端子进程测试**。通过 `MockLLMServer` 实现。

- **原理**: 启动一个独立的 Tornado 服务（默认端口 19876），模拟 OpenAI/Anthropic API 行为。
- **优势**: 
    - **全链路验证**: 验证 `llmApiUtil` 客户端的 HTTP 配置、请求头、重试逻辑。
    - **真实交互**: 与后端子进程完全解耦，模拟最真实的外部依赖环境。
    - **支持队列**: 通过 `SetResponseHandler` 动态推入预设的回复剧本。

---

## 3. 测试基类 `ServiceTestCase`

所有非纯单元测试的测试类都应继承自 `tests.base.ServiceTestCase`。它提供了以下统一能力：

### 3.1 外部依赖管理
通过类属性声明式开启依赖：
- `requires_backend = True`: 自动在 `setup_class` 启动后端子进程，并在 `teardown_class` 关闭。
- `requires_mock_llm = True`: 自动启动/关闭 `MockLLMServer`。

### 3.2 核心工具接口
- `patch_infer(responses=None, handler=None)`: 上下文管理器，用于注入 Mock 推理结果。
- `normalize_to_mock(data)`: 将简化的核心数据字典转换为 `MagicMock` 对象。
- `set_mock_response(response)`: 向外部 `MockLLMServer` 发送预设响应。

---

## 4. 配置文件加载逻辑

### 4.1 加载优先级

1. **自定义专用配置（优先）**: 测试类设置 `use_custom_config = True` 时，使用测试文件所在目录下的 `config/`（`os.path.dirname(test_file) + "/config"`），适用于需要特定房间结构、Prompt 或持久化路径的场景。
2. **默认公共配置**: 未设置时使用 `tests/config/`，包含通用的 LLM Mock 地址、基础 Team 和 Agent 定义。

由 `use_custom_config` 二选一，没有回退逻辑；自定义目录不存在时直接跳过配置加载。

### 4.2 加载过程实现

1. **复制配置目录**: 基类把选定的源目录整体复制到 per-worker 临时目录，后续读写都指向副本。
    - 副本位置：`<系统临时目录>/togospace-test-config-<worker>/<class-hash>-*`。worker 来自 `PYTEST_XDIST_WORKER`，类标识为「模块名 + 类名」的 hash。
    - 复制范围：整个配置目录，包括 `role_templates/`、`teams/`（该目录同时作为 preset 目录）。
2. **接管 in-process 加载**: 基类包装 `configUtil.load()`，把 `db_path` 改写为 worker 专属数据库；需要 Mock LLM 时，把各 provider 的 OpenAI / Anthropic URL 指向当前 worker 的 Mock 端口。
3. **启动后端**: 通过 `--config-dir` 指向同一份副本，保证 in-process 与子进程读写的是同一份配置。
4. **清理**: 后端进程停止后删除副本（`_safe_cleanup_isolated_config_dir`）。

> 复制到临时目录是写隔离的前提，原因与回归防线见 §5.2。

---

## 5. 隔离性保证

为了确保测试间互不干扰（特别是 Service 层的单例状态），项目采取了以下措施：

### 5.1 进程级隔离
- **并发框架**: 使用 `pytest-xdist`，每个测试 Worker 运行在独立的 Python 进程中。
- **并行策略**: 默认按测试类（`--dist loadscope`）分发任务，同一测试类的用例在同一个 Worker 中按序执行，不同测试类可并行。
- **测试模式**: 后端进程在测试环境 (`TEAMAGENT_ENV=test`) 下跳过 PID 检查，允许多实例并行运行在不同端口。

### 5.2 配置写隔离
- 所有 `ServiceTestCase` 的配置读写在 per-worker 临时副本上进行（见 §4.2），不依赖 teardown 备份写回。
- **为什么必须复制**: 会写配置的接口（`POST /config/llm.json`、`POST /config/quick_init.json`、`POST /system/update_config.json` 等）走 `update_setting()` → `_save_setting_to_file()` 的真实落盘链路，没有「只改内存」模式；原地写会改到受版本控制的文件，中断后就会留下脏文件。
- 测试类**不需要**在 `setup_class` / `teardown_class` 里手动备份、恢复 `setting.json`；也不要绕过基类直接对 `tests/config/` 调 `configUtil.load()` / `update_setting()`（一次性脚本请用 `tmp_path` / 临时目录）。
- **回归防线**: `tests/unit/test_config_write_isolation.py` 验证真实写盘可达、不碰源目录、副本会被清理、每次运行都重新复制。

### 5.3 状态重置
- **类级重置**: 在 `ServiceTestCase.setup_class` 中清空数据库、重建 Schema、启动外部依赖。
- **Service 级重置**: 集成测试必须在 `async_setup_class` 中显式调用 `service.startup()`，并在 `async_teardown_class` 中调用对应的 `shutdown()`（成对，不可省略）。
- **类内用例共享数据库**: 同一测试类的多个用例读写同一个 DB，用例需自行清理自己写入的数据，不能删除其他用例依赖的数据。
- **内存全局无隔离**: 模块级变量（Agent 注册表、房间注册表、工具表、配置缓存等）在整个 Worker 生命周期内持续存在，只能靠类级 start/shutdown 兜住，详见 [unit_integration_boundary.md](./unit_integration_boundary.md)。

### 5.4 端口隔离
- **自动偏移**: 基于 Worker ID 计算端口偏移量，避免多进程抢占。
    - **后端端口**: `18080 + worker_offset`
    - **Mock LLM 端口**: `19876 + worker_offset`
- **生命周期**: 在启动服务前调用 `_wait_port_released` 确保端口清理干净。

### 5.5 文件系统隔离

- **一个根**: 可写目录的设计落点是 `STORAGE_ROOT`，其派生项在 `src/appPaths.py:44-74` 里 **import 时一次定型**（`DATA_DIR` / `LOGS_DIR` / `WORKSPACE_ROOT` / `RESOURCES_ROOT` / `USER_SKILLS_DIR`，以及 `CONFIG_DIR` = 根本身）。取值优先级 **env `STORAGE_ROOT` > 打包模式 `~/.togospace` > 开发模式 `<repo>/dev_storage_root`**，env 优先由 `appPaths.py:59-62` 实现。例外分两类：**会写的** 是 `run/`（`backend_main.py:44`，仅靠 test 环境提前返回不写）与 `TEAMAGENT_DB_PATH` 父目录（独立 env）；**不写的** 是 `ASSETS_DIR` / `BUILTIN_SKILLS_DIR`（`appPaths.py:71`）/ `PRESET_DIR`（`appPaths.py:74`）。分清这两类与逐行依据见 [case_design_guide.md](./case_design_guide.md) §1.4。
- **两层，缺一不可**: `tests/conftest.py:23-25` 管 **pytest 进程自身**（integration 的 agent 会话在进程内起 gtsp，`--log-path` 派生自 `appPaths.LOGS_DIR`（`tspDriver.py:70-73`），不是从 env 直读）；`tests/base.py:_start_backend`（`632`，根装配 `651-654`）管**每个测试类的后端子进程**，各自一个 `mkdtemp` 根、互不共享 `resources/.staging/`。两层都**自建自删**（`base.py:366-369` 只删自建）；子类显式给了 `_storage_root` 则尊重、不覆盖、也不删。
- **必须早于 `import appPaths`**: 晚于 import 再改 `os.environ` 是**静默无效**（不报错、不生效），会长成「删掉兜底也不红」的假绿。自查动作（造红）与量程说明见 [case_design_guide.md](./case_design_guide.md) §1.4。
- **回归防线**: `tests/unit/test_storage_isolation.py`——验值（根在临时目录、派生项跟随、`LOGS_DIR/gtsp` 跟随）+ 两类后端各自的根 + 「尊重子类根 / 只删自建」成对。
