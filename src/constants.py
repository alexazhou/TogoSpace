import re
from enum import Enum, auto
from typing import Any, Literal, Optional, Union, get_args
from typing_extensions import Self


class EnhanceEnum(Enum):
    @classmethod
    def _normalize_token(cls, value: str) -> str:
        return re.sub(r"[^a-z0-9]+", "_", value.strip().lower()).strip("_")

    @classmethod
    def value_of(cls, value: Optional[Union[int, str]]) -> Self | None:
        if value is None:
            return None

        if isinstance(value, cls):
            return value

        try:
            return cls(value)
        except (TypeError, ValueError):
            pass

        if isinstance(value, str):
            normalized = cls._normalize_token(value)
            for member in cls:
                if cls._normalize_token(member.name) == normalized:
                    return member
                if isinstance(member.value, str) and cls._normalize_token(member.value) == normalized:
                    return member
        return None

    @classmethod
    def _missing_(cls, value: Any) -> Self | None:
        """支持字符串大小写不敏感匹配。

        匹配顺序：
        1. 枚举 name（例如 "GROUP" -> RoomType.GROUP）
        2. 字符串 value（例如 "native" -> DriverType.NATIVE）
        """
        if isinstance(value, str):
            normalized = cls._normalize_token(value)
            for member in cls:
                if cls._normalize_token(member.name) == normalized:
                    return member
                if isinstance(member.value, str) and cls._normalize_token(member.value) == normalized:
                    return member
        return None

    def __repr__(self) -> str:
        return '[' + self.name + ']'


class OpenaiApiRole(EnhanceEnum):
    # OpenAI 协议要求 role 使用固定小写字符串，不使用 auto()。
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"


# LLM 上游请求头：标识本次请求所属的 agent session（生成规则见 util/sessionUtil.py）。
LLM_SESSION_HEADER = "X-Session-Id"


# Tauri 桌面外壳的页面源（跨源访问后端时需要显式放行）。浏览器形态同源，不受影响。
DESKTOP_ALLOWED_ORIGINS = (
    "tauri://localhost",          # macOS / Linux Tauri v2 自定义协议
    "http://tauri.localhost",     # Windows Tauri v2
    "https://tauri.localhost",
)

# 仅 development_mode 下放行：`tauri dev` 窗口加载 Vite devUrl，与后端端口不同源。
DEVELOPMENT_ALLOWED_ORIGINS = (
    "http://localhost:8181",
    "http://127.0.0.1:8181",
)


class LlmProtocol(EnhanceEnum):
    """LLM 协议类型 — value 用于 URL 查找等字符串场景，不使用 auto()。"""
    OPENAI = "openai"
    ANTHROPIC = "anthropic"


class ModelInput(EnhanceEnum):
    """模型支持的输入类型（多模态能力）— 配置字段，不使用 auto()。"""
    TEXT = "text"     # 文本（基线能力，所有模型默认支持）
    IMAGE = "image"   # 图片/视觉（可读图）
    AUDIO = "audio"   # 音频
    VIDEO = "video"   # 视频（预留）


class LlmProviderType(EnhanceEnum):
    """LLM 提供商类型（公司/服务名） — value 用于 preset URL 查找，不使用 auto()。"""
    ALIYUN = "aliyun"
    ALIYUN_CODING = "aliyun_coding"
    VOLCENGINE_CODING = "volcengine_coding"
    OPENAI = "openai"
    DEEPSEEK = "deepseek"
    MIMO = "mimo"
    MIMO_TOKEN_PLAN = "mimo_token_plan"
    OPENCODE_GO = "opencode_go"
    ANTHROPIC = "anthropic"
    GOOGLE = "google"
    GT_AI_GATEWAY = "gt_ai_gateway"
    OTHER = "other"


