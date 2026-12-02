# R14-01 贵州旅行 Agent 源码与 MCP 接口审计

审计日期 2026-12-02（Asia/Shanghai）。源码基线 `72d271de89dfddb2180f673876ac7a215e0fa8e2`，分支 `codex/guizhou-travel-r13-natural-conversation`。起始工作区干净，`git pull --ff-only origin codex/guizhou-travel-r13-natural-conversation` 退出码 0，基线已同步。本阶段改动范围为审计 Markdown。

## 审计结论

**源码和接口审计已完成。** 在 8 个注册表服务中发现 51 个原生工具，14 个进入注册表白名单。另有 3 个由包装层直连的上游，共列出 20 个工具。71 个输入 Schema 和 15 个已声明的输出 Schema 已留档并通过元 Schema 校验。初次天气样本仅返回坐标元信息，复核加入小时变量后返回了 24 条时温记录。12306 站码查询与机场本地索引查询通过，中文原样机场查询出现业务错误。真实高德 JS 底图验收 `BLOCKED`，本机缺 `AMAP_JSAPI_KEY`、`AMAP_JSAPI_SECRET`。涉及费用或供应商额度的业务查询 `NOT_RUN`，当前供应商业务能力使用实际 Schema、转参源码和既有实测三类依据。[工具目录](audit/mcp-tool-catalog.md) [高德](audit/amap-audit.md) [供应商](audit/travel-provider-audit.md)

| 分工 | 实际执行 | 报告 |
| --- | --- | --- |
| A 前端 | 子代理 frontend 第一批 | [页面、组件、参数与网络](audit/frontend-audit.md) |
| B 数据库 | 子代理 database 第一批 | [SQLite 字段、约束、索引、迁移和复用](audit/database-audit.md) |
| C MCP | 主代理直接审计、握手、列举、校验和调用 | [原始工具、完整 Schema 和只读实测](audit/mcp-tool-catalog.md) |
| D 高德 | 子代理 frontend 第二批 | [地图 SDK、后端 API 与打车](audit/amap-audit.md) |
| E 航班、铁路和酒店 | 子代理 skills 第二批 | [上游和业务参数映射](audit/travel-provider-audit.md) |
| F Agent 与 Skill | 子代理 skills 第一批 | [模型路径、工具回读和 16 项 Skill 分流](audit/agent-skill-audit.md) |
| G 测试与运行 | 子代理 database 第二批 | [依赖、命令、注入与真实测试分类](audit/test-environment-audit.md) |

环境上限为 3 个同时运行的子代理。3 个实例分两轮完成 6 个子任务，主代理承担 C 及交叉审查。原始规则查阅 00A、00B、00C、00D、M15、M23，六份 Word 的 SHA-256 均匹配原件索引。按数据集索引核实 S2 主批为 120 题，80 道开发、40 道公开验收变体，预设三遍共 360 个请求。源金标题、能力模板和多轮数据各有独立用途。本轮基于 R14-01 的只读范围，不运行既有完整真实模型批次。[Word 索引](../../贵州旅游Agent_第二阶段开发与真实验收方案_Word合集/document_manifest.json) [原始数据集索引](../../贵州旅游Agent_第二阶段开发与真实验收方案_Word合集/datasets/dataset_manifest.json) [前置 R13-12](../review/R13-12.md) [R13-13A 源码审查要求](../architecture-correction/R13-13-unified-entry.md)

## 主代理交叉核对

