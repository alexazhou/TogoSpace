# 测试用例设计指南

本文档详细介绍了 Togobot 项目的测试用例隔离机制、动态资源分配策略以及测试脚本的使用方法。

---

## 1. 核心隔离机制

为了支持高效的并行测试（Parallel Execution），系统在多个维度实现了彻底的隔离：

### 1.1 进程级隔离 (Process Isolation)
- **并发框架**: 使用 `pytest-xdist`。每个测试 Worker 运行在独立的 Python 进程中。
- **并行策略**: 默认按测试类（`--dist loadscope`）分发任务，同一测试类的用例在同一个 Worker 中按序执行，不同测试类可并行。
- **测试模式**: 后端进程在测试环境 (`TEAMAGENT_ENV=test`) 下跳过 PID 检查，允许多实例并行运行在不同端口。

### 1.2 数据库隔离 (Database Isolation)
- **动态路径**: 每个测试类都会得到独立的 SQLite 数据库文件；并行时再叠加 Worker 维度隔离。
    - 路径模板:
      - 并行模式: `/tmp/teamagent_tests_{worker_id}_{class_hash}.db`
      - 串行模式: `/tmp/teamagent_tests_{class_hash}.db`
- **配置注入**: `ServiceTestCase` 会在 `setup_class` 时通过 `mock.patch` 拦截全局配置加载器 `util.configUtil.load`。
    - **作用**: 强制将 `persistence.db_path` 指向该 Worker 的专属路径。
    - **一致性**: 确保当前测试进程、内部 Service 以及通过 `subprocess` 启动的后端进程都读写同一个隔离的数据库。

### 1.3 端口隔离 (Network Port Isolation)
- **自动偏移**: 基于 Worker ID 计算端口偏移量，避免多进程抢占。
    - **后端端口**: `18080 + worker_offset`
    - **Mock LLM 端口**: `19876 + worker_offset`
- **生命周期**: 在 `setup_class` 启动服务前会调用 `_wait_port_released` 确保端口清理干净。

### 1.4 文件系统隔离 (Filesystem Isolation)

- **一个根 + 一张能逐行核对的表**: `src/appPaths.py` 把 `STORAGE_ROOT` 派生为一组**模块级常量**，**import 时一次求值**；运行时再改 `os.environ["STORAGE_ROOT"]` **不会传导到任何已导入的派生项**。

    | 行 | 内容 |
    |---|---|
    | `appPaths.py:44-51` | 8 个类型声明 |
    | `appPaths.py:53-56` | `_IS_FROZEN` 分支：打包 → `~/.togospace`；开发 → `<repo>/dev_storage_root` |
    | `appPaths.py:57` | `ASSETS_DIR = _resolve_assets_dir()` |
    | `appPaths.py:59-62` | **env 覆盖（优先级最高）**：`_ENV_STORAGE_ROOT` → `STORAGE_ROOT = $STORAGE_ROOT` |
    | `appPaths.py:63` | `DATA_DIR` = root/`data` |
    | `appPaths.py:64` | `LOGS_DIR` = root/`logs`/`backend` |
    | `appPaths.py:65` | `WORKSPACE_ROOT` = root/`workspace` |
    | `appPaths.py:70` | `RESOURCES_ROOT` = root/`resources` |
    | `appPaths.py:71` | `BUILTIN_SKILLS_DIR` = `ASSETS_DIR/skills` —— **不跟 root** |
    | `appPaths.py:72` | `USER_SKILLS_DIR` = root/`skills` |
    | `appPaths.py:73` | `CONFIG_DIR` = **`STORAGE_ROOT` 本身**（不是 `root/config`；照抄清单时最容易写错的就是这一行） |
    | `appPaths.py:74` | `PRESET_DIR` = `$TEAMAGENT_PRESET_DIR` 或 `ASSETS_DIR/preset` |

    ⇒ 取值优先级 **env `STORAGE_ROOT` > 打包 `~/.togospace` > 开发 `dev_storage_root`**。`appPaths.py:59-62` 这三行是「设一个 env 就能换整套可写目录」的**唯一依据**，没有它就只能改代码换落点。