class MessageBusTopic(EnhanceEnum):
    ROOM_MSG_ADDED = auto()            # 消息插入 store 时（含 pending）；payload: gt_room(GtRoom), gt_message(GtCoreRoomMessage)
    ROOM_MSG_CHANGED = auto()          # 消息状态变化（升级为 immediately 或被消费分配 seq）；payload: gt_room(GtRoom), gt_message(GtCoreRoomMessage)
    ROOM_STATUS_CHANGED = auto()       # 房间状态/发言人变更；payload: gt_room(GtRoom), state(RoomState), current_turn_agent_id(int|None), need_scheduling(bool)
    ROOM_ADDED = auto()                # 新房间创建（按需建控制房间）；payload: gt_room(GtRoom), team_id(int)
    AGENT_STATUS_CHANGED = auto()      # Agent 忙闲状态变更；payload: gt_agent(GtAgent), status(AgentStatus)
    AGENT_CONTAINER_STATE_CHANGED = auto()  # Agent 执行环境变更；payload: gt_agent(GtAgent), exec_env(str), current_container_id(str|None), container_name(str|None)
    AGENT_ACTIVITY_CHANGED = auto()    # Agent 活动记录变更；payload: event, data
    AGENT_MEMORY_CHANGED = auto()      # Agent 长期记忆变更（新建/更新/归档）；payload: team_id(int), agent_id(int), action(str: created|updated), memory_id(int)
    AGENT_CONTEXT_USAGE_CHANGED = auto()  # Agent 上下文用量变化；payload: team_id(int), agent_id(int), context_usage(dict)
    SCHEDULE_STATE_CHANGED = auto()    # 调度闸门状态变更；payload: schedule_state(str)
    TEAM_RELOADED = auto()             # Team 热更新完成；payload: team_id(int)
    TASK_CREATED = auto()              # 协作任务创建；payload: task(GtAgentTask)
    TASK_CHANGED = auto()              # 协作任务状态变更；payload: task(GtAgentTask), old_status(str)
    TASK_EVENT_APPENDED = auto()       # 任务事件追加（创建/流转/评论/系统推进）；payload: team_id(int), task(GtAgentTask), task_event(dict)


class RoomType(EnhanceEnum):
    PRIVATE = auto()  # 1v1 单聊模式 (Human + Agent)
    GROUP = auto()    # 多 Agent 自治群聊模式


class RoomTag(EnhanceEnum):
    """房间 `tags` 字段的取值（与 `RoomType` 正交：tags 是字符串数组，不是房间类型）。

    注意：新增此枚举时既有代码仍使用字符串字面量（如 `"DEPT"`），口径与枚举值一致；
    后续改动按需逐步改为引用枚举，不在此次范围内。
    """

    DEPT = "DEPT"        # 部门公共房间：由部门树管理，禁止重命名/删除
    CONTROL = "CONTROL"  # Operator 与某个 Agent 的私聊控制房


class SpecialAgent(EnhanceEnum):
    SYSTEM = -2    # 系统消息发送者
    OPERATOR = -1  # 人类操作者虚拟身份


# 房间读游标（`rooms.agent_read_index`）里代表「人类 Operator」的键（#516）。
#
# 该字典原先是 Agent 专用（key = 正数 Agent ID 的字符串），值语义为「下一条待读的 seq」。
# Operator 复用同一个字段与同一套语义，键取其虚拟身份 ID 的字符串 `"-1"`：
# - 不新增列 ⇒ 存量数据零迁移；
# - 正数键与 `"-1"` 天然不冲突（Agent ID 恒正，见 `SpecialAgent`）；
# - Operator 的未读 = `seq >= 游标值` 的消息条数，与 Agent 侧的判定口径完全一致。
OPERATOR_READ_INDEX_KEY = str(int(SpecialAgent.OPERATOR.value))


class RoomState(EnhanceEnum):
    INIT = auto()        # 房间初始化态：不推送事件，不持久化
    SCHEDULING = auto()  # 房间正在调度，有事件待处理
    IDLE = auto()        # 房间空闲，无更多事件


class AgentStatus(EnhanceEnum):
    ACTIVE = auto()
    IDLE   = auto()
    FAILED = auto()  # 任务执行失败
    CLOSED = auto()  # 实例被回收（重载或卸载）


