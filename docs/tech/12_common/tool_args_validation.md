# 工具参数校验：`null` 的处置（#195 / #359 / #461）

> 本文承接原 `src/service/funcToolService/toolArgsValidation.py` 里 `_is_ignorable_null` 的 docstring
> （2026-11-25 #359 曾把函数头 72 行压成 5 行、历史搬到本文）。
> **`#461` 之后该函数已删除**，本文改为记录「现行口径」+「它为什么曾经存在、为什么可以删」。

## 1. 现行口径：两条入口同一标准，`null` 只由 schema 说了算

| 路径 | 入口 | `null` 处置 |
| --- | --- | --- |
| 本地路径 | `func=`（schema 由本仓库 `python_type_to_json_schema` / TypeAdapter 生成） | 严格：schema 没声明 `null` ⇒ 拒 |
| 外部路径 | `schema=`（调用方传入，目前唯一调用方 `tspDriver._execute_tsp_tool`） | **同一标准**：schema 没声明 `null` ⇒ 拒 |

`validate_tool_args` 里**没有任何 null 特例分支**：`errors = list(validator.iter_errors(args))`，
其余逻辑只做「错误 → 中文文案」的翻译。

## 2. 为什么本地路径必须严格（#195 根因，仍然有效）

豁免成立的前提是「schema 里表达不出 `null` 的合法性」。这条前提在 #195 之前是真的：
`python_type_to_json_schema` 把 `Optional[T]` 剥成 `T`，于是 `{"timezone": null}` 只能靠豁免放行。

但豁免面按**「是否必填」**切，而 `null` 合法性该按**「注解是否含 None」**切 —— 两条线不重合的地方
就是 19 个注解不含 None 的字段（`create_task.description` / `.note` / `list_tasks.open_only` …）。
它们本不该接受 `null`，却被一并放行，一路撞到 `NOT NULL constraint failed`，用户看到裸数据库错误。

⇒ 正确修法是让 schema 表达 nullability（#195 换成 TypeAdapter，`Optional[T]` → `type: [T, "null"]`），
**豁免随之失去存在理由**。「把豁免面再收窄一点」是错方向：它治的是症状（哪一类错误被吃掉），
不是病因（schema 不知道自己能不能 `null`）。

## 3. 历史：外部路径为什么曾经保留豁免（B1，38 打回）

当时 gtsp 的 schema **一个 null 分支都没有**（v0.4.19：11 工具 / 39 property / 26 个「非必填但无 null」，
直连实测 14/26 **ACCEPT** null，如 `read_file.encoding`、`grep_search.path`）。若按 schema 严格，
就会把「对端本来就接受的合法写法」打死 —— 这就是 38 报的阻断项 B1。

当时的处置是**按「schema 来源」分流**（不是按「字段是否必填」）：外部路径放过「单个非必填字段整体为
`null`」，其余全拒。分流依据是来源，因为「必填与否决定键能否省略，注解是否含 null 决定值能否为 null」，
两者正交。

### 3.1 豁免面必须恰好是「路径长度为 1 的字段」（H1 + H2，38 两轮打回）

`absolute_path` 长度决定「错在哪一层」，三者必须分开处理：

| `len(path)` | 含义 | 当时的处置 |
| --- | --- | --- |
| `0` | **根节点**：整份参数不是对象（`function_args` 字面量就是 `null`）| **必须报错**（H1）|
| `1` | 单个参数整体为 `null` | 非必填 ⇒ 豁免；必填 ⇒ 报错 |
| `≥2` | **容器元素级** `null`（`{"tags": [null]}`、`{"a":{"b":null}}`）| **必须报错**（H2）|

- **H1**：只判 `instance is None` 时，根节点的 `type: object` 错误（`path=[]`、`instance=None`）
  落到 `return True` 被豁免 ⇒ `func(**None)` ⇒ 英文原话 + 无 `error_code`。实测修前 37 个工具喂
  `'null'` **全漏**。