- **「不受 `STORAGE_ROOT` 控制」要分两类**：**会写的**才是隐患，不写的只是"另有来源"。混成一类，读者会以为 `BUILTIN_SKILLS_DIR` 也是写入落点，而它恰恰不写。

    | 类别 | 路径 | 依据 |
    |---|---|---|
    | **会写（隐患）** | `run/` | `backend_main.py:44` 定义 `_RUN_DIR`；默认会写，只有 `TEAMAGENT_ENV == "test"` 时因 `_check_single_instance`（`backend_main.py:111-114`）与 `_write_pid`（`126-129`）提前返回才不写 |
    | **会写（隐患）** | `TEAMAGENT_DB_PATH` 的父目录 | 独立 env；`backend_main.py:99`、`db.py:147` 会 `makedirs` |
    | 不写 | `BUILTIN_SKILLS_DIR` | `appPaths.py:71`，打包后只读 |
    | 不写 | `PRESET_DIR` | `appPaths.py:74`，独立 env 或只读资源；测试里被 `base.py:657` 指到 per-class 临时副本 |

    ⇒ `appPaths.py:67` 那句注释「换 `STORAGE_ROOT` 换整套可写目录」**措辞过宽**，不要照抄——上面两个"会写"就是例外。配置写那一层见 [execution_architecture.md](./execution_architecture.md) §5.2。

- **为什么必须隔离（这条是整节的地基）**:
    - **漏了就写进真实数据目录，而且在 git 里完全隐形**：开发模式 `STORAGE_ROOT` = `<repo>/dev_storage_root`（`appPaths.py:53-56`），而 `~/.togospace` 是它的 **symlink**（本机 `ls -ld`：`~/.togospace -> /Volumes/PDATA/GitDB/TeamAgent/dev_storage_root`）⇒ 打包模式与开发模式**指向同一物理目录**；`.gitignore:42` 忽略 `dev_storage_root/` ⇒ 往这里写的东西**在 `git status` 里完全隐形**，「我们一直以为已经隔离了」就是这么来的。
    - **宿主进程本身经常已经设了 `STORAGE_ROOT`**（本机 agent 运行时 = `/Users/Alexa/.togospace`）⇒ 后端子进程「继承宿主 env」就等于直接写真实数据目录；所以判据不能看 `os.environ` 里有什么，要看不覆盖时子进程实际拿到的落点。
    - **实测后果**：一轮 integration 就往真实 `logs/backend/gtsp/` 新增数十个 `gt-agent-*.log`（本机实测；**非恒定值**，取决于该轮起了多少 agent 会话）。
    - **`CONFIG_DIR` 的边界要单写，这里是全节最容易引错的一处**：
        - 结构事实：`CONFIG_DIR` = `STORAGE_ROOT` **本身**（`appPaths.py:73`，不是 `root/config`）；写盘入口是 `ensure_config_dir`（`configUtil/core.py:42-44`），但它**只在没有显式传目录时**才作用于 `appPaths.CONFIG_DIR`（`backend_main.py:190-196`）。没走 `--config-dir` 的进程（桌面入口 `desktopEntry.py:261`、脚本、裸 `python -m`）写的才是真实根下的 `setting.json`。
        - **测试里 `update_setting` 是被真实调用的**（入口：`systemController.py:107`、`initController.py:91`、`settingController.py:100`、`thirdPartyController.py:68`；链路 `update_setting` → `_save_setting_to_file`，`configUtil/core.py:257-269`）。它落不到真实目录，**靠的是另一个层——配置副本**：`_make_isolated_config_dir`（`tests/base.py:92`）把配置复制到 per-worker 临时目录，再经 `--config-dir`（`base.py:663-664`）/ `TEAMAGENT_PRESET_DIR`（`base.py:656-657`）交给后端。
        - **`STORAGE_ROOT` 这一层兜的是"副本缺失时的回落"**：某个类没有配置源目录时 `_load_config` 直接 return（`base.py:571-572`）⇒ `_backend_config_dir` 为空 ⇒ 后端不带 `--config-dir` ⇒ `backend_main` 走 `ensure_config_dir(appPaths.CONFIG_DIR)`（`backend_main.py:190-196`），而此时**根已被换成临时目录**（`base.py:651-654`，无条件赋值在 `654`）。**两层任一失效，被改的就是真实 `setting.json`。**
        - **三层各管什么（"为什么单靠一层不够"的正面答案）**:

            | 层 | 负责对象 | 谁设置 |
            |---|---|---|
            | `STORAGE_ROOT` | `data/`、`logs/backend/`、`workspace/`、`resources/`、`skills/`，以及**回落时**的 `CONFIG_DIR` | `tests/conftest.py:23-25`（pytest 进程）+ `tests/base.py:651-654`（后端子进程） |
            | 配置副本 | `setting.json` 的读源与写目标（api 测试的常态路径） | `_make_isolated_config_dir`（`base.py:92`）+ `--config-dir`（`base.py:663-664`）/ `TEAMAGENT_PRESET_DIR`（`base.py:656-657`） |
            | `TEAMAGENT_DB_PATH` | SQLite 库 | `_get_test_db_path()`（赋值 `base.py:640`；定义 `base.py:222`） |

            注意这层不是"例外说明"而是分工：**配置的常态路径由副本层负责**，`STORAGE_ROOT` 只负责回落与其余可写目录——所以既不能写"`STORAGE_ROOT` 保证了配置不被改"，也不能写"配置跟 `STORAGE_ROOT` 无关"。
