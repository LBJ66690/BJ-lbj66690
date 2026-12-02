# M23A 自动完整性审计

日期：2026-11-30（Asia/Shanghai）
关卡：M23A 自动完整性审计
结论：**BLOCKED**
审计口径：以当前工作区正式应用 `ChatService` 实际使用的 registry、`skills/manifest.json` 和既有真实批次为准；不沿用旧报告的结论，不把后端直连成功当成 Skill 绑定成功。

## 1 结论摘要

| 项目 | 默认启动（`scripts/start-local.ps1`） | 演示配置（M19 已验收开关） |
| --- | ---: | ---: |
| 启用 MCP 服务 | 5 | 8 |
| 允许调用工具 | 8 | 13 |
| 服务端实际 `tools/list` 返回 | 34 | 50 |
| 其中未授权（unbound） | 26 | 37 |
| 模型可见 MCP 工具 | 8 | 12 |
| 模型可见合成工具 | 5 | 9 |
| 发现失败服务 | 0 | 0 |

- 16 个 Skill 都只是**清单声明注册**：`binding_status=unbound`、`handler=null`、`entrypoint=null`、`executable=false`，正式绑定 **0/16**。
- 16 个 Skill 声明了 80 条测试 ID（65 个唯一 ID），测试代码引用 **0 条**；不存在按 Skill ID 执行的选择、调用、输出校验或 UI 映射。
- 13 个允许工具都能发现，且 11 个至少有 1 次真实业务成功；其中 5 个能稳定完成“成功→回读→进入答复”（车次、打车报价、航班、天气、路线），4 个回读不稳定或只部分呈现（住宿搜索/房型、travel-search、web_search），1 个只作内部站码辅助（从不进入模型工具面）；`find_nearby_pois` 和 `web_fetch` 完全没有真实成功记录。
- 三个最影响演示的缺口：默认启动缺铁路/打车/住宿；旅行路书没有聊天入口；住宿和餐饮结果大多没有回到模型。
- M23A **不能放行**，M23B/M23C 保持 NOT_RUN。

## 2 范围与边界

本轮只做只读审计：

- 新增 `docs/phase2/evidence/M23A/` 下的审计脚本、原始 JSON 和本报告。
- 未修改 `backend/`、`frontend/`、`travel_*.py`、`skills/`、`docs/phase2/reviews/M21*`、`M22*`。
- 未提交、未推送、未部署、未安装依赖、未调用模型、未调用供应商业务接口。
- 未修改正式 SQLite；审计使用 `.phase2-local/m23/audit-db/` 隔离库。
- 未使用 fixture、录制回放或旧报告替代本轮发现；旧真实批次只用于“真实业务成功”证据复用。

必读资料：

- [AGENTS.md](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/AGENTS.md)
- [DEV_PROGRESS.md](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/DEV_PROGRESS.md)
- [M23_逐能力真实回归与提示词定版.docx](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/贵州旅游Agent_第二阶段开发与真实验收方案_Word合集/02_按顺序开发/M23_逐能力真实回归与提示词定版.docx)
- [M23-parallel-preflight.md](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/docs/phase2/reviews/M23-parallel-preflight.md)
- [skills/manifest.json](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/skills/manifest.json)
- [.mcp.json](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/.mcp.json)
- M19/M20/M21/M22 的真实证据与验收报告（见第 10 节）

## 3 Git 基线

| 命令 | 退出码 | 结果 |
| --- | ---: | --- |
| `git rev-parse --abbrev-ref HEAD` | 0 | `phase2/teammate-rag` |
| `git rev-parse HEAD` | 0 | `c284f6843ea46756c5d4c910b8512bf0dabf993f` |
| `git status --porcelain` | 0 | 277 项：39 项已跟踪修改、238 项未跟踪 |

工作区包含 M19/M20/M21/M22 并行改动，本轮全部保留。基准提交仍是 `c284f68`，未产生新提交。

关键文件 SHA-256（本次审计时）：

| 文件 | SHA-256 |
| --- | --- |
| `skills/manifest.json` | `4ba2f97b6632c548af22cb898e9689eeb7aa7cdd8441adf2ae65b36a894ec242` |
| `prompts/agent_system_v2.txt` | `43c81bddb3bc8942d717f3f999cbdbb7c5428c5539bc59972e247450e806cffd` |
| `backend/agent_service.py` | `e6716a0ee6cab9d4f91a7d975b836fbfb016c94d2c3c81f716a763a5abd87077` |
| `backend/agent/runtime.py` | `1a316d80ba91a710c79853c32abf03dd4d41eea3fb99e9b1fbc55aa65c28458d` |
| `backend/agent/planning.py` | `84f429a876b85762fd76b8b5bc0b485eae1f5cb2c686ef082682cf625f7ea001` |
| `backend/agent/quotes.py` | `f202f1991bd69279ae27a1626cfa80ce73f6fd8cd16b45c80437d29ae5734e38` |

