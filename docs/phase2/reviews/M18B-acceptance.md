# M18B 验收 · 公告原文与适用性

2026-11-29，北京时间。基线 `571b8a9`。按 [M18B 需求对照](../tasks/M18B.md) 验收，保留 M18A 的目录、团队语料和向量检索。真实 HTTP 测试均使用正式后端、真实 Radeon 及独立 SQLite 数据库。

## 交付

- `backend/agent/notice_verification.py` 接入现有单 Agent。默认由已注册 `search_travel_sources` 执行 Exa→AnySearch，搜索结果只作线索。用户给出 URL 时优先核对该 URL。明确选择 Parallel 时走独立 MCP；其摘录能作为线索，不能替代默认 reader 读到的完整页面。
- `travel_evidence_reader.py` 对目录中已核实的来源域执行 TLS 校验和公开 IP 固定，不自动扩域；重定向重新核验。测试机系统 DNS 对这些域名返回了虚拟占位地址；结构化 reader 仅在这一情形使用公有 DNS 查真实对外地址并继续校验。未使用失效页面、登录提示、图片或搜索摘要确认规则。
- `travel_evidence_structure.py` 和 Claim/Evidence schema 保留标题、段落、列表、行及单元格，区分公告发布时间、业务生效日期、对象、入口方向。保留独立来源组、引文哈希、原始采集时间和适用性；多个不同合格值保留冲突。正式聊天从实际证据生成最后展示的引文，以免模型漏链或增加未经核实的内容。

## 真实 Radeon 聊天

最终复测分两批 3/3 与 4/4，退出码均为 0。每题要求 Radeon 选择实际注册工具、同一工具调用 ID 被读回，且模型引用该次工具证据 ID。展示引用由服务端据真实证据生成；最终 7 题中 Radeon 的原始回复有 1 题自行附上正确 URL，其他题由服务端补全或在缺证据时保持无引用。

| 问题 | 独立观察与结果 | 状态 |
| --- | --- | --- |
| 梵净山 2026-09-27 西线 | 原文包含 9 月 25 日至 10 月 7 日的适用范围及西线 06:30–13:00。显示西线原文和链接。 | PASS |
| 同一公告能否用于 2026-11-29 | 已实读，但日期超出公告；引用历史段落并给出待核实。 | PASS |
| 东线步道施工能否证明 2026-07-22 西线入园时间 | 已实读；对象和方向不合格，保留待核实。 | PASS |
| 梵净山东线观光车，2025-01-02 | 源于 HTML 表格的“执行时间”行和“东线（黑湾河-鱼坳）”行，单程 24 元/人次。票价适用日期未从发布日期推断。 | PASS |
| 自然问法搜索购票须知、核对 2026-11-29 | Exa 首先找到官方须知，HTTP reader 实读预约条款，但没有支持目标日的适用期。引用条款并标待核实。 | PASS |
| 官网不存在的公告页 | 实际读取失败，无原文证据，无确定结论。 | PASS |
| 显式 Parallel 读同一购票须知 | MCP 返回网页摘录并回读给模型，来源类型为 `provider_excerpt`，保留待核实。 | PASS |

[日期和西线原公告](https://fanjingshan.gz.cn/?p=11957) · [东线步道公告](https://fanjingshan.gz.cn/?p=11592) · [票价表格](https://fanjingshan.gz.cn/?p=10114) · [购票须知](https://fanjingshan.gz.cn/?page_id=1188)

最终聊天证据为 [补测 3 题](../evidence/M18B/live-f6ec776da347.jsonl) 和 [重跑其余 4 题](../evidence/M18B/live-79722ba7f6e1.jsonl)。这 7 题累计 18 个 Radeon 请求，均为 HTTP 200，传输重试 0 次，返回合计 63,864 token；供应商报告费用数值合计 0.00379401，币种和账单未核实。累计耗时约 114 秒，最长约 27 秒。早期运行保留在证据目录，未计入这两个复测分母。

## 补测、首轮失误与限制

- 最后收紧 Parallel 明示授权检查后，[真实单题回归](../evidence/M18B/live-e11dd2b517e5.jsonl) 通过，3 次 Radeon 请求，10,814 token，耗时 12.8 秒。显式拒绝使用 Parallel 的规则另有确定性断言。

- [不经 Radeon 的真实来源与提供方实测](../evidence/M18B/providers.json) 4/4。除搜索与显式 Parallel，另测了把梵净山公告用于小七孔会被拦截，以及同一日期两份源公告西线开始时间不一致，保留两个来源且不确认。冲突判定两条[公告一](https://fanjingshan.gz.cn/?p=11554)和[公告二](https://fanjingshan.gz.cn/?p=11926)都在本机现场读取。
- 早期批次均退出 1。首次约束模型输出 JSON 后未选择工具，另有 Radeon 首字节超时。修复后 Radeon 能选工具，但将“梵净山观光车票价”等完整标题作为地点，导致目录拒绝。已允许从模型参数中提取用户实际点名的目录实体，同时仍从用户文本校验日期与方向。首测和中间证据保存在同一目录。
- 实际网页通过的是 HTML 表格。PDF 和图片 OCR 本轮未接通。真实失败样本是官网 404；登录和非文本响应由 reader 拒绝分支覆盖，本轮只做代码审计，未执行真实登录页和图片 URL。AnySearch 回退由原有固定数据用例复查，本轮真实默认搜索命中 Exa，未触发回退。
- 本地断言 7/7，M05 回归 13/13，M06 回归 10/10，M16 控制 8/8，M18A 目录与语料检查通过，上游原始混合检索 120/120。行程、版本表写入为零。M18C 的 20 条来源金标未开工。

## 实际复验命令

在项目根目录运行。使用用户现有 Radeon 与已配置 MCP，不变更实际行程数据库。

```powershell
$env:PYTHONPATH = (Get-Location).Path
.\.venv-flight\Scripts\python.exe -X utf8 docs/phase2/evidence/M18B/verify-scope.py
.\.venv-flight\Scripts\python.exe -X utf8 docs/phase2/evidence/M18B/verify-providers.py
.\.venv-flight\Scripts\python.exe -X utf8 docs/phase2/evidence/M18B/verify-live.py table discover wrong_scope
.\.venv-flight\Scripts\python.exe -X utf8 docs/phase2/evidence/M18B/verify-live.py covered_west after_period unreadable parallel
.\.venv-flight\Scripts\python.exe -X utf8 docs/phase2/evidence/M18/verify-catalog.py
.\.venv-flight\Scripts\python.exe -X utf8 docs/phase2/evidence/M16/verify-controls.py
```

手动验证可在正常本地聊天中粘贴第一条或第二条问法并附同一个官网链接，然后核对出处。回滚本关本地提交后重启即可，无数据库迁移。