- **两层隔离，各自管谁**（只做一层就漏掉一半）:

    | 层 | 位置 | 管谁 | 没有它会怎样 |
    |---|---|---|---|
    | pytest 进程自身 | `tests/conftest.py:23-25` | 会话级 `mkdtemp(prefix="teamagent-tests-storage-")` + `atexit` 删 | integration 的 agent 会话**在 pytest 进程内**起 gtsp（不走后端子进程），其 `--log-path` 派生自进程内已定型的 `appPaths.LOGS_DIR` ⇒ 灌进真实 `logs/backend/gtsp/` |
    | 每个测试类的后端子进程 | `tests/base.py:_start_backend`（`632`；根装配在 `651-654`） | 每类一个 `mkdtemp(prefix="teamagent-api-storage-")`，只写进子进程 env | 各类后端退化成共用同一个 `resources/.staging/`（「全仓后端共用一个 staging」的根因） |

- **`gtsp` 的日志路径要单独盯**: `--log-path` 由 `tspDriver.py:70-73` 拼 `os.path.join(appPaths.LOGS_DIR, "gtsp")`，**不是从 env 直读** ⇒ 「env 里设了 `STORAGE_ROOT`」≠「`gtsp` 真写到那个根下」。所以判据必须覆盖"派生项也跟过去了"，光看 env 变量不够。

- **必须早于 `import appPaths`**:
    - 派生项 import 时定型 ⇒ 晚于 import 改 `os.environ` 是**静默无效**（不报错、不生效），一路长成「删掉兜底也不红」的假绿：测试看着全绿，实际写的还是真实目录。所以 `conftest` 的赋值必须在最顶部，早于任何测试模块 import `appPaths`；`_start_backend` 里给后端子进程的 env 天然在 spawn 之前，不受此限。
    - **可自查的动作（造红，不是看绿）**: 把 `tests/conftest.py:24` 那行 `os.environ["STORAGE_ROOT"] = _TESTS_STORAGE_ROOT` **挪到 `import appPaths` 之后**，再跑：
        ```
        ./scripts/run_tests.sh --serial tests/unit/test_storage_isolation.py
        → 3 failed / 2 passed        ← 3 条验值红；base 层那 2 条不红，它们不依赖这一层
        ./scripts/run_tests.sh tests/unit/test_storage_isolation.py             # 默认 -n auto
        → 5 passed                   ← 假绿，不能拿它做自查
        ```
        **必须带 `--serial`**：`-n auto` 下 xdist 的 worker 进程**从 master 继承了 `os.environ`**，而 master 侧的 `conftest` 已经把它换成本次会话的临时根 ⇒ worker 里"早 import"拿到的仍是那个临时根（名字也带 `teamagent-tests-storage-` 前缀），3 条验值照旧全绿。**变异被运行时环境兜住了**（两行读数均为本机实测；"worker 继承 master 的 env" 是对该现象的解释）。
        `--serial` 的红点原文：
        ```
        AssertionError: 测试进程的根不在临时目录下: /Users/Alexa/.togospace
        AssertionError: 测试写进了真实数据目录: /Volumes/PDATA/GitDB/TeamAgent/dev_storage_root
        AssertionError: assert False = _is_under('/Users/Alexa/.togospace/logs/backend/gtsp', '/var/folders/.../T')
        ```
        **不红 ⇒ 判据本身失效，先修判据**；但**看到全绿要先确认自己是不是漏了 `--serial`**——假绿长在自查动作自己身上，比它本来要防的假绿更容易骗人。

        **先证明变异真生效，再看颜色**（只看 `5 passed` 分不清"变异没生效"与"判据失效"）。打印要打在**消费侧**——也就是变异那个 `import appPaths` 之后，让它把 import 时拿到的值打出来：

        ```python
        import sys; import appPaths   # 变异：env 赋值被挪到 import 之后
        print("appPaths.STORAGE_ROOT at import =", appPaths.STORAGE_ROOT, file=sys.stderr)
        ```

        ```
        --serial -s  →  appPaths.STORAGE_ROOT at import = /Users/Alexa/.togospace      ← 变异生效
                        3 failed（红点见上）

        -n auto  -s  →  master    = /Users/Alexa/.togospace
                        10 workers = /var/folders/…/T/teamagent-tests-storage-9e1miu_o   ← 10 个同后缀
                        5 passed
        ```

        **「10 个 worker 打印同一个后缀」本身是判据，不是注解**：worker 若各自去取宿主环境，必然出现 10 个不同的 `mkdtemp` 后缀。
        - **10 个同后缀** ⇒ 拿到的是 master 侧 conftest 已换好的那份继承值 ⇒ 全绿属于「变异被运行时环境兜住」，不是「判据失效」；
        - **10 个不同后缀（或 worker 也打出真实目录）** ⇒ 上面的"继承"解释不成立，**别拿它解释全绿**，要回头查这一轮为什么还是绿。

