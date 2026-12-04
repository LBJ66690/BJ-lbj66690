# 贵州旅游智能体架构审查

审查日期为 2026-12-03（Asia/Shanghai）。分支为 `codex/guizhou-travel-r13-natural-conversation`，本地 HEAD 和只读查询取得的远端 HEAD 均为 `3d4a13f137f4bfe5f6ed70c3178111f0d3a74b25`（Let the model scope saved-trip edits against the current itinerary）。审查对象是**正式桌面目录里的当前工作树**。开始时已有 14 个跟踪文件改动和两个未跟踪业务文件 `backend/agent/map_places.py`、`backend/agent/revision_tool.py`，主要涉及局部修改和地图。报告在相关证据处标出本地新增路径；源码行号按审查时的工作树。

## 1. 当前架构全景

**初步结论。普通自然聊天已经由真实模型驱动，决策权尚未贯穿所有自然语言入口。** 项目已有一条可用的主循环、正式会话与版本存储、安全的工具执行和带证据的结构化展示。现有风险集中在进入主循环前的词句分流、工具执行后的提前返回，以及持久记忆未经语义确认就被当成事实。已保存行程、地图、表单并不需要各建一个 Agent。

```mermaid
flowchart TD
  A["正式聊天 /chat · 原话、表单、候选、确认"] --> C["Starlette 消息接口 · 认证、模式、版本、幂等"]
  M["地图工作台 · 跨源高德地图框架"] --> C
  M --> O["地图选点保存 · 会话版本校验"]
  C --> S["SQLite · 用户消息、run、会话快照"]
  S --> G["ChatService._run"]
  S --> R["记录型表单回执"]
  G --> L["run_agent · 主模型原生工具决策"]
  G --> K["显式控制与旧专项分支"]
  L --> T["本地执行器 / MCP Registry / 供应商适配"]
  T --> L
  L --> F["结果合同、证据校验、最终消息"]
  K --> F
  F --> E["SQLite 原子终态 · REST / SSE"]
  R --> E
  E --> A
  E --> M
  A --> W["正式保存、局改提交、导出 · 受控接口"]
```