class ServiceStatus(EnhanceEnum):
    """服务（进程级）生命周期状态，由 serviceUtil 注解统一维护。"""
    Idle = auto()      # 未启动
    Starting = auto()  # 启动中
    Running = auto()   # 已启动
    Stopping = auto()  # 停止中
    Stopped = auto()   # 已停止（曾启动后停止）
    Error = auto()     # 启动失败


class EmployStatus(EnhanceEnum):
    ON_BOARD = auto()   # 在职，挂载在某部门
    OFF_BOARD = auto()  # 休闲，已从部门移除


class DriverType(EnhanceEnum):
    # 对外 API/配置约定使用固定小写字符串，不使用 auto()。
    NATIVE = "native"           # 原生 OpenAI API 驱动
    CLAUDE_SDK = "claude_sdk"   # Claude Agent SDK 驱动
    TSP = "tsp"                 # TSP 协议驱动


class RoleTemplateType(EnhanceEnum):
    # 角色模板类型是对外字段约定，保存小写字符串，不使用 auto()。
    # 保留 "system" / "user" 两个固定值。
    SYSTEM = "system"   # 启动时从配置导入
    USER = "user"       # 运行时由后台创建


class ToolCategory(EnhanceEnum):
    ADMIN = auto()    # 团队管理工具
    BASIC = auto()    # 群聊协作基础工具
    READ = auto()     # 通用只读查询工具
    WRITE = auto()    # 通用写入类工具
    EXECUTE = auto()  # 通用执行/控制类工具

    @classmethod
    def from_spec(cls, spec: str) -> "ToolCategory | None":
        """解析 'Category:Xxx' 格式的类别规格字符串，返回对应的 ToolCategory。"""
        prefix, sep, category_name = spec.partition(":")
        if sep != ":" or prefix.strip().lower() != "category":
            return None
        return cls.value_of(category_name)


class ToolVisibility(EnhanceEnum):
    """工具在「独立 Function Tool」与「Console 子命令」两个入口上的可见性（2×2=4）。

    与权限面 `enabled` 正交：`enabled` 回答「这个 Agent 有没有权限」，本枚举回答
    「这个工具从哪个入口对模型可见」。两者都通过才可用。

    - `TOOL_ONLY`：只作为独立工具暴露（如 `send_chat_msg` / `console` 自身）；
    - `CONSOLE_ONLY`：只通过 console 子命令暴露（D2 隐藏模式下的管理工具）；
    - `BOTH`：两个入口都可用（双轨过渡，或 `task ls|get|update` 的转发目标）；
    - `NONE`：两个入口都不可见（临时下线）。
    """

    NONE = auto()
    TOOL_ONLY = auto()
    CONSOLE_ONLY = auto()
    BOTH = auto()

    @property
    def tool_visible(self) -> bool:
        return self in (ToolVisibility.TOOL_ONLY, ToolVisibility.BOTH)

    @property
    def console_visible(self) -> bool:
        return self in (ToolVisibility.CONSOLE_ONLY, ToolVisibility.BOTH)


class ThirdPartyServiceName(EnhanceEnum):
    """三方搜索服务名称枚举。"""
    DEEPSEEK = "deepseek"
    XIAOMI_MIMO = "xiaomi_mimo"


class SystemConfigKey(EnhanceEnum):
    """系统配置项的 key 枚举。"""
    # DB 中 key 字段是稳定字符串，不使用 auto()。
    WORKING_DIRECTORY = "working_directory"  # 系统级别工作目录


class AgentHistoryTag(EnhanceEnum):
    ROOM_TURN_BEGIN = auto()
    ROOM_TURN_FINISH = auto()
    COMPACT_SUMMARY = auto()
    SELF_INTERRUPT = auto()  # 该 TOOL/INIT 条目由自中断工具产生，重启后自动标记为成功


