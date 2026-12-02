# R14-01 高德地图与打车审计

审计日期 2026-12-02（北京时间）。源码基线 `72d271de89dfddb2180f673876ac7a215e0fa8e2`。本报告区分源码、官方协议、历史实测和当次环境。真实 MCP 目录与协议回包详见 [工具目录](mcp-tool-catalog.md)。

## 高德 JS SDK 2.0

| 能力 | 当前实现 | 验证口径 |
| --- | --- | --- |
| 真实底图加载 | `sdk` 使用高德云脚本 2.0，`mapView` 创建实例、等候 `complete`，错误或超时降级到目录。JS API 平台的浏览器 Key 和安全码必须同时有效，浏览器 Key 通过登录后的 `task-options` 返回，安全码由同源 `/_AMapService` 代理注入。 | 源码已核对。本机有效配置未提供 `AMAP_JSAPI_KEY` 与 `AMAP_JSAPI_SECRET`，在线底图为 `BLOCKED`。现有浏览器测试用本地 SDK 替身。 [sdk](../../../frontend/chat/tasks/map/map-provider.js#L3) · [mapView](../../../frontend/chat/tasks/map/map-provider.js#L75) · [public_config/forward](../../../backend/map_sdk.py#L24) · [官方快速上手](https://lbs.amap.com/api/javascript-api-v2/getting-started) · [官方安全密钥说明](https://lbs.amap.com/api/javascript-api-v2/guide/abc/jscode) |
| 地点、POI 地址搜索 | `filter` 只搜索后端返回的本地目录。候选可含地区、地址提示、别名、数据来源和坐标。高德在线 `AMap.PlaceSearch` 与 `AMap.AutoComplete` 尚未加载，代理的白名单也不包含地点搜索。 | 源码缺失，官网能力与项目实际范围已分开核对。[目录生成](../../../backend/structured_tasks.py#L39) · [面板过滤](../../../frontend/chat/tasks/map/map-panel.js#L96) · [代理白名单](../../../backend/map_sdk.py#L13) · [官方 POI 插件](https://lbs.amap.com/api/javascript-api-v2/guide/services/autocomplete) |
| 点击、起终点和标记 | 地图标记或目录列表可选择已知地点，再设为起点或终点。支持交换、清空、地址/地区提示。仅具有目录端点资格的地点可提交。高德事件支持 `map.on('click')` 与 `e.lnglat`，当前实现只绑定 Marker 点击，未支持任意底图点击或逆地理编码。 | 源码已核对，历史替身场景验证选择、过滤、标签、降级。 [面板交互](../../../frontend/chat/tasks/map/map-panel.js#L76) · [端点更新](../../../frontend/chat/tasks/map/map-panel.js#L114) · [标记绑定](../../../frontend/chat/tasks/map/map-provider.js#L125) · [官方事件](https://lbs.amap.com/api/javascript-api-v2/guide/events/map_overlay) |
| 坐标转换与状态 | 目录坐标要求 WGS84，浏览器读取 `longitude`、`latitude` 后按 `[lng,lat]` 成批交给 `AMap.convertFrom` 的 `gps` 模式。坐标用于绘制，表单只发送目录 ID 和模式。任务弹窗在当前加载期间保留草稿，刷新后无选点、视口或过滤状态恢复。 | 源码已核对。高德 Web API 的官方转换从 GPS 等源坐标到高德坐标。未来 SDK 点击点应保留高德坐标系标签，避免在 SDK 渲染时重复转换。 [gps/convert](../../../frontend/chat/tasks/map/map-provider.js#L40) · [表单](../../../frontend/chat/tasks/map-picker.js#L7) · [草稿](../../../frontend/chat/tasks/task-home.js#L141) · [官方坐标转换](https://lbs.amap.com/api/webservice/guide/api/convert) |
| 路线展示 | 前端 `routeMap` 能展示 `LineString` 或明确标注的起终点位置示意（SVG 与高德虚线两种）。正式地图表单后端 `route_map` 当前只返回两端点、模式、距离、时长、查询时间和来源，未填几何。现有正式路径通常只能展示位置示意，SDK 的 `AMap.Driving` 等算路插件也未接入。 | 源码已核对。现有 R13-10C 与 R13-12 浏览器证据使用替身或固定服务。 [routeMap](../../../frontend/chat/tasks/map/map-route.js#L31) · [Polyline](../../../frontend/chat/tasks/map/map-provider.js#L133) · [后端路线卡](../../../backend/agent/form_queries.py#L285) · [历史 R13-10C](../../review/R13-10C.md#L40) · [官方 JS 路线插件](https://lbs.amap.com/api/javascript-api-v2/guide/services/navigation) |

`GET /api/v2/chat/task-options` 经鉴权返回地点数据与地图公开配置，`GET /_AMapService/{path}` 经鉴权代理既有白名单。代理验证浏览器 Key、不接受来客提交的安全参数，固定主机，不跟随重定向，限制请求和回包长度，并对响应类型与安全码泄露做检查。新增插件如有代理依赖，要在真实浏览器记录实际路径与字段，再扩展最小白名单。 [正式路由](../../../backend/app.py#L695) · [代理实现](../../../backend/map_sdk.py#L47)

## 高德 Web API、独立地图 MCP 与项目路由

| 接口 | 项目接法 | 已知边界 |
| --- | --- | --- |
| 高德 v5 地点 HTTP | 餐饮 `QuoteCalls._amap_places` 发 `place/text`，参数为 Web 服务凭据、`keywords`、`region`、`city_limit`、`page_size`、`show_fields=business`、`location`、`sortrule`，本地 `gcj02` 转换目录坐标，最终使用供应商 POI 渲染餐饮结果。酒店区域验证复用同 HTTP 路径，并要求酒店名唯一匹配行政区。 | 这是 HTTP 调用，暂无通用地图表单在线搜索接口。配置检查确认本机有 `AMAP_KEY`，未据此推断当前实际权限。餐饮与酒店位置调用使用的 flag/路径不同。 [餐饮 POI](../../../backend/agent/quotes.py#L570) · [酒店区县验证](../../../backend/agent/planning_logistics.py#L349) · [官方 v5 POI](https://lbs.amap.com/api/webservice/guide/api-advanced/newpoisearch) |
| 高德地理与逆地理 Web API | 官方分别提供地址→高德经纬度、经纬度→结构化地址。当前公开地图表单未使用这两个能力。高德数据里地点中心与真实上车入口可能不同，选择时保留供应商 POI ID、名字、精度和来源。 | 官方文档能力，未进行本阶段业务调用。 [地图面板](../../../frontend/chat/tasks/map/map-panel.js#L79) · [地理/逆地理编码](https://lbs.amap.com/api/webservice/guide/api/georegeo/?type=spa) · [POI 与入口点说明](https://lbs.amap.com/faq/basis/location/43730) |
| 高德 v5 路线 HTTP | 仅当前特定规划分支 `libo_route` 才在高德选定唯一地点后读取 `direction/driving` 或 `direction/transit/integrated`，用高德坐标与 `show_fields=cost`。SSE/trace 证据记录耗时、摘要和来源。 | `libo_taxi` 的 `route.taxi_cost` 属路线预估参考。真正按车型返回价格区间的是打车 MCP，单次路线的成本或公里数不能映射为该报价。 [libo_route](../../../backend/agent/planning_logistics.py#L163) · [费用和证据](../../../backend/agent/planning_logistics.py#L210) · [libo_taxi](../../../backend/agent/planning_logistics.py#L241) · [官方路线 Web API](https://lbs.amap.com/api/webservice/guide/api/newroute) |
| 独立高德地图通用 MCP | 官方 MCP 产品提供地理/逆地理、关键字/周边/详情、驾车/步行/骑行/公交等地理工具。正式项目运行设置只将 `AMAP_KEY` 绑定到 `amap-taxi`；通用地图 MCP 与该服务的 endpoint 和目录不同。 | 当前正式注册缺通用地图 MCP。官方功能描述用于选型，真实服务完整 JSON Schema 以及本账号能访问哪些工具要以对应连接 `tools/list` 为准。 [运行配置](../../../backend/config.py#L42) · [打车 endpoint 映射](../../../backend/agent/quotes.py#L60) · [历史配置核对](../../review/R13-09.md#L11) · [高德通用 MCP](https://lbs.amap.com/api/mcp-server/) · [官方接入](https://lbs.amap.com/api/mcp-server/gettingstarted) |
| 正式地图表单的路线 | `map_route` 绑定 `osm/route`，表单校验两个已收录 ID 与 `car\|walk`。后端用 WGS84 目录坐标和 `car\|foot` profile，请求使用 OSM 适配器格式。结果有来源、`distance_m`、`duration_s`；高德 JS SDK 可以独立负责展示。 | 路线供应商当前为 OSM。坐标分支按适配器转换，OSM 字符串使用 `lat,lng`，高德字符串使用 `lng,lat`。 [表单校验](../../../backend/structured_tasks.py#L124) · [路由供应商](../../../backend/agent/form_queries.py#L18) · [transport.call](../../../backend/agent/transport.py#L493) · [route_waypoints](../../../travel_transport_skills.py#L36) |

## 高德打车 MCP

当前正式服务标识 `amap-taxi`，项目允许的远端原名只有 `get_taxi_service`。运行开关优先为 `TRAVEL_M08_AMAP`，回退 `TRAVEL_M19_QUOTES`；本机默认未启用。加载目录后给模型暴露的应用包装是 `taxi_points` 与 `taxi_quote`。官网描述前者的远端能力为行前规划，另有独立确认/订单能力；本阶段只做目录与只读边界审计。真实供应商 Schema 及目录状态集中在 [MCP 工具目录](mcp-tool-catalog.md)。 [服务配置](../../../backend/config.py#L42) · [允许工具](../../../backend/agent/quotes.py#L32) · [构建包装器](../../../backend/agent/quotes.py#L177) · [官方打车能力](https://lbs.amap.com/api/skill/ready-to-use/amap-ride-hailing-skill)

| 环节 | 源码行为 |
| --- | --- |
| 选点 | `taxi_points` 接收明确的 `origin`、`destination` 文本，按已核对目录将其转换成 `CITY_POINTS` ID，并验证方向与会话约束。部分景点转换成入口/停车点参考。 `TaxiAdapter.query` 发当前供应商字段 `origin`、`destination`、`origin_city`、`destination_city`、`agent_name`、`departure_time`、`arrival_time`、`vehicle_type`、`vehicle_brands`、`price_range`、`price_reference`、`power_source`、`vehicle_body`、`incar_environment`、`driver_requirements`、`route_requirements`、`waypoints`、`businessData`。这些是已审计的调用参数，完整远端约束以目录为准。 [包装器](../../../backend/agent/quotes.py#L298) · [query](../../../travel_candidates.py#L177) |
| 确认后报价 | `taxi_quote` 可用 `context_id + choice_id`，或用当前会话最近上下文和 `choice_index`，可按 `vehicle_class` 过滤。禁止同一运行代替用户选择。供应商续请求保留缓存的条件，仅替换所选端点或经停点并带回该组的 `businessData`。选点上下文和报价各自有 10 分钟与 5 分钟时限。 [报价包装](../../../backend/agent/quotes.py#L329) · [choose](../../../travel_candidates.py#L192) · [作用域和 TTL](../../../travel_candidate_context.py#L14) |
| 返回与证据 | `taxi_entities` 从直接对象或 text JSON 提取 `entities`。`amap_car_point` 解析上下车场景、返回候选；`amap_car_plan` 解析 `transportTypeInfoList`、车型与 `minPrice/maxPrice`。缺金额、金额区间倒置或无可用车型标为失败。包装结果按整车 CNY 整数分生成证据，分开呈现车型、价格范围与查询状态，`booking_status=not_booked`。 [供方回包适配](../../../travel_candidates.py#L99) · [生成候选及证据](../../../travel_candidates.py#L210) · [报价业务回包](../../../backend/agent/quotes.py#L361) |
| 限制与现存行为 | 允许目录 ID/文本选点，暂未接受表单动态 `location`。候选序号续轮先由后端解析与查询，随后尝试 `quote_draft` 模型成文，模型不可用或输出未被采纳时已有固定摘要。正式 UI 只有地图路线，没有单独的打车表单。 [打车分发分支](../../../backend/agent_service.py#L676) · [报价续轮](../../../backend/agent_service.py#L735) · [地图字段](../../../frontend/chat/tasks/map-picker.js#L3) |

历史结果分开记录。R13-09 报告记录真实 `get_taxi_service` 选点成功，4 个候选，未询价或叫车。M19B 报告的 S2-044 历史验收是两轮真实选点再报价，带结构化观察与证据。R13-10C、R13-12 的浏览器覆盖为替身/固定供应商。2026-12-02 本分支审计未执行收费风险的报价或任何订单操作。 [R13-09](../../review/R13-09.md#L22) · [M19B 案例清单](../../phase2/reviews/M19B-acceptance.md#L20) · [R13 地图替身浏览器](../../../tests/travel_agent/repair/r13_map_browser.py#L1) · [R13-12 浏览器口径](../../review/R13-12.md#L66)

## 地图与报价契约设计候选

以下字段准备经过 R14-02 契约评审与 R14-03、R14-04 实测后定稿。前端以结构化端点对象为内部单一表示，表中的平铺字段用于对齐需求和映射，复用现有 `origin/destination` 目录 ID、结构化任务、候选组、工具观察与 evidence。

| 设计字段 | 现有可对照字段 | 计划校验 |
| --- | --- | --- |
| `origin_name`、`destination_name` | UI 显示 `label`，目录 ID 或打车适配器 `origin/destination` 文本互相独立。 | 名字供展示与回查，目录端点经服务器重查；动态点保留 `provider_poi_id`、来源类型与选点时间。 |
| `origin_address`、`destination_address` | 目录 `address` 可能是地区占位文本。 | 区分供应商逆地理值和名称/地区回退，不精确地址仍可保留可验证坐标。 |
| `origin_location`、`destination_location` | 目录 `coordinates.latitude/longitude`；高德 Web API 用 `lng,lat`，动态打车坐标入参须由远端 Schema 确认。 | 内部使用具名数值，验证有限值、范围、顺序和适用地区；杜绝按文本地址猜坐标。 |
| `origin_coordinate_system`、`destination_coordinate_system` | 目录为 WGS84；供应商高德格式为 GCJ-02。 | 在入站保存原始声明。以供应商要求产生转换视图并记转换方法/来源；以 WGS84 到 GCJ-02 的已知点实测。 |
| `route_mode` | 当前 `task_request.parameters.mode` 为 `car\|walk`。 | 若保留现有外部字段 `mode`，不要在同一请求引入第二个可冲突的模式字段。选点和估价各自校验。 |
| `vehicle_type` | 打车远端请求由 `TaxiAdapter.query` 生成数组，包装器筛选字段名为 `vehicle_class`。 | Schema 与实测均支持才映射。路线查询不依赖车型报价值；没有合法报价时返回缺失/失败状态。 |
| `passengers` | 旅行条件可记录成人/儿童；当前打车适配器没有该远端字段。 | 只用于用户解释或经验证的车型适用性；不让整车估价按人数相乘，不传给未声明的远端字段。 |
| `query_id` | 结构化查询卡已有组级 `query_id`，打车候选另有 `context_id/choice_id`。 | 用已有候选/查询组保存任务关联、作用域、有效期及 evidence 引用；供应商 token 不返回到前端。区分请求幂等键、选点上下文及报价组。 |

## 后续验证入口

- 本地地图代理与目录字段回归，使用项目虚拟环境并按仓库规则设置测试路径，执行 `python -B -m unittest test_r13_map_bootstrap test_r13_structured_messages test_r13_mcp_config test_m07 test_m08`。浏览器替身使用 `python -B tests/travel_agent/repair/r13_map_browser.py <chrome.exe>`。替身验证 UI 状态和渲染。 [测试类](../../../tests/travel_agent/repair/test_r13_map_bootstrap.py#L19) · [地图脚本参数](../../../tests/travel_agent/repair/r13_map_browser.py#L40)
- R14-03 真实浏览器门槛为有效 JS API 配置下真实底图 `complete`，用非目录 POI 从搜索结果选中起点，任意地图点击后解析终点，显示地址和起终点标记，刷新后恢复已保存状态，串会话读不到前一会话选点。用浏览器 network + 服务端复核权限和只读性。需为这条真实浏览器路径实现验收脚本，不能用当前 SDK 替身脚本代替。
- R14-04 使用真实目录约束及已知两点分别核对路线与只读报价。路线验收包括模式、来源、坐标系、线段和无路线处理；打车验收包括供应商选点和用户确认、期限、车型整车区间、证据、模型回读、刷新恢复，订单数保持 0。启用受管服务和计费额度须按该阶段授权安排。

本分报告读取源码、历史证据和官方文档。`.\.venv-flight\Scripts\python.exe -B -m unittest discover -s tests/travel_agent/repair -p test_r13_map_bootstrap.py -v` 通过 3/3（测试自身耗时 0.004 秒，命令耗时 1.840 秒，退出码 0），断言覆盖配置与 CSP、代理白名单和凭据隔离、目录坐标来源。代理网络使用 Mock。当前真实 SDK 浏览器链 `BLOCKED`，官网产品能力为文档级验证。本分报告未发出模型、供应商业务或订单请求。实际 MCP 审计批次及测试结果以总报告和工具目录为准。