| 范围 | 实际入口和调用 |
| --- | --- |
| 前端与启动 | `scripts/start-local.ps1` 启动 `backend.app`。正式界面是 `frontend/chat/index.html`，原生 JS 通过 `chat.js` 管理消息、会话、候选和事件，`tasks/task-home.js` 管理工作台表单，`tasks/map/workbench.js` 管理地图页。普通 `send` 传递用户原话。按钮送出的候选语句和年龄等字段校验有明确局部用途。旧 `frontend/travel_workbench.*` 与 `/api/turn` 归旧演示。 [启动](../../scripts/start-local.ps1#L33) [正式页面](../../frontend/chat/index.html#L12) [普通发送](../../frontend/chat/chat.js#L1257) |
| HTTP 与存储 | `create_service` 在 lifespan 创建应用、单个 `ChatService` 和 SQLite 存储。消息入口验证 owner、CSRF、入口类别、表单签名、会话版本及操作参数；`agent_storage.start` 事务写消息与 run，`ChatService.launch` 启动后台任务；`finish` 一次完成 run、助理消息、会话快照和带 seq 的终态，可经 REST/SSE 回放。记录型表单在 `start` 直接收口。 [服务](../../backend/app.py#L411) [消息](../../backend/app.py#L779) [状态](../../backend/agent_storage.py#L238) [结束](../../backend/agent_storage.py#L642) [SSE](../../backend/app.py#L874) |
| 主模型 | `ChatService._run → query_tools → run_agent`；`ReplyComposer.messages/context` 加载系统提示和当前日期、历史、状态、授权偏好。源码默认 ModelArts MaaS `deepseek-v4.1-flash-1017` 和 `max`，前端保留思考档，配置可选 Radeon 协议适配。原生 `tool_choice=auto` 让模型直接回答或选工具，迭代受调用数、时间和进度约束。随后解码最终回复、校验证据，个别场景触发修正或降级。 [配置](../../backend/config.py#L83) [模型](../../backend/providers/modelarts_runtime.py#L5) [Provider turn](../../backend/providers/radeon_runtime.py#L166) [主循环](../../backend/agent/runtime.py#L1063) |
| Skill、MCP 与观察 | 启动配置决定服务和白名单；`ChatService.catalog` 发现并缓存，`MCPRegistry.discover` 通过 SDK 握手后读取分页工具列表、校验 Schema、分配稳定别名；`call` 二次核对许可和参数。Runtime 还有本地工具、合成供应商工具与可选 `read_skill`。成功、失败、缓存结果多数以原 `tool_call_id` 进入同一模型消息链，体积较大的观察可分页读取。trace 中应区分工具完成与模型下一轮实际消费。 [发现](../../backend/agent_service.py#L419) [Registry](../../backend/tools/registry.py#L363) [派发](../../backend/tools/registry.py#L448) [回读](../../backend/agent/runtime.py#L1573) |
| 多轮、记忆与状态 | `messages` 存原话和助理回复，`conversation_state` 按版本积累旅行条件、关联行程 revision、候选、表单和地图确认点。运行快照通常包含当前旅行最近 12 条无授权偏好标记的消息，并排除取消 run 关联消息。短期状态与用户账号长期偏好的授权读取分开。任务执行状态 `TaskState` 生命周期与 run 相联，`finish` 选择性写回。 [快照](../../backend/agent_storage.py#L388) [上下文](../../backend/agent/context.py#L113) [长期偏好](../../backend/agent/memory.py#L505) [任务](../../backend/agent/task_state.py#L60) |
| 旅游业务 | 本地贵州地点目录和知识检索提供地点与资料，天气、OSM 路线、公告和网页核验等按配置执行。航班、铁路、酒店经表单确认；当前正式表单中的三类配置为先记录条件，注入或明确受控路径另有执行能力。打车区分地点消歧与选点后实时报价。草案由 `TripPlanner` 结合证据和时间轴规则计算；局改、复查、路书使用已保存版本及确认接口。 [工具接线](../../backend/agent_service.py#L930) [结构化查询](../../backend/agent/form_queries.py#L301) [行程](../../backend/agent/planning.py#L560) [版本](../../backend/trip_revisions.py#L8) [路书](../../backend/exports.py#L80) |
| 地图 | 主聊天与独立地图工作台共用会话状态，显式选点走版本校验后持久化。工作台高德 SDK 走隔离 origin、访问凭据、消息协议和后端代理；聊天路线卡有独立的地图加载方式。路线当前可显示距离、估时及示意，已验收的底图和选点只证明相应能力。 [地图入口](../../backend/app.py#L497) [版本保存](../../backend/app.py#L673) [隔离入口](../../backend/map_workspace.py#L60) [地图面板](../../frontend/chat/tasks/map/map-panel.js#L332) [路线卡](../../frontend/chat/tasks/map/map-route.js#L31) |

正式 API 由 `ChatService` 负责。历史 `travel_agent.Conversation.ask`、`TypedTurn` 仍服务旧入口或演示；活跃专项分支另有手动天气、显式规划、特定局改与固定交付，其中显式规划可有独立模型调用。判断“多套逻辑”应看正式入口的活跃分支。 [旧对话](../../travel_agent.py#L110) [旧应用入口](../../travel_state_app.py#L389) [手动天气](../../backend/agent_service.py#L786) [显式规划](../../backend/agent_service.py#L869) [规划模型调用](../../backend/agent/planning.py#L193)

## 2–3. 核心问题和代码证据

### P0 · 模型的核心决策链

#### 1. 已保存行程的预览工具执行后提前退出（当前本地改动）

- **证据与行为。** `ChatService._run.execute_edit` 将 `preview_saved_trip_edit` 暴露给模型。 `run_agent` 执行后替换 trace 并直接返回预览。相邻的 `propose_trip_draft` 会组装 `role=tool`、保留原调用 ID 后继续。地点目录返回歧义时也存在同型短路，写入了内存中的工具回复便直接生成澄清，未再发模型请求。 [工具接入](../../backend/agent_service.py#L897) [预览与草案](../../backend/agent/runtime.py#L1205) [地点歧义](../../backend/agent/runtime.py#L1573)
- **根因与影响。** 执行函数返回的是可直接交付的整份回复，主循环把这份回复同时当成了工具完成与整个 run 完成。离线注入同批预览及表单调用时，只出现一轮模型请求，后一个工具未执行。模型无法解释真实修改差异、失败或继续处理其他请求。HEAD 通过 `revision_intent` 选择专项并可调用 `choose_revision_candidate`，历史单例覆盖该路径；本地改动已把普通 edit 的选择移到主模型，仍留下其他显式动作及回读缺口。 [专项动作](../../backend/agent_service.py#L842) [历史单例](../../DEV_PROGRESS.md#L5)
- **最小方案。** 沿用草案的观察回读与卡片保全语义，给预览返回真实结果、差异、证据和待确认状态。完成已获许可的同批独立动作，再让同一主模型成文。地点若必须暂停，仍保留候选和禁止下游猜点的规则。以原调用 ID 回读、批内第二项、最终文案来源、未确认时正式版本零变化作为门槛。

#### 2. 已选候选让自然追问进入固定或无工具路径

- **证据与行为。** `ChatService._run` 在普通循环之前运行 `selected_result/flight_guidance`，部分航班衔接和路线追问直接由模板回答。其余已解析候选追问虽注入 `selected_query_result`，却以 `text_only=True` 调用 `query_tools`，后者清空工具目录。“再查一次”等短句可用旧候选参数直接刷新。显式 `select/requery` 的协议与同一条件块内的自然语义互相依赖。 [候选路由](../../backend/agent_service.py#L649) [固定衔接](../../backend/agent/form_queries.py#L198) [工具清空](../../backend/agent_service.py#L930)
- **根因与影响。** “已经关联有效候选”同时表示“当前请求只需解释候选”。当用户问“用这班航班的落地地点继续查天气和到酒店的路线”，一旦绑定当前候选，模型仍可能拿不到已许可的天气和路线工具。显式点击仍可以确定性地设置候选。打车确认选点后的报价路径会将归一结果送模型成文，应继续区分选点授权与结果解释。 [报价续接](../../backend/agent_service.py#L753) [报价成文](../../backend/agent/reply_composer.py#L236)
- **最小方案。** 将有效候选作为带来源、时效的上下文送同一循环，默认保留本轮已授权的只读工具；复用既有受控动作处理纯选择和显式重新查询。验收单纯追问零新增供应请求、同一候选跨能力只读续查、已过期候选拒绝、预订类供应商仍受确认约束。

#### 3. 旧关键词规则与模型决策及表单授权互相抵消

- **证据与行为。** `budget_for_turn` 在模型前依据 `planning_requested`、旧局改意图和 `goal_conditions` 分配不同上限，普通循环用模板档位决定何时禁止后续工具。自然聊天可由模型调用 `offer_travel_form`，而航班、铁路、酒店供应能力出于确认规则被过滤。Runtime 的终稿检查又按“查、航班、酒店”等字面词要求对应供应工具已执行，`ChatService` 最后把已生成的表单附回结果。 [预算判断](../../backend/agent_service.py#L76) [模型工具预算](../../backend/agent/runtime.py#L1001) [供应过滤](../../backend/agent_service.py#L955) [终稿判定](../../backend/agent/runtime.py#L1772) [表单附回](../../backend/agent_service.py#L1078)
- **根因与影响。** 能力授权、语义解释、预算档位和交付判定各自读取原句，没有共同消费已发生的结构化动作。离线注入两轮模型确认航班表单生成并回读，Runtime 仍返回 `partial`、“本轮未查到航班的可用结果”。旧测试主要检查卡片和未越权派发，遗漏顶层状态与话术。预算按说法分档是静态风险，本轮仅复现了终稿覆盖。 [既有测试](../../tests/travel_agent/repair/test_r13_routing.py#L66)
- **最小方案。** 先按已验证的表单结果和真实观察确定交付状态，去掉普通聊天用关键词倒推“必须已执行”的要求。保留总时长、预算硬上限及安全校验，后续按已校验的实际任务或运行阶段决定细分档位。用同义问法、否定、条件性陈述、混合任务验证状态、供应商零越权请求、工具消费和中文回答一致。

### P1 · 多模块耦合和重复维护

#### 4. 会话事实和重答历史没有一致的生效规则

- **证据与行为。** `memory.values_from` 以正则匹配人数、预算、日期等；`memory.update` 合并规则结果并把用户文本匹配的值以 `source=message` 写入 slots，传入的表单字段走另一来源。普通消息在模型之前由 `agent_storage.start` 更新并写入状态，随后状态与用户原话由 `context` 一并提供给模型。`query_conditions` 与表单预填也读 slots。 [预算解析](../../backend/agent/memory.py#L172) [事实写入](../../backend/agent/memory.py#L337) [模型前处理](../../backend/agent_storage.py#L388) [状态注入](../../backend/agent/context.py#L113) [表单预填](../../backend/agent/chat_conditions.py#L181)
- **根因与影响。** 语义是否成立和金额格式是否有效共用同一个规则提取结果。离线 `memory.update` 从全团 4000 元开始，输入“先别把预算改成5000元”得到了 5000 元；输入“甲说两人预算3000元，乙说四人预算7000元，我还没定”得到了 7000 元、4 人。这是持久化前的实际输入，影响后续条件与表单。
- **再生成证据。** `regenerate` 给旧问题配当前槽位，却按旧消息边界截断历史。内存 SQLite 复现旧问题“两人 3000 元”配到当前“三人 6000 元”。`finish` 按当前会话版本接受重答结果更新待确认项和候选。取消后重答使用同一 `message_id`，历史过滤因曾有取消记录而继续屏蔽原用户话，实测下一轮只有助理重答。界面网络重试沿用同一请求 ID，服务对重复 ID 统一报冲突。 [重答读取及请求幂等](../../backend/agent_storage.py#L488) [正常历史过滤](../../backend/agent_storage.py#L388) [共享状态写回](../../backend/agent_storage.py#L663) [前端重试](../../frontend/chat/chat.js#L1315)
- **最小方案。** 先将有歧义的自由文本条件保留为待确认信息，复用 slots 的来源和消息标识。确定旧轮能重答的范围、允许使用的快照和状态写回规则，并让取消后成功重答恢复原话；重试复用原发送的同参幂等语义。字段格式、旅行归属、锁定和日期上限继续由服务端校验。验收反例、明确改口、取消后成功重答、丢回执重试和表单条件，并核对下一轮上下文及数据库。

#### 5. 候选状态及按钮动作依赖自然语言文案

- **证据与行为。** `choice_prompt` 已生成选项 ID、有效期和上下文。`appendCandidateText` 仍从第一处句号和编号拆文案生成按钮，点击又发送名称或序号字符串。`agent_storage.start` 与 `ChatService._run` 分别解释选择。同一趟行程还有报价候选、`waiting_choice`、`structured_results` 和选中引用，`finish` 根据多套字段更新。航班、铁路等工作台卡片已有 `result_action` + `query_id/candidate_id` 路径可复用。 [候选构造](../../backend/agent/chat_choices.py#L10) [文本拆卡](../../frontend/chat/chat.js#L299) [先行消费](../../backend/agent_storage.py#L412) [服务解析](../../backend/agent_service.py#L729) [写回](../../backend/agent_storage.py#L678) [受控卡片](../../frontend/chat/chat.js#L438)
- **根因与影响。** 显式点击和自由文本共用表面表达，规范化选择发生多次。改变自然答复的标点或编号会影响交互。刷新、两种候选同时存在和同名候选都需要靠调度分支解释。
- **最小方案。** 前端从结构化选项渲染，以 ID、来源与版本提交显式点击。文本短序号和唯一名称在同一服务端选择逻辑做一次解析，持久化只认同一选择结果。使用现有状态、证据和幂等检查，支持旧历史卡。验收刷新后选点、同名与过期、会话隔离、重复提交和“先讨论再选择”。

#### 6. 本轮工具能否被模型看到需要维护多份规则

- **证据与行为。** `ChatService.__aenter__` 拼接探针、交通、报价白名单；`query_tools` 发现并再次追加/过滤；`run_agent` 复用 `model_probe.build_catalog` 的探针筛选后按类别补回；`CapabilityDirectory` 再维护硬编码映射。当前本地新增高德地点搜索同时修改了服务的目录/派发与 Runtime 的工具列表，现有能力映射无对应条目。`/chat/capabilities` 表示配置和诊断，普通聊天请求无访客 MCP 开关。 [启动](../../backend/agent_service.py#L181) [目录](../../backend/agent_service.py#L930) [探针筛选](../../backend/tools/model_probe.py#L48) [Runtime 目录](../../backend/agent/runtime.py#L614) [能力映射](../../backend/tools/capabilities.py#L9) [诊断](../../backend/app.py#L734)
- **根因与影响。** 安装/发现、产品许可、模型可见性和执行审计从多个不同集合推导。同一工具可能已经注册却不出现在模型工具列表，或执行、诊断对同一能力给出不同结论。
- **最小方案。** 由现有服务在核验本轮授权后产出一次有效清单，Runtime 用该清单生成模型工具、调用映射与按轮诊断。Registry 保留独立的白名单及 Schema 二次校验。选既有天气、路线、高德地点和未授权订购工具验证“可见的能正确执行”“不可见的不能派发”。

#### 7. 业务 Skill 的文档、可执行状态与手动模式缺少清楚映射

- **证据与行为。** `skills/manifest.json` 16 项均为 `pending/unbound`，入口为空。 `backend/skills/runtime.py` 按需验证/加载正文，Runtime 公开 `read_skill`，用 `allowed_capabilities` 做 trace 归因、缺项说明。前端手动天气、行程和导出由 `MANUAL_SKILLS` 接受，使用另一组 ID 和专项分支。当前代码未提供 Word 00B 约定的独立 `skill.invoke` 主路径。 [业务 manifest](../../skills/manifest.json#L15) [规程加载](../../backend/skills/runtime.py#L27) [读取流程](../../backend/agent/runtime.py#L744) [手动模式](../../backend/agent_service.py#L139) [前端选项](../../frontend/chat/index.html#L126)
- **根因与影响。** 同一个“Skill”名称覆盖了规程、可绑定执行入口和 UI 快捷意图。阅读 S1 或调用某条细粒度 MCP 只能证实各自发生的动作，无法证明独立入口已经执行或全面验收。
- **最小方案。** 继续使用按需规程，统一呈现规程可读、当前工具可用及独立执行状态。把天气或规划快捷入口的语义交给现有主循环，明确导出等受控动作。只有真正需要独立复用的既有 handler 才绑定入口。验收分别统计“读规程、选工具、执行、模型消费”，先复用两种现有能力验证。

#### 8. 航班、铁路、酒店按钮承诺查询，正式入口只记录条件

- **证据与行为。** `task-home.mountTask` 按钮显示“开始查询”。正式 `post_message` 对 `SUBMISSION_ONLY_TASKS` 启用 `capture_only`；`agent_storage.start` 直接返回 `completed/task_submission/recorded` 和 `prior=None`，随后不调用 `launch`。`execute_structured_fixtures` 能让注入用例进入查询路径。R14-02A 的已验收范围是记录协议。 [按钮](../../frontend/chat/tasks/task-home.js#L191) [正式分流](../../backend/app.py#L829) [收据](../../backend/agent_storage.py#L284) [当前任务类型](../../backend/structured_tasks.py#L38) [原验收](R14-02A-task-submission.md#L22)
- **根因与影响。** UI 复用了执行型任务的呈现，默认服务配置和测试执行配置的语义有差异。用户可能把完成态解读为已查到结果，历史流程通过也容易误算为供应商已接通。
- **最小方案。** 先按真实执行状态呈现确认保存、等待执行或查询结果，保留记录回执。经授权后让确认快照进入既有执行模块并走同一模型结果路径；逐类核对正式默认配置、工具事件、幂等和未响应供应商时的状态。

#### 9. 地图可保存点与路线可用点的契约未接齐

- **证据与行为。** 当前工作树的 `map_places.chat_map_search → ChatService → chat.js` 可给工作台提供高德结果，`map-panel.setPlace` 也接收高德 POI 和点击点。`map-picker.validate`、`structured_tasks.validate_request` 的路线表单仍只接旅行目录 ID，`TransportCalls.call.resolve_endpoint` 走目录解析。未保存 POI 的可信来源在进程缓存内，历史卡的点击入口不跟随来源过期。离线内存夹具先成功验证同一 POI，清空缓存后返回 `unverified provider point`；已保存点的旧数据豁免仍有效。 [本地搜索结果](../../backend/agent/map_places.py#L61) [工作台选点](../../frontend/chat/tasks/map/map-panel.js#L332) [路线表单](../../backend/structured_tasks.py#L213) [运行时端点](../../backend/agent/transport.py#L473) [可信缓存](../../backend/map_sdk.py#L145) [旧点验证](../../backend/structured_tasks.py#L94)
- **根因与影响。** 展示、持久化、执行共用“点”的名称，实际接受的 ID 和坐标证据不同。用户能选点保存，但不能用部分点发起路线；工作树新历史卡受缓存重启和过期影响。历史 R14-03B/C 只验收底图/选点相应路径。
- **最小方案。** 按可信来源明确每个点可执行的操作，过期允许服务端重新核实或明确提示，继续保留已有的坐标系、来源、持久化保护。需开放外部点路线时将同一已核验 ID 与坐标传入现有路线模块；避免为地图增加 Agent。验收目录点、供应商点、旧已存点、缓存重启与失效。

### P2 · 局部维护性

#### 10. 聊天和地图工作台重复拼装同一请求合同

- **证据与行为。** `chat.js:api/submit/submitTravelTask` 与 `map/workbench.js:api/start` 各自管理 `/api/v2`、任务提交 envelope、表单授权头和失败处理；`task-home.js` 跨窗口模式依赖多组 `window.*`。工作台 iframe 与聊天路线卡的渲染方式有真实差异。 [聊天请求](../../frontend/chat/chat.js#L98) [聊天提交](../../frontend/chat/chat.js#L1167) [地图工作台](../../frontend/chat/tasks/map/workbench.js#L7) [工作台依赖](../../frontend/chat/tasks/task-home.js#L147)
- **根因与影响。** 两个页面各装配同一个服务端合同，修改版本、签名或错误结构容易遗漏另一个入口。渲染层差异可继续独立维护。
- **最小方案。** 先让普通聊天和独立工作台复用现有任务请求的组包规则，界面保留各自交互。验收同一表单契约、重复提交、过期 409 和页面间会话恢复，保留已经验收的 CSP 与地图框架权限。

## 4. 应保留的设计

- 单一正式聊天服务和原生模型迭代。一般只读工具的原 ID 回读、失败反馈、分页观察以及可查证的证据 ID 已具备复用价值。
- 认证与会话隔离、CSRF、表单签名、Schema、白名单、只读权限、版本与幂等。保留取消、运行预算、证据校验、供应商失败的可区分状态，继续将调度和正式交易授权交给后端。
- 草案/预览与正式保存分开。保留既有规划器、行程规则、锁和版本历史、核查及路书，正式变更仍需明确确认。结算和验收应按原有供应商授权执行。
- SQLite 会话、SSE 顺序及恢复、偏好授权、候选有效期以及已保存地图点的恢复。优先调整这些模块的职责和数据流，现有用户数据仍可沿用。
- 高德隔离地图工作台、地图无凭据时的降级、地图路网估算口径、已确认候选的无额外查询解释。保留 ModelArts 和网页现有档位。

## 5. 最小改造路线

| 优先序 | 范围和依赖 | 预期与验收 |
| --- | --- | --- |
| 必须修复 1 | 修复主循环预览工具回读和独立批内动作，再覆盖目录歧义。沿用草案协议，依赖现有预览/版本事务。 | 注入模型验证原 `tool_call_id`、下一轮真实输入、第二工具、最终回复来源与断线恢复；检查预览阶段正式版本零新增、确认一次新增一版。 |
| 必须修复 2 | 在主入口收敛候选自然追问与旧终稿关键词分流。先保持受控选择、表单和工具授权原有约束，复用步骤 1 的回读合同。 | 同一跨能力请求有候选上下文和真实工具结果；只解释旧结果时零额外供应商请求；生成表单的状态、话术和卡片一致。覆盖改口、否定、比较和两项组合。 |
| 必须修复 3 | 阻止未确认的自由文本覆盖已知事实，明确历史重答的快照和写回权限，并让显式点击使用结构化候选 ID。沿用会话 CAS、来源标记和有效期。 | 复现用例变为否定不覆盖、未定不落已确认值，明确改口仍正确。覆盖旧轮重答、取消后成功重答、丢回执、刷新、同名和过期。 |
| 建议优化 4 | 合并本轮工具可见性规则与诊断投影，明确规程、可调用能力及手动快捷动作。依赖步骤 1–2 验证同一主循环。 | 当前可见工具都走原白名单和 Schema 校验；MCP 别名仍稳定；开关或能力缺失有准确状态；回归覆盖真实协议/离线分层。 |
| 建议优化 5 | 先校准记录型表单的界面文字和地图点的实际能力，再共用任务提交组包。供应商执行和外部点路线扩展各自等待相关授权。 | 正式启动默认模式与测试夹具分别验证；已有表单、地图签名、已保存点与隔离工作台继续正常，状态与按钮一致。 |
| 暂时不要动 | 模型供应商、数据库版本体系、RAG/目录内容、已验收的预算/取消/确认/安全校验、地图隔离、旧演示入口。 | 先通过正式入口测试确认哪条旧分支仍在用，再定向收敛。保持现有生产入口和历史数据可用。 |

## 6. 最终结论

| 问题 | 判断 |
| --- | --- |
| 当前架构是否健康 | 主干可用，入口到模型成文的一致性欠缺。适合继续增量开发，需先完成核心决定与持久化职责收敛。 |
| 是否存在系统性问题 | 有。与自然语言相关的决定分散在预算档位、候选续接、局改、记忆与终稿规则；工具和卡片缺少一致的观察/消费合同。问题跨越功能，继续做每个业务的例外规则还会重复出现。 |
| 现在是否值得返工 | 值得做定向收敛。从已经真实通过的模型迭代和原有事务出发，保留工作台与确定性规则，避免重做业务能力。 |
| 哪些地方应停止继续打补丁 | 停止新增关键词业务捷径和终稿模板覆盖，停止用助手文案承载候选 ID，停止在多份工具白名单引入一项能力所需的重复配置。 |
| 先改哪三处 | 先修工具回读与终态，尤其当前局改预览；再让自然候选追问和表单交付走同一个模型决策合同；最后集中保护会话事实和候选状态的持久化。 |

## 7. 审查方法与验证

依据 [第二阶段原始清单](../../贵州旅游Agent_第二阶段开发与真实验收方案_Word合集/document_manifest.json)、[数据集清单](../../贵州旅游Agent_第二阶段开发与真实验收方案_Word合集/datasets/dataset_manifest.json)、[现有架构纠偏原则](../architecture-correction/README.md) 和 [开发进度](../../DEV_PROGRESS.md)。只读抽取公共规范 00B/00C/00D/00E 及 M15/M16/M17/M21 的相关章节。原始数据集包括 120 条聊天场景、12 个连续剧本、来源金标候选及设施故障用例，本轮仅核对索引与资产类型。依据当前请求采用 Markdown 并只交付本报告，Skill 的设计讨论留给确认后。

历史真实验收包括 R14-04B-2 地点目录回读、R14-04B-3 连续地点到路线、R14-04C 多轮沿用和改口、R14-04E 刷新候选、R14-05A 草案及显式保存、以及 12 月 3 日的已保存行程局改单例。地图历史上按各关验证了隔离底图与选点，最新供应商覆盖及全部回归仍需分开看。本轮新增真实模型、真实供应商和浏览器实测均为 `NOT_RUN`，真实业务调用费用为 0。 [历史聊天证据](../../DEV_PROGRESS.md#L25) [历史地图证据](../../DEV_PROGRESS.md#L13) [历史大批回归基线](R14-03A-amap-base-map.md)

主审与四个只读子代理分工追踪入口、工具、界面和状态。关键发现交叉核对源码，能独立复现的行为分别记录执行结果。

### 本轮回归与复现

| 检查 | 命令与结果 | 证据范围 |
| --- | --- | --- |
| 主审定向回归 | PowerShell 设置 `$env:PYTHONPATH='tests/travel_agent/repair'`，执行 `./.venv-flight/Scripts/python.exe -B -X utf8 -m unittest test_r02_loop test_r03_registry test_r03_stdio test_r13_routing test_r13_reply_composer test_r13_structured_messages test_r13_task_handoff test_r14_02b_map_selection`。61 项测试，unittest 303.866 秒，退出 1，`FAIL`（17 个 failure、6 个 error，包含子用例）。 | 失败涉及表单结果种类和字段、天气及复合任务路由、回复格式和旧“无模型执行”断言。至少部分夹具在看到草案工具时先选择草案，另有旧测试明确要求模型轨迹为空，两者均影响结果归因。本轮未与 HEAD 逐条对照，当前失败数不足以统计新增生产缺陷。 [路由断言](../../tests/travel_agent/repair/test_r13_routing.py#L66) [交接断言](../../tests/travel_agent/repair/test_r13_task_handoff.py#L59) |
| 工具与 Registry 独立复核 | `./.venv-flight/Scripts/python.exe -B -X utf8 -m unittest -v tests.travel_agent.repair.test_r02_loop tests.travel_agent.repair.test_r03_registry`，7 项 `PASS`，1.017 秒，退出 0。 | 注入模型的连续回读、成功和失败同批反馈、非法调用拒绝、最终修正及 MCP 分页和白名单校验。与主审批次有重叠。 |
| 地图隔离与语法 | `./.venv-flight/Scripts/python.exe -B -X utf8 -m unittest tests.travel_agent.repair.test_r14_03a_3_map_origin tests.travel_agent.repair.test_r14_03c_click`，5 项 `PASS`，0.159 秒，退出 0。用 `node --input-type=module --check` 从 stdin 检查 8 个正式前端脚本，均退出 0。 | 独立 host/CSP、地图访问凭据、坐标规则和已保存点恢复。语法检查覆盖聊天、任务工作台、地图工作台、面板、provider、frame-client、路线卡和 iframe。 |
| 专项离线探针 | 通过 PowerShell here-string 将内存夹具传给 `./.venv-flight/Scripts/python.exe -B -X utf8 -`。Runtime 两例合计 1.93 秒，候选绑定 1.82 秒，预算记忆 1.73 秒，会话 SQLite 两例合计 1.61 秒，另有地图进程缓存探针，均退出 0。 | `PASS` 表示成功复现已报告行为。覆盖预览截断、表单终稿覆盖、跨能力候选工具丢失、否定预算、混用重答快照、取消后丢原话和未存 POI 丢来源。 |

### 工程 Skill 安装核验

- Windows 环境 `Microsoft Windows 10.0.26200`，正式目录 `C:/Users/谭友俊/Desktop/ict/guizhou-travel-agent`。Superpowers 仓库由 PowerShell 克隆至用户目录 `.codex/superpowers`，SHA 为 `22f0b463e7a5e579904dd6211a520321035526f7`，已创建指向该仓库 `skills` 的 Junction。Codex CLI 0.173.0-alpha.4.1 强制重扫没有发现该 Junction 下的技能，随后保留链接、将 15 个完整技能目录复制到用户 Skill 根目录的直接子目录。逐文件哈希比对为零差异。以后只更新 Git 仓库时，这些直接复制的目录需同步更新。 [Superpowers 上游](https://github.com/obra/superpowers)
- 在正式根目录以 `npx.cmd --yes skills@latest add mattpocock/skills --skill improve-codebase-architecture --skill codebase-design --skill grilling --skill domain-modeling -a codex --yes` 安装。安装器成功克隆并报告四项安装完成。项目新增 `.agents/skills/` 下四个目录及 `skills-lock.json`。正文、配套指南和 agent 配置齐全，业务 `skills/manifest.json` 保持原样。 [Matt Pocock Skills 上游](https://github.com/mattpocock/skills)
- 新启动本地 Codex app-server，调用 `skills/list(forceReload=true)` 并核对 `enabled` 与实际路径。四个项目 Skill 和六个指定 Superpowers Skill 均启用，退出 0。该验证覆盖引擎重载和发现，桌面 UI 进程未关闭。本轮实际使用四个只读子代理，用户 `config.toml` 保持原样。Skill 的实现与设计讨论留到用户确认后。

仓库最后一次 `git diff --check` 退出 0，暂存区为空。既有业务改动及两个新增业务文件保持原样。本轮项目 Git 操作为查询，提交、推送、创建分支和部署均为 `SKIPPED`。