- **H2**：只补 `if not path` 后 `len(path) >= 2` 仍落到 `return True`：`{"depends_on": [null]}`
  被豁免 ⇒ `int(None)`；TSP 远端更严重——**非法参数已越过进程边界发给对端**。

这两条边界在 `#461` 之后由 schema 自己保证（`items` 不含 null ⇒ 元素 null 报 `type` 错；
根节点 `type: object` ⇒ 拒），判据仍留在
`tests/unit/service/funcToolService/test_tool_schema_nullable_tsp.py` §④ 与
`test_tool_args_validation.py` 的 H1/H2 组。

## 4. `#461`：豁免为什么可以删（评估读数）

`#456` 把 TeamAgent 对齐到能表达 null 的 gtsp（TSP dev `4979554`）后：

| 读数 | 值 |
| --- | --- |
| 真实 fixture 形态 | 11 工具 / **43** property；「非必填但 schema 不可空」= **0 个**（所有非必填字段都已声明可空、所有不可空字段都必填）|
| 56 条 null 注入输入（43 字段 + 11 根节点 + 2 元素级），逐条比对「豁免开 vs 豁免关」| **差异 0 条** |
| 给 `_is_ignorable_null` 装计数器跑同样 56 条 | 调用 **26** 次，**返回 True = 0 次**（从未生效，不是「很少生效」）|
| 删掉豁免后全量 `pytest tests` | 仅本主题下 2 条「按来源分流」旧判据红，其余全绿 |

⇒ 结论：**删除**。判据是「保留则必须能指认它现在还在挡哪条输入」——一个都指认不出；
而留着它的方向性风险是**漏报**：将来外部 schema 出现「非可空 · 非必填」字段时，
本地会静默放过本该被拒的 `null`（漏报比误报危险：错误被推迟到对端，报错更远、更贵）。

### 4.1 删除后唯一会变的一格（口径变更，速查）

| 输入形态 | 之前 | 之后 | 判定 |
| --- | --- | --- | --- |
| 可空字段传 `null` | ACCEPT | ACCEPT | 无变化（schema 层就放行）|
| **非可空但非必填**字段传 `null` | ACCEPT（靠豁免）| **REJECT** | **更严**（且更严是对的）；真实 schema 上不可达（0 个此类字段），判据用合成 schema 钉 |
| 根对象为 `null` | REJECT | REJECT | 无变化 |
| 数组元素为 `null` | REJECT | REJECT | 无变化 |
| `enum` 型可空字段（`timeout_action`）`null` | ACCEPT | ACCEPT | 无变化（`enum`/`type` 含 null）|
| 必填字段传 `null` | REJECT | REJECT | 无变化 |

### 4.2 残余风险（已知前提，不是待办）

删除后本仓库对「外部 schema」**100% 信任 schema**。若将来接第三方 TSP 服务端，或其 schema
生成器表达不出 nullability 却在运行时接受 `null`，会重新出现 B1 形态的误杀。
缓解路径是**版本/能力协商**（声明「本端 schema 是否可表达 null」），**不是**退回
「按字段是否必填放行」——后者会把 19 个注解不含 None 的本地字段一起放过（§2 的病根）。

## 5. `validate_tool_args` 的参数语义与失败返回

```python
validate_tool_args(tool_name, args, *, func=None, schema=None) -> dict | None
```

| 参数 | 语义 |
| --- | --- |
| `tool_name` | 工具名，仅用于日志与错误文案 |
| `args` | `json.loads(function_args)` 的结果（正常是 dict；模型给 `[]` / `5` 时也可能不是 dict，那本身就该被 schema 的 `type: object` 拦下） |
| `func` | 本地工具的可调用对象；给了就按身份缓存取 schema |
| `schema` | 已解析好的 schema（TSP 远端路径用）。**给了就不再用 `func`** |

返回值：通过返回 `None`；不通过返回结构化失败返回体
`{"success": False, "error_code": "invalid_tool_args", "message": <字段级>}`。
schema 不可用（取不到 / 非法）时也返回 `None`（warning 已由取 schema 的函数记过）。