- **自建自删 + 尊重子类**:
    - `_storage_root` 为空 ⇒ 基座建临时根并置 `_owns_storage_root=True`（`tests/base.py:651-653`）；`teardown_class` 里**只删自建**（`tests/base.py:366-369`），子类给的根归子类自己清理。
    - 子类显式给了根就**尊重、不覆盖、也不删**。活例子是 `tests/api/test_ws_frontend_log/test.py`：它按 `cls._storage_root` 推算 `logs/backend/frontend/frontend.log` 的盘上路径再断言（`test.py:79`），被覆盖就必红。它的 `_start_backend` 见 `test.py:47-67`，自己的根在 `teardown_class` 里删（`test.py:70-74`）。它的顺序**本身就是机制成立的条件**：
        ```python
        cls._storage_root = tempfile.mkdtemp(...)
        os.environ["STORAGE_ROOT"] = cls._storage_root
        try:
            super()._start_backend()      # 必须「先赋值再调 super()」
        finally:
            ...                           # 还原 os.environ
        ```
        必须先赋值再 `super()`，`base.py` 里的 `if not cls._storage_root:` 才看得到非空、才不会覆盖。`finally` 还原 env 的理由，代码注释说得最准：**「只影响 spawn 出来的子进程；父进程里 `appPaths` 早在 import 时就定型了」**。
    - **隔离 ≠ 清理**，两者正交：只解决"往哪写"不等于"写完会收"。建了临时根不删，只是把累积点从真实目录搬到 `/var/folders`——所以基座必须自建自删。

- **怎么读"隔离生效了"**（三种验法，少一种就有一类漏网看不见）:
    1. **验值**: 进程内 `appPaths.STORAGE_ROOT` / `LOGS_DIR` / `RESOURCES_ROOT` 落在本次 `mkdtemp` 根下、且不是真实数据目录（`tests/unit/test_storage_isolation.py:28-54`）；
    2. **验实体**: 临时根里确实长出了 `logs/backend/`、`resources/.staging/`、`skills/`——这些目录由启动序列 `makedirs` 出来、**目录名由求值结果拼出** ⇒ 实体位置本身就是求值证据；
    3. **验漏网**: 真实根用**文件名集合差**（跑前取名字集合、跑后重取、求差），**不要用计数差 / 体积差**。

- **为什么"验值"优先，而不是"事后看真实目录有没有变"**（现场实证，2026-12-02 23:18 本机）:
    ```
    ~/.togospace/setting.json      3,889 字节   mtime 23:18:25
    assets/config_template.json    1,743 字节   cmp → 不同
    ```
    mtime 被写过、内容又不是模板 ⇒ 那次改动来自**正常业务写盘**（`_copy_template_if_missing` 只在目标缺失时才写，见 `configUtil/core.py:90-91`；改已有文件只能走 `update_setting()` → `_save_setting_to_file()`，`core.py:257-269`；**具体是哪个进程写的不可归因**，这里只用它说明真实根是「活的」）。**真实配置目录本来就是"活的"、有常驻进程在正常写它** ⇒ "事后看真实目录的 mtime / 内容有没有变"**根本不能判断测试有没有写过它**，正常写入会把痕迹盖掉。判据必须钉**落点（验值）**，不能钉**结果（事后看有没有被污染）**。