class AgentHistoryStatus(EnhanceEnum):
    INIT = auto()
    SUCCESS = auto()
    FAILED = auto()
    CANCELLED = auto()


class AgentActivityType(EnhanceEnum):
    LLM_INFER = auto()
    TOOL_CALL = auto()
    COMPACT = auto()
    AGENT_STATE = auto()
    REASONING = auto()      # 思考内容（reasoning_content）
    CHAT_REPLY = auto()     # 直接发言（有 content 但无 tool_calls）
    MESSAGE_RECEIVED = auto()  # 收到房间消息
    TASK_RECEIVED = auto()     # 收到协作任务提醒


class AgentActivityStatus(EnhanceEnum):
    STARTED = auto()
    SUCCEEDED = auto()
    FAILED = auto()
    CANCELLED = auto()


class InferRequestStateType(EnhanceEnum):
    RETRY_SCHEDULED = auto()
    RETRYING = auto()


class LlmErrorCategory(EnhanceEnum):
    CONTEXT_WINDOW  = auto()  # 上下文超长（确定性失败）
    AUTH_ERROR      = auto()  # 认证失败
    INVALID_REQUEST = auto()  # 请求参数有误
    CONTENT_POLICY  = auto()  # 内容策略违规
    RATE_LIMITED    = auto()  # 限流
    SERVER_ERROR    = auto()  # 服务端 5xx
    NETWORK_ERROR   = auto()  # 连接/超时
    UNKNOWN         = auto()  # 未分类


class TaskStatus(EnhanceEnum):
    """协作任务状态枚举。

    `WAIT_REVIEW` / `REVIEWING` 是一对**同阶段两态**（#466）：棒交到审核节点 `READY`
    ⇒ `WAIT_REVIEW`（待验收，尚未认领）；审核人认领、节点转 `ACTIVE` ⇒ `REVIEWING`
    （验收中）。`REVIEWING` 的值不变，但语义从「待验收」收窄为「验收中」——这也是
    修「认领验收时时间线显示『待验收 → 待验收』」的根因（原实现两态共用一个值）。
    """
    TODO        = "TODO"
    PENDING     = "PENDING"
    IN_PROGRESS = "IN_PROGRESS"
    WAIT_REVIEW = "WAIT_REVIEW"
    ON_HOLD     = "ON_HOLD"
    REVIEWING   = "REVIEWING"
    DONE        = "DONE"
    CANCELLED   = "CANCELLED"


class TaskPriority(EnhanceEnum):
    """协作任务优先级枚举。"""
    HIGH   = "HIGH"
    NORMAL = "NORMAL"
    LOW    = "LOW"


# ---------------------------------------------------------------------------
# 任务系统 v3：单棒接力工作流（节点链）
# ---------------------------------------------------------------------------

class StageNodeType(EnhanceEnum):
    """工作流节点类型（v3）。

    顶层 `TaskStatus` 由「棒落在哪类节点 + 该节点的局部状态」映射得出（#466）：
    `EXECUTION → IN_PROGRESS`；`REVIEW` + `READY` → `WAIT_REVIEW`（待验收）、
    `REVIEW` + `ACTIVE` → `REVIEWING`（验收中）。见
    `docs/design/2026-11-14-agent-task-system-v3/step2_technical.md` §4.1。
    """
    EXECUTION = "EXECUTION"   # 执行节点（映射 IN_PROGRESS）
    REVIEW    = "REVIEW"      # 审核节点（READY→WAIT_REVIEW / ACTIVE→REVIEWING；认领后任何人均不可删除）


class StageStatus(EnhanceEnum):
    """工作流节点**局部**状态（与顶层 TaskStatus 正交）。"""
    WAITING  = "WAITING"    # 尚未轮到（stage_index > current_stage，或依赖闸门未放行）
    READY    = "READY"      # 轮到、**尚未认领开工**（stage_index == current_stage）
    ACTIVE   = "ACTIVE"     # **已被认领、正在做**（本单沿用 ACTIVE，不引入 RUNNING）
    APPROVED = "APPROVED"   # 本轮已交棒通过（stage_index < current_stage，或全部完成）


