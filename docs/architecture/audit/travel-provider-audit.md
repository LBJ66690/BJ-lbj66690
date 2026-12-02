# R14-01 航班、铁路和酒店供应商接口审计

- 审计日期为 2026-12-02（北京时间）。
- 源码基线为 `72d271de89dfddb2180f673876ac7a215e0fa8e2`，分支为 `codex/guizhou-travel-r13-natural-conversation`。
- “真实发现”以本次 MCP `tools/list` 为准。“真实调用”仅指本次只读样本。“源码”说明当前适配器实际发送或读取的字段。“历史”沿用原批次证据。上游业务输出未实现声明或本次未采集时，不能从适配器读字段推定其完整输出。

## 入口、工具和接口来源

航班、铁路和酒店当前在 `POST /api/v2/conversations/{conversation_id}/messages` 中以 `task_request` 进入。后端先用 Draft 2020-12 校验表单，并核对端点、站城和日期等语义。 `execute_query()` 处理缓存、选择供应商、生成候选和运行证据。模型聊天目录过滤 `12306`、`flights`、`rollinggo` 及对应的业务包装工具。R14 统一模型时，表单确认后才授权相应供应商，已有查询观察可供自然语言追问。[app.py L712–764](../../../backend/app.py#L712) · [structured_tasks.py L14–35](../../../backend/structured_tasks.py#L14) · [structured_tasks.py L99–141](../../../backend/structured_tasks.py#L99) · [form_queries.py L301–409](../../../backend/agent/form_queries.py#L301) · [agent_service.py L1083–1093](../../../backend/agent_service.py#L1083)

下列链接定位至服务器真实返回的完整 JSON Schema，含未使用的可选字段以及可获得的 outputSchema。本次真实发现 Aviation 与 Tripmatch 各 9 项，上游目录及样本统一见 [MCP 工具目录](mcp-tool-catalog.md)。供应商的 MCP 标注只表达语义提示，授权以项目 allowlist 和每次请求作用域为准。

| 供应商或服务 | 原始工具 | 项目 alias | MCP 输入和输出 | 项目状态 |
| --- | --- | --- | --- | --- |
| `flights` stdio | `resolve_airports` | `flights__resolve_airports_be006d1d20fd7df25baf239d` | [完整输入及输出](mcp-tool-catalog.md#tool-3-3) | 允许，查询本地机场索引，无上游费用 |
| `flights` stdio | `search_flights` | `flights__search_flights_115ae613ebb49e73af29cc78` | [完整输入，未声明输出](mcp-tool-catalog.md#tool-3-2) | 允许，映射 Aviation 的按城市报价 |
| VariFlight Aviation Streamable HTTP | `getFlightPriceByCities` | 无，飞常准桥内部直调原始名称 | [完整输入，未声明输出](mcp-tool-catalog.md#upstream-1-9) · [Aviation 官方工具参考](https://ai.variflight.com/zh/docs/aviation) | 当前实现使用该报价工具。官方标价 25 积分/次 |
| `12306` stdio | `get-station-code-by-names` | `12306__get-station-code-_088fbcb8bac8ef30f8b1cdda` | [完整输入，未声明输出](mcp-tool-catalog.md#tool-1-4) | 允许，通常作为内部站码工具 |
| `12306` stdio | `get-tickets` | `12306__get-tickets_662ebcee41c54f7bb2a60143` | [完整输入，未声明输出](mcp-tool-catalog.md#tool-1-6) | 允许，默认铁路供应商 |
| `flights` stdio | `searchTrainTickets` | `flights__searchTrainTicket_02d1e35448c39626ef5cc827` | [完整输入，未声明输出](mcp-tool-catalog.md#tool-3-1) | 允许，项目目录包装后的业务名为 `get-tickets`，同时保留 `provider_tool` 原名 |
| VariFlight Tripmatch Streamable HTTP | `searchTrainTickets` | 无，飞常准桥内部直调原始名称 | [完整输入，未声明输出](mcp-tool-catalog.md#upstream-2-7) · [Tripmatch 官方工具参考](https://ai.variflight.com/zh/docs/tripmatch) | 12306 工具不存在时的铁路表单备选。官方标价 25 积分/次 |
| RollingGo Streamable HTTP | `searchHotels` | `rollinggo__searchHotels_ef4d1c44e686b28762fb9838` | [完整输入，未声明输出](mcp-tool-catalog.md#tool-7-4) | 允许，酒店初筛 |
| RollingGo Streamable HTTP | `getHotelDetail` | `rollinggo__getHotelDetail_36417d0818d6e4ef5eb2ce6b` | [完整输入，未声明输出](mcp-tool-catalog.md#tool-7-1) | 允许，已搜索酒店的房型及报价 |
| RollingGo Streamable HTTP | `getHotelSearchTags`、`getHotelStaticInfo` | 无 | [标签元数据](mcp-tool-catalog.md#tool-7-2) · [静态资料](mcp-tool-catalog.md#tool-7-3) | 两项已发现，当前 allowlist 拒绝 |
| VariFlight Aviation / Tripmatch Streamable HTTP | `searchFlightsByDepArr`、`searchFlightsByNumber`、`searchTrainStations`（仅 Tripmatch）等 | 无 | [航班列表](mcp-tool-catalog.md#upstream-1-1) · [航班号详情](mcp-tool-catalog.md#upstream-1-2) · [铁路站名搜索](mcp-tool-catalog.md#upstream-2-9) | 上游有航班列表、航班号详情和铁路站名搜索。项目三项 stdio 工具没有这些独立入口 |

配置按 `RuntimeSettings` 解析。12306 需要受信任的本地入口（配置项 `TRAVEL_M07_RAIL_ENTRY` / `TRAVEL_12306_MCP_ENTRY`）。飞常准使用 `VARIFLIGHT_API_KEY` 及本地固定桥。RollingGo 用 `ROLLINGGO_HOTEL_API_KEY` 和单服务开关。仅凭工具可发现，无法判断真实供应商的业务结果是否可用。[config.py L45–53](../../../backend/config.py#L45) · [config.py L93–117](../../../backend/config.py#L93) · [agent_service.py L243–319](../../../backend/agent_service.py#L243) · [quotes.py L59–92](../../../backend/agent/quotes.py#L59)

## 航班

### 实际参数链

1. 航班表单的八个字段为 `origin`、`destination`、`depart_date`、`adults`、`cabin`、`currency`、`max_results`、`nonstop`，此处均必填。仅接受 CNY、直飞、1–9 成人、四种舱位及 1–12 条候选。这是前端业务契约，不能与 stdio MCP 的可选字段和默认混用。[structured_tasks.py L14–35](../../../backend/structured_tasks.py#L14)
2. 对起终点各调用一次本地 `resolve_airports`，发送归一化的 `query` 和 `limit: 20`。北京、上海、广州通过特定英文城市名归一。其他机场可按已核实目录转成 IATA，例如贵阳目录解析到 `KWE`。解析器结果包含 `query`、`count`、`airports[]`；表单保留匹配城市或机场的 IATA、国内范围、实体种类和都市圈机场集合。歧义返回 `unresolved_airport`。[airport_arguments.py L8–35](../../../backend/agent/airport_arguments.py#L8) · [form_flights.py L12–42](../../../backend/agent/form_flights.py#L12) · [variflight_mcp.py L210–219](../../../backend/providers/variflight_mcp.py#L210)
3. `search_flights` 接收已转换的端点及其他表单值，再用本地索引确认两端。到 Aviation 的唯一业务请求为 `dep_city`、`arr_city`、`dep_date`。固定映射 PEK/PKX→BJS、PVG→SHA、TFU→CTU，剩余代码原样使用。原指定机场在回包中过滤。人数、舱位、条数、人民币和直飞条件由本地验证、筛选或记账。原始参数名和已发现的全量 Schema 由目录保留。[form_flights.py L45–82](../../../backend/agent/form_flights.py#L45) · [variflight_mcp.py L22–27](../../../backend/providers/variflight_mcp.py#L22) · [variflight_mcp.py L82–87](../../../backend/providers/variflight_mcp.py#L82) · [variflight_mcp.py L176–207](../../../backend/providers/variflight_mcp.py#L176)

### 返回、错误和缺口

- `provider_payload()` 优先读 `structured_content`，兼容单一文本块中的 `Flight prices: ` 字典表示，有长度上限，要求业务顶层 `code=200`。当前桥消费 `data[]` 中的 `flightdepcode`、`flightarrcode`、`depcitycode`、`arrcitycode`、`depdate`、`stopflag`、`flightno`、`flightdeptimeplandate`、`flightarrtimeplandate` 和 `cabins[].cabinclass/price`。按北京时间转换时间，匹配方向、日期、直飞、舱位、金额，去重后按票价和起飞时刻排序。这是适配器读取的字段，未声称完整上游输出。[variflight_mcp.py L40–67](../../../backend/providers/variflight_mcp.py#L40) · [variflight_mcp.py L109–157](../../../backend/providers/variflight_mcp.py#L109)
- stdio 返回 `origin`、`destination`、`currency`、`depart_date`、`requested_adults`、`price_scope`、`source`、`source_url`、`flights[]`、`days[]`。表单输出实际航段、航班号、单人基础票价分、请求成人数、`tax_status=unknown`、`party_status=unknown`。实际座位、税费、行李、接驳和团队金额均缺正式验证。官网称票价接口有 `tax`、`oilfee`、`airline`、`airlineAbbrev`，桥当前未转发这些字段。[variflight_mcp.py L148–154](../../../backend/providers/variflight_mcp.py#L148) · [variflight_mcp.py L200–207](../../../backend/providers/variflight_mcp.py#L200) · [form_flights.py L61–82](../../../backend/agent/form_flights.py#L61) · [Aviation 官方工具参考](https://ai.variflight.com/zh/docs/aviation)
- 假如直接使用 stdio 工具，`nonstop=false` 可通过其布尔 Schema，执行仍只留 `stopflag=0`。同样，`currency`、`cabin` 和日期的具体业务取值只在实现中进一步核对。正式表单约束正确，但桥应缩窄握手契约或实现相应能力。只有按城市价格工具已接线；按航班号详情、转机、真库存、成人儿童分舱以及可购全价当前缺入口。[variflight_mcp.py L117–143](../../../backend/providers/variflight_mcp.py#L117) · [variflight_mcp.py L176–199](../../../backend/providers/variflight_mcp.py#L176) · [structured_tasks.py L26–31](../../../backend/structured_tasks.py#L26)
- 桥的 HTTP 客户端使用 32 秒超时配置，父 Registry 常规每次限 45 秒并受剩余预算限制。工作流将 401、403、超时、传输错误和上游数据无效归类，普通业务失败、价格缺失和空结果分开。不能把 403 原因直接断言为余额不足。 `fare_rows()` 的“暂无数据”是业务空结果。[variflight_mcp.py L40–87](../../../backend/providers/variflight_mcp.py#L40) · [variflight_mcp.py L160–173](../../../backend/providers/variflight_mcp.py#L160) · [backend/tools/registry.py L448–546](../../../backend/tools/registry.py#L448)

## 铁路

- 表单要求 `origin`、`destination` 站点 ID、`origin_city`、`destination_city`、`date`、`adults`、`children`。后端校验站城对应，再将 ID 转目录标签。先送 `get-station-code-by-names({stationNames:"起站|终站"})`，从回包逐站读 `station_code`，再送 `get-tickets({date,fromStation,toStation,limitedNum:8,format:"json"})`。当前查询发送固定 limit 和格式，MCP 所列其他选项以完整 Schema 为准。成人和儿童属于报价范围和证据参数，不发送 12306 上游。[structured_tasks.py L22–25](../../../backend/structured_tasks.py#L22) · [structured_tasks.py L116–123](../../../backend/structured_tasks.py#L116) · [travel_transport.py L212–251](../../../travel_transport.py#L212)
- 站点下拉选项调用 `GET /api/v2/chat/task-stations?city=…`。`station_options()` 只确认目录已有候选的站码，查询失败回退目录并标 `source: catalog`，没有开放全国站点搜索。正式车票查询要求单一日期，服务端北京时间以 `0 <= 差值 < 15` 限制预售窗。[app.py L707–710](../../../backend/app.py#L707) · [structured_tasks.py L74–96](../../../backend/structured_tasks.py#L74) · [transport.py L343–371](../../../backend/agent/transport.py#L343)
- 12306 `get-tickets` 的特殊适配允许单一文本 JSON 数组并在 Registry 包成 `result`。后端消费 `start_train_code`、`from_station`、`to_station`、可选两侧 `*_telecode`、`start_date`、`start_time`、`arrive_date`、`arrive_time`、`prices[].seat_name/price/num`。数字余量及“有/无”转换成数值或状态，儿童在组时不合算二等座参考总价；未知余量和全程总价保留空值。[backend/tools/registry.py L521–538](../../../backend/tools/registry.py#L521) · [travel_transport.py L183–205](../../../travel_transport.py#L183) · [transport.py L422–432](../../../backend/agent/transport.py#L422)
- Tripmatch 备选仅在 12306 的可用工具不存在时选用，普通查询失败或空结果不触发自动换供应商。按目录和表单计算中文 `from_city`、`to_city` 和 `date`；桥接受上游成功报文的内层 `code=0`，取 `data[]` 输出为 `trains[]`。随后按选定两站过滤并读取 `fromStation`、`toStation`、`fromTimeStamp`、`toTimeStamp`、`fromTime`、`toTime`、`trainNumber` 、`fromTccode`、`toTccode` 与 `seatLists[].seatName/seatPrice/ticketLeft`，转相同业务结构。车次过滤后没有可用内容时交付空结果，不以城际其他站的车次替代。[form_queries.py L327–339](../../../backend/agent/form_queries.py#L327) · [transport.py L99–151](../../../backend/agent/transport.py#L99) · [transport.py L404–421](../../../backend/agent/transport.py#L404) · [variflight_mcp.py L90–106](../../../backend/providers/variflight_mcp.py#L90)
- 铁路 `invoke()` 记录供应商入参、回包哈希和耗时，按只读重试策略最多两次，已在重试链时降为一次。日期窗、站点错配、无效参数、无业务数据与运输超时区分。当前卡片没有退改政策、待兑现余票和全程接驳确认。[transport.py L375–402](../../../backend/agent/transport.py#L375) · [form_queries.py L37–79](../../../backend/agent/form_queries.py#L37) · [form_queries.py L382–393](../../../backend/agent/form_queries.py#L382)

## 酒店

- 表单要求 `place_id`、`check_in`、`nights`、`adults`、`rooms`，可选 `children`、`child_ages`、`next_stop_id`。 `place_id` 目前限贵阳市、青岩古镇、甲秀楼映射，最多 14 晚、9 成人、3 间、3 儿童。校验儿童年龄数与人数一致，入住日从当天至 365 天。 `check_out` 由入住日和晚数计算。[quotes.py L113–129](../../../backend/agent/quotes.py#L113) · [quotes.py L384–422](../../../backend/agent/quotes.py#L384) · [structured_tasks.py L129–138](../../../backend/structured_tasks.py#L129) · [travel_candidates.py L31–32](../../../travel_candidates.py#L31)
- 对 `searchHotels` 实际发送 `originQuery`、`place`、`placeType`、`checkInParam{checkInDate,stayNights,adultCount}`、`size`。从 `hotelInformationList[]` 读取 `hotelId`、`name`、`address`、`price{hasPrice,currency,lowestPrice}` 和路线使用的坐标。项目未发送 `hotelTags`、`nextPageToken`；目前只取第一页。工具声明的地点说明要求按类型补城市或国家，项目固定映射仍使用 `贵阳市`、`青岩古镇`、`甲秀楼` 原标签，需继续核对同名地点及行政边界。[travel_candidates.py L309–353](../../../travel_candidates.py#L309) · [quotes.py L265–287](../../../backend/agent/quotes.py#L265) · [搜索工具完整 Schema](mcp-tool-catalog.md#tool-7-4)
- 对 `getHotelDetail` 实际发送已搜索出来的 `hotelId`、`dateParam{checkInDate,checkOutDate}`、`occupancyParam{adultCount,roomCount,childCount?,childAgeDetails?}`，搜索价格和房型价格分别计算。读取 `roomRatePlans[]` 的 `roomName`、`currency`、`averagePrice`、`totalPrice`、`hasPrice`、`cancelPolicy`、`isOnRequest`，用 `hotelId` 防止串酒店。当前项目把整组 `adults`、`children`、`child_ages` 直接传给供应商描述为“每间房”的字段，多房时缺房间分配和金额覆盖范围证据。R14-07 要明确房间入住分组和供应商支持的请求形态。在多房语义验证前，整段一口价不能从当前返回推得。[travel_candidates.py L324–327](../../../travel_candidates.py#L324) · [travel_candidates.py L358–404](../../../travel_candidates.py#L358) · [详情工具完整 Schema](mcp-tool-catalog.md#tool-7-1)
- 包装结果返回候选 ID、酒店、房型、地址、每晚参考价分、整段总价分、币种、原退改条件和状态、下一站路段、库存状态。仅明确的结构化 `totalPrice` 可成为当前整段参考价，不能把最低价乘晚数当供应商总报价。仅识别 `isOnRequest` 状态，其余库存保持未确认。接驳估时自动使用已知坐标与 OSM，独立证据和等待上限 8 秒。现有退改归一有模板二次判断，具体时间条件仍需保留原文。[travel_candidates.py L270–294](../../../travel_candidates.py#L270) · [travel_candidates.py L387–425](../../../travel_candidates.py#L387) · [quotes.py L429–473](../../../backend/agent/quotes.py#L429)
- RollingGo 业务层识别显式 `success:false` 及 `code`，映射 401/403、429、402/10044、空结果等；发现失败、坏回包、超时仍有独立状态。某个房型失败时保留有证据的候选，认证、限额或限流会中止后续详情。搜索/详情经 Registry 的只读重试集合，最多两次，每次受 45 秒上限及运行预算影响。[travel_candidates.py L247–259](../../../travel_candidates.py#L247) · [travel_candidates.py L364–386](../../../travel_candidates.py#L364) · [quotes.py L234–254](../../../backend/agent/quotes.py#L234) · [registry.py L40](../../../backend/tools/registry.py#L40) · [registry.py L448–542](../../../backend/tools/registry.py#L448)

## 证据与复验

在现有飞常准依赖上直接调用项目端点转换和本地索引，无网络请求。结果显示“贵阳”与“贵阳龙洞堡机场”在表单路径上先归一为 `KWE`，均可查到该机场。“贵阳市”与“贵阳龙洞堡国际机场”保持原输入并返回空。也核对了上海、广州及北京的英文都市圈归一。该差异解释了为什么中文原始 MCP 样本失败就不能直接认定正式表单同样失败，另两种中文别名则需要补覆盖。[表单端点处理](../../../backend/agent/form_flights.py#L22) · [接口名归一化](../../../backend/agent/airport_arguments.py#L12) · [安全只读复核](mcp-tool-catalog.md#安全只读复核)

| 业务 | 本次 R14-01 | 历史线上证明 | 后续真实验收方法 |
| --- | --- | --- | --- |
| 航班 | stdio 三工具真实发现。原始 MCP 请求 `query=贵阳` 得到 `isError:true`。 `KWE`、`Guiyang` 经真实 MCP 查询通过，返回对应机场的 `structuredContent`，Registry 对 `KWE` 同样通过。当期带费用的航空报价本节未发。 | R13-12 上海至贵阳返回 3 张报价卡，实际发生 2 次机场解析与 1 次报价。M15C 北京固定日定向得 CA4166 与单人裸票，供应商实扣未核对。 | 先使用同一运转进程确认受信任入口和 Schema，再用两个有效 IATA（包括指定机场）提交正式表单，对照源回包中的机场方向、日期、舱位、时间、单人基础价；另做无效机场/无结果、跨午夜、税费缺失。需先有报价费用授权。[R13-12](../../review/R13-12.md#真实对话前后对照) · [M15C 定向复验](../../phase2/reviews/M15-acceptance.md#飞常准定向复验) |
| 铁路 | 12306 真实站码样本 `stationNames: 贵阳北`，返回 `content:text`、`isError:false`、对象顶层含贵阳北。带费用的 Tripmatch 查询本节未发。 | M19A 贵阳北→荔波确有车次、对应日期和查询证据。M19A 最终定版有接驳与航班组合复验。 | 正式铁路表单选择贵阳北→荔波和当前窗内日，核对站码、列车方向、日期、席别价格和余票表现；反向、超预售窗、儿童参考价和不自动调用付费备选需用断言明确。历史命令以 [M19A](../../phase2/reviews/M19A-acceptance.md) 为准，重新运行前应按目标日期和现行授权调整。 |
| 酒店 | RollingGo 两项准入工具与两项拒绝工具真实发现。本期房型、最终价格、库存及退改未做业务调用核验。 | M19B S2-045 有一轮真实 2 成人、1 个 8 岁儿童、3 晚查询。供应商未给 `totalPrice`，整段总价保持 `null`；R13-12 给两张酒店卡，各有房型，库存仍未知。 | 获得业务查询授权后，在隔离会话提交正式表单，至少覆盖日期区间、单房家庭、不同人数分房、详情部分缺失、无 `totalPrice`、退改条件与币种。记录 search→detail 的酒店 ID、请求人数口径、房型及时间。历史入口为 [M19B 样本](../../phase2/reviews/M19B-acceptance.md) 和 [R13-12](../../review/R13-12.md#真实对话前后对照)。 |

统一表单包按运行生成项目 observation/evidence。正式卡片持有供后续引用的 `query_id`、`candidate_id`、证据 ID、创建及失效时间；本地 ID 与供应商工具回包层分开。供应商原始回包、分步证据和适配结果应按该边界保存。Registry 没有声明正常 outputSchema 时由适配器领域断言补齐，实际费用和未采集字段保持未知。[form_queries.py L379–409](../../../backend/agent/form_queries.py#L379) · [agent_service.py L530–540](../../../backend/agent_service.py#L530) · [MCP 只读样本](mcp-tool-catalog.md#只读样本和命令证据)

### 追加离线回放

```powershell
$env:PYTHONPATH='.;tests/travel_agent;tests/travel_agent/repair;tests/travel_agent/m07;tests/travel_agent/m08'
.\.venv-flight\Scripts\python.exe -B -m unittest test_m07 test_m08 test_r13_hotel_draft
```

状态 `PASS`，23/23，退出码 0，unittest 耗时 9.309 秒。固定供应商或单元验证，使用隔离测试数据。覆盖车次与未知口径、航班参数、酒店缺总价和房型部分成功。该组真实供应商、真实模型和外部调用费用均为 0。另有 F 模块的正式消息回放覆盖航班和列车候选追问，详见 [模型与 Skill 审计](agent-skill-audit.md#本次离线回放)。
