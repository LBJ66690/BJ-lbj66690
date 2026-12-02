# R14-01 前端架构审计

审计日期 2026-12-02（北京时间）。源码基线 `72d271de89dfddb2180f673876ac7a215e0fa8e2`。

已验证项来自基线源码和测试入口检查。浏览器实测、地图库加载和在线供应商回包在此分报告中标为 `NOT_RUN`。引用的 R13 浏览器结果是历史固定回放。

## 页面和组件

| 入口或组件 | 文件与职责 |
| --- | --- |
| 正式聊天工作台 `/`、`/chat` | [路由](../../../backend/app.py#L468) 送出 [聊天 HTML](../../../frontend/chat/index.html#L6)。页内有登录注册、会话和已保存行程侧栏、旅行工具菜单及空态入口、消息区、已保存行程视图、条件栏和输入区。HTML 入口同时加载 `theme.css`、`chat.css`、`workbench.css`、`tasks/tasks.css`、`tasks/map/map.css` 和通用结果组件 `travel_result.js`。`assets/guizhou-karst.webp` 为工作台图片资产。 |
| 聊天状态与交互 | [chat.js](../../../frontend/chat/chat.js#L12) 持有会话、运行、草稿、候选和旅行条件状态。[assistantNode](../../../frontend/chat/chat.js#L307) 渲染回复、任务建议、查询结果、行程、变更与复查。[taskResultCard](../../../frontend/chat/chat.js#L380) 渲染结构化字段、路线、继续追问、选择和重新查询。[itineraryBlock](../../../frontend/chat/chat.js#L552) 与 [draftControls](../../../frontend/chat/chat.js#L574) 渲染行程与草稿编辑保存。[renderTripView](../../../frontend/chat/chat.js#L718) 对应已保存行程。 |
| 旅行工具弹窗 | [task-home.js](../../../frontend/chat/tasks/task-home.js#L105) 的同一 `dialog` 按字段定义构造铁路、航班、酒店、地图和行程表单。[fields.js](../../../frontend/chat/tasks/fields.js#L1) 是基础字段和不同起终点校验。[catalog-fields.js](../../../frontend/chat/tasks/catalog-fields.js#L18) 提供地点目录、入住区域、车站联动。[task-suggestion.js](../../../frontend/chat/tasks/task-suggestion.js#L48) 提供聊天内建议、已知字段/缺失字段和状态控制。 |
| 路线和地图 | [map-panel.js](../../../frontend/chat/tasks/map/map-panel.js#L36) 构造底图、目录过滤、起终点、地址/地区提示和管理按钮。[map-provider.js](../../../frontend/chat/tasks/map/map-provider.js#L75) 挂载实际 SDK 和覆层。[map-route.js](../../../frontend/chat/tasks/map/map-route.js#L31) 渲染查询结果图和可展开底图，涉及 `map.css`。通用结果组件复用 [renderResult](../../../frontend/travel_result.js#L231) 的 schema 和卡片渲染。 |
| M04 时间线本地演示 | `timeline_m04.html`、`timeline_m04.css`、`timeline_m04.js`，复用 `travel_result`；[demo_m04.py](../../../scripts/travel_agent/demo_m04.py#L72) 提供页面。 |
| M10 行程复查本地演示 | `travel_recheck.html`、`travel_recheck.css`、`travel_recheck.js`、`travel_patch.js`，复用 `travel_result`；[demo_m10.py](../../../scripts/travel_agent/demo_m10.py#L68) 提供页面。 |
| M11 旅行工作台本地演示 | `travel_workbench.html`、`travel_workbench.css`、`travel_workbench.js`，复用 `travel_result`；[demo_m11.py](../../../scripts/travel_agent/demo_m11.py#L324) 提供页面。 |
| Skill 本地演示 | `demo_skills_live.html`、`demo_skills_live.js`，复用 `travel_result`；[demo_skills_live.py](../../../scripts/travel_agent/demo_skills_live.py#L25) 管理页面和静态资源。 |
| M02 本地交互预览 | `travel_chat_demo.js` 由 [preview_m02.py](../../../scripts/travel_agent/preview_m02.py#L75) 注入页面。[提交监听](../../../frontend/travel_chat_demo.js#L31) 处理演示输入。 |

## 复杂任务入口与字段

入口菜单与空态卡片见 [index.html](../../../frontend/chat/index.html#L69)，`data-task` 事件统一由 [task-home.js](../../../frontend/chat/tasks/task-home.js#L286) 处理。已注册 `task_type` 的任务也可由聊天建议卡进入。

| 入口 → `task_type` | 完整表单字段与约束 | 参数构造与提交 |
| --- | --- | --- |
| 航班查询 `flight` → `flight_search` | 必填 `origin`、`destination`（城市或机场文本，上限 120 字符，两端不同）、`depart_date`；`adults` 1–9，默认 1；`cabin` `economy`、`premium_economy`、`business`、`first`，默认首项；`max_results` 1–12，默认 3；`nonstop` 仅直飞。页面限定大陆单程查询。 | [flight-search.js](../../../frontend/chat/tasks/flight-search.js#L3) 的 `validate`/`parameters`，参数补 `currency: CNY` 并将 `nonstop` 明确为布尔 `true`。`prompt` 生成展示文本。通用 `openTask` 发送。 |
| 火车票查询 `rail` → `rail_search` | 必填 `date`、`origin_city`、`origin`、`destination_city`、`destination`；车站通过各自城市联动，车站 ID 不相同；`adults` 1–9，默认 1；`children` 0–5，默认 0。 | [rail-search.js](../../../frontend/chat/tasks/rail-search.js#L3) 的 `parameters: q => q`，传城市和车站 ID 等七字段。`prompt` 使用站点展示名。通用 `openTask` 发送。 |
| 酒店搜索 `hotel` → `hotel_search` | 必填 `place_id`（入住区域目录）、`check_in`、`nights`（1–14，默认 1）、`adults`（1–9，默认 2）、`children`（0–3，默认 0）、`rooms`（1–3，默认 1）。`child_ages` 随儿童数条件必填，每个 0–17 周岁且数量相符。`next_stop_id` 为选填地点目录 ID。 | [hotel-search.js](../../../frontend/chat/tasks/hotel-search.js#L13) 的 `validate`、`parameters` 把年龄文本拆成整数数组，无儿童发送 `[]`，省略空的下一站 ID。通用 `openTask` 发送。 |
| 地图与路线 `map` → `map_route` | 必填 `origin`、`destination`（不同的目录 ID）、`mode`（`car` 或 `walk`，默认首项）。辅助控件有未纳入请求的搜索文本、地区过滤和地点类型过滤，以及设为起点/终点、交换、清空按钮。 | [map-picker.js](../../../frontend/chat/tasks/map-picker.js#L3) 的 `parameters: q => q`，只提交两个 ID 与模式。`prompt` 使用目录选项和模式显示名。通用 `openTask` 发送。 |
| 行程规划 `itinerary` → 当前无 `task_type` | 必填 `destination`、`startDate`、`days`（1–7，默认 2）、`adults`（1–6，默认 2）、`pace`（`常规节奏` 或 `慢节奏`，默认首项）。选填 `mustVisit`。`destination` 和 `mustVisit` 上限 120 字符。 | [itinerary-form.js](../../../frontend/chat/tasks/itinerary-form.js#L3) 无 `parameters`，`prompt` 拼装文本；[提交分支](../../../frontend/chat/tasks/task-home.js#L208) 将文本附加到聊天草稿，用户再发送。静态例由 `renderSample` 渲染并明确标注。 |

聊天条件栏还有 `destination`、`start_date`、`days`、`adults`、`children`、`child_ages`、`budget_yuan`、`budget_scope`（`group`/`person`）、`must_visit`、`pace`、`return_constraint`。[HTML 字段](../../../frontend/chat/index.html#L96) 与 [send](../../../frontend/chat/chat.js#L1155) 将已修改非空值转换成 `form_patch: {form_version, changes}` 随消息提交。它与行程弹窗的命名、字段和提交语义均不同。会话改名 `rename-input` 最长 200 字符，认证表单字段为用户名和密码，参见 [登录表单](../../../frontend/chat/index.html#L21)、[改名表单](../../../frontend/chat/index.html#L62)。

## 请求、SSE 和恢复

| 前端组件 | 请求和提交点 |
| --- | --- |
| `boot`、`authenticate`、`bindEvents`、`enterApp` | `GET /api/v2/auth/me`，`POST /api/v2/auth/login`、`/register`、`/logout`，`GET /api/v2/ui/reply-schema`。[认证和启动](../../../frontend/chat/chat.js#L1361) · [进入工作台](../../../frontend/chat/chat.js#L804) |
| 会话列表、创建、改名、删除 | `GET/POST /api/v2/conversations`，`PATCH/DELETE /api/v2/conversations/{id}`。[loadConversations](../../../frontend/chat/chat.js#L798) · [会话写入控制](../../../frontend/chat/chat.js#L1283) |
| `selectConversation`、`refreshConditions` | `GET /api/v2/conversations/{id}/messages?limit=100`、`/runs?limit=50`、`/state`。建议点击前更新 `/state`，旧建议另取 `/runs?limit=1`。[切换与初次回读](../../../frontend/chat/chat.js#L827) · [建议版本](../../../frontend/chat/chat.js#L34) · [刷新条件](../../../frontend/chat/chat.js#L956) |
| `openTask`、目录和建议 | `GET /api/v2/chat/task-options`，自行打开的铁路表单追加 `GET /api/v2/chat/task-stations?city=…`；建议预填铁路选择基于本地目录，车站接口调用只在自行打开模式传入。`POST /api/v2/conversations/{id}/suggestions/{suggestionId}/cancel` 取消已持久化建议。[openTask](../../../frontend/chat/tasks/task-home.js#L242) · [bindStation](../../../frontend/chat/tasks/catalog-fields.js#L63) · [dismiss](../../../frontend/chat/tasks/task-home.js#L27) |
| `submitTravelTask`、`submit`、`api` | `openTask` 的提交监听器调用 `readTask` 作数字转换与去除首尾空格，再调用 `task.parameters` 和 `submitTravelTask`。`POST /api/v2/conversations/{id}/messages` 发送 `client_request_id`、展示 `text`、`task_request: {task_type, parameters}`；已有状态版本时用 `If-Match`，有建议 ID 时用 `X-Task-Suggestion`。写入依赖同源会话及 `X-CSRF-Token`。通用普通消息也用同一 URL。后端创建 run 并返回 `202 {run_id,message_id,events_url}`。[表单提交](../../../frontend/chat/tasks/task-home.js#L152) · [submit](../../../frontend/chat/chat.js#L1084) · [api](../../../frontend/chat/chat.js#L86) · [post_message](../../../backend/app.py#L712) |
| 查询结果 `taskResultCard` 与 `send` | `选择这项`、`重新查询`、`继续询问此结果` 通过同地址提交 `result_action: {query_id,candidate_id,action}`。`ask` 先将有绑定前缀写入草稿，再随用户输入发送；过期时禁用现场选择/追问，允许重新查询。卡片也可返回入口，路线卡调用地图组件。[结果卡](../../../frontend/chat/chat.js#L380) · [send](../../../frontend/chat/chat.js#L1155) |
| SSE、取消和重试 | `EventSource GET /api/v2/runs/{runId}/events?after_seq=…` 监听启动、工具、终止事件，按 `seq` 去重并交给 `finishRun`；原连接异常由 `EventSource` 自动重连，当前来源与 run 双重校验。`POST /api/v2/runs/{id}/cancel`、`/regenerate`。流终止重新读旅行条件。后端事件接口支持 `Last-Event-ID` 与 `after_seq`。[connect/onEvent](../../../frontend/chat/chat.js#L1003) · [finishRun](../../../frontend/chat/chat.js#L1054) · [regenerate/stop](../../../frontend/chat/chat.js#L1213) · [SSE 路由](../../../backend/app.py#L796) |
| 行程草稿、保存、导出 | `GET /api/v2/drafts/{id}`、`POST …/edit`、`POST /api/v2/trips`、`GET /api/v2/trips?limit=50`、`GET /api/v2/trips/{id}`、`POST …/exports`、`GET /api/v2/exports/{artifact_id}` 含下载切换。内联变更确认和取消另发 `POST /api/v2/trips/{id}/patch/{commit,discard}`，由 [trip_revisions.py](../../../backend/trip_revisions.py#L41) 注册。此控件网络失败后可再次提交，当前无单独的操作状态 GET 调用。[草稿控件](../../../frontend/chat/chat.js#L630) · [已保存行程](../../../frontend/chat/chat.js#L701) · [导出](../../../frontend/chat/chat.js#L748) · [patchControls](../../../frontend/chat/chat.js#L471) |
| 地图 | 面板和结果图读 `GET /api/v2/chat/task-options`。浏览器从高德加载 SDK，由同源 `GET /_AMapService/{path}` 代理白名单操作。[设置与代理](../../../backend/app.py#L695) · [路线图](../../../frontend/chat/tasks/map/map-route.js#L54) |
| 历史 M04 | `/api/preview`、`/api/edit`、`/api/cancel`、`/api/save`、`/api/trip`。[页面事件](../../../frontend/timeline_m04.js#L114) |
| 历史 M10 | `/schema`、`/api/trip`、`/api/travel/trips/{id}/patch/{preview,discard,commit,operation-status}`，以及 `/api/travel/trips/{id}/recheck[/{runId}[/preview或/decline]]`。[patch](../../../frontend/travel_patch.js#L56) · [recheck](../../../frontend/travel_recheck.js#L47) |
| 历史 M11 | `/api/setup`、`/api/turn`、`/api/plan`、`/api/choice`、`/api/draft/{edit,save,cancel}`、`/api/trips/{id}` 及 `/export`、`/recheck` 和 patch 子资源，`/api/exports/{artifact_id}` 用于导出读回。[call11](../../../frontend/travel_workbench.js#L22) · [操作](../../../frontend/travel_workbench.js#L203) · [按模式发送](../../../frontend/travel_workbench.js#L322) |
| Skill 演示和 M02 | Skill 页 `GET /setup`，`POST /ask`、`/pick`，[页面脚本](../../../frontend/demo_skills_live.js#L10)；M02 为浏览器内的预览交互，[页面脚本](../../../frontend/travel_chat_demo.js#L31)。 |

页面刷新从 `localStorage.travel.conversation` 恢复最后会话，从服务端恢复已存消息、run、建议和条件。运行中的最新任务从序号 0 恢复事件流，服务重启标为中断并允许重新生成。未提交的聊天草稿、候选追问草稿与复杂表单草稿只在 JS `Map` 中缓存。复杂表单按用户/会话、任务与建议 ID 隔离，离开登录态时清除。地图过滤条件、视口、当前标记未序列化。历史消息与有答复的运行按顺序配对，消息上限为 100、运行上限为 50；如果两页覆盖的边界不同，没有稳定的 ID 匹配来保证卡片与消息对齐，需用分页/并发情况下的回归确认。参见 [selectConversation/renderHistory](../../../frontend/chat/chat.js#L827) 和 [formKey](../../../frontend/chat/tasks/task-home.js#L42)。

## 地图能力核对

| 检查项 | 基线证据 |
| --- | --- |
| 高德 JS API 2.0 与真实加载 | 源码动态加载 `webapi.amap.com/maps?v=2.0`，创建 `AMap.Map`，监听 `complete`，保护 SDK 加载、坐标转换和地图完成超时。浏览器凭据与安全代理均应可用。R14-01 的真实底图访问在此分报告为 `NOT_RUN`。[sdk](../../../frontend/chat/tasks/map/map-provider.js#L3) · [start](../../../frontend/chat/tasks/map/map-provider.js#L104) |
| 搜索、点击和起终点 | `filter` 检索已收录地点的名称、地址、地区、别称，并按区域和类别过滤；支持点击现有标记或列表行，选中已收录且允许作为端点的地点，再设为起点/终点。缺失 SDK/在线 POI 搜索、地理编码、逆地理编码与底图任意坐标拾取。[filter](../../../frontend/chat/tasks/map/map-panel.js#L96) · [端点](../../../frontend/chat/tasks/map/map-panel.js#L118) · [marker click](../../../frontend/chat/tasks/map/map-provider.js#L125) |
| 经度、纬度和坐标系 | 已知地点 `coordinates` 可含 `latitude`、`longitude`、`system: WGS84`，`gps` 验证范围后转 `[lng, lat]`。渲染时以每批至多 40 点调用 `AMap.convertFrom(..., 'gps')`。提交携带目录 ID，不保存浏览器选出坐标、坐标系或来源。[gps/convert](../../../frontend/chat/tasks/map/map-provider.js#L40) · [map parameters](../../../frontend/chat/tasks/map-picker.js#L13) |
| 路线与降级 | 结构化路线结果具备坐标时展开图，高德中将合法 `LineString` 作为实线路径；仅有两端点时画明确标注的虚线位置示意。基线正式路线卡只带两个端点和统计数据，未向前端透传几何，正常走位置示意。SVG 示意在无底图时仍可展示，查询弹窗则保留目录选择。可见地图、路线和报价是三种不同的能力。[routeMap](../../../frontend/chat/tasks/map/map-route.js#L31) · [Polyline](../../../frontend/chat/tasks/map/map-provider.js#L133) · [后端路线卡](../../../backend/agent/form_queries.py#L285) |
| 代理与配置要求 | `AMAP_JSAPI_KEY` 和 `AMAP_JSAPI_SECRET` 均存在且浏览器 Key 与私密服务凭据不同才能启用；安全码仅由同源鉴权代理添加，代理只开放样式、初始化、地图瓦片与坐标转换当前列举项。浏览器配置与后端路线/报价凭据分开。[map_sdk.py](../../../backend/map_sdk.py#L9) · [代理路由](../../../backend/app.py#L701) |

[R13 地图浏览器脚本](../../../tests/travel_agent/repair/r13_map_browser.py#L1) 拦截高德 SDK 网络请求并注入替身。[R13-12 报告](../../review/R13-12.md#L66) 记载的工作台和任务引导浏览器通过也使用固定供应商，外部模型和供应商请求均为 0。

## 缺失项、复用点与预计修改位置

| 缺失或风险 | 复用点与预计修改位置 |
| --- | --- |
| 地图从在线 POI 或点击拾取的地点无法当真实端点，也缺坐标、坐标系和地图草稿恢复。 | 复用目录、起终点控件、SDK 装载、标记、地址、禁用状态、真实线路组件。修改 `map-provider.js:sdk/mapView`、`map-panel.js:buildMapPanel`、`map-picker.js:fields/parameters`、`task-home.js:openTask`；后端 `map_sdk.py:forward` 配合核对真正被调用的服务，`structured_tasks` 核对坐标标准、权限和持久化。在真实浏览器验证地图 `complete`、POI、任意坐标点击、标记、地址、保存恢复。 |
| 行程前端入口仍走文本拼装；与聊天条件栏重复，儿童、预算、回程等字段不一致。 | 复用 `fields.js` 组件、`task-home.js:openTask/readTask`、`chat.js:submitTravelTask/itineraryBlock`。增加明确的结构化行程 schema 后更新 `itinerary-form.js` 并消除双录入歧义。静态样例可维持独立说明。 |
| 航班缺机场确认目录和多航段 UI；当前产品范围是大陆单程直飞，人数为成人字段。酒店日期以 `check_in + nights` 表达，儿童与房间策略已受限；已有续问卡，房型/库存/退改实际字段取决于后端回包。铁路使用城市目录和可信候选，历史建议路径没有相同的动态车站更新。 | 保留现有 `flight-search.js`、`rail-search.js`、`hotel-search.js` 字段和 `catalog-fields.js` 的目录选择、过时响应判定。新增能力先核对服务器和供应商 schema，再决定是否变更 `parameters`、候选来源和 `chat.js:taskResultCard`。 |
| 思考档在 `send` 中随普通聊天/候选追问发送，`submitTravelTask` 未读取用户选择，`选择这项`/`重新查询` 的 `act` 同样没有传。 | 复用现有 `reasoning-effort` 控件与 `submit` 已有字段，修改 `chat.js:submitTravelTask/taskResultCard` 时验收档位按路径一致。默认档由后端配置确认。 |
| 页面只保留未提交草稿到本次加载，恢复卡片目前依赖结果与消息排序。 | 保留服务端会话恢复、请求 ID、版本校验和 SSE 响应处理，修改 `task-home.js:openTask` 与 `chat.js:selectConversation/renderHistory/connect` 时增加同会话恢复、不串会话、掉线恢复和分页配对用例。 |
| 当前 CSS 与 modal 可覆盖移动/桌面宽度，真实 SDK 与真实多供应商在浏览器的联动没有本次证据。 | 复用 [工作台浏览器入口](../../../tests/travel_agent/repair/r13_workbench_browser.py#L42) 与 [建议卡浏览器脚本](../../../tests/travel_agent/repair/r13_11_suggestion_browser.py#L1)。真实场景还需检查浏览器与服务端同一查询 ID、模型结束答复与证据，历史回放和真实测试分开记录。 |

本分报告新增文档，源码与测试保持原基线。使用 `rg --files frontend -g '*.js'` 枚举后，逐文件执行 `node --check <文件>`，20/20 通过，进程退出总状态 0，耗时 1041 ms。核对相对路径和源码行号 87/87 通过。浏览器 `NOT_RUN`，模型和供应商调用 0，费用 0。