class TaskEventAction(EnhanceEnum):
    """任务事件的动作类型（v3 新增列 `agent_task_events.action_type`）。

    为什么要单独一列：`from_status`/`to_status` 无法区分同态流转
    （`REVIEWING → REVIEWING` 的「打回到前一个审核节点」与「交棒给下一个审核节点」
    四个字段完全一样），时间线读起来是歧义句。历史事件该列为 NULL。
    """
    CREATED        = "CREATED"
    CLAIM          = "CLAIM"
    ADVANCE        = "ADVANCE"
    REJECT         = "REJECT"
    HOLD           = "HOLD"
    RESUME         = "RESUME"
    CANCEL         = "CANCEL"
    AUTO_TODO      = "AUTO_TODO"
    STAGE_ADD      = "STAGE_ADD"
    STAGE_REMOVE   = "STAGE_REMOVE"
    STAGE_REASSIGN = "STAGE_REASSIGN"
    COMMENT        = "COMMENT"


# 单任务节点数上限：防止 Agent 异常循环「后置加签」把工作流撑到无法收敛
# （step2_technical.md §6.2）。超限时由 taskService 拒绝 `append_stages`。
MAX_TASK_STAGES = 20


# `update_agent / update_dept / update_room` 的 `clear_fields` 白名单（#196 PATCH 下沉）。
#
# 与 #181 的 `ClearField`（已在 Agent 任务接口统一 #417 中随 `clear_fields` 一起删除）
# 同一套「Literal → frozenset 派生」口径。三张表**分开**而不是共用一个，是因为它们描述的是
# **不同工具**的可清除面：合成一个大集合后，`update_agent(clear_fields=["max_rounds"])`
# 这种跨工具的错配就只能靠服务层各自再拦一遍，白名单就不再是「这一个工具能清什么」
# 的事实源。分开后每个 Literal 就是该工具面上的完整答案。
#
# 语义口径（draft §2.2 字段级语义表）：清除 = 回到「没有这层覆盖」的状态，
# 不是写一个空值。各字段的落库形态由对应 save 工具实现决定。
AgentClearField = Literal["model", "allow_tools", "allow_skills"]
ALLOWED_AGENT_CLEAR_FIELDS: frozenset[str] = frozenset(get_args(AgentClearField))

DeptClearField = Literal["parent_name"]
ALLOWED_DEPT_CLEAR_FIELDS: frozenset[str] = frozenset(get_args(DeptClearField))

RoomClearField = Literal["initial_topic", "max_rounds"]
ALLOWED_ROOM_CLEAR_FIELDS: frozenset[str] = frozenset(get_args(RoomClearField))


# 面向 Agent 呈现任务事件时的**单条内容**截断长度（Operator 2026-10-26 定调）：
# 所有「注入 / 展示」事件内容的路径（任务通知注入、get_task_detail、list_task_events，
# 以及由事件派生的 last_note / current_block_reason）都按此长度截断，超出部分丢弃并加省略标记；
# 唯一例外是 get_task_event（按事件 id 取单条），返回完整原文。
EVENT_CONTENT_MAX_CHARS = 100

# 事件内容被截断时统一追加的省略标记（全仓单一口径，勿各写一套）。
EVENT_TRUNCATED_SUFFIX = "…(已截断)"



class MemoryStarLevel(EnhanceEnum):
    """长期记忆星标级别。

    对外字段约定：保留固定小写字符串 value，不使用 auto()。

    注意口径差异（勿混用）：
    - **DB 与 JSON**：`EnumField.db_value()` 存的是枚举 **name**（NONE/TITLE/SUMMARY），
      `jsonUtil.json_dump` 遇到 Enum 也输出 **name** —— 所以落库值、工具返回值、
      HTTP 接口返回的 `star_level` 全是**大写**，前端与测试断言必须按大写比较。
    - **模板**：`system_prompt.j2` 里读 `mem.star_level.value`，拿到的是这里的**小写** value。
    """
    NONE    = "none"     # 普通记忆，不进入 System Prompt
    TITLE   = "title"    # 标题级星标：Agent 始终知道主题与 ID 存在
    SUMMARY = "summary"  # 概要级星标：ID、标题与核心结论始终浮现在提示词中