| 链路 | 审计事实 | 后续落点 |
| --- | --- | --- |
| 复杂入口到 API | 航班、铁路、酒店、路线都经 `POST /api/v2/conversations/{id}/messages` 发送 `task_request`。行程入口仍将示例文本填进聊天。表单、候选动作与普通消息共享语义不一致的 reasoning 配置。 | 扩展同一路由和任务契约，保留恢复及并发检查。 [提交](../../frontend/chat/chat.js#L1084) [表单](../../frontend/chat/tasks/task-home.js#L105) [校验](../../backend/structured_tasks.py#L99) [API](../../backend/app.py#L712) |
| API 到模型 | `post_message` 允许特定表单和候选问答在模型缺失时继续。`execute_query` 直接运行供应商和恢复缓存，`query_summary` 拼接固定文案。航班选中后的部分续聊也直接由后端回答。 | 保留确定性校验、快照与卡片。表单分析和候选建议进入同一个模型循环。 [入口](../../backend/app.py#L751) [离线守卫](../../backend/agent_storage.py#L359) [表单执行](../../backend/agent/form_queries.py#L301) [续聊](../../backend/agent_service.py#L668) |
| 地图显示与路线 | AMap 2.0 负责底图、坐标转换、目录标记选点。前端搜索用本地目录，当前没有任意底图选点或真实 POI 搜索。普通表单用 OSM 路由，当前地图 DTO 只带出端点及摘要。荔波有独立 AMap REST，路线预算与真实打车报价不同。 | 统一选点契约和坐标来源。仅在真实路径存在时绘制折线。 [SDK](../../frontend/chat/tasks/map/map-provider.js#L75) [地图 DTO](../../backend/agent/form_queries.py#L285) [荔波](../../backend/agent/planning_logistics.py#L163) |
| 工具到模型 | Registry 白名单认证原生服务及名称，运行时另有每轮工具集。`12306/get-station-code-by-names` 是内部依赖。`flights/searchTrainTickets` 改写为统一铁路能力，保留原工具映射。普通网页抓取优先使用 local-web 合成能力，Parallel 有专用直连路径。 | 保留能力 ID、原生名、模型 schema、供应商 schema 和授权来源。 [Registry](../../backend/tools/registry.py#L360) [铁路映射](../../backend/agent/transport.py#L99) [能力目录](../../backend/tools/capabilities.py#L10) [回读](../../backend/agent/runtime.py#L1341) |
| 供应商参数 | 飞常准航空上游仅收城市码和日期，人数、舱位、直飞、基础单价和返回上限由本地语义处理。铁路人数也不会自动变成供应商乘客参数。RollingGo 声明按房计人数，当前适配器在房间数之外传入整组人数，房间分配和总价范围待核。 | 先固定原生契约与净化规则，再接前端条件和模型解释。 [航空转参](../../backend/providers/variflight_mcp.py#L82) [酒店适配](../../travel_candidates.py#L324) [铁路适配](../../backend/agent/transport.py#L343) |
| 数据和持久化 | 17 张应用表，迁移版本 4。账户经会话持有消息、执行和状态，运行持有事件，行程持有版本及锁定项。候选组目前在运行结果和会话 JSON 中，打车另有 `taxi_choice_contexts`。观察当前主要是运行时暂存和运行结果追踪。 | 先复用现有结构，补任务快照、地图确认点和必要证据关联。见 [数据库审计](audit/database-audit.md)。 |
| Skill 与业务能力 | 16 个 manifest 文档条目，当前正式绑定 0。建议默认自然语言处理景点、天气、附近、打车与已选候选解释，航班、高铁、酒店、复杂路线及多日规划进入独立表单，保存、回滚和导出经明确操作控制。 | `read_skill`、工具组与任务来源一同约束，业务能力调用与 Skill 文档读取分别验收。 [Skill 审计](audit/agent-skill-audit.md) |
| 暂未使用的工具 | 明确区分启用、允许、可见与使用。订单工具、Parallel `send_feedback`、OSM `geocode`、RollingGo 详情之外的标签和静态信息均无当前注册授权，完整余项见 MCP 表。当前高德 JS 点位选择无需启用这些扩展工具。 | 后续只逐项绑定产品必需能力。 [工具表](audit/mcp-tool-catalog.md#统一工具表) |

## R14-02 至 R14-10 实施拆分

以下为后续验收计划。请求和响应是建议契约样例。迁移、UI、代码及测试保持待开发状态。已有 API 优先扩展，示例日期仅表示字段格式，真实验收日期以北京时间和供应商可查窗口选择。

### 共用接口与命令

- **提交接口** `POST /api/v2/conversations/{id}/messages`。请求 `{"client_request_id":"req-1","task_request":{"task_type":"<任务>","parameters":{}}}`，依赖型建议沿用 `If-Match` 与 `X-Task-Suggestion`。当前 HTTP 202 `{"run_id":"r","message_id":"m","events_url":"/api/v2/runs/r/events"}`，SSE 与 `GET /api/v2/runs/{run_id}` 返回状态与结果。下面结果样例为业务数据子树，复用已存在事件和公共结果外壳。
- **候选动作** 沿用相同 POST，提交 `{"client_request_id":"req-2","result_action":{"action":"ask","query_id":"q","candidate_id":"c"},"text":"这班适合带老人吗？"}`，服务器验证 owner、会话、旅行版本、有效期、证据。
- **回归命令** 项目根先在当前 PowerShell 设置 `$env:PYTHONPATH='tests/travel_agent/repair'`，随后以 `.\.venv-flight\Scripts\python.exe -B -X utf8 -m unittest <测试模块或方法>` 执行下表命令。与正式接口等价的注入 HTTP 测试使用独立数据库资源。正文里新增的 R14 断言需随对应改动落地。
- **浏览器命令** `.\.venv\Scripts\python.exe -B -X utf8 tests/travel_agent/repair/r13_map_browser.py "<Chrome路径>"` 用于地图无凭据和假 SDK 回归。工作台基线用 `.\.venv-flight\Scripts\python.exe -B -X utf8 -m scripts.travel_agent.run_repair_ui_fixture --browser-python .venv/Scripts/python.exe --out "<已授权证据目录>"`，使用注入供应商。真实地图、模型和供应商项目各用真实配置在隔离本地实例重复指定浏览器步骤并核对请求、事件、结构化结果和截图。
- **真实验收请求** 在已获授权的隔离本地服务，将各项示例落成 UTF-8 JSON，通过已登录测试会话执行 `curl.exe -fsS -b "<临时测试会话cookie文件>" -H "X-CSRF-Token: <测试会话CSRF>" -H "Content-Type: application/json" --data-binary "@<请求文件>" "http://127.0.0.1:8000/api/v2/conversations/<测试会话ID>/messages"`。随后按 202 的 `events_url` 执行 `curl.exe -fsSN -b "<临时测试会话cookie文件>" "http://127.0.0.1:8000<events_url>"`。频次与费用按真实运行单列。原始 MCP 输入契约均引用 [完整 JSON Schema](audit/mcp-tool-catalog.md#真实工具逐项-schema)，不得将客户端参数直接作为供应商 arguments。

### R14-02 任务数据、API 契约、数据库迁移

- **02A 固定任务入口**。修改 [`structured_tasks.validate_request`](../../backend/structured_tasks.py#L99)、[`post_message`](../../backend/app.py#L712)、[`agent_storage.start`](../../backend/agent_storage.py#L176) 与 [`submitTravelTask`](../../frontend/chat/chat.js#L1146)。任务 JSON 持久化增加 `entry_point`、`schema_version`、用户确认时间和引用版本，由服务端生成。独立表单提交一个既有航班请求，回读 202 和同一 run 的任务快照。前端双击维持一个 run，普通聊天不得伪造表单授权。MCP 无。命令 `-m unittest test_r13_structured_messages test_r13_task_handoff`。
- **02B 迁移和约束**。改 [数据库初始化与迁移入口](audit/database-audit.md) 及 [`_persist_state`、`finish`](../../backend/agent_storage.py#L93)。优先复用 `runs.request_options`、`conversation_state.state_json`、`runs.result_json` 和 `run_events.payload`，先通过迁移 v4→v5 测试再确定是否需要独立的观察关联表。确认的点增加 `id,label,address,lon,lat,crs,source,confirmed_at`。现有 `GET /api/v2/conversations/{id}/state` 预期含 `{"map_selection":{"origin":null,"destination":null,"version":1}}`。浏览器刷新、切换会话、旧版本提交，断言数据完整、跨属主拒绝、旧版本 409、无正式行程写入。MCP 无。使用 [SQLite 内存迁移探针](audit/database-audit.md) 并新增 v4→v5、幂等及旧数据回归。

### R14-03 高德真实地图

- **03A SDK 配置及生命周期**。改 [`map_sdk.public_config/forward`](../../backend/map_sdk.py#L24) 与 [`mapView`](../../frontend/chat/tasks/map/map-provider.js#L75)。沿用 `GET /api/v2/chat/task-options`，响应 `{"map_config":{"enabled":true}}` 展示启用语义，实际公开字段见高德分册。无数据库新增或 MCP。新版 JS Key、域名白名单、安全密钥按官方配置核实。实际点击地图入口、切换页面回开，无凭据另验证降级。命令 `-m unittest test_r13_map_bootstrap` 和地图浏览器命令。真实底图事件、受限代理、无安全密钥下发齐全才通过。
- **03B POI 搜索、点击和恢复**。改 [`buildMapPanel`](../../frontend/chat/tasks/map/map-panel.js#L36)、`mapView`、[`task_options`](../../backend/structured_tasks.py#L39)。搜索和经纬度地址解析先用 JS SDK，范围走 AMap 已配置 Web 能力。地图点击右侧选择复用 02B 的点对象。建议 `PATCH /api/v2/conversations/{id}/state/map-selection`，请求 `{"expected_version":1,"origin":{"label":"贵阳北站","address":"公开地址","lon":106.67,"lat":26.62,"crs":"GCJ02","source":"amap_js"},"destination":null}`，响应 `{"version":2,"map_selection":{"origin":{"point_id":"p"},"destination":null}}`。输入数值为格式示例。MCP 无，独立一般 AMap MCP 当前未配置。用真 SDK 搜索、点选起终点、交换、刷新和跨会话，验证来源和坐标系，目录 WGS84 仅转换一次。命令为真实地图浏览器步骤加 02B 所有权测试。

### R14-04 地图路线与真实打车

- **04A 路线与地图**。改 [`TransportCalls.call`](../../backend/agent/transport.py#L434)、[`route_map`](../../backend/agent/form_queries.py#L285)、`buildMapPanel`。提交 `map_route` 参数 `{"origin_point_id":"p","destination_point_id":"q","mode":"car"}`，结果 `{"distance_km":5.5,"duration_min":15,"geometry":null,"evidence_ids":["e"]}`。真实 OSM [route 完整 Schema](audit/mcp-tool-catalog.md#osm--route)，有轨迹才保留 `geometry`、坐标系和来源。复用运行结果，避免另建路线表。UI 选真实起终点查询和恢复，遇到无轨迹应保留来源和端点示意。命令 `-m unittest test_r13_structured_messages test_r13_map_bootstrap` 加真实请求与地图浏览器。
- **04B 报价和点确认闭环**。改 [`QuoteCalls.taxi_points/taxi_quote`](../../backend/agent/quotes.py#L298) 和 [`TaxiAdapter`](../../travel_candidates.py#L172)。可从聊天引导确认，地图工作台亦可提交 `taxi_quote` 参数 `{"origin_point_id":"p","destination_point_id":"q","vehicle_class":"经济"}`。结果子树 `{"query_id":"q1","status":"choice_required","candidates":[{"candidate_id":"c"}]}` 或 `{"query_id":"q1","status":"success","quotes":[],"evidence_ids":["e"]}`。原生 [get_taxi_service 完整 Schema](audit/mcp-tool-catalog.md#amap-taxi--get_taxi_service)。复用 `taxi_choice_contexts`，为失败重试明确消费与取回语义。浏览器确认上下车点，真实报价在获得费用授权后验证价格与车型及来源。命令 `.\.venv-flight\Scripts\python.exe -B -X utf8 -m unittest discover -s tests/travel_agent/m19b` 加真实请求。订单工具不得被调用。

### R14-05 航班工作台与持久化

- **05A 参数和恢复**。改 [航班表单](../../frontend/chat/tasks/flight-search.js)、`submitTravelTask`、`validate_request`。沿用 `flight_search` 参数 `{"origin":"上海","destination":"贵阳","depart_date":"2026-12-04","adults":2,"cabin":"economy","currency":"CNY","max_results":3,"nonstop":true}`，返回 202。请求和真实 UTC/当地日期口径保留在任务快照，界面保存原先修改、人群、舱位和推理档。此小步只固定 API 与数据，使用注入供应商确认网络调用次数及无自动执行。命令 `-m unittest test_r13_structured_messages test_r13_conversation` 加工作台浏览器。
- **05B 候选持久引用**。改 [`cards_for`](../../backend/agent/form_queries.py#L37)、[`completed_query`](../../backend/agent_storage.py#L478)，复用 `query_id,candidate_id,expires_at,trip_version` 和 `runs.result_json`。预期业务结果 `{"query_id":"q","candidates":[{"candidate_id":"c","evidence_ids":["e"]}]}`。UI 双标签刷新、选择、改日期重查，断言旧候选失效、部分成功候选按明确策略保存。验收入口与 05A 相同，MCP 实际调用留到 06。

### R14-06 航班 MCP 与模型交付

- **06A 原生工具适配**。改 [`form_flights.search_flights`](../../backend/agent/form_flights.py#L45)、[`read_fares/flight_options`](../../backend/providers/variflight_mcp.py#L82)。沿用 05A 的 API。保存航司、计划时刻、机场、基础每人价、币种、税费状态、采集时间和证据。工具为 [resolve_airports](audit/mcp-tool-catalog.md#flights--resolve_airports)、[search_flights](audit/mcp-tool-catalog.md#flights--search_flights) 及 [VariFlight Aviation 上游](audit/mcp-tool-catalog.md#mcp-包装器直连上游)。实际浏览器核对同日期同方向，未证实税费单列。命令 `-m unittest test_r13_mcp_config test_r13_transport_delivery` 加有供应商授权的真实请求。
- **06B 模型读取与成文**。改 [`ChatService._run`](../../backend/agent_service.py#L481)、[`run_agent`](../../backend/agent/runtime.py#L551)、[`query_summary`](../../backend/agent/form_queries.py#L80)。工作台仍显示结构化候选，同时沿既有运行结果增加 `{"text":"模型回答","evidence_ids":["e"],"candidates":[]}` 的语义。复用现有 trace 与事件，记录实际读取 Skill、工具 arguments、观察回读和最后模型答复证据。验证正常、缓存、空结果、模型不可用和过期续聊，UI 实际提交及选择。命令 `-m unittest test_r13_structured_messages test_r13_reply_composer` 加同一表单真实 ModelArts 和飞常准链。

### R14-07 铁路与酒店工作台

- **07A 铁路**。改 [铁路表单](../../frontend/chat/tasks/rail-search.js)、[`station_options`](../../backend/structured_tasks.py#L74)、[`TransportCalls.rail`](../../backend/agent/transport.py#L343)。`rail_search` 参数 `{"origin":"shanghai-hongqiao","origin_city":"上海","destination":"guiyang-north","destination_city":"贵阳","date":"2026-12-04","adults":2,"children":1}`，卡片返回候选、票价计算口径、席别及证据。工具为 [12306 站码](audit/mcp-tool-catalog.md#12306--get-station-code-by-names)、[get-tickets](audit/mcp-tool-catalog.md#12306--get-tickets)、[Tripmatch](audit/mcp-tool-catalog.md#flights--searchtraintickets)，备用规则和来源显式，不混合缓存。持久变量用任务快照和候选组。界面验证城市车站、预售窗、候选比较与恢复。命令 `-m unittest test_r13_mcp_config test_r13_structured_messages` 加真实请求。
- **07B 酒店**。改 [酒店表单](../../frontend/chat/tasks/hotel-search.js)、[`QuoteCalls.hotel_search`](../../backend/agent/quotes.py#L384)、[`HotelAdapter`](../../travel_candidates.py#L297)。`hotel_search` 参数 `{"place_id":"jiaxiulou","check_in":"2026-12-04","nights":2,"adults":2,"rooms":1,"children":1,"child_ages":[8]}`，结果含 `query_id,candidate_id,detail_status,availability_status,evidence_ids`。多房等确认人数分配契约后增可选 occupancy 并保存，不引入新酒店通用表。工具为 [searchHotels](audit/mcp-tool-catalog.md#rollinggo--searchhotels)、[getHotelDetail](audit/mcp-tool-catalog.md#rollinggo--gethoteldetail)。浏览器提交酒店后查看房型，详情缺失时保留候选并说明范围，验证每晚、整段、房间数、退改和库存有来源。命令 `-m unittest test_r13_hotel_draft test_r13_structured_messages` 加获授权的真实请求。

### R14-08 简单 Skill 自然语言

- **08A 能力分流**。改 [`load_registry`](../../backend/skills/registry.py)、[`context`](../../backend/agent/context.py#L113)、[`CapabilityDirectory`](../../backend/tools/capabilities.py#L56)。沿用消息 `{"client_request_id":"r","text":"贵阳明天天气怎么样？","reasoning_effort":"max"}`，202 后结果含 `text,evidence_ids`。按 [16 项分类](audit/agent-skill-audit.md) 声明策略来源和每种入口的可见工具，观察追踪复用 run。工具用 [weather_forecast](audit/mcp-tool-catalog.md#open-meteo--weather_forecast)、[find_nearby_pois](audit/mcp-tool-catalog.md#osm--find_nearby_pois)、自然语言可见打车封装和本地知识/票价。浏览器至少各选天气、景点、票价、附近餐饮、打车，以及只提航班关键词应弹建议而不调用供应商。命令 `-m unittest test_r13_routing test_r05_skills.SkillContracts` 加真实 ModelArts 及经批准的供应商工具。
- **08B 受控写入**。改 `CapabilityDirectory`、`post_message` 及保存确认入口检查。浏览器聊天中讨论保存不修改行程，点确认才从已有 `POST /api/v2/trips` 提交 `{"draft_id":"d","draft_version":1,"confirmed":true,"confirmation_token":"<原草稿令牌>","idempotency_key":"save-1","accepted_unknowns":[]}`，读回 `{"trip_id":"t","revision":1}`，`accepted_unknowns` 须等于原草稿的未知项。无外部 MCP，沿用 `trips,trip_versions,trip_locks`。在隔离库运行 `-m unittest test_r11_plan test_r13_task_handoff`，断言跨属主无写入、重复确认仅一版。

### R14-09 统一循环、上下文和记忆

- **09A 分步收敛**。改 `_run/run_agent/execute_query`，沿用原消息和结果读取 API。候选追问用共用候选请求，期望 `model.started → model.responded（选择工具）→ tool.started → tool.finished → model.started → model.responded（最终成文）→ run.completed` 的因果轨迹，纯历史可由真实模型读已确认观察而零供应商。落地按工具观察保留 `call_id,observation_id,evidence_ids,tool/schema_version`，沿用 run 及 events。MCP 仍由各受授权 Skill 的真实 Schema 决定。工作台复测缓存和跨轮。命令 `-m unittest test_r11_protocol test_r11_stream test_r13_reply_composer`。
- **09B 复杂行程表单和记忆**。改 [行程入口](../../frontend/chat/tasks/itinerary-form.js)、`structured_tasks.validate_request`、`TripPlanner` 调用面和 `context`。新 `itinerary_plan` 参数建议 `{"start_date":"2026-12-04","days":3,"origin":"贵阳","interests":["自然景观"]}`，结果引用 `draft_id,revision,evidence_ids` 和未确认缺口。复用 `planning_drafts`、会话状态和旅行版本。地图和天气允许，航班、铁路、酒店需要各自已确认的工作台参数。验证真实 ModelArts 只读已确认输入，旅行版本变更不污染其他会话。命令 `-m unittest test_r13_conversation test_r13_task_handoff test_r11_plan` 加真实浏览器表单、重新打开和显式确认保存。

### R14-10 真实端到端

- **10A 小样本真链路**。现有消息、状态、run、SSE API 和共用 JSON，检查 [`post_message`](../../backend/app.py#L712)、`_run/run_agent`、`finish`、[前端恢复](../../frontend/chat/chat.js#L827)。用真实登录、真实 SDK、ModelArts 和已授权供应商验 03–09 的正负例，确认旧版/无权限/取消/跨会话时不触发副作用。网络费和调用次数、状态转换、截图、币种和证据原文逐项记。沿用共用 curl 及浏览器操作，不新增业务 DB。
- **10B 发布验收回归**。以真实样本和原始数据集关联 case_id，先逐项验收再按预算跑预先冻结的完整批次。命令先运行 [测试环境分册](audit/test-environment-audit.md) 的分组与审阅脚本，再按同一路由真实请求，报告首次决策、交付、取消、缓存、权限、恢复和使用成本。验收以用户批准的 R14 门槛及所引用原始阈值为准，证据未齐保留对应待验状态。

## 本轮本地验证

`$env:PYTHONPATH='tests/travel_agent/repair'` 后运行 `.\.venv-flight\Scripts\python.exe -B -X utf8 -m unittest test_r03_registry test_r03_stdio test_r13_mcp_config test_r13_map_bootstrap test_r13_structured_messages test_r13_task_handoff`，35/35，34.648 秒，退出 0。覆盖 MCP 注入与真实本地测试 stdio 子进程的分页、错误和取消，表单正式 API 注入、地图配置、依赖型任务，未作为真实供应商结果计数。F 分册另有 62/62，部分用例和这组重叠。B 分册验证真实 SQLite 内存迁移和完整性。R14-02 等待本轮结果确认。
