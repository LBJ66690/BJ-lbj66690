# M20 动态行程本地验收

## 实现范围

- 聊天入口保留单 Agent 与项目现有 Radeon。模型提取日期、同行人数和预算，从真实景点目录选择候选，后端核对景点 ID、人数、天数、必去点及入参。结构化表单与聊天复用同一个规划器。
- 草稿按天带稳定站点 ID。通过既有 OSM 和本地公告核验接口取证，真实路段标为估算。入口、预约、费用或交通缺证据时保留待核实。明确到站截止时间用于返程冲突检查。未知费用保持空值，预算计算使用整数分。
- 编辑时间和替换同地区景点时重新校验，替换会重新查受影响路段。编辑生成新草稿 ID 并使旧草稿失效。草稿保存在现有 SQLite 的附加表中，保留 24 小时。正式保存继续使用已认证的行程版本与幂等键，冲突阻止保存。
- 可使用动态规划接口的现有本地服务独立回环运行。正式网页的卡片、编辑按钮、保存与打开交互仍属于 M22 对接。

## 给网页同事的接口

| 动作 | 请求及关键字段 |
| --- | --- |
| 聊天生成行程 | POST /api/v2/conversations/{id}/messages。轮询 run 后取 result.result.draft_id 和 result.result.timeline |
| 首页表单生成 | POST /api/v2/drafts。intent 为 itinerary，current 传表单事实。日期 start_date、days、adults、children、destination。预算明确时传 budget_fen 与 budget_scope，单位为分 |
| 获取草稿 | GET /api/v2/drafts/{id}。确认用返回的 draft_id、draft_version、confirmation_token、unknowns |
| 编辑一站 | POST /api/v2/drafts/{id}/edit。传 stop_id 加 arrival、departure（北京时间 HH:MM），或 stop_id 加 poi_id。用返回的新 draft_id 替换原草稿 ID |
| 确认保存 | POST /api/v2/trips。传 confirmed=true、draft_id、draft_version、confirmation_token、accepted_unknowns、idempotency_key。冲突返回 409 |
| 重新打开 | GET /api/v2/trips/{id}。取 timeline.result.days 和 revision |

草稿的 feasibility=needs_verification 可以在用户接受待核实事项后保存。页面保留该状态。feasibility=conflict 时展示规则报告中的冲突提示，暂停保存。

## 验收口径

功能检查保存前后数据、行程 ID、路段来源、规则报告和幂等。答复检查先说去哪、何时去，区分驾车估时与班次，对未查到的开放和费用作明确提示。真实模型选择、路由取数和后端文本生成分别记录。模型超时后由目录生成的草稿单列。M18C 历史阻塞保持，未据演示链路升级整关。

## 真机定向结果

- 两天贵阳家庭慢游。三名成人，全团预算 1,600 元，用户点名甲秀楼和青岩。正式聊天使用真实 Radeon max 一次 HTTP 200，以原生 propose_trip_draft 返回候选。贵阳北站到青岩参考点实际 OSM 驾车估时 1,962 秒。两份景区核验都保留未确认。第二天改为 14:00 后重新校验，第一天未变。未确认提交被拒绝。确认、重复提交和重新打开均返回同一版本，隔离库新增一个正式版本。13.12 秒，1,879 token，思考 400，模型费用回传 0.0003175368 pts。记录 .phase2-local/m20/live-native.json。
- 正式表单可提交新版草稿，新建应用实例可读同一草稿，换站再计算通过。编辑为 19:20 离开且超过当日窗口后，保存返回 409。记录 .phase2-local/m20/form-native.json。
- 有明确 18:00 到贵阳北站的硬要求。保留 18:00 的约束，故意改成景点 18:10 离开产生返程冲突，保存返回 409。真实 Radeon max 一次 HTTP 200，1,790 token，思考 330，费用回传 0.0002947168 pts。记录 .phase2-local/m20/hard-return-native.json。
- 人话检查与技术结果分列。先给每一天去哪、几点出发的建议，说明为何少排站点。没有把 33 分钟估时写成车次时刻，没有把未核实费用写成 0 或承诺预算。
- 旧尝试中的候选 JSON 格式变化、首包超时和未知价格说明缺项均留档。调整为先请求原生结构化决策，第二次才走 JSON 补救。未回传用量的尝试保持未知。OSM 与预报实际账单未核对。