## 4 实际命令、退出码与耗时

| 命令 | 退出码 | 耗时 | 结果 |
| --- | ---: | ---: | --- |
| `.venv-flight\Scripts\python.exe -B -X utf8 -m scripts.phase2.doctor` | 0 | 1.706 s | 静态配置 PASS；16 Skill 可读；0 绑定 |
| `.venv-flight\Scripts\python.exe -B -X utf8 docs/phase2/evidence/M23A/probe-tool-inventory.py` | 0 | 44.586 s（两次配置合计） | 5/8 服务、8/13 允许、34/50 原始工具，全部发现成功 |
| `.venv-flight\Scripts\python.exe -B -X utf8 docs/phase2/evidence/M23A/index-capability-evidence.py` | 0 | 0.2 s | 索引 211 个含 trace 的真实运行、137 个有工具调用的用例 |
| `.venv-flight\Scripts\python.exe -B -m unittest discover -s tests/travel_agent/m19b` | 0 | 1.284 s | 17/17 OK |
| `.venv-flight\Scripts\python.exe -B -m unittest discover -s tests/travel_agent/m19c` | 0 | 1.200 s | 5/5 OK |
| `.venv-flight\Scripts\python.exe -B -m unittest discover -s tests/travel_agent/m20` | 0 | 1.191 s | 10/10 OK |
| `.venv-flight\Scripts\python.exe -B -m unittest discover -s tests/travel_agent/m22` | 0 | 3.694 s | 4/4 OK |

费用状态：本轮真实模型调用 **0**、供应商业务调用 **0**、MCP 业务工具调用 **0**，费用 **0**。仅发生 MCP 握手与 `tools/list`（默认 5 个、演示 8 个服务；每个服务一次原始列举、一次受控发现，构建 catalog 时再发现一次）。没有第三方账单变化。

## 5 正式 registry 的真实 `tools/list`

### 5.1 两种启动配置

