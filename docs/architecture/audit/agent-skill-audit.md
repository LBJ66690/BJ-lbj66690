# R14-01 模型与 Skill 审计

- 审计日期为 2026-12-02（北京时间）。
- 源码基线为 `72d271de89dfddb2180f673876ac7a215e0fa8e2`，分支为 `codex/guizhou-travel-r13-natural-conversation`。
- “已验证（源码）”表示在本提交核对了入口及控制流。本篇未调用真实模型或供应商。历史在线证据见 [R13-12 验收](../../review/R13-12.md)，该批次的模型和供应商计数仅适用于当时的输入和配置。

## 当前模型及上下文

| 方面 | 已验证（源码） | 源码 |
| --- | --- | --- |
| 正式模型 | 默认 `modelarts`，模型 ID 固定为 `deepseek-v4.1-flash-1017`。配置可显式切换到 Radeon；启动只装载当前选择，无自动跨供应商回退。缺所选凭据时 `chat.model` 未初始化。ModelArts 继承共用传输层，增加 thinking 标志，启用思考时在模型请求最大输出额度中补 4096。 | [config.py L83–123](../../../backend/config.py#L83) · [agent_service.py L181–197](../../../backend/agent_service.py#L181) · [modelarts_runtime.py L5–23](../../../backend/providers/modelarts_runtime.py#L5) |
| 思考档与调度 | 默认 `max`，环境优先。网页保留“跟随本机默认”、`low`、`medium`、`high`、`xhigh`、`max`，有明确选择时由 API 校验并透传。模型客户端带并发、读超时、总超时、有界重试；MaaS 实例使用 75 秒 idle、85 秒 total，轮次还有独立预算。 | [config.py L83](../../../backend/config.py#L83) · [index.html L133–141](../../../frontend/chat/index.html#L133) · [chat.js L1084–1113](../../../frontend/chat/chat.js#L1084) · [app.py L744](../../../backend/app.py#L744) · [agent_service.py L1131–1139](../../../backend/agent_service.py#L1131) · [radeon_runtime.py L166–211](../../../backend/providers/radeon_runtime.py#L166) |
| 系统提示 | `context()` 从 UTF-8 源文件生成提示及 SHA-256，附北京时间、最终 JSON 约束、授权偏好和当前会话快照。提示要求复杂实时查询走表单、只用可信候选与证据、写入需确认。复合目标、可见工具和部分查询专用提示在运行时追加。 | [agent_system_v2.txt L1–29](../../../prompts/agent_system_v2.txt#L1) · [context.py L113–141](../../../backend/agent/context.py#L113) · [runtime.py L648–729](../../../backend/agent/runtime.py#L648) |
| 历史与记忆 | `agent_storage.start()` 将消息、状态版本、运行选项关联到会话；`context()` 传最后 12 条历史里的用户及助手消息，每条截取末尾 4000 字符。候选过期或缺失时清除传给模型的历史。Composer 排除原始候选组、阶段性任务对象及 URL 来源记录，单独传已选候选与适用约束；长期偏好从独立授权快照读取。 | [agent_storage.py L176–184](../../../backend/agent_storage.py#L176) · [agent_storage.py L282–356](../../../backend/agent_storage.py#L282) · [context.py L121–140](../../../backend/agent/context.py#L121) · [reply_composer.py L52–68](../../../backend/agent/reply_composer.py#L52) · [memory.py L492–524](../../../backend/agent/memory.py#L492) |
| 正式 API | 登录及写入权限检查后，`POST /api/v2/conversations/{conversation_id}/messages` 校验消息、`task_request`、`result_action`、`If-Match` 和建议引用，持久化后启动同一个 `ChatService._run()` 调度器，返回 202 和 SSE URL。后续自然语言分支并非都进入同一个模型循环。 | [app.py L712–764](../../../backend/app.py#L712) · [agent_service.py L465–507](../../../backend/agent_service.py#L465) |

配置是否生效、真实 ModelArts 响应、思考档返回行为和时延，本篇状态为 `NOT_RUN`。历史 R13-12 证明当时一个普通问答轮收到 ModelArts HTTP 200，且航班、酒店表单和特定航班追问无需模型即可交付。该正例同时为当前架构缺口提供历史对照。

## 调用链与交付归属

| 入口 | 已验证（源码）的现状 | R14 差距及可复用边界 |
| --- | --- | --- |
| 普通聊天、概念、建议和条件补充 | `context.text_only_intent()` 以正则识别咨询、陈述或闲聊。`ChatService._run()` 根据分类进入 `query_tools()`，纯文本轮保持空工具目录并调用 `run_agent()`。Composer 可去套话、校正未确认偏好和数字，也可把整句换成固定建议。[context.py L34–106](../../../backend/agent/context.py#L34) · [agent_service.py L886–941](../../../backend/agent_service.py#L886) · [runtime.py L842–847](../../../backend/agent/runtime.py#L842) · [reply_composer.py L70–171](../../../backend/agent/reply_composer.py#L70) | 可复用记忆、提示、证据限制及具体错误校验；由主模型决定会话用途并组织正文。 |
| 自然语言只读查询 | `query_conditions()`、`goal_conditions()` 用关键词和正则提前推导查询类型、绑定日期/人数/路线；`_run()` 可直接生成缺项澄清或服务不可用包。走模型的路径还能按天气、铁路或公告触发强制工具、提前限制目录。[chat_conditions.py L261–362](../../../backend/agent/chat_conditions.py#L261) · [chat_conditions.py L412](../../../backend/agent/chat_conditions.py#L412) · [agent_service.py L915–941](../../../backend/agent_service.py#L915) · [agent_service.py L1045–1052](../../../backend/agent_service.py#L1045) · [runtime.py L562–641](../../../backend/agent/runtime.py#L562) | 已确认的数据解析、日期窗、歧义、Schema 和失败码应保留。查询意图、澄清语句及工具选择交给同一模型。 |
| 多请求、复杂任务引导 | `structured_intent()`、`task_requests()` 用句子、否定、日期和连接词规则生成表单建议及剩余只读任务。复杂供应商的所有者、有效期、前置条件和任务确认有确定性守卫。普通聊天目录确实过滤铁路、航班、RollingGo 和对应包装工具，但多日规划仍能由自然语言直接触发。[chat_conditions.py L58–162](../../../backend/agent/chat_conditions.py#L58) · [agent_service.py L76–92](../../../backend/agent_service.py#L76) · [agent_service.py L142–146](../../../backend/agent_service.py#L142) · [agent_service.py L831–885](../../../backend/agent_service.py#L831) · [agent_service.py L1083–1093](../../../backend/agent_service.py#L1083) · [agent_storage.py L282–306](../../../backend/agent_storage.py#L282) | 分离“模型建议打开表单”与“用户确认后授权执行”。保留任务依赖、`If-Match` 和过期控制。新增用户剖面、偏好、日期等确定性字段应保持按会话及版本隔离。 |
| 航班、铁路、酒店、路线表单 | `_run.structured()` 直接调用 `execute_query()`。它初始化空 `trace.model`，命中复用结果走固定 `query_summary()`，否则直接发现服务、调用适配器、绑定证据、用 `query_summary()` 写最终正文。新候选卡可进入历史和后续会话。 `_local_answer_available()` 当前显式允许表单和选中/重查在无模型时启动。[agent_service.py L565–578](../../../backend/agent_service.py#L565) · [agent_service.py L623–624](../../../backend/agent_service.py#L623) · [form_queries.py L301–409](../../../backend/agent/form_queries.py#L301) · [agent_storage.py L360–391](../../../backend/agent_storage.py#L360) · [app.py L751–754](../../../backend/app.py#L751) | 将 `validate_request()` 后的参数、缓存证据、卡片适配器和权限交给统一执行循环。命中缓存可免外部查询，成功的自然语言正文仍要经过模型。旧“无模型也完成表单”的测试代表待更换的旧契约。 |
| 行程草案与修改 | `skill=\"itinerary\"` 或 `planning_requested()` 直接进入 `TripPlanner.draft()`。另有 `POST /api/v2/drafts`，`intent=itinerary` 同样直接使用 Planner。Planner 的 `select()` 可调用模型选择候选，规划失败时能走目录回退，`build()` 直接取数、校验并持久化草案，`plan_reply()` 用 `visitor_text()` 输出。修订另由 `revision_intent()` 与 `run_revision()` 分流。[agent_service.py L824–830](../../../backend/agent_service.py#L824) · [agent_service.py L870–885](../../../backend/agent_service.py#L870) · [app.py L845–872](../../../backend/app.py#L845) · [planning.py L561–675](../../../backend/agent/planning.py#L561) · [planning.py L1032–1059](../../../backend/agent/planning.py#L1032) · [revisions.py L35–60](../../../backend/agent/revisions.py#L35) | 保留草案、确定性规则、锁定项、费用和冲突校验，规划条件以单独表单授权。步骤间观察和最终说明回到同一模型；行程修改或正式保存继续走提案及确认。 |
| 候选选择和追问 | 已选候选按身份、会话、行程、版本、有效期和证据查找。现有航班 `flight_guidance()` 和 `memory.candidate_opinion()` 直接返回建议，选中/过期/依赖状态也可直接回执。其余有效候选追问可以注入 `selected_query_result` 并走 `query_tools()`。 [form_queries.py L118–281](../../../backend/agent/form_queries.py#L118) · [agent_service.py L632–710](../../../backend/agent_service.py#L632) · [memory.py L448–489](../../../backend/agent/memory.py#L448) · [reply_composer.py L52–57](../../../backend/agent/reply_composer.py#L52) | 将候选解析和事实比较作为结构化观察；有效候选自然语言建议经过模型，纯选择、关闭或取消指令可以保持状态回执。 |
| 天气快捷项、打车二次选点、导出 | `skill=\"weather\"` 直接发现/调用天气工具，返回 `trace.model=[]` 的天气句子。打车走受控选点，第二次确认由后端执行报价，模型 `quote_draft()` 可回读草稿，响应不可用或证据不符时仍以报价模板交付。导出由专用路由或聊天转交 `ExportStore`。[agent_service.py L713–823](../../../backend/agent_service.py#L713) · [reply_composer.py L223–279](../../../backend/agent/reply_composer.py#L223) · [reply_composer.py L290–328](../../../backend/agent/reply_composer.py#L290) · [app.py L975–999](../../../backend/app.py#L975) | 天气快捷项应进入同一模型循环。打车有效报价需要经过模型回读并保留已确认选点限制，文件导出和下载继续保留权限与状态语义。 |

## Skill 索引、权限、调用与回读

- 仓库有 16 份操作规程和对应的 16 对输入/输出 Schema。每个 manifest 条目当前为 `pending`、`unbound`。注册器核对元字段、路径、JSON、Schema、绑定声明，运行时可隔离无法读取的条目。独立 handler 判定与实际模型索引分开，`skill_index()` 当前固定发 `executable: false`。能力诊断页列出 16 项各自的可读和绑定状态。[manifest.json L1–454](../../../skills/manifest.json#L1) · [registry.py L130–205](../../../backend/skills/registry.py#L130) · [registry.py L219–310](../../../backend/skills/registry.py#L219) · [skills/runtime.py L26–37](../../../backend/skills/runtime.py#L26) · [app.py L680–691](../../../backend/app.py#L680)
- 普通运行读取索引元数据，模型通过原生 `read_skill({skill_id})` 按需取正文。纯文本、记忆复述及超预报窗路径不载入索引。模型可读取完整可用索引里的任意已登记 ID，当前未按业务分类限制阅读范围。单轮成功读取上限 2 次，正文上限 8192 字节，记录版本、哈希和是否截断；模型收到 `role=tool`，读取记录本身不产生业务证据。部分强制工具路径人为把轮次优先交给模型读规程。[runtime.py L49](../../../backend/agent/runtime.py#L49) · [runtime.py L665–683](../../../backend/agent/runtime.py#L665) · [runtime.py L922–942](../../../backend/agent/runtime.py#L922) · [runtime.py L1097–1120](../../../backend/agent/runtime.py#L1097) · [skills/runtime.py L72–86](../../../backend/skills/runtime.py#L72)
- Skill 的 `allowed_capabilities` 用于索引里的缺项提示，以及工具执行后的 Skill、目标和证据关联。主授权来自 `ChatService` 服务和工具准入、按请求裁剪的目录、`TaskState.permits()`、限流、查询预算、 `LimitedCalls` 精确 alias 检查及适配器业务范围。模型已读某 Skill 不构成执行授权。运行时 `native_specs()` 将可用 alias 的实际模型层 Schema 作为函数参数提供给模型，复合任务可用本地 `discover_capabilities` 扩展已经授权的可见集合。[agent_service.py L198–206](../../../backend/agent_service.py#L198) · [agent_service.py L1083–1129](../../../backend/agent_service.py#L1083) · [task_state.py L136–139](../../../backend/agent/task_state.py#L136) · [runtime.py L648–664](../../../backend/agent/runtime.py#L648) · [runtime.py L690–695](../../../backend/agent/runtime.py#L690) · [runtime.py L1223–1235](../../../backend/agent/runtime.py#L1223) · [skills/runtime.py L40–69](../../../backend/skills/runtime.py#L40)
- `run_agent()` 以 `runtime.turn()` 发原生函数定义，校验模型函数名称、唯一调用及 JSON 参数，再经 `LimitedCalls.call()` 路由本地知识/公告、报价、交通适配或 MCP。观察存储限制公开字段、记录数据、查询指纹和有效范围，分页用本次运行的观察 ID 和游标。正常与错误结果均作为关联调用 ID 的 tool message 追加，下一步模型 trace 记录读回 ID、状态、使用量和时延。消息中被引用的证据必须来自本轮有效观察。 [runtime.py L894–982](../../../backend/agent/runtime.py#L894) · [model_probe.py L44–100](../../../backend/tools/model_probe.py#L44) · [runtime.py L1180–1261](../../../backend/agent/runtime.py#L1180) · [observations.py L208–317](../../../backend/agent/observations.py#L208) · [runtime.py L1340–1410](../../../backend/agent/runtime.py#L1340) · [protocol.py L61–96](../../../backend/agent/protocol.py#L61)
- 模型终稿经 `decode_final()`、证据校验和 `ReplyComposer.compose()`。对天气、门票、门到门总价/时长、公告、复合缺项会校验并可能替换整段；来源标签 `agent`、`agent_repaired`、`verified_fallback`、`workflow` 可定位。这些来源标签能作为迁移验收信号。当前 `verified_fallback` 和 `workflow` 覆盖部分完成态，不能用出现一次模型 HTTP 200 当作最终正文由模型生成的证据。[runtime.py L1422–1446](../../../backend/agent/runtime.py#L1422) · [runtime.py L1477–1650](../../../backend/agent/runtime.py#L1477) · [reply_composer.py L281–373](../../../backend/agent/reply_composer.py#L281) · [reply_composer.py L390](../../../backend/agent/reply_composer.py#L390) · [agent_service.py L1199–1264](../../../backend/agent_service.py#L1199)

## R14 Skill 分类

每行的分类为拟采用的授权入口。触发词用于说明业务范围；供应商工具名以 MCP 审计记录和适配器为准。部分规程横跨多种操作，按用户实际动作分别约束；本阶段不实施。

| Skill | 当前声明 | R14 分类及入口约束 | 能力映射与缺口 |
| --- | --- | --- | --- |
| [S1 贵州路线规划](../../../skills/manifest.json#L7) | `conversation_guidance` | `frontend_form`，复杂路线、跨区、多段、多日。端点明确的单段查路复用 S8。 | `catalog.resolve`、`route.leg` 有地点/路线适配。声明的 `transport.compare`、`evidence.verify`、`trip.rules` 不是同名可调用项，需链接已有观察/行程规则。 |
| [S2 行程草案](../../../skills/manifest.json#L35) | `conversation_guidance` | `frontend_form`，填写日期、人数、偏好。提交正式行程为 `controlled_action`。 | 已有独立 `TripPlanner` 草案链；`trip.draft` 需要安全复用，`budget.calculate` 要与已有算术能力对齐。 |
| [S3 跨城交通比较](../../../skills/manifest.json#L63) | `structured_task` | `frontend_form`，新查铁路或航班用各自表单。已有且有效的车次/航班比较为 `natural_language`。 | `rail.search`、`flights.search` 映射到能力名，但模型聊天隔离这三类供应商。需把已确认参数开放给同一模型，保留车站 resolver、接驳和费用口径。 |
| [S4 行程预算](../../../skills/manifest.json#L91) | `conversation_guidance` | `natural_language`，使用已确认数据计算。需要新查航班、铁路和住宿时先给对应入口。 | `family_fare`、`cost_summary` 是当前工具名；`fare.calculate`、`fare.normalize`、`evidence.read` 要分别映射。 |
| [S5 天气与改排](../../../skills/manifest.json#L119) | `natural_readonly` | `natural_language` 提供地点天气和轻量建议；多日重新规划走 `frontend_form`，正式替换需 `controlled_action`。 | `weather.forecast` 已有；`trip.patch_preview` 的提案链从修订执行进入。开放公告需要自己的证据。 |
| [S6 攻略与事实核验](../../../skills/manifest.json#L147) | `natural_readonly` | `natural_language`。 | `search.travel_sources`、`source.fetch`、`knowledge.retrieve` 已有映射；`evidence.verify` 应指明 `verify_travel_notice` 的覆盖范围。 |
| [S7 周末吃喝玩乐](../../../skills/manifest.json#L175) | `natural_readonly` | `natural_language`，只查周边、餐馆与公开资料。 | 餐饮路径有 `dining_search` 包装；`map.nearby` 和 `evidence.verify` 需要在目录中反映实际服务、数据和边界。 |
| [S8 地图周边与路段](../../../skills/manifest.json#L203) | `natural_readonly` | `natural_language` 用于周边和端点明确的单段；地图点击选起终点、复杂路线为 `frontend_form`。 | `route.leg` 映射 `map.route`；POI 详情、逆地理编码和地图选点需明确区分前端 SDK 与后端可调用能力。 |
| [S9 旅行路书](../../../skills/manifest.json#L231) | `controlled_execution` | `controlled_action` 执行导出，落实用户、已保存版本与格式；只读回顾可自然问答。 | 当前已有 `ExportStore` 和下载权限。 `trip.read`、`guidebook.preview`、`guidebook.export`、`evidence.read` 属于产品能力，还缺与模型可见目录的正式映射。 |
| [E1 信息补全](../../../skills/manifest.json#L259) | `conversation_guidance` | `natural_language`，从快照复用条件、问必要的一个问题；写长期偏好走授权操作。 | 当前上下文和授权偏好依存会话，`context.read`、`preference.read_authorized` 应从安全快照提供。 |
| [E2 打车估价](../../../skills/manifest.json#L287) | `natural_readonly` | `natural_language` 可请求报价和发起点位发现；歧义走地图表单或选点确认，之后仅授权只读报价。 | `taxi_points` 可见，`taxi_quote` 当前从普通模型目录剔除，由候选消费触发；保留确认、过期、真实整车区间和价格口径。 |
| [E3 住宿比较](../../../skills/manifest.json#L315) | `structured_task` | `frontend_form` 查新房源/房型；既有有效候选对比走 `natural_language`。 | `hotel.detail` 索引归入 `hotel.search` 包装，包装本身要求搜索和详情两项发现。候选和整段价格需要显式区分。 |
| [E4 餐馆与广告辨别](../../../skills/manifest.json#L343) | `natural_readonly` | `natural_language`，餐饮候选、到访经历与广告证据分开。 | 有 `dining_search`、公开搜索及原文读取；餐厅营业、排队、过敏与库存无法从搜到的文字自动确认。 |
| [E5 开放演出与末班车](../../../skills/manifest.json#L371) | `natural_readonly` | `natural_language`，接驳方向、对象、日期和适用性明确后核验。 | 公告、检索和原文读取可覆盖部分案例。当前规程声明缺少专门末班车工具，不能把路线时长当班车时刻。 |
| [E6 景区费用明细](../../../skills/manifest.json#L399) | `natural_readonly` | `natural_language`，按票种、年龄和日期计算只读价格。 | `family_fare` 支持部分规则，组合要用可追溯政策与计算结果。实时门票采购能力缺失。 |
| [E7 打开行程复查](../../../skills/manifest.json#L427) | `controlled_execution` | `controlled_action` 绑定已有行程或确认采用提案；绑定后自然语言复查可读取证据并展示提案。 | 复查、书签版本及提案 API 已有分流。需要连接主模型观察，并保留已保存版本和未确认提案的区分。 |

复核时应将 Skill Schema、内部能力 ID、模型入参 Schema、供应商 MCP 原始 Schema 分开比对。现行 `CAPABILITY_NAMES` 只覆盖部分同义项，`missing_capabilities` 当前依据本轮可见 alias 计算，可能同时代表“本轮未授权”“供应商未就绪”或“命名无法映射”。例如 `hotel.detail` 折到 `hotel.search` 会隐藏两项分别就绪的差异。`dining_search`、`family_fare` 及 `cost_summary` 有实现却未用该名称出现在 manifest 的 `allowed_capabilities` 中。以下是源码不一致，真实供应商是否已发现，以 MCP 目录为准。[skills/runtime.py L17–37](../../../backend/skills/runtime.py#L17) · [task_state.py L8–24](../../../backend/agent/task_state.py#L8) · [quotes.py L177–228](../../../backend/agent/quotes.py#L177)

## 迁移验收

| 小步 | 建议复用 | 用现有正式 API 核对 |
| --- | --- | --- |
| 统一复杂入口 | `backend/structured_tasks.py::validate_request`、`task_handoff`、`form_queries.py::cards_for`、供应商 adapters、缓存/候选作用域 | 新提交及有效缓存命中均应产生真实模型的最终成文；未确认表单及关键词单提时，复杂供应商工具执行数为 0；模型缺失返回 503。 |
| 自然语言及候选追问 | `context()`、`resolve_action()`、`selected_result()`、形态安全和有效期检查 | 正常口语、同义改写、复合条件、否定查询、候选换选和过期是必测输入；当前 `flight_guidance` 和 `candidate_opinion` 的已知事实进入模型观察。 |
| 统一 Skill 与工具回读 | `read_skill()`、`native_specs()`、`ObservationStore`、角色消息、错误回读、`record_delivery()` | 同一运行保持模型选择、Skill 可选读取、工具执行、观察回读、证据、最终事件的可追溯关系；读取规程和供应商 annotations 都不扩大授权。 |
| 专用控制与交付 | `validate_call()`、`quote_answer_guard()`、`revision`/导出控制、`agent_storage.finish()` | 身份、版本、取消、幂等、待确认、空结果和部分结果按真实状态出现。有证据的模型正常正文保留，无可靠最终成文时给出明确错误或仅状态信息。 |

历史本地验收见 [R13-12 固定回放与浏览器](../../review/R13-12.md#固定回放与浏览器)。正式在线测试若在后续阶段授权，应在隔离数据库和独立认证会话中记录 Provider、模型、思考档、调用 ID、观测 ID、证据 ID、最终来源、耗时和账单口径。



## 本次离线回放

```powershell
$env:PYTHONPATH='.;tests/travel_agent;tests/travel_agent/repair;tests/travel_agent/m07;tests/travel_agent/m08;tests/travel_agent/m09;tests/travel_agent/m10'
.\.venv-flight\Scripts\python.exe -B -m unittest test_r13_routing test_r13_structured_messages test_r13_conversation test_r13_reply_composer test_r05_skills.SkillContracts test_r05_skills.SkillChat
```

状态 `PASS`，62/62，退出码 0，unittest 耗时 62.767 秒。测试使用固定模型及供应商回包或纯函数，请求通过本地测试客户端和临时 SQLite 隔离。真实模型、真实供应商和外部调用费用为 0。已覆盖旧入口路由、正式消息 API、候选过期、正文守卫、Skill 注册契约、按需读规程和天气回读。一条 S5 回放记录了 3 次注入模型响应，观察调用与已消费 evidence 在 trace 中对应。
