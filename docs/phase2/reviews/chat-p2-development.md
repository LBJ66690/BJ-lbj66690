# Travel-agent 第二批修复与回归

2026-11-30，北京时间。基于当前工作树完成，HEAD 为 c284f68。测试使用临时 SQLite 和正式消息接口。正式网页回归在仅本机可访问的服务上执行。第一批 P1 和工作树已有改动保留。

## 修改文件

| 范围 | 文件 |
| --- | --- |
| 从消息到工具 | [聊天服务](../../../backend/agent_service.py)、[结构化条件](../../../backend/agent/chat_conditions.py)、[路线解析](../../../backend/agent/journey.py)、[会话字段](../../../backend/agent/memory.py)、[模型工具编排与答复](../../../backend/agent/runtime.py)、[交通适配](../../../backend/agent/transport.py)、[报价适配](../../../backend/agent/quotes.py)、[交通与候选点目录](../../../data/travel_catalog_m18.json)、[候选工具](../../../travel_candidates.py) |
| 候选与数据库 | [待选流程](../../../backend/agent/chat_choices.py)、[消息落库](../../../backend/agent_storage.py)、[迁移](../../../backend/repository.py)、[供应商选点上下文](../../../travel_candidate_context.py) |
| 规划与草稿 | [规划器](../../../backend/agent/planning.py)、[行程供应商参数](../../../backend/agent/planning_logistics.py)、[行程字段](../../../travel_state.py)、[草稿与保存](../../../travel_state_app.py)、[行程结果契约](../../../contracts/travel_agent/v1/reply.schema.json) |
| 正式页面 | [表单](../../../frontend/chat/index.html)、[消息、表单版本与候选展示](../../../frontend/chat/chat.js)、[样式](../../../frontend/chat/chat.css)、[行程结果卡片](../../../frontend/travel_result.js) |
| 回归 | [正式消息接口回归](../../../tests/travel_agent/m20/test_chat_p2.py)、[正式页面替身回归](../../../tests/travel_agent/m20/chat_p2_page.py) |