class MemoryStatus(EnhanceEnum):
    """长期记忆状态（DB / JSON 口径同为枚举 name：ACTIVE / ARCHIVED）。"""
    ACTIVE   = "active"    # 活跃：参与列表、检索与星标快照
    ARCHIVED = "archived"  # 已归档：自动剥离星标，不参与检索；仅按 ID 读取或前端查阅


# ---- 长期记忆校验与配额（集中在此，调整无需迁移表结构）----

# 标题上限：单行主题标题（去首尾空白后非空、不含换行）
MEMORY_TITLE_MAX_CHARS = 80
# 概要上限：单句结论概要（去首尾空白后非空、不含换行）——
# 面向 AI 的目标水位，写进提示词 / 工具说明；实际落库还允许加下面的存储宽限。
MEMORY_SUMMARY_MAX_CHARS = 100
# 概要存储宽限：AI 对长度感知不强，允许超出上述上限不超过该值仍可落库
MEMORY_SUMMARY_GRACE_CHARS = 20
# 正文上限：完整可执行正文（面向 AI 的上限，写进提示词 / 工具说明）
MEMORY_CONTENT_MAX_CHARS = 1000
# 正文存储宽限：AI 对长度感知不强，允许超出上述上限不超过该值仍可落库
MEMORY_CONTENT_GRACE_CHARS = 100
# 标签数量上限
MEMORY_TAGS_MAX_COUNT = 5
# 单个标签长度上限
MEMORY_TAG_MAX_CHARS = 24
# 单 Agent 活跃星标总上限（TITLE + SUMMARY）
MEMORY_STAR_TOTAL_LIMIT = 12
# 其中 SUMMARY 级星标上限
MEMORY_STAR_SUMMARY_LIMIT = 6

# `memory_search` 的 limit 边界（防止 Agent 传入极端值把整库拉出来）
MEMORY_SEARCH_LIMIT_MIN = 1
MEMORY_SEARCH_LIMIT_MAX = 20
MEMORY_SEARCH_LIMIT_DEFAULT = 5

# `extract_snippet` 命中窗口：命中关键词前 / 后各截取的字符数
MEMORY_SNIPPET_PREFIX_CHARS = 40
MEMORY_SNIPPET_SUFFIX_CHARS = 80
# 片段被截断时首尾追加的省略号
MEMORY_SNIPPET_ELLIPSIS = "…"

# 多关键词检索字段权重（title / tags / summary / content）
MEMORY_SEARCH_WEIGHT_TITLE = 4
MEMORY_SEARCH_WEIGHT_TAGS = 3
MEMORY_SEARCH_WEIGHT_SUMMARY = 2
MEMORY_SEARCH_WEIGHT_CONTENT = 1


class ScheduleJobType(EnhanceEnum):
    """Agent 调度任务类型枚举。

    注意与协作任务（`GtAgentTask` / `TaskStatus`）区分：本枚举描述的是
    scheduler 投递给 Agent 的**执行单元**，不是协作任务本体。
    TODO_TASK 指「由协作任务驱动的调度任务」，值名保留历史叫法（Operator 11-03 决定）。
    """
    ROOM_MESSAGE = auto()
    TODO_TASK = auto()  # 协作任务驱动（Agent 间结构化任务）


class ScheduleJobStatus(EnhanceEnum):
    """Agent 调度任务状态枚举。"""
    PENDING = auto()      # 待处理
    RUNNING = auto()      # 正在处理
    COMPLETED = auto()    # 已完成
    FAILED = auto()       # 失败
    CANCELLED = auto()    # 被人工停止


