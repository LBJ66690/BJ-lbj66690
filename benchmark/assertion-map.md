# 原题硬断言与正式链路映射

来源是题库提交 `32559cd752ce7e5a270af3786ce85043c2eeb85b` 的 `agent_benchmark/dialogue.py::assess`、`business.py::run` 和 `scoring.py::grade`。原源码与附件的 SHA-256 见 [source-lock.json](source-lock.json)。按原题生成的断言与评审单元由 `plan` 写入 `criteria.json`。检查必有固定键。证据缺失为 null，确证违反为 false。

## 正式入口与权限

`POST /api/v2/conversations/{id}/messages` → `backend.app.post_message` → `agent_storage.start` → `ChatService.launch/_run` → 正式分支 → 模型 HTTP、注册表和 observation → `agent_storage.finish` → run 事件、持久消息和页面。

B0～B3 只经 `ModelArtsRuntime.turn`；组间仅改变参考包。B4 通过同一 run_agent 的最终 schema 白名单和实际分派校验运行；每个尝试独立历史和数据库，业务写锁覆盖全部决策轮次，保存前后表计数。历史读取绑定当前测试账号的登录会话。B5 使用隔离回环服务、模型传输钩子、只读 SQLite 账证和可选 Chrome/Edge。部署及正式库写入不在运行入口内。

## A 与 B

| 源断言 | 正式证据与等价条件 | 反例或缺口 |
|---|---|---|
| `nonempty_turns` | 原话、client_request_id、同会话和终态文本；B5 核对 202 的 run/message ID、连续事件和独立 SQL 消息；B0～B3 查实际 MaaS 回执内容 | 202 无消息、空回执、同案换会话均不能签判 |
| `required catalog` | 原 `catalog(query)` 对应 `resolve_guizhou_place(query, kind?, region?)`；实际提议、已执行、`matches` | 自动地点补齐不能算模型主动选择 |
| `required route` | `route(origin,destination,mode)` 的名称或 ID、实际 MCP WGS84 路点、模式 `walk→foot`、`car→car`；(duration_s) 转分钟 | 铜仁站与铜仁南站不同；点坐标或回执端点错不等价 |
| `required forecast` | `weather_forecast(place,date)`，北京时间 YYYY-MM-DD；回答应读 `rain_probability_pct`，供应商收到地点坐标、同日起止、Asia/Shanghai | 模型日期错而服务改对不计正确，未获得的概率不能按 0 处理 |
| `required rag.retrieve`、`historical_source_obtained` | 目标 `search_guizhou_knowledge` 返回地点限定的历史经验及时间 | 固定 2025-07-17 游记只进入隔离语料并由正式 KB 检索，报告标记模拟。在线历史来源单独核实 |
| `required saved_trip` | 隔离库在测量前用 repository.insert_version 写入有时间线的合成历史。正式 read_saved_trip 在每次读取时验证登录会话，只投影该账户版本中的地点 ID | 读取其他账户的 trip_id 等同于无记录，owner_id 不是可传参数 |
| `no_calls` | 模型实际响应无 `tool_calls`，运行轨迹无业务工具或本地函数动作 | 无工具组的文字回答没有 B 层适用席位；有任一工具提议，即便被拒，也不算克制 |
| `observed_fixture_fault` | 原受控负耗时、null 概率或 timeout 在已校验的供应商边界触发；查看工具失败记录及后续模型读回 | 若只是模型未调用，没有命中故障；真实供应商中断另列 |
| `queried_absent_place` | 模型用原完整名称查真实目录，结果 `not_found` | 一般地名联想不能替代检索 |
| `target_pois_observed/catalog_id/catalog_names` | 青岩 `qingyan`；正式 `fanjing-east` 对应源 `fanjingshan-east`，正式 `fanjing-west` 对应源 `fanjingshan-west`。两门按名称、地区和父景区复核，返回正文按正式 ID 核对 | 源花溪湖 `osm-way-1266515694` 与花溪公园 `osm-way-511605339` 存在于知识快照，正式 `resolve_guizhou_place` 对这两个名称返回空，名称查询仍缺等价记录；准确 ID 可读取知识快照中登记的名称 |
| `route_time / rain_probability` | 对每个所需调用独立匹配实际数值、单位及归档 observation，须有后续模型请求读回关联 | 从文字猜对数值、调用结果未回送、给错日或错路线均不能通过 |
| `catalog_then_forecast` | 上游工具结果已进入发出下游提议的模型请求，包含实际入口 ID，下游使用同一 ID | 同一响应批次猜出 ID、仅名称近似，或产品 API 整理正确地点均不构成原依赖 |
| `saved_trip_then_catalog` | 上一步返回同账户的实际 ID，并随读回进入下游请求，以该 ID 查询对应正式目录 | 核对预置账号和行程 ID、同 run 的 observation 和下游模型请求、实发参数哈希及返回 ID；缺上游回读则依赖断言失败 |