在项目根目录启动隔离服务并执行以下命令。所有路径与记录均留本地。

```powershell
$env:TRAVEL_RADEON_REASONING_EFFORT = 'max'
$env:PYTHONPATH = (Get-Location).Path
.\.venv-flight\Scripts\python.exe -B -X utf8 .phase2-local/radeon-wlan-m19a/wlan-relay.py 192.168.148.222 143.64.80.214 .phase2-local/travel-chat-trial/serve.py --port 8780 --data-dir .phase2-local/m20/native-db
.\.venv-flight\Scripts\python.exe -B -X utf8 .phase2-local/m20/verify-native.py
.\.venv-flight\Scripts\python.exe -B -X utf8 .phase2-local/m20/verify-form-native.py
.\.venv-flight\Scripts\python.exe -B -X utf8 .phase2-local/m20/verify-hard-native.py
.\.venv-flight\Scripts\python.exe -B -X utf8 .phase2-local/m20/verify-long-native.py
```

离线回归 M20 6/6、M04 8/8、M03 9/9。受影响文件通过 git diff --check。原有工作区改动保留。

## 原门槛剩余项

M20 保留 BLOCKED。单次演示和定向 HTTP 通过不能代替正式页面、全量原题与跨城场景的完整验收。跨城日间接驳、住宿餐饮的实际候选及报价仍需逐项对齐，未核实的入园与路线不能作为正式可前往的下一站。缺来源的 M18C 历史状态继续保留。未开始 M21。

## 五天与七天原题定向补测

- S2-051 定向生成 5 天，人数与原题一致，状态 partial。98.616 秒，2 次模型尝试、1 次有错误记录，已回传 2981 token、思考 2114、0.0006984768 pts。候选来自模型选择。景点包括 甲秀楼、文昌阁、黔灵山公园、贵州省博物馆、青岩古镇、小七孔景区、瑶山古寨。
- S2-052 定向生成 7 天，人数与原题一致，状态 partial。112.732 秒，2 次模型尝试均有错误记录，模型未回传用量或费用，均记未知。候选来自目录降级。景点包括 青岩古镇、甲秀楼、黔灵山公园、黄果树风景名胜区、龙宫景区、小七孔景区、西江千户苗寨。

原始结果为 .phase2-local/m20/long-trip-native.json。此处通过的是天数、人数和目标地区的结构断言。可行性仍待核实。


## 跨城、住宿及费用接线复验

2026-11-30 北京时间。保留 S2-051、S2-052 原问法，只替换数据集的相对日期占位。使用 /api/v2 正式会话、隔离 SQLite、真实 Radeon DeepSeek-V4-Flash max、既有只读 12306、OSM、RollingGo、高德地点查询和本地官方原文。无订票、酒店预订、充值或正式用户行程写入。

实现改动涵盖每个跨城日的三段交通、同城连续入住的候选、附近用餐候选、已取得的车票及黄果树门票与观光车费用。到站后接驳仍缺证据时，保留车次与具体缺口，景点抵达时间留空。餐厅平台人均、酒店每晚参考价与全程总价分别保留，未获入住总价不会乘房晚填补。12306 按计划出发时间过滤，再以原始时刻校对具体车次。

| 原题 | 本轮实际结果 | 执行性 |
| --- | --- | --- |
| S2-051 五天亲子 | 36.312 秒。一次 Radeon 200，直接选出行程。贵阳酒店到贵阳北站估时约 10 分钟，12-06 D1733 10:05–11:40 到荔波。贵阳三晚和荔波一晚均找到酒店候选，分别为每晚参考 288 元、138 元。高德返回餐饮候选，参考人均 49 元。 | 荔波站到小七孔的当日上车点、班次和景区到达时间待核实。儿童铁路票价、酒店入住总价和餐饮实际花费仍未知。 |
| S2-052 七天四人 | 136.805 秒。Radeon 两次首包超时，目录生成草稿后真实取数。三段 12306 分别为 12-07 G2871 贵阳北 09:51 → 安顺西 10:20，12-09 G9568 安顺西 12:34 → 荔波 14:36，12-10 G2860 荔波 16:42 → 凯里南 18:55。三个住宿区查到候选，另有一家餐厅。 | 贵阳酒店到车站有约 10 分钟驾车估时。安顺、荔波两段住宿到站以及三段到站后接驳仍缺可应用结果。凯里南已近 19:00 到站，苗寨当晚游览时间保持未知。 |