class TurnStepResult(EnhanceEnum):
    """Turn 内部单步推进结果枚举。"""
    TURN_DONE = auto()                      # finish 类工具执行成功，turn 结束
    TOOL_EXECUTE_SUCCESS = auto()           # 非 finish 工具执行成功，turn 继续推进
    TOOL_EXECUTE_FAILED_FINISH = auto()     # finish 类工具执行失败
    LLM_OUTPUT_ERROR = auto()               # 模型输出格式异常（如将 tool call 写入 content 字段）
    LLM_OUTPUT_NO_ACTION = auto()           # 模型输出纯文本，无工具调用
    LLM_OUTPUT_TOOL_CALLS = auto()          # 模型生成了 tool_calls，待执行


class ScheduleState(EnhanceEnum):
    """调度闸门状态。"""
    STOPPED = auto()    # 调度未开启或已显式停止
    BLOCKED = auto()    # 前置条件不满足（如未配置 LLM）
    RUNNING = auto()    # 允许房间激活、创建 task、启动 consumer


class ExecEnv(EnhanceEnum):
    """Agent 当前执行环境。

    只存在于 Driver 内存，不落库：后端重启后一律回到宿主（外部容器无法可靠恢复，
    避免出现「DB 说在容器、实际不在」）。对外字段约定使用固定小写字符串。
    """
    HOST = "host"
    CONTAINER = "container"


# ─────────────────────────────────────────────────────────────────────────────
# Docker 容器化 Agent 沙箱 —— 运行参数（本版不支持用户配置，全部硬编码）
# 设计依据：docs/design/2026-10-31-docker-agent-sandbox/step2_technical.md §3.1
# ─────────────────────────────────────────────────────────────────────────────

class ContainerArch(EnhanceEnum):
    """容器镜像架构（决定注入哪份 Linux gtsp 产物）。

    只保留 Docker 实际会返回并支持的两种；`x86_64` / `aarch64` 等别名由
    `appPaths.normalize_container_arch` 在进入本枚举前归一化。
    """
    AMD64 = "amd64"
    ARM64 = "arm64"


class ContainerState(EnhanceEnum):
    """容器状态。

    对外字段约定：保存固定小写字符串，不使用 auto() —— 前端与工具返回值直接
    展示这些值，改动会破坏协议。

    前七个直接透传 Docker inspect 的 `State.Status` 原值，不做归一化；
    `MISSING` / `UNKNOWN` 是本系统补的哨兵值，用于「查不到」和「查失败」两种情形。
    """
    CREATED = "created"
    RUNNING = "running"
    EXITED = "exited"
    PAUSED = "paused"
    RESTARTING = "restarting"
    REMOVING = "removing"
    DEAD = "dead"
    MISSING = "missing"   # 容器不存在（外部删除 / 预记录尚未真正创建）
    UNKNOWN = "unknown"   # inspect 本身失败（Docker 不可用、超时等），不能据此判定容器已丢


# 自建容器默认镜像。只做参数默认值，不做成系统配置项。
DEFAULT_CONTAINER_IMAGE = "ubuntu:24.04"

# 单个 Agent 自建容器上限（含创建中的预记录与已停止的；外部容器不占配额）
MAX_CONTAINERS_PER_AGENT = 3

# 容器说明（note）长度上限（字符数，不是字节数）。超长**报错**、不截断：
# 静默裁剪会让 Agent 以为自己写下的说明被保存了，实际丢了一半，且无法从返回里察觉。
MAX_CONTAINER_NOTE_LENGTH = 200

# 创建容器超时（秒）
CONTAINER_CREATE_TIMEOUT_SEC = 60

# 进入容器与 gtsp 握手超时（秒）
CONTAINER_ENTER_TIMEOUT_SEC = 60

# docker 可执行文件缺失。跨 service / util 共享：argv 构造在 util 层就能发现
# 这个问题，不能为了同一个错误码再让 util 反向依赖 service。
ERROR_DOCKER_CLI_NOT_FOUND = "docker_cli_not_found"

