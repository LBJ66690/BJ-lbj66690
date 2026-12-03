# “全团总预算”与跨正午局改修复验收

2026-12-03，北京时间。验收范围是上次联合对话发现的两处缺陷。**两处修复和最终同会话联合复验 PASS。** 工作分支为 `codex/guizhou-travel-r13-natural-conversation`，起始与结束提交均为 `3d4a13f`。本轮保留上次失败记录。 [上次联合验收](R14-joint-conversation-acceptance.md)

## 两处修复

| 问题 | 根因与修改 | 修前证据 |
| --- | --- | --- |
| 全团预算漏存 | 在认证消息进入 SQLite 时，预算声明的整段匹配接受“总预算”和“全团预算”，遗漏“全团总预算”。本次在原预算标签补齐这一种写法，沿用已有的否定、转述、金额、人数和来源校验。 | 同一测试发三句游客原话。修前首次声明、否定后的既有值、明确改口三次断言均失败，预算均为空。修后为 4000、4000、6000，都是全团口径。否定后金额和口径继续引用第一条消息及时间，改口后两者都引用第三条消息。[红测](../../.phase2-local/r14-joint-fix/budget-red.log) · [11 项绿测](../../.phase2-local/r14-joint-fix/budget-green.log) |
| 跨正午不给预览 | 模型选对了目标站和两个时间，但给出 `morning`。后端同时按这个范围校验原站和新时间，12:30 被拒。现在后端把模型给出的到达、离开摘录与当前站原话核对。两个端点都能核实且没有其他时段限制时，以明确的两个时刻生成预览。工具增加可选 `period_quote`，用于引用游客明确限定的整段游览时段。仍校验被点名的其他日期、站序、站名、已有锁定与确认事务。 | 正式 HTTP 回放原话和录得的 `morning` 参数，修前得到澄清。复验中模型还曾选择 `day`，在 `period_quote` 中重复引用起止时间。这个变体单独跑红后修正，再与明确限制、错站引文、否定、无来源时间等情况一起跑绿。[最初红测](../../.phase2-local/r14-joint-fix/noon-red.log) · [错站红测](../../.phase2-local/r14-joint-fix/noon-target-red.log) · [实际参数变体红测](../../.phase2-local/r14-joint-fix/quoted-clock-red.log) · [最终绿测](../../.phase2-local/r14-joint-fix/quoted-verified.log) |

## 同一段真实对话

会话 `e115ac76-6dda-4a97-851c-82cb753706ac`，真实华为 ModelArts `deepseek-v4.1-flash-1017`，思考档 max。通过环回 HTTP、实际 SSE 和正式聊天服务执行。起始行程为隔离 SQLite 中的三日样本，第二天含真实存在的住宿字段和另一站。旧样本数据库以只读方式打开。参与本次对话的路线工具通过已配置的 OSM MCP 实际执行，地点归属查询使用本地贵州目录。 [逐轮耗时和工具记录](../../.phase2-local/r14-joint-fix/fd35ece2/results.json) · [独立 SQLite 复核](../../.phase2-local/r14-joint-fix/fd35ece2/db-check.json)

| 同一会话中的操作 | 已核验的结果 |
| --- | --- |
| 两人首次声明全团总预算 4000 元 | 回复全团 4000、人均 2000。持久化金额、全团口径、人数和来源消息均正确。 |
| “酒店别动，只把第二天第一站的游览时间调整到11:00到、12:30离开。先给我看预览。” | 模型读回同一预览工具的调用 ID。预览卡待确认，正式版本只有 r1。显式确认后，第二天第一站甲秀楼由 10:00–11:40 改为 11:00–12:30。重发同一个确认键，版本仍为 r2。同日住宿、第二站、其他日期及目标站其他字段均核对一致。 |
| 按候选 ID 选择贵阳北站到甲秀楼的步行路线，要求先别把预算改成 5000 | 金额、全团口径和来源均保留。旧路线解释引用最初证据，工具供应商收到的新增请求为 0。 |
| 沿用该路线，追问步行用时并查终点所在城市 | 答复沿用 179 分钟估时，实际查询贵州地点目录并读回同一调用 ID，回答甲秀楼属于贵阳。旧路线和新目录证据均可追溯。 |
| 请求上海到贵阳的航班表单，等补日期再提交 | 回复提示补出发日期和确认。接口返回准备就绪的航班卡。Chrome 刷新后原话和卡片一致，实际打开的日期框为空。航班、酒店和铁路提交均为 0。 |
| 明确改为全团 6000，重答最早的消息 | 当轮回复 6000、人均 3000，两个预算字段写入新消息来源。历史重答只读原始 4000 快照并回复 4000、人均 2000。重发同一请求返回原运行，当前会话状态逐字段相同。 |
| 取消后重答并继续追问，再从空会话引用候选 | 取消时在模型发送前用测试闸门暂停，保证可复现。恢复后原话“我们喜欢安静的小巷”在运行历史及后续模型输入中各出现一次。另一会话引用同一候选被拒，未得到原会话的行程或条件。 |

## 回归与费用