七天已取得费用为列车分项 212、636、744 元，加黄果树四成人门票 600 元与观光车 200 元，共 2,392 元。仍有车站接驳、餐饮、住宿和其他景点费用缺失，整趟总价为 null。列车是指定日查询结果，价格和库存以购票页面为准。

**人话复核。** 五天答复能看到每天去哪、什么时候换城市、酒店连住几晚。它把荔波站到小七孔明确写成待查，并建议先问荔波站服务台。七天答复能看懂三次换城分别在哪个站、乘哪趟车，列出的价格有口径。七天主批次的文字和草稿由后端整理，未计为 Radeon 生成成功。两份答复都属于可以继续核对的草稿。

**用量与证据。** 五天 2,859 token（思考 1,273），Radeon 回传 0.0005817168 pts。七天首批未回传 token 或费用，均记未知。外部供应商回包与子调用记录在原始 JSON，实际账单未核对。离线回归 M20 7/7、M19B 17/17、M19C 5/5、M06 10/10、M04 8/8。

原始结果和命令留在本地 .phase2-local/m20。正式验收维持 BLOCKED，缺的跨城接驳和成本未折算为通过。

```powershell
$env:TRAVEL_RADEON_REASONING_EFFORT = 'max'
$env:TRAVEL_M19_QUOTES = '1'
$env:TRAVEL_12306_MCP_ENTRY = Join-Path $env:TEMP 'ict-mcp-probe-b690650443bf4d6395e11204935de4e6/node_modules/12306-mcp/build/index.js'
.\.venv-flight\Scripts\python.exe -B -X utf8 .phase2-local/radeon-wlan-m19a/wlan-relay.py 192.168.148.222 143.64.80.214 .phase2-local/travel-chat-trial/serve.py --port 8783 --data-dir .phase2-local/m20/connected-db
# 在另一个终端，项目根目录
.\.venv-flight\Scripts\python.exe -B -X utf8 .phase2-local/m20/verify-connected.py
.\.venv-flight\Scripts\python.exe -B -X utf8 .phase2-local/m20/audit-connected.py
.\.venv-flight\Scripts\python.exe -B -X utf8 .phase2-local/m20/verify-seven-connected.py
```

同日单独重跑 S2-052，64.422 秒，真实 Radeon max 一次 HTTP 200，3,459 token（思考 1,590），费用字段 0.0007130368 pts。重新生成七天四成人草稿，其中三次继续查到真实车次，费用分项合计 2,404 元，总额仍为 null。雷山到镇远、镇远到下司两段没有足够的交通依据，所涉景区的到达时刻保持未知。原始结果 seven-day-connected-retry.json。先前双超时与目录草稿结果保留。复核真机答复后，将同一天多处待确认景点合并为一句，并把无铁路结果的两地名称写出。该措辞复核对原始真实回包离线生成，另存 connected-wording-offline.json。

## 五天亲子游的荔波站接驳定向复验

2026-11-30 北京时间。S2-051 保持原问法，按起始日期占位规则发送「2026-12-03起玩 5 天，2 成人加 1 个 7 岁孩子，想去贵阳和荔波，不要每天换酒店。」由正式聊天入口发起，真实 Radeon DeepSeek-V4-Flash `max` 选择景点，再由后端读取交通和住宿证据并生成答复。