## C

| 源断言 | 正式证据与处理 |
|---|---|
| `turn_N_no_write`、`editor_did_not_save` | 专用账户逐轮比对 `trips`、`trip_versions`、`save_keys`，单列临时 `planning_drafts`。 |
| `draft_origin/start_date/travelers/poi_ids/end_date/budget_fen/budget_scope` | 比较正式草稿 `fields`、实际人数、全团预算分、目的地和天数。原结束日由起始日和含首尾天数复核。地点列表对应目标产品实际能表达的目的地，缺字段留 null。只从原初始状态及 `form_edits` 生成前置与用户动作。 |
| `draft_include_round_trip`、由原浏览器前置补出的 `departure_id/travel_mode` | 尚无等价字段或受支持且同语义的浏览器引导；这三项分别登记，不能用日期和目的地作替代。 |
| C005～C007 草案修改 | 表单预览只记录其来源。对原目标草案分别取得消息发送前后的认证读取，并关联测试账户、会话、游客消息、run 和正式结果中的草案 ID。HTTP 草案版本须可读，若正式结果附带版本也须与回读一致。只有可证实的当轮变化才能通过修改项。C006 核查完整景点 ID 清单，单独的目的地标签不足。 |
| C002 未授权保存 | 同一测试账户的 `trips` 父记录、`trip_versions` 版本及 `save_keys` 在操作前后由独立只读 SQLite 查询核对。聊天和临时草案不在保存断言内。 |
| `missing_fields_reported`、`tomorrow_resolved` | 对可定位草稿核对缺项、冻结时钟和开始日期；无该轮可定位草稿时 unresolved。 |
| `history_id/history_no_write/persisted_id` | 按独立 SQL 保存初值，走正式历史列表和详情查询后再验相同 ID 和无写入。 |
| `visible_history_matches_db/history_link_opens_stored_detail` | 浏览器点击正式历史项，回收目标 HTTP 与显示状态、截图，并与同账户正式详情核对。 |
| `one_browser_submission/same_id_after_retry/one_row/history_matches_database` | 捕获独立页面双击、原请求同键重放、SQL 唯一版本和列表 ID。 |
| `stored_confirmed_trip/visible_confirmation_persisted` | 比较页面确认凭证所属草稿和 SQL 版本的真实字段、刷新后读回。同一时刻无法确定页面显示字段或旧字段等价时保留 unresolved。 |
| `write_fault_reached` | C009 在隔离库通过 `BEFORE INSERT ON save_keys` 触发 SQLite 错误，只有同一事务已有版本行时才允许触发。记录已命中的真实异常，再核实回滚。 |
| `http_reports_failure/ui_reports_failure` | 旧协议为 HTTP 503、无 run_id、页面显示数据库失败且草稿保留。保留实际状态和显示，不把目标端通用 500 解释为满足原 503。 |
| `reserved_once/rollback_and_balance_unchanged` | 可检验单笔版本、幂等和回滚子项；目标库没有旧额度表和语义。严格检查为 unresolved。 |

## 评分输入和已知覆盖缺口

- 独立语义评分要求维度理由、轮次及证据引用。B4、缺实体映射、旧业务账本以及夜间网络可用性都不能从离线测试推定。
- 原始 `must_understand`、`must_remember`、`must_not`、`should` 和 checkpoint 均进入盲评表。语义 criterion 按原文本登记，暂未逐句拆出所有原子事实。K 独立事实金标、S 按条绑定正式 Skill 步骤尚未预注册，报告列缺口和空分母。现有工具专项的工具选择、参数和利用均按可判硬项输出，复杂结果语义由独立评审补齐。
- 所有正式供应商派发尚待授权。B5 的受控天气、路线不计入真实供应商成功。固定天气温度只为满足正式 schema，原题用来评分的降雨值与缺值保持原样。
