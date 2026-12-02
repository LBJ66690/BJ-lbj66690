# R14-01 数据库架构审计

审计日期 2026-12-02（Asia/Shanghai）。源码提交 `72d271de89dfddb2180f673876ac7a215e0fa8e2`，分支 `codex/guizhou-travel-r13-natural-conversation`。

| 核对范围 | 状态 | 证据 |
| --- | --- | --- |
| 正式 SQLite Schema、索引、外键和版本 | PASS | 源码及真实 SQLite 内存重放 |
| 迁移版本和合成旧数据保留 | PASS | 现有 `repository.migrate`，`0/1/2/3 → 4`、`4 → 4`，版本 5 拒绝 |
| 存储调用链、数据形态及所有权 | 已核对 | 源码静态审计。局部并发、跨重启和边界行为按下文的验证范围解读 |
| 正式环境实际数据、文件备份恢复、供应商数据分布 | NOT_RUN | 本次仅连接 `:memory:`，探针不启动服务 |
| R14 新契约 | 提案 | 拟复用现有表及形态。供应商字段须等真实接口核验 |

## 初始化和迁移

- 正式 HTTP 服务在 lifespan 中调用 `_open_application`。数据目录下使用 `travel.sqlite3`。`prepare_database` 只读检查已有数据库版本，旧库先备份，匹配版本跳过备份，新文件由 `TravelApplication` 初始化，超过支持版本拒绝启动。`TripRepository.__init__` 执行基础 `state.sql`，随后 `repository.migrate` 更新 `PRAGMA user_version`。readiness 重新检查版本。参见 [backend/app.py:335](../../../backend/app.py#L335)、[backend/app.py:380](../../../backend/app.py#L380)、[backend/repository.py:5](../../../backend/repository.py#L5)、[travel_state_app.py:43](../../../travel_state_app.py#L43)、[scripts/phase2/database.py:77](../../../scripts/phase2/database.py#L77)。
- `state.sql` 定义基础九表及两个非唯一索引，使用 `CREATE … IF NOT EXISTS`。迁移在 `BEGIN IMMEDIATE` 中读取版本并推进，`0` 建 `conversations`，`0/1` 执行 `migrate_chat`，`0/1/2` 执行 `migrate_memory`，`0/1/2/3` 执行 `migrate_choices` 并置 `4`。版本 `4` 直接返回。基础 DDL 复用与 `user_version` 迁移是两个执行边界。参见 [state.sql:1](../../../contracts/travel_agent/v1/state.sql#L1)、[backend/repository.py:9](../../../backend/repository.py#L9)、[backend/agent_storage.py:22](../../../backend/agent_storage.py#L22)。
- 每次 DB 操作通过连接上下文设置 `sqlite3.Row`、`foreign_keys=ON`、`timeout=8`、`isolation_level=None`。写事务显式 `BEGIN IMMEDIATE`，成功提交、异常回滚。外部查询与事件逐次持久化位于各自事务，模型及供应商等待不占用整轮数据库事务。参见 [travel_state_app.py:51](../../../travel_state_app.py#L51)、[backend/agent_storage.py:505](../../../backend/agent_storage.py#L505)、[backend/agent_service.py:526](../../../backend/agent_service.py#L526)。

## 全部 17 张表

字段类型中的 `T`、`I`、`R`、`B` 分别表示 `TEXT`、`INTEGER`、`REAL`、`BLOB`。`?` 表示 SQLite DDL 没有声明 `NOT NULL`，包括六张迁移表的普通 rowid `TEXT PRIMARY KEY`。表中其余字段均为 `NOT NULL`，未显示默认值的列均无显式 `DEFAULT`。

| 表 | 全部字段 | 主键、唯一性与 CHECK | 外键 | DDL |
| --- | --- | --- | --- | --- |
| `accounts` | `owner_id T, username T, salt B, password_hash B` | PK `owner_id`。UQ `username` | — | [state.sql:3](../../../contracts/travel_agent/v1/state.sql#L3) |
| `auth_sessions` | `token_hash T, owner_id T, expires_at I` | PK `token_hash` | `owner_id → accounts.owner_id` | [state.sql:10](../../../contracts/travel_agent/v1/state.sql#L10) |
| `preferences` | `owner_id T, fields_json T` | PK `owner_id` | `owner_id → accounts.owner_id` | [state.sql:16](../../../contracts/travel_agent/v1/state.sql#L16) |
| `consents` | `owner_id T, authorized I, enabled I, fields_json T, updated_at T` | PK `owner_id`。两个布尔列分别限制 `0/1` | `owner_id → accounts.owner_id` | [state.sql:21](../../../contracts/travel_agent/v1/state.sql#L21) |
| `trips` | `trip_id T, owner_id T?` | PK `trip_id` | `owner_id → accounts.owner_id` | [state.sql:29](../../../contracts/travel_agent/v1/state.sql#L29) |
| `trip_versions` | `trip_id T, revision I, schema_version T, payload_json T` | PK `(trip_id, revision)`。`revision >= 1` | `trip_id → trips.trip_id` | [state.sql:34](../../../contracts/travel_agent/v1/state.sql#L34) |
| `save_keys` | `owner_id T, request_key T, draft_id T, trip_id T, revision I` | PK `(owner_id, request_key)` | `owner_id → accounts.owner_id`。`(trip_id, revision) → trip_versions(trip_id, revision)` | [state.sql:42](../../../contracts/travel_agent/v1/state.sql#L42) |
| `planning_drafts` | `draft_id T, owner_id T, expires_at I, payload_json T` | PK `draft_id` | `owner_id → accounts.owner_id` | [state.sql:53](../../../contracts/travel_agent/v1/state.sql#L53) |
| `recheck_runs` | `run_id T, owner_id T, trip_id T, base_revision I, fact_key T, trigger T, status T, created_at T, reusable_until T, decision_key T?, declined I DEFAULT 0, result_json T?` | PK `run_id`。`status ∈ {running,done}`，`declined ∈ {0,1}` | `owner_id → accounts.owner_id`。`(trip_id, base_revision) → trip_versions(trip_id, revision)` | [state.sql:61](../../../contracts/travel_agent/v1/state.sql#L61) |
| `conversations` | `id T?, owner_id T, title T, created_at T, deleted_at T?` | PK `id` | `owner_id → accounts.owner_id` | [repository.py:19](../../../backend/repository.py#L19)、[agent_storage.py:59](../../../backend/agent_storage.py#L59) |
| `messages` | `id T?, conversation_id T, role T, content T, created_at T, uses_preferences I DEFAULT 0` | PK `id`。`role ∈ {user,assistant}` | `conversation_id → conversations.id` | [agent_storage.py:24](../../../backend/agent_storage.py#L24)、[agent_storage.py:56](../../../backend/agent_storage.py#L56) |
| `runs` | `id T?, conversation_id T, owner_id T, message_id T, client_request_id T, request_text T, state T, created_at T, result_json T?, request_options T?, memory_version I?` | PK `id`。UQ `(owner_id, conversation_id, client_request_id)` | `conversation_id → conversations.id`。`owner_id → accounts.owner_id`。`message_id → messages.id` | [agent_storage.py:32](../../../backend/agent_storage.py#L32)、[agent_storage.py:57](../../../backend/agent_storage.py#L57) |
| `run_events` | `run_id T, seq I, created_at T, type T, payload T` | PK `(run_id, seq)` | `run_id → runs.id` | [agent_storage.py:43](../../../backend/agent_storage.py#L43) |
| `conversation_state` | `conversation_id T?, version I, state_json T` | PK `conversation_id` | `conversation_id → conversations.id` | [agent_storage.py:52](../../../backend/agent_storage.py#L52) |
| `preference_versions` | `owner_id T?, version I` | PK `owner_id` | `owner_id → accounts.owner_id` | [agent_storage.py:60](../../../backend/agent_storage.py#L60) |
| `preference_audit` | `owner_id T, version I, action T, created_at T` | PK `(owner_id, version)` | `owner_id → accounts.owner_id` | [agent_storage.py:63](../../../backend/agent_storage.py#L63) |
| `taxi_choice_contexts` | `id T?, owner_id T, conversation_id T, turn T, expires_at R, args_json T, options_json T, chosen_id T?` | PK `id` | `owner_id → accounts.owner_id`。`conversation_id → conversations.id` | [agent_storage.py:70](../../../backend/agent_storage.py#L70) |

每张表的主键产生 `sqlite_autoindex_<表名>_1`。另有 `sqlite_autoindex_accounts_2(username)` 和 `sqlite_autoindex_runs_2(owner_id,conversation_id,client_request_id)`，共 19 个自动索引。六个显式索引均非唯一。

| 索引 | 表和索引列 |
| --- | --- |
| `planning_drafts_expiry` | `planning_drafts(expires_at)` |
| `recheck_run_scope` | `recheck_runs(owner_id, trip_id, base_revision, fact_key, reusable_until)` |
| `idx_conversations_owner_id` | `conversations(owner_id)` |
| `idx_messages_conversation` | `messages(conversation_id, created_at, id)` |
| `idx_runs_conversation` | `runs(conversation_id, state)` |
| `idx_taxi_choice_expiry` | `taxi_choice_contexts(expires_at)` |

账户一对多会话、鉴权令牌、行程、草稿与执行。账户对偏好、授权和版本计数均至多一行，偏好审计按账户和版本可多行。会话一对多消息、运行及打车选择上下文，对状态快照至多一行。一个用户消息可对应多条运行，例如重新生成。一个运行有多条按序事件。行程有多个版本。版本关联幂等收据和事实复核。所有声明外键的更新与删除动作均为 SQLite 默认 `NO ACTION`。会话、运行与消息之间的所有权路径依赖应用检查，当前外键仅约束各 ID 的存在性。`save_keys.draft_id` 是可保存草稿或变更提案引用，`taxi_choice_contexts.turn` 是轮次引用，两者均为普通字段。参见 [backend/agent_storage.py:149](../../../backend/agent_storage.py#L149)、[backend/agent_storage.py:401](../../../backend/agent_storage.py#L401)、[travel_patch.py:226](../../../travel_patch.py#L226)。

## 状态、执行、候选和证据

| 领域 | 当前持久化和事务行为 | 源码 |
| --- | --- | --- |
| 用户、登录和偏好 | `accounts` 保存 PBKDF2 哈希及随机盐。`auth_sessions` 保存令牌哈希及秒级过期，退出删除登录记录。偏好 `preferences` 受 `consents` 控制，v2 写入在同一事务校验期望版本并维护 `preference_versions` 和 `preference_audit`。 | [travel_state_app.py:120](../../../travel_state_app.py#L120)、[backend/agent/memory.py:505](../../../backend/agent/memory.py#L505) |
| Chat 和 Travel State | `start` 按 owner、conversation、client request 查幂等记录，比对原文字和选项，冲突拒绝。检查同会话运行中状态，原子写状态、用户消息、running 行和首条事件。`state_json` 保存 `slots`、旅行上下文、待确认条件、候选引用、表单建议和任务状态。第一次读缺失状态时从用户消息重建。打开轻量预览会话的 `SessionContext` 另存 `TravelApplication._sessions` 内存。 | [backend/agent_storage.py:81](../../../backend/agent_storage.py#L81)、[backend/agent_storage.py:176](../../../backend/agent_storage.py#L176)、[backend/agent_storage.py:342](../../../backend/agent_storage.py#L342)、[travel_state_app.py:218](../../../travel_state_app.py#L218) |
| 已保存 Trip State | `trips` 管所有权，`trip_versions.payload_json` 记录 `fields`、`provenance`、`locked_items` 和 `timeline`。`create_trip` 在同事务核对 draft 和幂等键、插入版本与 `save_keys`。行程挂接在 `conversation_state.state_json.trip_ref`，读取验证同 owner 的确切 revision。过期草稿由新草稿持久化时清理，含 planning 的草稿有效 24h。只在内存的早期草稿及 patch proposal 会在进程退出后丢失。 | [travel_state_app.py:70](../../../travel_state_app.py#L70)、[travel_state_app.py:228](../../../travel_state_app.py#L228)、[travel_state_app.py:284](../../../travel_state_app.py#L284)、[travel_state_app.py:323](../../../travel_state_app.py#L323)、[backend/agent/memory.py:492](../../../backend/agent/memory.py#L492)、[travel_patch.py:140](../../../travel_patch.py#L140) |
| Agent 执行及 SSE | `finish` 在短事务核验运行状态、写 `result_json`、助手消息、匹配 `memory_version` 的状态与终止事件。`run_events` 的 `(run_id, seq)` 支持 SSE 按 `after` 恢复。取消后后续 `event` 忽略终态，遗留 running 会在服务生命周期标记 interrupted。删除会话软删并取消运行中任务，同时清除对应打车选择上下文。 | [backend/agent_storage.py:149](../../../backend/agent_storage.py#L149)、[backend/agent_storage.py:505](../../../backend/agent_storage.py#L505)、[backend/agent_storage.py:543](../../../backend/agent_storage.py#L543)、[backend/agent_storage.py:651](../../../backend/agent_storage.py#L651)、[backend/app.py:796](../../../backend/app.py#L796)、[backend/agent_service.py:182](../../../backend/agent_service.py#L182) |
| 多目标任务与表单候选 | `TaskState.snapshot` 保存 `conversation`、`run_id`、`version` 和 goals 数组。`finish` 将同版本任务写入 `state_json.task_state`。结构化查询给每个候选分配 ID，包含 `query_id`（源 run ID）、`parameters`、`evidence_ids`、`trip_ref`、`trip_context_id`、`expires_at`、`selected_candidate_id`、cards 等。`finish` 对最近有效且条件不同的记录最多保留 7 条旧记录和 1 条新记录。候选详情按会话、旅行上下文、查询、候选及有效性校验。同条件复用用 `completed_query` 读同 owner 和会话的已完成结果。 | [backend/agent/task_state.py:36](../../../backend/agent/task_state.py#L36)、[backend/agent/task_state.py:102](../../../backend/agent/task_state.py#L102)、[backend/agent/form_queries.py:118](../../../backend/agent/form_queries.py#L118)、[backend/agent/form_queries.py:301](../../../backend/agent/form_queries.py#L301)、[backend/agent/form_queries.py:398](../../../backend/agent/form_queries.py#L398)、[backend/agent_storage.py:478](../../../backend/agent_storage.py#L478)、[backend/agent_storage.py:579](../../../backend/agent_storage.py#L579)、[backend/agent_storage.py:608](../../../backend/agent_storage.py#L608) |
| 打车选点 | `ToolContextStore.issue` 将 scoped 选择、接口上下文及 provider 数据保存在 `taxi_choice_contexts` 的 JSON 中，取号时清理过期。`_claim` 在事务内核对 owner、conversation、过期与候选集合，再以 `chosen_id IS NULL` 的条件更新。现有点选 TTL 10 分钟和报价 TTL 5 分钟，5 分钟重放逻辑位于内存实现路径。 | [travel_candidate_context.py:14](../../../travel_candidate_context.py#L14)、[travel_candidate_context.py:50](../../../travel_candidate_context.py#L50)、[travel_candidate_context.py:76](../../../travel_candidate_context.py#L76)、[travel_candidate_context.py:123](../../../travel_candidate_context.py#L123) |
| 工具观察、证据、事实复核 | `ObservationStore.accept` 为清理后结构化结果分配 `observation_id`，仅可引用 scope 分配 `evidence_id`，并记录工具、调用 ID、数据模式、查询时间、适用性、来源。运行完成时私有 `_observation_archive` 随 `runs.result_json` 入库。公开快照去掉私有档案，保留公开 trace 与证据引用。规划与保存版本的 `timeline` 可内嵌 evidence，版本复核结果另存 `recheck_runs.result_json`。HTML/原文 `EvidenceCache` 在内存，正式导出文件在数据库之外。 | [backend/agent/observations.py:208](../../../backend/agent/observations.py#L208)、[backend/agent_service.py:125](../../../backend/agent_service.py#L125)、[backend/agent_service.py:1257](../../../backend/agent_service.py#L1257)、[backend/agent_storage.py:469](../../../backend/agent_storage.py#L469)、[backend/agent_storage.py:543](../../../backend/agent_storage.py#L543)、[travel_recheck.py:235](../../../travel_recheck.py#L235)、[travel_evidence.py:153](../../../travel_evidence.py#L153)、[backend/exports.py:29](../../../backend/exports.py#L29) |

## 缺口与 R14 数据模型建议

| 缺口或约束 | 建议的存储和验收 |
| --- | --- |
| 服务器缺会话内地图选点草稿 | 先给 `conversation_state.state_json` 新增可选版本化 `map_selection`，按 `owner + conversation_id + trip_context_id` 隔离，通过现有事务与 `version` 做乐观锁。草稿保存起、终点，各含显示名、地址、经度、纬度、坐标系、来源、选点时间。只同步用户确认的工作台状态。旧记录缺字段时按空草稿读取。 |
| 路线 form 当前 `origin/destination` 使用目录 ID，地图卡从目录补经纬度与坐标系 | 新契约允许校验后结构化两端点，显式声明 CRS 并保留准确来源。路线查询条件及 `route_mode` 进 `runs.request_options.task_request`，按需加 `parameters_schema_version` 或嵌套版本。结果的距离、时长、路径几何、来源及时间进源 run 的 `result_json` 与 observations。前端只画同一坐标系的几何。实际供应商 URL 或字段核验后再决定转换边界。[backend/agent/form_queries.py:285](../../../backend/agent/form_queries.py#L285) · [backend/agent/form_queries.py:357](../../../backend/agent/form_queries.py#L357) |
| 现有 taxi DB 选点先持久化占用，后异步调用供应商，失败或退出后原 context 处于已消费状态。供应商可重试语义与报价重放缺统一契约 | 显式区分临时消歧的 `context_id`、授权且已校验的端点、报价 `query_id = runs.id`。复用既有 owner 和会话约束、运行幂等键、工具事件。报价结果单独记录 provider、币种、车型、金额口径、请求时点、过期时间及证据 ID。验证并发、超时、取消、同键重复及新键重查。根据实际需要再给现有 `taxi_choice_contexts` 增加 run 引用或状态。 |
| 航班、铁路、酒店查询共享 JSON，缺明确的输入/返回载荷版本、独立跨会话搜索索引及持久候选血缘 | 现在线路可复用 `request_options.task_request` 保存每类经确认的 app 参数，源 run 保存候选和观察，`structured_results` 做当前旅行内索引。航班存日期、机场标识、单/往返和人数、舱位，以及航班标识、价格含税口径与可查时间。铁路存站名与站码、日期、人数口径、车次席别及余票状态。酒店存地点、入住/退房、人数、房数及 room/rate、价格适用性、库存、退改。字段可用性与口径按供应商实测保留空值，未确认值保持缺失。候选只引用源 run 内对应证据与事实快照。 |
| `structured_results`、源 run cards 和 trace 都有副本，当前复合引用、过期及清理主要在应用层 | R14-02 加统一读取 helper 作为 source of truth，兼容既有缓存结构。`(owner, conversation, trip revision/context, query_id, candidate_id)` 及 `observed_at / expires_at` 同时校验。当前 `completed_query` 只恢复 completed，`finish` 也索引 partial，需显式定义 partial 缓存与恢复。根据查询负载再为已有表加范围索引。 |
| 证据档案只随终态快照保存，无可跨运行 FK、独立 TTL/清理、事件流完整关系约束 | 本轮证据继续用源 run 的 `_observation_archive`，同一执行中以 `(run_id, observation_id, evidence_id)` 为稳定关系，只有到期、可见性及归属通过后才可进入模型上下文。事件存公开元数据。若未来确需复用及按来源查询，评估 `run_observations` 这种单一增量表，避免再造 runs/event/candidates。 |
| `state_json` 的一些原地改动（完成态、取消建议）以旧版本做条件更新，同时保留该版本 | R14-02 将用户表单并发基准与服务器后台观察的修订含义写入契约。任何新增地图确认写均需读取、归属校验、比较预期版本、递增版本、写入在同一个事务内完成。对旧草稿版本和双标签页恢复做回归。[backend/agent_storage.py:93](../../../backend/agent_storage.py#L93) · [backend/agent_storage.py:136](../../../backend/agent_storage.py#L136) · [backend/agent_storage.py:628](../../../backend/agent_storage.py#L628) |
| 当前 DDL 对 `runs.state`、`request_options`、`result_json`、 `chosen_id` 成员、会话与行程复合归属均无完整数据库约束 | 先完善应用层 schema、读取边界及兼容回归。任何新增关联字段须有明确 owner 路径、过期策略和去重键。迁移若最终需要新列或索引，再从 4 递增版本并验证旧库行存、拒绝未来版本和失败回滚。 |

建议的界面契约示意如下，字段位于应用层，供应商转换由相应适配器负责。`query_id` 在查询提交成功后分配，预编辑草稿不需要预先请求 query ID。

```json
{
  "schema_version": 1,
  "origin": {"name": "贵阳北站", "address": null, "location": {"longitude": 106.676, "latitude": 26.625, "coordinate_system": "GCJ02"}, "source": "map_click"},
  "destination": {"name": "甲秀楼", "address": null, "location": {"longitude": 106.721, "latitude": 26.569, "coordinate_system": "GCJ02"}, "source": "map_click"},
  "route_mode": "driving",
  "vehicle_type": null,
  "passengers": 2
}
```

上例坐标为请求形态示意，真实地点和值由地图选点返回后校验。本阶段不实施新增表、字段、API 或迁移。

## 验证记录

- `FAIL` 初次依赖验证使用系统 Python 及 `.venv/Scripts/python.exe -B` 导入 `backend.agent_storage`，均因 `mcp.server.mcpserver` 缺失退出 1。改用项目已有的 `.venv-flight` 的 Python 3.13.11，正常导入，不安装依赖。
- `PASS` 使用 PowerShell here-string 将 Python 探针通过 stdin 交给 `.venv-flight/Scripts/python.exe -B -X utf8 -`。SQLite 3.51.0，退出码 0，1.806 秒，真实模型 0 次，真实供应商 0 次，费用 0。正式 DDL、`TripRepository.transaction` 等价的内存事务包装、正式导入 `repository.migrate` 和 `agent_storage`。逐版本以 `sqlite_schema` 比较与新建库的完整结构，同时验证合成账号、会话、消息、状态保留、`foreign_key_check` 空、`integrity_check=ok`、未来版本拒绝且不改结构。17 表、6 个显式索引、19 个自动索引的断言全部通过。
- `NOT_RUN` 未运行服务启动、磁盘迁移与备份恢复。上面的 SQL 重放覆盖表及迁移逻辑，文件路径、文件权限、备份复制和真实用户旧库兼容留待后续批准的隔离验收。