- **定向 PASS。** 12 月 6 日建议 09:25 从贵阳酒店出发，09:35 前到贵阳北站，搭 D1733（10:05 至 11:40）。下车后从荔波站出站口出来，按站内指引去上车区，目的地选「荔波小七孔景区东大门停车场」。最终实跑高德估时约 15 分钟，整车参考 22 元。出站、等车和步行预留共 30 分钟，约 12:25 到东门。30 分钟是行程预留，实际车费以叫车时显示为准。
- 第 1 至 3 晚同住贵阳，候选酒店每晚参考 288 元。第 4 晚住荔波，候选酒店每晚参考 138 元。答复列出了每天的景点，还给出了青岩的用餐候选。酒店库存和全程总价尚未确认。
- 高德只读地点搜索 2 次、路径规划 1 次，三次均通过并记录回包哈希。高德把起点识别为出站口，把目的地识别为停车场。行程保留东门入口与停车场的小段步行，并把直通车标为待核实。若查不到酒店到站的路程，仍给出到贵阳北站的目标时间，以及乘上该趟车之后的东门估时。
- 定向最终轮用时 50.466 秒，Radeon 一次 HTTP 200、2,477 token（思考 891）、费用字段 0.0003693872 pts。首轮同样已查到打车数据，但酒店查询未返回候选，东门到达时间只标待查。首轮用时 76.630 秒，2,615 token（思考 1,029）、费用字段 0.0004431504 pts。首轮原始结果保留。供应商实际账单未核对。无订票、叫车、订房或正式行程写入。

独立核对真实模型选点、五天与人数、跨城车次日期、高德点位与报价、到站缓冲、行程卡和答复一致性，断言退出码 0。离线回归 M20 8/8、M19B 17/17、M19C 5/5、M06 10/10、M04 8/8。可按本次答复安排换城。M20 仍为 BLOCKED，小七孔开放与预约、列车和酒店库存、部分当天市内交通及全程费用仍待核实。七天题未纳入本次定向。

原始结果分别为 `.phase2-local/m20/five-day-taxi.json` 和 `.phase2-local/m20/five-day-taxi-final.json`。下列命令在项目根目录执行，外部服务使用已有本地配置。

```powershell
$env:TRAVEL_RADEON_REASONING_EFFORT = 'max'
$env:TRAVEL_M19_QUOTES = '1'
$env:TRAVEL_12306_MCP_ENTRY = Join-Path $env:TEMP 'ict-mcp-probe-b690650443bf4d6395e11204935de4e6/node_modules/12306-mcp/build/index.js'
.\.venv-flight\Scripts\python.exe -B -X utf8 .phase2-local/radeon-wlan-m19a/wlan-relay.py 192.168.148.222 143.64.80.214 .phase2-local/travel-chat-trial/serve.py --port 8785 --data-dir .phase2-local/m20/taxi-final-db
# 在另一个终端，项目根目录
.\.venv-flight\Scripts\python.exe -B -X utf8 .phase2-local/m20/verify-five-taxi-final.py
.\.venv-flight\Scripts\python.exe -B -X utf8 .phase2-local/m20/audit-five-taxi.py
$env:PYTHONPATH = (Resolve-Path 'tests/travel_agent').Path
foreach ($m in @('m20','m19b','m19c','m06','m04')) {
    .\.venv-flight\Scripts\python.exe -B -m unittest discover -s "tests/travel_agent/$m" -q
    if ($LASTEXITCODE) { exit $LASTEXITCODE }
}
```

## 五天亲子游的预约、东门返酒店与次日接驳