# docker inspect 状态查询超时（秒）：必须短，避免状态查询阻塞工具调用
CONTAINER_INSPECT_TIMEOUT_SEC = 3

# 容器内固定二进制注入路径。/tmp 必须已存在且可写（docker cp 不补父目录），
# 缺失或不可写时按失败处理，本版不做兜底。
CONTAINER_GTSP_PATH = "/tmp/gtsp"

# 容器内日志目录（显式传给 gtsp 的 --log-path，必须是容器内可写路径）。
# 不能取 /tmp/gtsp/logs：/tmp/gtsp 是二进制文件，gtsp 对日志目录做 MkdirAll 会失败。
CONTAINER_LOG_DIR = "/tmp/gtsp-logs"

# Label 键：记录归属校验用。按容器名清理预记录前必须校验该 label 与期望值一致，
# 否则绝不 docker rm -f——避免误删宿主上同名的外部容器（设计文档 §3.5）。
CONTAINER_LABEL_RECORD_ID = "com.togospace.container_record_id"

# 自建容器内的两个挂载点
CONTAINER_SELF_MOUNT_PATH = "/workspace/self"
CONTAINER_SHARED_MOUNT_PATH = "/workspace/team_shared"

# ── Agent 头像（#517 引入，#518 改为「形态 + 载荷」字符串）────────────────────────
#
# **命名契约（三处一个名字，2026-12-09 小马哥拍定）**：
#   DB 列 = `avatar`、API 响应字段 = `avatar`、前端 props / store = `avatar`。
#   不许出现「两名一实」（例如库里叫 avatar、接口叫 avatar_index）：同一个概念在层与层
#   之间换名字，下一个人就得靠猜，且序列化漏字段这类 bug 会变得不可 grep。
#
# **规范形唯一（#518 追加要求）**：`builtin` 的编号统一补零到 3 位（`builtin:044`）。
#   非补零写法（`builtin:44` / `builtin:1`）**合法但会被归一** —— 即在写库前
#   `_normalize_avatar_ref` 转成规范形，而不是拒收：外部调用方不该被迫知道补零约定，
#   而库里必须只有一种写法。二选一取「归一」，理由见 `agentController._normalize_avatar_ref`。
#
# 存储形态：`agents.avatar` 是**可空 TEXT**，值为 `<kind>:<payload>`
#   * `NULL`          = **未设置** ⇒ 前端沿用「按 name 哈希」的老展示规则
#   * `builtin:044`   = 内置素材（`frontend/public/avatars/NNN.png`，编号补零 3 位）
#   * `user:<id>` / `url:<...>` = 未来形态，本版**尚未实现**
# 「未设置」与「显式设为某个内置素材」必须是两个状态，所以不能用空串/0 代替 NULL；
# 空串是**非法值**（写入被拒），不是「未设置」的第二种写法。
#
# 为什么是带前缀的字符串而不是整数下标（#518，Operator 判定）：
#   整数只能表达「第几张内置图」，加不了「用户自选/上传」这类新形态；而且以后两种形态
#   共用同一个数字空间时，「60」到底指内置还是用户的自选图无法区分。前缀编码把
#   **形态**和**载荷**分开表达，新增形态不需要再改列。
#
# 编码空间能容纳未来形态，但**写入校验只放行已实现的 kind**（当前仅 `builtin`）：
# 存进一个前端渲染不出来的形态等于写坏数据，等该形态真的实现时再往白名单加一项。
AVATAR_KIND_BUILTIN = "builtin"

# 内置素材编号区间：对应 `frontend/public/avatars/NNN.png`（1..116）。
# 前端 `frontend/src/avatarRef.ts` 的同名常量是它的镜像，改素材时两边一起改。
AVATAR_INDEX_MIN = 1
AVATAR_INDEX_MAX = 116

# `avatar` 整串的最大长度（防御性上限）。当前最长合法值 `builtin:116` 只有 11 字符。
AVATAR_REF_MAX_LEN = 64