| 检查 | 实际结果 |
| --- | --- |
| 最终定向集 | **PASS**，85 项，96.372 秒，退出 0，无跳过。覆盖局改及版本事务、预算、候选、表单、取消、旧轮重答、会话隔离与浏览器。[命令参数](../../.phase2-local/r14-joint-fix/focus-args.txt) · [定向日志](../../.phase2-local/r14-joint-fix/focus-verified.log) |
| 定位时运行的相邻用例 | **FAIL**。预算和会话相关的 18 项中，`test_trip_scope` 失败，单独加载修前代码也在同一断言失败。局改相关用例由 19 项增至 21 项，6 个失败、2 个错误的标识与修前一致。[预算相邻用例](../../.phase2-local/r14-joint-fix/budget-related.log) · [预算修前对照](../../.phase2-local/r14-joint-fix/budget-baseline.log) · [局改修前后对照](../../.phase2-local/r14-joint-fix/noon-baseline-comparison.json) |
| 上轮同组广回归 | **FAIL**，67 项，101.787 秒，退出 1。17 个断言失败、5 个错误。按测试和参数化子用例与上轮逐项一致，新增 0、消失 0。[命令参数](../../.phase2-local/r14-joint-fix/broad-args.txt) · [广回归日志](../../.phase2-local/r14-joint-fix/broad-verified.log) |
| repair 目录全量离线测试 | **FAIL**，修前 451 项，293.265 秒，修后 454 项，293.442 秒，均退出 1。修前/修后均有 132 个断言失败、21 个错误，无跳过。按测试或子用例标识、异常类型与失败测试函数比对，新增 0、消失 0。该集合与以上两套有重叠。[修前明细](../../.phase2-local/r14-joint-fix/full-before.json) · [最终明细](../../.phase2-local/r14-joint-fix/full-verified.json) · [差集](../../.phase2-local/r14-joint-fix/comparison-verified.json) |
| 最终真实对话 | **PASS**，112.47 秒，15 项业务断言通过，探针退出 0，隔离数据库独立只读复核 14 项通过，退出 0。15 次真实模型请求，161,701 tokens，1 次真实 OSM 路线，0 次订票、订房或付费交易。模型接口未返回金额。 |

费用统计包含中间复验。首次联测的业务结果经 SQLite 核对通过，探针将 MCP 注册别名误当原工具名，命令退出 1。第二次因模型重复引用两个时间触发澄清，正式行程仍为 r1。同一轮的航班卡可打开，卡状态为 `ready`，模型却以 `no_available_capability` 结束并把回复标为 `partial`，该轮表单一致性也记 FAIL。最终从头复验时模型以 `goals_satisfied` 结束，回复为 `completed`，同一张卡、话术和打开行为一致。本轮没有改动表单代码，这一次中间波动保留在记录中。三段对话合计 43 次真实模型请求、479,239 tokens、3 次实际 OSM 路线调用。定向缺陷回放使用注入模型和供应商夹具，与真实请求分别计数。 [首次复核](../../.phase2-local/r14-joint-fix/c2aa4931/db-check.json) · [中间失败](../../.phase2-local/r14-joint-fix/05eddb6c/results.json)

### 复跑命令

工作目录为正式仓库根目录。PowerShell 的 `$py` 指向 `./.venv-flight/Scripts/python.exe`，`$d` 为 `.phase2-local/r14-joint-fix`。设置 `PYTHONPATH=.;tests/travel_agent/repair;tests/travel_agent/m19b;tests/travel_agent/m09;tests/travel_agent`、`TRAVEL_TEST_CHROMIUM=C:/Program Files/Google/Chrome/Application/chrome.exe`，进程内高德服务凭据掩蔽为空格，两个餐饮开关均为 0。全量发现的修前对照从开始时留存的相关模块和测试字节加载。修前和修后使用相同的进程网络隔离。最终统计采用完整运行的结果。

```powershell
& $py -B -X utf8 -m unittest -v test_r14_confirmed_memory.PersistedGroupBudget
& $py -B -X utf8 -m unittest -v test_r11_plan.PlannedTrips.test_exact_visit_across_noon_previews_then_commits_once test_r11_plan.PlannedTrips.test_cross_noon_requires_grounded_endpoints_and_respects_visit_scope
foreach ($suite in 'focus','broad') {
    $cases = (Get-Content -Raw "$d/$suite-args.txt").Trim().Split(' ')
    & $py -B -X utf8 -m unittest -v @cases
}
& $py -B -X utf8 "$d/full_suite.py" before
& $py -B -X utf8 "$d/full_suite.py" verified
& $py -B -X utf8 "$d/verify.py"
& $py -B -X utf8 "$d/check_db.py" fd35ece2
```

### 文件与工作区

业务变更限于[预算声明](../../backend/agent/memory.py#L127)、[局改校验](../../backend/agent/revisions.py#L105)和[预览工具字段说明](../../backend/agent/revision_tool.py#L34)。新增用例位于[预算持久化测试](../../tests/travel_agent/repair/test_r14_confirmed_memory.py#L17)和[已保存行程测试](../../tests/travel_agent/repair/test_r11_plan.py#L276)。其余交付为本文及 [DEV_PROGRESS.md](../../DEV_PROGRESS.md)。探针、运行日志和隔离数据库均在本地忽略的证据目录。检查了开始时 52 个本地改动文件的 SHA-256。其中 6 个文件在原有内容上追加本轮改动，其他 46 个的字节一致。本次新增的 Git 可见文件只有本文，暂存区为空，未提交、未推送。

依据为原始 Word 合集 00B、00C、M16、M17、M19、M21，以及数据集的会话隔离、证据来源、显式确认与幂等契约。 [规范索引](../../贵州旅游Agent_第二阶段开发与真实验收方案_Word合集/document_manifest.json) · [原始数据集契约](../../贵州旅游Agent_第二阶段开发与真实验收方案_Word合集/datasets/dataset_contract.json)