“默认启动”指按 [start-local.ps1](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/scripts/start-local.ps1) 直接运行，只读取 `.env` 中已有的非开关配置；“演示配置”指 M19A/M19B/M19C 验收时使用的 `TRAVEL_M19_QUOTES=1`、`TRAVEL_M19_FOOD=1` 和 `TRAVEL_12306_MCP_ENTRY`。两种配置都走同一个 [ChatService](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/backend/agent_service.py#L47-L78) 和 [MCPRegistry](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/backend/tools/registry.py#L98-L228)。

差异原因：

- `.mcp.json` 只声明 `flights`、`travel-search`、`parallel-search`、`open-meteo`、`osm`。
- `12306` 只在 `TRAVEL_12306_MCP_ENTRY` 存在时注入；`amap-taxi`、`rollinggo` 只在 `TRAVEL_M19_QUOTES=1` 且 `.env` 有对应 Key 时注入。
- `.env` 有 `AMAP_KEY`、`ROLLINGGO_HOTEL_API_KEY`，但没有 `TRAVEL_M19_QUOTES`、`TRAVEL_M19_FOOD`、`TRAVEL_12306_MCP_ENTRY`。
- 默认 5 个服务中，`open-meteo`、`osm` 的入口在 `%TEMP%\ict-mcp-probe-...` 下；演示配置新增的 `12306` 也指向同一临时目录。临时目录被清理后，天气、路线和铁路都会启动失败。

### 5.2 逐服务原始 `tools/list`

默认启动：

| 服务 | 原始工具数 | 允许工具 | 未授权工具（原始返回但不在允许集） | 发现状态 | 耗时 |
| --- | ---: | --- | --- | --- | ---: |
| flights | 2 | `resolve_airports`、`search_flights` | 无 | PASS | 1.386 s |
| open-meteo | 17 | `weather_forecast` | `air_quality`、`climate_projection`、`dwd_icon_forecast`、`ecmwf_forecast`、`elevation`、`ensemble_forecast`、`flood_forecast`、`gem_forecast`、`geocoding`、`gfs_forecast`、`jma_forecast`、`marine_weather`、`meteofrance_forecast`、`metno_forecast`、`seasonal_forecast`、`weather_archive` | PASS | 5.226 s |
| osm | 11 | `route`、`find_nearby_pois` | `geocode`、`isochrone`、`map_link`、`optimize_route`、`poi_details`、`reverse_geocode`、`route_matrix`、`straight_line_distance`、`suggest_meeting_point` | PASS | 0.197 s |
| parallel-search | 3 | `web_search`、`web_fetch` | `send_feedback` | PASS | 1.501 s |
| travel-search | 1 | `search_travel_sources` | 无 | PASS | 0.879 s |

演示配置新增：

| 服务 | 原始工具数 | 允许工具 | 未授权工具 | 发现状态 | 耗时 |
| --- | ---: | --- | --- | --- | ---: |
| 12306 | 8 | `get-tickets`、`get-station-code-by-names` | `get-current-date`、`get-interline-tickets`、`get-station-by-telecode`、`get-station-code-of-citys`、`get-stations-code-in-city`、`get-train-route-stations` | PASS | 5.444 s |
| amap-taxi | 4 | `get_taxi_service` | `cancel_order`、`confirm_order`、`query_orders` | PASS | 1.255 s |
| rollinggo | 4 | `searchHotels`、`getHotelDetail` | `getHotelSearchTags`、`getHotelStaticInfo` | PASS | 0.668 s |

原始记录：[tool-inventory-default.json](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/docs/phase2/evidence/M23A/tool-inventory-default.json)、[tool-inventory-demo.json](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/docs/phase2/evidence/M23A/tool-inventory-demo.json)。每个工具都记录了输入 schema SHA-256、必填字段、属性名和是否有输出 schema。

### 5.3 允许范围核对

- 允许集来自 [agent_service.py](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/backend/agent_service.py#L67-L78) 的 `_ALLOWED | PROVIDERS | CANDIDATE_PROVIDERS | station_code`，共 13 对（默认 8 对）。
- 13 个允许工具全部出现在服务端原始返回中，`allowed_missing_from_raw` 全为空；没有“配置允许但供应商已删除”的工具。
- 允许集与上一轮预检的 13 个完全一致，没有新增或消失；上一轮预检的 13 个“可发现工具”实际是 `discover()` 过滤后的允许集。本轮原始 `tools/list` 新暴露 37 个未授权工具（默认 26 个）。
- 发现失败 0 个服务；没有超时、鉴权失败、协议错误或空列表。
- 安全边界：`amap-taxi` 的 `confirm_order`、`cancel_order`、`query_orders` 是交易/订单类工具，当前不在允许集内，`MCPRegistry.call()` 会在授权检查处拒绝。本轮没有调用它们。
- `12306 get-station-code-by-names` 虽在允许集，但 [adapt_catalog](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/backend/agent/transport.py#L97-L110) 只把它作为 `get-tickets` 的 `station_alias` 内部辅助，不进入模型工具列表。因此模型可见 MCP 工具是 12 个而不是 13 个。

### 5.4 模型实际可见工具面

| 配置 | MCP 工具 | 合成工具 | 合计上限 |
| --- | ---: | ---: | ---: |
| 默认启动 | 8 | 2 报价（`family_fare`、`cost_summary`）+ 2 知识库 + 1 公告 = 5 | 13 |
| 演示配置 | 12 | 6 报价（`taxi_points`、`taxi_quote`、`hotel_search`、`family_fare`、`dining_search`、`cost_summary`）+ 2 知识库 + 1 公告 = 9 | 21 |

合成工具只在实际意图分支下才出现，不是每轮都全量暴露。`dining_search` 还要求 `TRAVEL_M19_FOOD=1`、OSM 周边工具和 travel-search 都被发现。

## 6 13 个允许工具的四段证据

统计口径来自 [capability-evidence.json](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/docs/phase2/evidence/M23A/capability-evidence.json)：共扫描 211 个含 trace 的真实运行、137 个有工具调用的用例，覆盖 M19 聊天/报价/餐饮批次、M20 本地真实批次、M21 并行聊天批次。`回读` 指模型某次 HTTP 200 决策的 `readback_ids` 含该调用；`答复` 指最终 `assistant_text` 出现该工具回包中的车次、航班号、价格、地点或来源 URL。计数以 trace 中的工具名为准；`searchHotels`、`getHotelDetail`、`get-station-code-by-names` 只在 `provider_calls` 中出现，按 provider 返回计数。

| # | 服务/工具 | 能发现 | 真实业务成功 | 回读模型 | 进入答复 | 证据 |
| ---: | --- | --- | --- | --- | --- | --- |
| 1 | 12306 `get-tickets` | PASS | PASS 23 次 | PASS 22 次 | PASS 22 次 | M19A 铁路正例/超窗、S2-041、S2-043 |
| 2 | 12306 `get-station-code-by-names` | PASS | PASS（22 次 provider 调用；示例“贵阳北\|荔波”→ KQW/UBE） | 不适用：从不进入模型工具面 | 不适用 | 站码由 `get-tickets` 别名携带 |
| 3 | amap-taxi `get_taxi_service` | PASS | PASS 43 次 provider 返回；选点外层 13 次、报价外层 10 次 | 选点 9/13；报价 10/10 | 10/13 | S2-044、S2-093 |
| 4 | flights `search_flights` | PASS | PASS 7 次 | 5 次 | 4 次 | S2-043 |
| 5 | flights `resolve_airports` | PASS | PASS 4 次 | 3 次 | 0 次（辅助） | S2-043 |
| 6 | open-meteo `weather_forecast` | PASS | PASS 16 次 | 16 次 | 16 次 | S2-039、S2-040、S2-057 |
| 7 | osm `route` | PASS | PASS 19 次 | 19 次 | 19 次 | S2-041、S2-043 |
| 8 | osm `find_nearby_pois` | PASS | **无真实成功记录** | 无 | 无 | 全部证据文件 0 次 |
| 9 | parallel-search `web_search` | PASS | PASS 1 次 | **0 次** | 1 次（服务端兜底文本） | S2-097 |
| 10 | parallel-search `web_fetch` | PASS | **无真实调用记录** | 无 | 无 | 全部证据文件 0 次 |
| 11 | rollinggo `searchHotels` | PASS | PASS 69 次 provider 返回 | 9 次外层 `hotel_search` 回读 | 3 次 | S2-045、S2-051、S2-052、C1/C3 |
| 12 | rollinggo `getHotelDetail` | PASS | PASS 92 次 provider 返回 | 9 次外层 `hotel_search` 回读 | 3 次 | 同上 |
| 13 | travel-search `search_travel_sources` | PASS | PASS 4 次 | 4 次 | 内容进入答复，但未带 URL | S2-046、S2-050、S2-107 |

合成工具（非 MCP，但占模型工具面）：

| 工具 | 成功 | 回读 | 进入答复 | 说明 |
| --- | ---: | ---: | ---: | --- |
| `taxi_points` | 13 | 9 | 10 | 选点必须先于报价 |
| `taxi_quote` | 10 | 10 | 10 | 整车区间，不乘人数 |
| `hotel_search` | 45 | 9 | 3 | 多数成功来自 M20 规划器，未回读模型 |
| `family_fare` | 24 | 18 | 20 | 黄果树官方票价与观光车 |
| `dining_search` | 20 | 1 | 1 | 仅 1 次进入模型回读 |
| `cost_summary` | 6 | 6 | 3 | 总额为 null 时给下界 |
| `search_guizhou_knowledge` | 10 | 9 | 6 | 团队知识库 |
| `verify_travel_notice` | 11 | 8 | 4 | 另有 117 次失败/未命中，M18C 仍 BLOCKED |

结论：

- **发现层完整**：13/13 允许工具都能从正式 registry 发现，0 失败。
- **业务层不完整**：`find_nearby_pois`、`web_fetch` 没有真实成功记录；`web_search` 仅 1 次且没有回读。
- **回读层是主要断点**：住宿 45 次成功只有 9 次回读、3 次进入答复；餐饮 20 次成功只有 1 次回读。M20 规划器直接执行并拼装草稿，trace 中 `observed` 为 `null`，因此不能证明模型消费了这些结果。
- **答复层基本可用**：车次、天气、路线、打车报价、门票的最终文本能对应回包；酒店/餐饮只在少数模型分支中出现。稳定完成全链路的允许工具是 5 个：`get-tickets`、`get_taxi_service`（经 `taxi_quote`）、`search_flights`、`weather_forecast`、`route`。

## 7 16 个 Skill 逐项能力表

### 7.1 注册与绑定总览

| 项目 | 结果 |
| --- | --- |
| 清单声明注册 | 16/16，正文与输入/输出 schema 均可读，doctor PASS |
| 正式绑定 | 0/16，全部 `binding_status=unbound`、`handler=null`、`entrypoint=null` |
| 可执行 | 0/16，`executable=false` |
| 聊天内 Skill 索引 | 每轮把 16 个 `{id,name,binding}` 全部写入 system prompt；3 个不同问题的 `skill_ids` 都是 16 个，证明它不是“选择结果” |
| Skill 输出 schema 校验 | 0 次；运行时不调用 `skills/schemas/*.output.json` |
| Skill 级 UI 映射 | 0 个；网页只按 v2 结果 kind 渲染卡片 |
| 声明测试 ID | 80 条（65 个唯一 ID），测试代码引用 0 条 |
| 清单元数据 | `current_gate` 仍是 `M19`，与当前 M23 不一致；`content_hash` 由加载器运行时计算 |

关键代码：[context.py](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/backend/agent/context.py#L13-L45) 只生成索引；[runtime.py](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/backend/agent/runtime.py#L449) 把全部 ID 写进 trace；[registry.py](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/backend/skills/registry.py#L217-L271) 只做清单校验和文档加载，没有执行器。

### 7.2 逐项表

“正式注册”指清单声明；“绑定”指 handler/entrypoint 可执行；“聊天入口”指当前正式聊天实际走到的分支或工具循环。业务已由后端直连实现的，同时标注“直连通过”和“Skill 未绑定”。

| ID | 名称与用户问题 | 正式注册 | 绑定 | 聊天入口 | 执行函数 | 网页展示 | 测试 | 真实证据 | 状态 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| S1 | 贵州路线规划：多日路线、顺序、每日衔接 | 是 | 否 | 带 token 的正式会话 → `plan_intent` → 规划分支 | [planning.py:461](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/backend/agent/planning.py#L461) `TripPlanner.draft` | 聊天文本 + `itinerary` 行程卡 | 声明 5 条，执行 0 | M20 S2-051/S2-052；M22B 真实三天亲子行程 | 直连 PASS；Skill BLOCKED |
| S2 | 行程草案：自然语言/表单先出可核实草案 | 是 | 否 | 同上；缺项走 `PlanInput` 澄清 | `TripPlanner.draft`、`plan_reply` | `itinerary` / `clarification` 卡 | 声明 5 条，执行 0 | M20 五天/七天、M22B B-09 | 直连 PASS；Skill BLOCKED |
| S3 | 跨城交通比较：铁路/航班同口径比较 | 是 | 否 | 铁路/航班/比较意图 → 通用工具循环 | [transport.py](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/backend/agent/transport.py#L97-L110) 适配 + `run_agent` | 聊天文本；无类型化交通卡 | 声明 5 条，执行 0 | M19A 原五题 PASS；车次回读 22 次，航班回读 5 次、进入答复 4 次 | 直连 PASS；Skill BLOCKED |
| S4 | 行程预算：按人/房晚/整车/必选费用合计 | 是 | 否 | `quote_intent` → 报价分支 | [quotes.py](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/backend/agent/quotes.py#L644) `cost_summary` | 聊天文本；无类型化费用卡 | 声明 5 条，执行 0 | M19B 650 元家庭票价、M19C 合计 null | 直连 PASS；Skill BLOCKED |
| S5 | 天气与受影响行程改排：真实天气 + 替代 | 是 | 否 | 天气工具循环；“改排”走 M21 复查分支 | `weather_forecast` 工具；[revisions.py:403](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/backend/agent/revisions.py#L403) | 聊天文本；`weather` 卡未交付 | 声明 5 条，执行 0 | S2-039/040/057，16/16 回读 | 天气直连 PASS；改排 BLOCKED |
| S6 | 攻略与事实核验：检索原文、核对冲突 | 是 | 否 | 工具循环或公告分支 | `search_travel_sources`、`web_search/web_fetch`、`verify_travel_notice` | 聊天文本 + 来源链接 | 声明 5 条，执行 0 | M18B 7/7；M18C 3/20 BLOCKED；`web_fetch` 0 次 | 部分 PASS；Skill BLOCKED |
| S7 | 周末吃喝玩乐：附近餐饮/游玩候选 | 是 | 否 | `quote_intent` + FOOD 开关 | [quotes.py:568](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/backend/agent/quotes.py#L568) `dining_search` | 聊天文本；无候选卡 | 声明 5 条，执行 0 | M19C 5 家排序；20 次成功仅 1 次回读 | 直连 PASS；模型消费 BLOCKED |
| S8 | 地图周边与路段：路线、附近、入口消歧 | 是 | 否 | 路线/打车分支 + 工具循环 | `route`、`find_nearby_pois`、`taxi_points` | 聊天文本 + 地图链接字段 | 声明 5 条，执行 0 | 路线 19/19；附近检索 0 次 | 部分 PASS；Skill BLOCKED |
| S9 | 旅行路书：已保存版本导出 HTML/PDF | 是 | 否 | **没有聊天入口**；仅行程页按钮 | [exports.py](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/backend/exports.py) `ExportStore.create` | 行程页导出按钮；`export_result` 卡 | 声明 5 条，执行 0 | M22C PASS：HTML 3,337 B、PDF 101,670 B、4 页 | UI PASS；聊天不可达 |
| E1 | 信息补全：合并上下文、一次问一个关键项 | 是 | 否 | 会话记忆 + `PlanInput` 澄清 | [context.py](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/backend/agent/context.py#L44-L57)、`planning.py` | `clarification` 卡 | 声明 5 条，执行 0 | M17 8 轮记忆/改口/隔离 PASS；M22B B-09 | 直连 PASS；Skill BLOCKED |
| E2 | 打车估价：选点后查整车参考区间 | 是 | 否 | `quote_intent` → 报价分支 | [quotes.py:274](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/backend/agent/quotes.py#L274) `taxi_points` / `taxi_quote` | 聊天文本；`pickup_choices` 卡未交付 | 声明 5 条，执行 0 | M19B PASS；报价 10/10 回读 | 直连 PASS；Skill BLOCKED |
| E3 | 住宿比较：搜索→房型→次日路段 | 是 | 否 | `quote_intent` → 报价分支；规划器也会直调 | [quotes.py:348](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/backend/agent/quotes.py#L348) `hotel_search` | 聊天文本；`candidates` 卡未交付 | 声明 5 条，执行 0 | M19B PASS；45 次成功 9 次回读 | 直连 PASS；模型消费 BLOCKED |
| E4 | 餐馆与广告辨别：附近餐馆 + 推广分列 | 是 | 否 | `quote_intent` + `TRAVEL_M19_FOOD=1` | [quotes.py:568](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/backend/agent/quotes.py#L568) `dining_search` | 聊天文本；无候选卡 | 声明 5 条，执行 0 | M19C PASS；20 次成功 1 次回读 | 直连 PASS；模型消费 BLOCKED |
| E5 | 开放演出与末班车：按日期/方向核验公告 | 是 | 否 | 公告意图分支或工具循环 | [notice_verification.py](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/backend/agent/notice_verification.py) `NoticeVerifier.verify` | 聊天文本 + 原文链接；`verification` 卡未交付 | 声明 5 条，执行 0 | M18B PASS；M18C BLOCKED；11 成功/117 失败 | 部分 PASS；Skill BLOCKED |
| E6 | 景区费用明细：票种、儿童/老人、观光车 | 是 | 否 | `quote_intent` → 报价分支 | [quotes.py:432](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/backend/agent/quotes.py#L432) `family_fare` | 聊天文本；`cost_breakdown` 卡未交付 | 声明 5 条，执行 0 | M19B 650/500 两套算术 PASS；18 次回读 | 直连 PASS；Skill BLOCKED |
| E7 | 打开行程复查：重开时定向查过期事实 | 是 | 否 | 已保存行程附加后 → `revision_intent` → `run_revision` | [revisions.py:316](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/backend/agent/revisions.py#L316) `run_revision`、`travel_recheck.py` | 当前代码已返回 `recheck` 卡 | 声明 5 条，执行 0 | M21 最近批次 3/8，S2-064 FAIL；M21-M22 网页定向复查另记 PASS（本轮未复核） | 部分 PASS；整关 BLOCKED |

### 7.3 测试与真实证据说明

- 16 个 Skill 的 `test_ids` 只是清单字段；`tests/` 下没有任何用例引用 `S1-M20-positive-1`、`E7-M21-positive-1` 等 ID。M15A 的 doctor 只校验字段可读，不等于测试存在。
- 7 个 Skill 的 `evidence` 字段标了 `selection/execution/consumption/acceptance=PASS`（S3、S4、S7、S8、E2、E3、E4）。这些 PASS 对应的是后端直连的真实验收，不是 Skill handler 的选择与执行；清单本身仍是 `pending/unbound`。
- 真实证据来源：M19A/B/C 验收报告与 `docs/phase2/evidence/M19/*.jsonl`；M20 的 `.phase2-local/m20/*.json`；M21 的 `.phase2-local/m21/*.json`；M22A/B/C 验收报告与 `docs/phase2/evidence/M22/*.json`。本轮没有新增真实模型或供应商业务调用。

## 8 三个最影响演示的缺口

### 缺口 1：默认启动缺铁路、打车、住宿，演示能力直接缩水

**用户会看到什么。** 按正式入口 `scripts\start-local.ps1` 启动后，用户问“12月6日贵阳到荔波的高铁”“帮我查贵阳酒店”“从贵阳北站打车到青岩多少钱”，聊天里没有 12306、高德打车、RollingGo 工具；模型只能说明无法查询或改用其他方式。M20 五天亲子游、M19B 打车/酒店的真实验收依赖这些服务；M19C 餐饮在高德不可用时只能退回 OSM 与直线距离。默认启动无法复现已验收的演示。

**断在哪。** [start-local.ps1](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/scripts/start-local.ps1#L40-L44) 只设置 `PYTHONPATH` 和 `PYTHONUTF8`；`.env` 没有 `TRAVEL_M19_QUOTES`、`TRAVEL_M19_FOOD`、`TRAVEL_12306_MCP_ENTRY`；[agent_service.py](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/backend/agent_service.py#L63-L67) 因此只加载 5 个服务。另有持久性风险：`open-meteo`、`osm`、`12306` 三个入口在 `%TEMP%\ict-mcp-probe-...` 下，临时目录被清理后连默认的天气/路线也会失败。

**怎么修。** 在正式启动入口显式设置演示开关和稳定的 12306 入口路径；把 `%TEMP%` 下的 MCP 安装迁到项目内固定目录或启动前做存在性校验并 fail-fast；`doctor` 增加“启用服务数/允许工具数”的演示基线断言（期望 8/13）。改动只涉及启动脚本与只读配置，不需要改 M21/M22 业务代码。

**原问法验收。** `12月6日贵阳到荔波的高铁，两个大人一个8岁孩子，帮我看下车次和时间。` 在默认启动下断言：出现真实车次与 12306 来源、儿童票口径待核实，不能出现“没有铁路工具”。

**当前状态。** 静态 FAIL（默认配置无 12306/高德/RollingGo）；对话验收 NOT_RUN（留给 M23B）。

### 缺口 2：旅行路书没有聊天入口，S9 只能点按钮

**用户会看到什么。** 用户在聊天里说“把我刚保存的贵阳三天行程导成 PDF，我要发给家人”，模型没有导出工具，也没有导出意图分支，只能让用户自己去行程页点按钮；对只使用聊天框的用户，S9 等于不可达。

**断在哪。** [agent_service.py](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/backend/agent_service.py#L125-L241) 的运行分支只有规划、局改、通用工具循环；没有“导出/路书/PDF”意图。[app.py](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/backend/app.py#L897-L920) 只提供 HTTP 导出接口，[exports.py](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/backend/exports.py#L117) 能生成 `export_result`，但聊天不会调用。Skill 清单里 S9 也是 `handler=null`。

**怎么修。** 在 `ChatService._run` 增加确定性导出意图（导出/路书/PDF/HTML）：要求当前会话已附加行程与有效 token，调用 `ExportStore.create`，把 `export_result` 卡和下载链接返回聊天；未保存或版本不明确时只问“导出哪一版”。也可以把 S9 绑定为正式 handler，但本轮不新增第二套导出系统。

**原问法验收。** `把我刚保存的贵阳三天行程导成 PDF，我要发给家人。` 断言返回 `download_url`、生成的 PDF 与 M22C 同口径（4 页、无缺字、保留来源链接），且未保存行程时不会伪造文件。

**当前状态。** 聊天入口 FAIL；UI 导出 M22C PASS。

### 缺口 3：住宿和餐饮结果大多没有回到模型

**用户会看到什么。** 规划路径里酒店/餐饮确实查到了真实候选，但结果由后端直接拼进草稿，模型没有看到回包。用户可能看到“这晚还没查到可用的酒店候选”与同一答复中的酒店名并存，或者模型无法解释为什么选这家、不能按用户追问继续比较。M22B 真实批次的规划答复里已经出现过“住宿：这晚还没查到可用的酒店候选”。

**断在哪。** [planning.py](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/backend/agent/planning.py#L461) 的 `TripPlanner.draft` 直接执行 `hotel_search`/`dining_search` 并组装草稿；这些 trace 的 `observed` 是 `null`，也没有进入 `readback_ids`。统计上：酒店 45 次成功只有 9 次回读、3 次进入答复；餐饮 20 次成功只有 1 次回读。通用 `run_agent` 分支虽然有回读，但规划分支绕过了它。

**怎么修。** 在规划器的模型回合中加入有界的酒店/餐饮/路段 observation（沿用 `bounded()` 脱敏和长度限制），让模型基于回包写住宿与餐饮段；或在规划完成后增加一致性守卫：若本轮有 PASS 的酒店/餐饮回包，最终文本不得声称“没查到”，并必须出现回包中的候选名。不要用固定样例补文案。

**原问法验收。** `12月4日到6日贵阳三天亲子行程，两个大人一个8岁孩子，预算2000，想去甲秀楼和青岩古镇，帮我看看住哪、晚上吃什么。` 断言最终答复中的酒店名和餐馆名都来自本轮 `hotel_search`/`dining_search` 回包，且没有“没查到”与候选并存；若供应商失败，明确写待核实。

**当前状态。** 证据层 FAIL（回读比例过低）；对话验收 NOT_RUN（留给 M23B）。

## 9 M23A 放行判定

M23A 原始放行条件与本轮结果：

| 条件 | 结果 | 说明 |
| --- | --- | --- |
| 无孤立 Skill | FAIL | 16/16 未绑定，0 个 handler/entrypoint |
| 无孤立启用工具 | FAIL | 13 个允许工具中 2 个无真实成功记录，4 个回读不稳定或只部分呈现；37 个原始工具未授权，本轮未见逐工具审批记录 |
| 每个需求有实现和验收 ID | FAIL | Skill 只有声明 ID，测试代码 0 引用；MCP 工具没有逐工具验收 ID |
| 源码无正式 fixture 回退 | PASS | `backend/skills/registry.py` 禁止 fixture/demo/mock/tests/samples-1124 绑定；本轮未见回退 |
| 新增/删除/schema 变化有记录 | 部分 | 本轮记录了原始 schema 哈希和 37 个未授权工具；没有历史 schema 基线可比，变化审批仍缺 |
| 旧报告不自动沿用 | PASS | 本轮重新执行发现与证据索引，旧报告只作业务证据来源 |

**判定：M23A BLOCKED。** 不是“所有能力都坏了”，而是完整性门槛未满足：正式 Skill 没有绑定，允许工具的证据链不齐，且默认启动配置会让演示少掉一半能力。M23B（逐能力真实选择调用）、M23C（提示词与候选冻结）、M24 均未开始。

## 10 原始记录与证据索引

| 文件 | 内容 |
| --- | --- |
| [probe-tool-inventory.py](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/docs/phase2/evidence/M23A/probe-tool-inventory.py) | 正式 registry 原始 `tools/list`、允许集、过滤发现、模型工具面、Skill 索引 |
| [tool-inventory-default.json](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/docs/phase2/evidence/M23A/tool-inventory-default.json) | 默认启动原始记录（5 服务/34 工具） |
| [tool-inventory-demo.json](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/docs/phase2/evidence/M23A/tool-inventory-demo.json) | 演示配置原始记录（8 服务/50 工具） |
| [index-capability-evidence.py](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/docs/phase2/evidence/M23A/index-capability-evidence.py) | 既有真实批次的逐工具回读/答复索引 |
| [capability-evidence.json](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/docs/phase2/evidence/M23A/capability-evidence.json) | 211 个运行、137 个用例的逐工具统计与 case_id |
| [doctor.json](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/docs/phase2/evidence/M23A/doctor.json) | 静态配置扫描原始输出 |
| [M19A](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/docs/phase2/reviews/M19A-acceptance.md)、[M19B](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/docs/phase2/reviews/M19B-acceptance.md)、[M19C](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/docs/phase2/reviews/M19C-acceptance.md) | 铁路、打车/住宿、餐饮/费用真实验收 |
| [M20](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/docs/phase2/reviews/M20-acceptance.md) | 多日规划、跨城、接驳真实批次 |
| [M21 聊天](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/docs/phase2/reviews/M21-chat-acceptance.md) | 局改、确认、复查的真实批次与失败 |
| [M21-M22 网页闭环](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/docs/phase2/reviews/M21-M22-web-acceptance.md) | 复查卡片、PDF 下载和版本核验的网页定向批次 |
| [M22A](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/docs/phase2/reviews/M22A-acceptance.md)、[M22B](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/docs/phase2/reviews/M22B-acceptance.md)、[M22C](file:///c:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/docs/phase2/reviews/M22C-acceptance.md) | 网页闭环、卡片缺口、导出真实结果 |

## 11 后续

- M23B：每个 Skill 与启用 MCP 三个不同自然表达成功样例；显式选择与间接调用分开留证；重点补 `find_nearby_pois`、`web_fetch`、`web_search` 回读，以及住宿/餐饮的模型消费。
- M23C：在 20–30 道真实题上修 prompt/skill/schema，冻结 prompt、registry、schema、rules、catalog、datasets；先把 `skills/manifest.json` 的 `current_gate` 与真实阶段对齐。
- M24：等 M21/M22 的阻塞解除后再做总测。

## 12 回滚

本轮没有修改业务代码，无需回滚业务。若要移除审计产物，删除 `docs/phase2/evidence/M23A/` 和本报告即可；`.phase2-local/m23/audit-db/` 是隔离审计库，可直接删除，不影响正式 SQLite。