- **结论的量程（按这个措辞写）**: 真实根上有常驻进程在 append（本机实测：开发后端 + 打包 app 两套，共 60 个 gtsp 子进程）⇒ 计数差、体积差必被污染，只有文件名集合差能用；但集合差**只看得见新建的名字**，看不见"覆盖/追加到已存在文件" ⇒ 结论只能写「**没有新的文件名出现**」，**不能写「没有写入」**。
- **未覆盖项要给出可观察的征兆**: 如果漏网者 append 到已存在文件，你会看到「**集合差 = 0 而 `backend.log` 体积涨了**」这种组合——出现即说明漏了，不是"没写"。

- **本机制不负责的**: `TEAMAGENT_DB_PATH` 生成的 `teamagent_tests_*.db` **已按测试类隔离、但从不清理**（`tests/base.py:_get_test_db_path`，另一个缺口，不在本节范围）；`run/` 与 `TEAMAGENT_DB_PATH` 父目录不受 `STORAGE_ROOT` 控制，见上面「不受 `STORAGE_ROOT` 控制」那张表。

---

## 2. 状态重置与清理

虽然 Worker 之间是完全隔离的，但在同一个 Worker 内，为了保证测试类之间的干净状态：

- **类级重置 (`setup_class`)**:
    1. 停止并移除上一个类的配置 Patch。
    2. 物理删除当前 Worker 专属的数据库文件。
    3. 运行数据库迁移脚本（`migrate_database`）重建 Schema。
    4. 启动该类所需的外部依赖（Backend, MockLLM）。
- **Service 级重置**:
    - 集成测试通常在 `async_setup_class` 中显式调用 `service.startup()`，并在 `async_teardown_class` 中调用 `shutdown()`，清空内存中的单例状态（如 `messageBus` 订阅者、`roomService` 缓存等）。

---

## 3. 测试脚本使用 (`run_tests.sh`)

项目提供了一个统一的入口脚本 `scripts/run_tests.sh`，封装了复杂的 pytest 参数。

### 3.1 常用命令

| 场景 | 命令 | 说明 |
|------|------|------|
| **快速测试 (推荐)** | `./scripts/run_tests.sh` | 默认并行运行，关闭覆盖率，速度最快。 |
| **覆盖率测试** | `./scripts/run_tests.sh --cov` | 开启覆盖率分析，生成终端报告及 XML 文件。 |
| **串行调试** | `./scripts/run_tests.sh --serial` | 禁用并行，适合排查复杂的竞争问题。 |
| **运行特定文件** | `./scripts/run_tests.sh path/to/test.py` | 仅运行指定文件。 |
| **关键字过滤** | `./scripts/run_tests.sh -k "keyword"` | 运行名称匹配关键字的用例。 |

### 3.2 进阶用法
脚本支持透传所有 `pytest` 原生参数：
```bash
# 运行 unit 测试，显示详细输出，并在第一个失败处停止
./scripts/run_tests.sh tests/unit -v -x
```

---

## 4. 开发建议

1. **本地开发**: 优先使用默认模式 `./scripts/run_tests.sh`，反馈最快。
2. **CI 流程**: 使用 `./scripts/run_tests.sh --cov` 以确保代码质量并收集合并覆盖率。
3. **断点调试**: 如果需要在测试中使用 `breakpoint()` 或 `pdb`，必须加上 `--serial` 参数，因为并行模式下标准输入会被重定向，无法交互。
4. **数据库查看**: 如果某个 Worker 的测试失败，可以在 `/tmp/` 目录下找到对应的 `.db` 文件进行排查。
5. **单元测试不碰全局**: 纯单元测试不得启动 Service、连数据库或改写模块级全局；需要服务生命周期的测试请放到 `tests/integration/` 并继承 `ServiceTestCase`。判据与全局状态清单见 [unit_integration_boundary.md](./unit_integration_boundary.md)。
6. **偶发失败先排除并发干扰**: 同时运行多个 pytest 会争抢同一个 Worker 专属 DB，日志还可能交错写入同一文件，产生自相矛盾的汇总行。排查前先用 `pgrep -fl "python.*-m pytest"` 确认没有残留进程。

## 5. 同 Worker 内的状态边界

- **数据库**: 按测试类隔离，类内多个用例共享同一个 DB。
- **内存全局**: 无隔离。模块级变量（Agent 注册表、房间注册表、工具表、Skill 索引、配置缓存）会跨用例、跨测试类持续存在。
- **必须成对**: `async_setup_class` 中 `startup()` 的每个服务，都要在 `async_teardown_class` 中 `shutdown()`。
- **谁污染谁清理**: 用例失败时应如实失败，不要在后续用例里做补救性清理。

完整说明见 [unit_integration_boundary.md](./unit_integration_boundary.md)。