贵阳东站新增 WGS84 车站参考坐标，页面标明地图站点依据。青岩古镇北门与北门停车场分别处理，打车使用停车场时在候选前说明。目录中缺少小七孔东门坐标时保留入口名并追问具体点位。[贵阳东站地图数据](https://mapcarta.com/N3059393382) · [青岩北入口停车场规划](https://www.guizhou.gov.cn/ztzl/gzsswgh/szsswgh/gys/202209/P020250515376387075756.pdf)

## 改动前后的开发回归

| 复现 | 修改前观测 | 修改后实际入参或行为 |
| --- | --- | --- |
| 正向、倒装、反向步行 | 无有效地图请求 | OSM profile=foot。正向与倒装均为 26.6225,106.6725 → 26.5747214,106.7161334。反向交换前后坐标 |
| 补、改起点 | 缺起点轮未进入可续接的起点追问 | 首轮只问起点。补北站沿用正向请求，改东站只把首坐标换为 26.66763,106.74073 |
| 小七孔东门 | 无入口坐标时缺少针对东门的页面说明 | 明确标明东门坐标待核实，无地图供应商请求 |
| 明日高铁二等座 | 初轮立即按旧口径查，确认成人后没有有效供应商续接 | 首轮只问成人构成。答“都是成人”后查 stationNames=上海虹桥\|贵阳北，再查 AOH→KQW、2026-12-01。替身价 49.5 元/成人、99 元/两成人。空车次时终态 partial 并标缺 |
| 家庭酒店 | 供应商详情参数缺儿童和年龄，后续改口未接回入住任务 | RollingGo 详情首轮 adultCount=2、childCount=1、childAgeDetails=[8]、roomCount=1，次轮 adultCount=3、roomCount=1。两轮 checkInDate=2026-12-01，checkOutDate=2026-12-02 |
| 航班和门票 | 定版补充覆盖 | 飞行供应商替身收到 PVG→KWE、2026-12-01、adults=2，回包保持单人裸票口径。酒店会话续问门票，黄果树成人票、儿童票和观光车数量分别为 2、1、3 |
| 纯表单与改天数 | 状态已写入预算等条件，TripPlanner.draft 实际收到 form=null，未生成目标草稿 | 规划器、草稿和 Chrome 卡片一致。贵阳，2026-12-01，2→3 天，2 成人，group、240000 分。过期版本试图写入 1 元时草稿仍为 240000 分。未知总花费仍为 null |
| 同轮覆盖、总人数与返程 | 定版补充覆盖 | 有效表单从 2 天被同轮文字改为 3 天。总人数 2 保留构成未知，不调用需入住构成的酒店详情。草稿保存返程约束并使用 2026-12-03 18:00 北京时间作为到站约束 |
| 打车候选与刷新 | 供应商返回选点后，消息终态仍为 completed，未出现持久化待选任务 | 四种序号写法都消费页面第二项稳定 ID。供应商替身收到贵阳北站西广场 → 青岩古镇北门停车场。相同请求 ID 返回原 run，不重复报价。过期、越界、跨会话及已消费选择均无报价。重新构造候选存储后仍可在有效期内继续 |
| 成人数、同名地点、新会话的序号 | 数字未按任务分流。地点用例的初版工具别名与正式工具不一致 | 成人回复更新为 2，续查同一酒店。地点回复选中页面第二实体。新会话仅澄清指代，三者均无打车调用 |

基线命令退出 1，12 个顶层用例、14 个失败（含打车序号子例）。基线文件保留当时运行结果。后续校正了酒店详情的真实字段路径和地点工具别名，酒店修改前的结论取原始供应商参数。定版 M20 命令退出 0，33 项全过，含原 15 项。相关 M03、M07、M08、M09、M11、M19、M19B、M19C、M22 共 90 项全过。机酒工具同轮可用、12306 票价路由、补日期后续问人数、四成人行程文案和无天气证据终态均已复验。

第一次中间调试未屏蔽规划器直连的餐饮接口，记录到 2 次真实高德地点回包，账单未核对。定版开发回归及替身 Chrome 测试均替换了模型与供应商并屏蔽直连配置。单独在临时数据库验证 v3→v4，保留既有会话和消息，新增选点数据表。未修改已有用户数据库。

### 复现命令

~~~powershell
$env:TRAVEL_P2_EVIDENCE = 'docs/phase2/evidence/chat-p2-after.jsonl'
.venv-flight/Scripts/python.exe -X utf8 -m unittest discover -s tests/travel_agent/m20 -v
.venv/Scripts/python.exe -X utf8 tests/travel_agent/m20/chat_p2_page.py --chrome 'C:/Program Files/Google/Chrome/Application/chrome.exe' --evidence docs/phase2/evidence/chat-p2-page.json

$env:PYTHONPATH = 'tests/travel_agent'
foreach ($suite in @('m03','m07','m08','m09','m11','m19','m19b','m19c','m22')) {
  .venv-flight/Scripts/python.exe -X utf8 -m unittest discover -s "tests/travel_agent/$suite" -q
}
~~~

替身证据的 inputs 逐轮记录规划器实参、模型可见工具和实际供应商调用实参。state 和 run 分别记录已落库的会话与终态。独立 Chrome 资料含真实模型和供应商实参、回包和页面结果。

- [改前测试输出](../evidence/chat-p2-before.log) · [改前逐轮参数](../evidence/chat-p2-before.jsonl)
- [改后测试输出](../evidence/chat-p2-after.log) · [改后逐轮参数](../evidence/chat-p2-after.jsonl) · [相关模块回归](../evidence/chat-p2-related.log)
- [替身 Chrome 页面结果](../evidence/chat-p2-page.json)
- [独立真实网页定版报告](../evidence/chat-p2-live.final.report.md) · [Chrome 验收数据](../evidence/chat-p2-live.final.browser.json) · [真实模型与供应商逐轮调用](../evidence/chat-p2-live.final.calls.jsonl)
- [独立真实网页首跑](../evidence/chat-p2-live.report.md)

## 验证边界

冻结代码后，独立 Agent 从正式 Chrome 页面发送 19 轮消息，17 项检查全部通过。真实供应商验收覆盖用户给出的路线、铁路、酒店、行程表单、打车及序号组。航班的人数和裸票范围、门票跨任务人数、过期及越界候选、空列车回包和表单返程约束，本次使用替身或本地票价规则验证。真实账单、正式用户数据迁移及正式保存行程不在本次验证范围。未提交、推送或部署。
