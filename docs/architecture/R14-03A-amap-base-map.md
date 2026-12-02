# R14-03A 高德 JS API 2.0 底图验收

**状态 BLOCKED。** 2026-12-02（Asia/Shanghai）。正式分支 `codex/guizhou-travel-r13-natural-conversation`，基线 `a902ae2f07d8d261bed4ec1d44befe5fb59e227c`。快进核对通过。当前改动保留于本地工作区，真实浏览器验收门槛未通过。

## 三项只读审查

| 分工 | 核对结果 |
| --- | --- |
| SDK 与代理 | 旧入口只有直接 maps 脚本。已在 SDK 前设置同源代理，缺官方 Loader、版本字段和地图控件。代理原诊断集中为 404/502。 |
| 前端生命周期 | 弹窗打开后挂载、关闭时销毁原本已存在。旧代码未验证容器尺寸，坐标转换先于底图且失败会阻止底图创建，原视野为区域级。 |
| 浏览器和环境 | 本机两项 JS 凭据均存在，Chrome 158.0.8127.37 可访问官方 Loader。历史 R13 使用 SDK 替身，R14-02B 使用无凭据目录模式。 |

## 本地改动

- [map-provider.js](../../frontend/chat/tasks/map/map-provider.js) 的 `officialLoader`、`sdk` 和 `mapView` 统一使用官方 `AMapLoader.load` 固定 2.0，按需加载 Scale 和 ToolBar，共享加载 Promise。仅在可见且有有效尺寸的容器中创建地图，监听 resize，关闭销毁。先初始化底图，随后转换 WGS84 渲染副本，GCJ02 直用。默认贵阳城区视野参考已核实的 `jiaxiu-entry` 目录点，采用该点的 GCJ02 投影。
- [map-panel.js](../../frontend/chat/tasks/map/map-panel.js) 的 `buildMapPanel` 从已保存位置恢复 Marker 渲染数据。桌面右侧底图、左侧地点工具，窄屏纵向排列。[地图样式](../../frontend/chat/tasks/map/map.css)
- [map_sdk.py](../../backend/map_sdk.py) 的 `public_config`、`sdk_csp`、`forward` 仅公开四个允许字段。安全代理仍用固定上游和旧路径白名单，增加固定错误码及最终编码的长度校验。CSP 加入真 Chrome 观察到的 `jsapi-service.amap.com/mapsplugincdn`、`jsapi.amap.com/web/init`、`o4.amap.com/style/`，并允许观察到的 WebAssembly 编译 `wasm-unsafe-eval`。JavaScript `unsafe-eval` 与脚本 `unsafe-inline` 保持禁止。[官方 Loader](https://lbs.amap.com/api/javascript-api-v2/getting-started) [官方代理](https://lbs.amap.com/api/javascript-api-v2/guide/abc/jscode) [官方错误码](https://lbs.amap.com/api/webservice/guide/tools/info)

## 验证

- Python 回归 `test_r13_map_bootstrap test_r14_02b_map_selection test_r13_structured_messages` 23/23，退出 0，28.115 秒。鉴权诊断码末次调整后，`test_r13_map_bootstrap` 4/4 复测通过。变更的两个 JS 文件 `node --check` 通过。
- 真 Chrome 配合替身的 `r13_map_browser.py` 退出 0，覆盖无配置、加载失败、Loader 单次初始化、控件、目录 Marker、转换及销毁。R14-02B 真实本地 HTTP/SQLite/Chrome 无凭据回归 28/28，退出 0，14.719 秒。两组结果均不计入真实高德底图验收。
- 真实 Chrome 使用 Windows 正式脚本，随机回环端口和独立 SQLite。登录后的 `task-options` 仅返回约定字段，两条匿名读取被 401 拦截，未允许的代理路径返回 404，4 项检查通过。启动、停止退出码均为 0。
- 真实网络观测中，官方 `/loader.js`、`/maps`、插件、初始化、样式及图标请求返回 200。同源代理 `/v3/log/init` 返回 200。基线同源坐标转换请求也返回 200。资源 200 未能证明完整底图鉴权或瓦片加载。
- 真实 Chrome 最终捕获高德 SDK 来源 `webapi.amap.com` 的两次 JavaScript 字符串求值 CSP 拦截和一次内联脚本 CSP 拦截。底图区显示降级提示，没有真实底图可见、瓦片成功、道路地名、真实滑动缩放、Marker 或重开通过的证据。未找到官方文档明示当前 JS API 2.0 必须放行 JavaScript `unsafe-eval`。工作台截图和仅含主机、路径、状态的诊断保存在本地忽略目录 `.phase2-local/r14-03a/`。

本轮仅执行高德底图范围的真实请求。R14-03B 等待阶段验收，不在本轮实施。

## R14-03A-1 CSP 源码定位与对照

2026-12-02，继续使用上述未提交工作区和基线。3 个子代理分别只读审查 CSP、官方 SDK 执行链和真实 Chrome/CDP。使用正式 Windows 启停脚本、随机回环端口和隔离 SQLite。旧截图及网络记录保留。

### 根因

真实 `/chat` 只有一个强制 CSP 响应头，无 CSP meta 或独立 `script-src-elem`。HTML 中有且仅有三个项目同源外部脚本。Chrome 的 `script-src-elem` 违规按回退规则受 `script-src` 控制。下列行列均为真实浏览器显示的 1-based 位置，第三方脚本 URL 已移除查询参数。

| 违规 | 官方代码位置与上游 |
| --- | --- |
| 动态求值 | `https://webapi.amap.com/maps:1:205590` 的 `nS` 执行 `eval(clsText)`。经同文件 `window._jsload_:1:538423`，首次调用由核心 `/maps:3:1` 发起。 |
| JavaScript URL | 同一 `/maps:1:541380` 的 `watchSize`，经 SDK 地图构造链连接到项目 `map-provider.js:137`。控制台明确标记 JavaScript URL。 |
| 第二次动态求值 | 同一 `nS` 和 `window._jsload_`，调用方是 `https://jsapi-service.amap.com/mapsplugincdn:1:1`，CDP 发起链连接到 SDK 地图构造。 |

同一官方 SDK 脚本还在 `1:205608` 尝试回退求值。CSP 允许了官方外部 Loader、SDK 与插件的网络加载。此版本的官方 `loader.js` 仅插入外部 SDK 脚本，未见 nonce 传播或两条 eval。页面中的 Loader 和 SDK 脚本分别出现一次，`AMap.version` 为 2.0。Scale 和 ToolBar 未完成注册。安全代理在首次 Loader 前设置，同源初始化代理响应 200。没有观察到独立的鉴权错误，也没有证据表明完整鉴权或地图初始化已通过。

### 单变量真实 Chrome 对照

| 唯一变量 | 观察 |
| --- | --- |
| 以官方直接脚本加载替换 CDN Loader，保留 SDK 2.0、两控件、代理和 CSP | 相同的两条 eval 和一条 JavaScript URL 违规，画布隐藏，瓦片请求 0。启动和停止均退出 0。 |
| 加载前启用官方 `window.forbidenWebGL=true`，其余与基线相同 | 矢量初始化及样式请求消失，证明进入栅格分支。相同三条违规，画布隐藏，Marker 0，瓦片请求 0。 |
| 只设 `resizeEnable:false`，保留原 Loader、代理和 CSP | JavaScript URL 和两条 eval 均仍复现，画布隐藏，瓦片请求 0。启动和停止均退出 0。 |

两个替换试验只替换隔离 Chrome 中项目自身模块的响应，所有高德资源保持真实。栅格对照只在隔离页启动时设置官方开关。未将三个对照变量写入正式代码。

真实加载阶段未达到地图 `complete`。道路、地名、拖动、缩放、Marker 和在线重开均未达到验收前置条件。本轮证据位于 `.phase2-local/r14-03a-1/` 的 `chrome-csp-baseline.json`、`chrome-workbench-baseline.png`、`direct-control.json`、`resize-control.json` 及相应截图。

### 回归与下一决策

原 Python 地图、代理、任务及存储回归 23/23，R14-02B 真实本地 Chrome 无凭据选点恢复 28/28，既有 SDK 替身回归通过，两份 JavaScript 语法检查通过。新增 `test_chat_scripts_remain_external_under_map_csp`，分别检查启用地图与无凭据时单一 CSP、无 meta、仅同源外部初始化脚本及脚本规则中无宽泛执行权限。新增后地图专项 5/5，通过。此前源码修改保留，未改正式 CSP、未加 nonce。

当前实测的官方 SDK 2.0 核心模块和插件链确实执行字符串求值，nonce 不授予此权限。若要继续评估可运行方案，需先获得授权，仅在独立 origin 的隔离地图文档试验动态执行权限，保持聊天页面原 CSP。地图文档不能读取聊天 DOM、会话 Cookie 或调用有写权限的聊天 API。地图数据通过严格校验源及载荷的消息通信，代理使用短期限权凭据和现有固定路径。隔离仅缩小权限影响范围，无法消除第三方动态代码风险。SDK 的 JavaScript URL 违规需独立核验，不能假设放行 eval 后就能正常显示。

R14-03A 继续为 BLOCKED，R14-03B 未启动。未提交或推送。

## R14-03A-3 正式栅格地图工作台

直接在原 `/chat` 弹窗中嵌入，在已登录 Chrome 实测被强制 `frame-src` 拦截，独立地图页面未收到请求。当前聊天 CSP 无 `frame-src` 或 `child-src`，回退到 `default-src 'none'`。经用户确认，原地图入口切换到同一标签页的 `/map-workspace`，保持 `/` 和 `/chat` 的原始策略。左栏复用原地点目录、起终点确认与路线表单，右栏加载真实高德地图。正式工作台的失败态允许继续使用地点目录或重试。[CSP 回退规则](https://www.w3.org/TR/CSP3/#get-fetch-directive-fallback-list)

```mermaid
flowchart LR
    Chat[原聊天入口和原 CSP]
    Workspace[主站地图工作台 127.0.0.1]
    Map[独立高德 iframe localhost]
    API[主站登录和 R14-02B 保存接口]
    Vendor[高德 JS API 与栅格瓦片]
    Chat --> Workspace
    Workspace -->|校验来源、窗口和状态代次| Map
    Map -->|回传当前已有 Marker 的地点编号| Workspace
    Workspace -->|会话、CSRF、If-Match| API
    Map -->|官方资源及两条只读代理路径| Vendor
```

- **隔离审查 A**核实了聊天响应的强制策略。仅工作台文档允许精确地图源。iframe 的 `frame-ancestors`、沙箱与主站分离的主机名继续生效。地图 Host 走独立白名单，地图代理仅支持两条已验证的 GET 路径和短期签名许可，安全密钥仍只在服务端使用。
- **组件审查 B**复用原工作台的侧栏、保存与路线提交契约，保留航班、铁路、酒店和行程表单。实测发现独立页面往返会丢失未提交的聊天行程条件。本轮已恢复同账号同会话的草稿及原版本校验，并处理坐标转换失败后的旧 Marker。
- **生命周期审查 C**在真实 Chrome 定位滚轮根因。可信滚轮事件确实抵达 iframe。高德栅格 SDK 用空闲后的首个滚轮输入分类设备，第一次可能不缩放，随后在精确地图中心计算指针角度时产生 `0/0`，导致中心失效。正式子页关闭 SDK 的原生滚轮处理，在地图容器捕获可信方向输入，节流后调用公开的 `zoomIn` / `zoomOut`。Chrome 验收用实际鼠标输入，未直接设定缩放值。

iframe 接收受限的 `origin`、`destination`、`active_point_id`，校验坐标系、范围、结构和字节长度。回传的 Marker 编号必须属于当前起点或终点，并匹配当前 iframe 窗口、来源与状态代次。正式父页从当前可信数据解析地点，继续使用 R14-02B 的 CSRF、If-Match、冲突和草稿恢复。关闭销毁子页。跨账户刷新会拒绝重新挂载旧地点。

本阶段只验证固定四个高德瓦片主机、贵阳和青岩视野以及 z13–z15。SDK 的部分额外样式与 `mapclick` 资源仍受限，获准的操作不依赖这些路径。矢量模式仍沿用之前的未通过结论。未引入 POI 搜索、任意选点或数据库迁移。

### 实测与回归

| 层级 | 结论与证据 |
| --- | --- |
| Python 地图与受影响回归 | 42 项 PASS，退出 0。覆盖 SDK 与代理、地图源与签名许可、CSP、选点、结构化消息、路由和任务交接。 |
| JavaScript | 正式聊天和任务前端共 16 份 `node --check` 通过。 |
| 正式 Chrome 与独立 iframe | Chrome 158 跑通 13 组，覆盖登录、普通聊天与原工作台 CSP、地图首开、拖动、滚轮双向及工具栏缩放、双 Marker、保存、重开和刷新、会话隔离、单标签及跨标签换账号、失联重试、真实离线草稿恢复。 |
| 真实本地 HTTP 与 SQLite | R14-02B 无凭据回归 28 项 PASS，其中包含 21 项 HTTP 边界检查和 1 组 SQLite 校验。真地图验收另外直接比对两个会话的 SQLite 存储与服务器保存回执，并通过 `PRAGMA integrity_check`。 |
| 高德真实网络 | 正式工作台 210 张 PNG 瓦片均为 HTTP 200。贵阳 56 张，青岩 78 张，重开和刷新 44 张，重试及后续阶段 32 张。两处均覆盖 z13、14、15 和 `webrd01–04.is.autonavi.com/appmaptile`，独立安全代理另有 13 个成功响应。无真实模型调用，未查询高德账单。 |
| 浏览器夹具及 SDK 替身 | 原工作台和原建议卡两套 Chrome 夹具回归通过，包含路线查询提交、过期表单 HTTP 409 和跨表单隔离。SDK 替身单独通过，用于原地图展示回归。全量发现中环境条件跳过的聊天回复 DOM 用例，以 `TRAVEL_TEST_CHROMIUM` 指向本机 Chrome 单独执行并通过。 |

`/` 和 `/chat` 的实际 CSP 与本阶段接入前的本地工作区响应逐字一致，普通聊天、航班、铁路、酒店及行程规划继续使用原聊天文档。相对 Git 基线，本次一起提交的早先 R14-03A 本地修改已包含高德 CDN、样式端点和 WebAssembly 的白名单调整。正式集成新增的 JavaScript `unsafe-eval` 只存在于隔离地图文档。跨标签注销或登录后，旧工作台收到无敏感字段的同源登录状态通知，按 `/auth/me` 复核并移除 iframe。隔离子页访问聊天 DOM、Cookie 和存储失败，真实聊天消息和地图保存写入受浏览器及服务端双重限制。

证据在 `.phase2-local/r14-03a-3/`。`workspace-full.png`、`workspace-guiyang.png`、`workspace-qingyan.png` 为正式 Chrome 截图，`workspace-network.json` 为脱敏网络和检查记录，`workspace-lifecycle-extra.json` 与 `workspace-foreign-refresh.json` 为附加边界探针。R14-03A-2 原型、报告和证据保留。

### 全量历史回归对照

测试基线为 `a902ae2f07d8d261bed4ec1d44befe5fb59e227c`。使用该提交的 Git 归档作为临时测试输入，以相同 Python 解释器和 `tests/travel_agent/repair` 发现范围执行。归档目录不含工作树元数据。逐条比对失败类别、测试或子测试 ID、断言位置与异常类型。

| 版本 | 执行 | 断言失败 | 错误 | 原有环境条件跳过 |
| --- | ---: | ---: | ---: | ---: |
| Git 基线 | 419 | 54 | 12 | 1 |
| 当前工作区 | 424 | 54 | 12 | 1 |
| 当前工作区新增失败或错误 | | 0 | 0 | 0 |

54 个失败、12 个错误逐条与基线匹配。执行清单净增 5 个测试，没有移除测试。失败和错误的逐条列表见下文，脱敏对照保存在 `.phase2-local/r14-03a-3/regression-comparison.json`。按用户明确授权，发布以地图真实 Chrome、地图专项及受影响回归通过为门槛。

[高德官方加载方式](https://lbs.amap.com/api/javascript-api-v2/guide/abc/load) · [高德官方栅格模式](https://lbs.amap.com/faq/js-api/map-js-api/layer/43373)

<details>
<summary>基线已复现的 54 个断言失败</summary>

- `test_chat_tourist.TouristPhrasing.test_flight` · test_chat_tourist.py:53
- `test_chat_tourist.TouristPhrasing.test_flight` · test_chat_tourist.py:53
- `test_chat_tourist.TouristPhrasing.test_hotel` · test_chat_tourist.py:60
- `test_chat_tourist.TouristPhrasing.test_hotel` · test_chat_tourist.py:60
- `test_r01_events.EventTests.test_t01_10_success_and_failure_have_locatable_events` · test_r01_events.py:48
- `test_r04_conditions.GoalConditions.test_t04_01` · test_r04_conditions.py:51
- `test_r04_conditions.GoalSelection.test_t04_05` · test_r04_conditions.py:133
- `test_r04_conditions.GoalSelection.test_t04_07` · test_r04_conditions.py:160
- `test_r04_conditions.GoalSelection.test_t04_08` · test_r04_conditions.py:174
- `test_r04_conditions.GoalSelection.test_t04_09` · test_r04_conditions.py:207
- `test_r04_conditions.GoalSelection.test_t04_12 (question='明天两位成人在贵阳市区住一晚，一间房，查酒店和天气。')` · test_r04_conditions.py:310
- `test_r04_conditions.GoalSelection.test_t04_12 (question='给两位成人看看贵阳市区明晚一间房的住宿，也看看贵阳明天会不会下雨。')` · test_r04_conditions.py:310
- `test_r04_conditions.GoalSelection.test_t04_12 (question='贵阳明天气温多少？顺便给两位成人在贵阳市区找一间房，住一晚。')` · test_r04_conditions.py:310
- `test_r05_delivery_review.DeliveryReview.test_hotel_cancellation_delivery` · test_r05_delivery_review.py:79
- `test_r05_dispatch_review.DispatchReview.test_named_hotel_step_only_offers_hotel` · test_r05_dispatch_review.py:61
- `test_r08_budget.ChatBudget.test_t08_05_five_distinct_actions_in_composite_budget` · test_r08_budget.py:72
- `test_r08_goals.GoalLoop.test_t08_02_early_final_allows_hotel_to_finish` · test_r08_goals.py:68
- `test_r08_stop.StopTests.test_t08_10_configured_limit_is_used_by_formal_chat` · test_r08_stop.py:63
- `test_r08_stop.StopTests.test_t08_10_early_final_stops_when_actionable_goals_still_unanswered` · test_r08_stop.py:55
- `test_r08_stop.StopTests.test_t08_10_same_unavailable_action_stops_at_manifest_threshold` · test_r08_stop.py:45
- `test_r08_stop.StopTests.test_t08_12_budget_completion_keeps_two_confirmed_goals_and_lists_remaining` · test_r08_stop.py:151
- `test_r09_cache.CacheChat.test_t09_12_failed_hotel_does_not_erase_recovered_rail` · test_r09_cache.py:199
- `test_r09_cache.CacheChat.test_t09_12_supplier_recovers_without_unresolved_error` · test_r09_cache.py:149
- `test_r09_errors.ParameterRepair.test_t09_01_invalid_date_then_valid` · test_r09_errors.py:40
- `test_r09_errors.ParameterRepair.test_t09_02_second_invalid_submission_stops_that_action` · test_r09_errors.py:73
- `test_r09_errors.ParameterRepair.test_t09_03_supplier_auth_failure_never_retries` · test_r09_errors.py:91
- `test_r10_dates.ChatDates.test_t10_05_weather_and_rail_window_do_not_dispatch (tool='get-tickets')` · test_r10_dates.py:96
- `test_r10_evidence.Evidence.test_t10_12_invented_evidence_is_rejected_once_then_repairs` · test_r10_evidence.py:136
- `test_r10_memory.ScopedCorrections.test_t10_07_child_removed_without_implicit_lookup` · test_r10_memory.py:91
- `test_r10_memory.ScopedCorrections.test_t10_08_explicit_date_update_invalidates_previous_hotel_cost` · test_r10_memory.py:122
- `test_r11_delivery.Delivery.test_t11_05_bad_hotel_total_keeps_weather_and_fact_gap` · test_r11_delivery.py:60
- `test_r11_delivery.Delivery.test_t11_06_hotel_alternatives_do_not_add_up` · test_r11_delivery.py:74
- `test_r11_delivery.Delivery.test_t11_07_base_fare_does_not_confirm_included_tax` · test_r11_delivery.py:106
- `test_r11_delivery.Delivery.test_t11_08_driving_estimate_never_becomes_bus_time` · test_r11_delivery.py:115
- `test_r12_boundary.BoundaryAPI.test_a19_legal_empty_is_not_a_train_quote` · test_r12_boundary.py:94
- `test_r12_boundary.BoundaryAPI.test_a19_rejects_an_invented_train_number_adjacent_to_chinese` · test_r12_boundary.py:94
- `test_r12_boundary.BoundaryAPI.test_a22_replays_one_recorded_native_lookup_in_live_style_case` · test_r12_boundary.py:94
- `test_r12_boundary.BoundaryAPI.test_a22_retry_same_normalized_weather_respects_local_budget` · test_r12_boundary.py:94
- `test_r12_live_findings.PilotLodgingWording.test_a04_implied_hotel_and_explicit_weather_both_dispatch` · test_r12_live_findings.py:42
- `test_r12_positive_cases.FormalPositiveTests.test_a05_detail_search_and_occupancy` · test_r12_positive_cases.py:130
- `test_r12_positive_cases.FormalPositiveTests.test_a05_reports_one_usable_detail_when_spare_is_also_empty` · test_r12_positive_cases.py:169
- `test_r12_positive_cases.FormalPositiveTests.test_a05_tries_at_most_one_spare_under_the_same_occupancy` · test_r12_positive_cases.py:130
- `test_r12_positive_cases.FormalPositiveTests.test_a05_two_room_details_with_unknown_prices_do_not_trigger_another_lookup` · test_r12_positive_cases.py:130
- `test_r12_positive_cases.FormalPositiveTests.test_a07_rail_stations_and_seat_unit` · test_r12_positive_cases.py:130
- `test_r12_positive_cases.FormalPositiveTests.test_a08_accepts_frozen_airport_names_without_airport_suffix` · test_r12_positive_cases.py:130
- `test_r12_positive_cases.FormalPositiveTests.test_a08_airfare_fallback_keeps_the_cross_date_arrival (day='2026-12-08')` · test_r12_positive_cases.py:130
- `test_r12_positive_cases.FormalPositiveTests.test_a08_airfare_fallback_keeps_the_cross_date_arrival (day='2026-12-09')` · test_r12_positive_cases.py:130
- `test_r12_positive_cases.FormalPositiveTests.test_a08_airport_and_base_fare` · test_r12_positive_cases.py:130
- `test_r12_positive_cases.FormalPositiveTests.test_a08_rejects_hongqiao_when_pudong_was_requested` · test_r12_positive_cases.py:206
- `test_r12_positive_cases.FormalPositiveTests.test_a09_frozen_literal_reaches_actual_departure_access` · test_r12_positive_cases.py:130
- `test_r12_positive_cases.FormalPositiveTests.test_a13_clarifies_age_then_uses_saved_conditions` · test_r12_positive_cases.py:130
- `test_r12_positive_cases.FormalPositiveTests.test_a16_requery_conditions_and_invalidate_quote` · test_r12_positive_cases.py:130
- `test_r12_transport_findings.RailwayIntent.test_a12_frozen_wording_routes_to_real_comparison_entry` · test_r12_transport_findings.py:50
- `test_r12_transport_findings.RailwayIntent.test_a12_reports_all_six_goals_from_formal_injected_observations` · test_r12_transport_findings.py:97

</details>

<details>
<summary>基线已复现的 12 个错误</summary>

- `test_r04_conditions.GoalConditions.test_t04_03 (field='adults')` · test_r04_conditions.py:78
- `test_r04_conditions.GoalConditions.test_t04_03 (field='child_ages')` · test_r04_conditions.py:78
- `test_r04_conditions.GoalConditions.test_t04_04` · test_r04_conditions.py:87
- `test_r05_dispatch_review.DispatchReview.test_exhausted_read_budget_removes_spec` · test_r05_dispatch_review.py:52
- `test_r08_goals.GoalLoop.test_t08_03_empty_hotel_does_not_satisfy_goal` · test_r08_goals.py:85
- `test_r10_evidence.Evidence.test_t10_10_sixth_flight_requires_local_page_not_a_new_query` · test_r10_evidence.py:91
- `test_r10_evidence.Evidence.test_t10_11_current_conversation_only` · test_r10_evidence.py:87
- `test_r10_evidence.Evidence.test_t10_13_flight_scope_and_unknown_tax_survive_summary` · test_r10_evidence.py:144
- `test_r10_memory.ScopedCorrections.test_t10_06_latest_date_reaches_both_suppliers_and_discards_old_evidence` · test_r10_memory.py:58
- `test_r11_delivery.Delivery.test_t11_09_recovered_error_does_not_erase_flight` · test_r11_delivery.py:124
- `test_r12_pilot.PilotGate.test_missing_live_budget_keeps_all_trials_in_denominator` · test_r12_pilot.py:15
- `test_r12_pilot.PilotGate.test_missing_pilot_budget_preserves_five_ordered_trials` · test_r12_pilot.py:15

</details>