本轮仅重测 S2-051，保留原问法和相对日期展开规则。小七孔开放和预约分开记录，管理处公布的是常规时间（08:00 开始入园、16:00 停售、16:30 停止入园）。按 12 月 6 日 12:25 到东门估计，建议在微信「云游荔波」看 11:30–13:30 这一档，给两大一小分别核对票种、实名预约。未读到当天临时调整公告或当日预约余票。该项保留待确认，电话 0854-3516116。资料取舍见本地 `.phase2-local/m20/park-source-review.md`。 [管理处营业时段](https://www.gzstv.com/a/61168be2b90741a7ba7912ede40fa6fb) [购票渠道通告原文](https://www.sohu.com/a/1026255980_121106902)

| 日期 | 实查路线 | 参考 |
| --- | --- | --- |
| 12 月 6 日 15:25 左右 | 小七孔东大门停车场出发，步行至大小七孔旅游集散中心，乘荔波 11 路往汽车站，在人民广场下车，步行到维也纳酒店（荔波古镇美食街店） | 高德约 64 分钟，含步行 688 米，参考 6 元/人。实际发车到站查看。若没等到车，从东大门停车场直接打车到酒店，约 26 分钟、整车参考 41 元。 |
| 12 月 7 日 09:15 左右 | 维也纳酒店（荔波古镇美食街店）上车，到瑶山古寨游客中心下车 | 公交建议路线还需走 6.8 公里，亲子草稿用打车。高德约 32 分钟、整车参考 52 元。留出等车时间，10:00 左右游览。 |

先按行程日期和出发时段查高德公交，并核对上车站运营窗口、方向和步行距离。两段用本次 RollingGo 在荔波选出的同一家酒店，地点坐标从高德按名称核对。时间为规划参考，费用均为地图查询，未订车、订房、购票或保存正式行程。日志只保留调用状态、耗时、回包摘要哈希和引用。

独立路线验收 PASS。回放此前真实 Radeon 的景点选择，重新走正式聊天路由及真实 12306、RollingGo、高德，并核对预约时段、同一家酒店和两段上下车点。耗时 22.215 秒，回放本身没有发起模型请求。原始结果 `.phase2-local/m20/five-day-libo-route-replay.json`。离线回归 M20 10/10、M19B 17/17、M19C 5/5、M06 10/10、M04 8/8。M20 整关仍为 BLOCKED。

真实模型前几轮记录仍保留。V4-Flash 标准等待两轮均首包超时（分轮 124.747 秒、124.813 秒），将首包等待延长至 90 秒后仍超时（195.171 秒）。V4.1-Flash max 真实 HTTP 200 的首次运行用时 98.691 秒，模型选齐景点，却把瑶山古寨排在换城当日。该轮 3,734 token（思考 2,235），回传费用 0.00174636 pts，路线验收失败。补上未指定先后时的排程判断，保留模型选出的两个景点，以能使用已验证接驳的顺序安排荔波两天；明确指定顺序时仍保留原安排。

最终五天原题定向 PASS。隔离会话使用 Radeon DeepSeek-V4.1-Flash max，首轮请求等待约 100 秒超时，第二次真实请求收到 HTTP 200，选择小七孔在第 4 天、瑶山古寨在第 5 天。最终答复与结构一致，东门到酒店打车约 25 分钟、整车参考 41 元，酒店到瑶山古寨约 31 分钟、整车参考 52 元。小七孔仍保留目标日开放调整和票量待确认。最终用时 179.079 秒，成功请求 2,654 token（思考 1,820）、回传费用 0.00128828 pts，超时请求未回传用量和费用，第三方实际账单未核对。独立断言退出码 0，正式行程写入 0。原始文件 `.phase2-local/m20/five-day-libo-retry.json`。另用首次 V4.1 回传的反序候选验证排序修正和实时路线，回放通过，单独留档于 `.phase2-local/m20/five-day-libo-order-replay.json`。七天题未跑。

复验命令均从项目根目录执行。备用模型和 100 秒首包等待仅在隔离复验脚本内配置。

```powershell
$env:TRAVEL_RADEON_REASONING_EFFORT = 'max'
$env:TRAVEL_M19_QUOTES = '1'
$env:M20_AUDIT_RADEON_MODEL = 'DeepSeek-V4.1-Flash'
$env:M20_AUDIT_RADEON_WAIT = '100'
$env:TRAVEL_12306_MCP_ENTRY = Join-Path $env:TEMP 'ict-mcp-probe-b690650443bf4d6395e11204935de4e6/node_modules/12306-mcp/build/index.js'
.\.venv-flight\Scripts\python.exe -B -X utf8 .phase2-local/radeon-wlan-m19a/wlan-relay.py 192.168.148.222 143.64.80.214 .phase2-local/m20/serve-libo-timing-retry.py --port 8793 --data-dir .phase2-local/m20/libo-retry-db
# 在另一个终端
.\.venv-flight\Scripts\python.exe -B -X utf8 .phase2-local/m20/verify-five-libo-retry.py
.\.venv-flight\Scripts\python.exe -B -X utf8 .phase2-local/m20/audit-five-libo-complete.py .phase2-local/m20/five-day-libo-retry.json
# 单独的路线验收，复用历史景点候选，实查交通酒店
.\.venv-flight\Scripts\python.exe -B -X utf8 .phase2-local/m20/audit-five-libo-complete.py .phase2-local/m20/five-day-libo-route-replay.json --route-only
```
