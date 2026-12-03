# 第二阶段开发进度

后续由 Codex 按原始门槛独立验收，无需用户逐关确认。

2026-12-03 R14-06/R14-07 撤回路线场景 **PASS**，仅记录验收。基线 `bc583a9cf8c7aee4c1ed3e8dbf46f78ea93bdcd3`，依据 v3 第 12 节、00B、00F 和前述地点点选续办、R14-07 记录。正式 Chrome、隔离运行库、真实 ModelArts `deepseek-v4.1-flash-1017`、max。

首轮 `r_61194ffd4e944043ae2ac74be05e5ab7` 用时 36.86 秒，页面有南北入口按钮，路线调用 0，天气证据 `r_61194ffd4e944043ae2ac74be05e5ab7-e1`，12 月 4 日贵阳市区 13.5–23.7 ℃、降雨概率 25%。第二轮 `r_8e16e326c67149feb4a6220bc5283ca6` 用时 8.59 秒。模型收到撤回原话、首轮天气答复及旧目标状态后直接回答，天气、地点、路线及其他工具调用均为 0。日期、温度、降雨概率与首轮回执一致。模型通过历史答复沿用天气，第二轮结构化 evidence_ids 为空。页面状态已完成，后端未追加继续执行指令，刷新后回复一致。旧候选和旧任务快照仍保留，第二轮未再次要求选点，未测试之后点击旧卡。

有效两轮共 48.05 秒，真实模型成功响应 4 次、本地成功动作 2 次（任务登记、地点目录各 1 次）、外部业务 1 次（Open-Meteo）、注入 0 次。先前两轮有按钮但探针误用 Markdown 原文逐字比对而提前退出，另一次未交付候选，三次均未发送撤回消息、退出 1，不计作撤回成败。全批真实模型成功响应 14 次，本地成功动作 7 次（任务登记 3、地点目录 4），外部业务调用 4 次（全为 Open-Meteo），账单金额未返回。业务代码无改动，定向回归与全量 **NOT_RUN**。

有效浏览器及只读复核命令均退出 0。两轮页面、精简模型输入／输出和回执在 `.phase2-local/r14-06-route-withdrawal-complete/`。

```powershell
$caseDir = '.phase2-local/r14-06-route-withdrawal-complete'
$env:TRAVEL_DEMO_DEFAULTS = '1'
$env:TRAVEL_M07_WEATHER_ENTRY = (Get-Content -Encoding utf8 .mcp.json -Raw | ConvertFrom-Json).mcpServers.'open-meteo'.args[0]
.\.venv-flight\Scripts\python.exe -B -X utf8 "$caseDir\accept.py"
.\.venv-flight\Scripts\python.exe -B -X utf8 "$caseDir\verify-capture.py"
```

2026-12-03 R14-07 连续游记追问收口 **PASS**。基线 `38899af757812f21dc3de5347567e5d8f8ff9769`。上一版只从最近答复所在 run 的工具记录里找游记，因此无工具的第二轮虽保留原证据 ID，第三轮却拿不到摘录。`backend/agent_storage.py` 改为按上一轮实际引用的证据 ID 回查同一用户、同一会话可见历史中的成功检索，核对原始答复和上一轮均已展示原帖，沿用原摘录与 ID。仅扩展 `tests/travel_agent/repair/test_r13_routing.py` 中已有用例，回复校验沿用现有实现。

对照 v3 第 12 节、Word 合集 00B 与 00F、S2-025 和下方 R14-07 实跑。只读打开原 `r14-07-experience-final/travel.sqlite3`，基线第二、三轮输入游记数为 1、0，修后为 1、1，原库 SHA-256 核对一致。扩展的 `TaskRouting.test_followup_can_cite_the_last_delivered_note_without_retrieval` 先在第三轮 **FAIL**，退出 1，2.898 秒。按本页原 R14-07 PowerShell 命令复跑，仍计 25 项 **PASS**，退出 0，16.478 秒。扩展断言覆盖两次零重查和同一证据、同批未展示的原帖、只展示链接却未引用证据，以及不同会话隔离。全量 **NOT_RUN**。

正式 Chrome 同一会话三轮 **PASS**，真实 ModelArts `deepseek-v4.1-flash-1017`、max。运行号依次为 `r_7197e67510024dcdb6dd16f223872085`、`r_dd7843a8d00f4f049cc192563365cec4`、`r_e4378a0c739949b9b89af3935fccd935`，分别用时 21.91、10.05、9.56 秒，含页面操作和刷新共 44.16 秒。首轮本地知识库读取 1 次并回读，两个追问工具调用均为 0。实际模型入参中的原帖、原摘录和证据 ID 逐项匹配首轮回执，终稿保留同一证据 ID，紫葡萄口味暂时染色的描述与摘录一致，原帖 URL 显示在页面上，刷新后回复一致。真实模型成功响应 4 次、外部供应商业务调用 0 次、真实验收注入响应 0 次。定向测试的脚本化模型单独计入测试，账单金额未返回。

浏览器与复核命令均退出 0。证据、模型入参摘录和截图位于本地 `.phase2-local/r14-07-traveler-note-continuity/`。

```powershell
$caseDir = '.phase2-local/r14-07-traveler-note-continuity'
$env:TRAVEL_DEMO_DEFAULTS = '1'
$env:TRAVEL_M07_WEATHER_ENTRY = (Get-Content -Encoding utf8 .mcp.json -Raw | ConvertFrom-Json).mcpServers.'open-meteo'.args[0]
.\.venv-flight\Scripts\python.exe -B -X utf8 "$caseDir\accept.py"
.\.venv-flight\Scripts\python.exe -B -X utf8 "$caseDir\verify-capture.py"
```

2026-12-03 R14-07 实际体验打磨 **PASS**。先用正式 Chrome 连续跑三段、四轮，再只修实测问题。新增地点目录对“景区全名＋已登记出入口名”的一致解析，以及未命中后继续细化的机会。路线仍需等已登记的地点依赖满足。游记追问可引用上一轮已展示且可核实的原帖，无需重新检索。路线和天气正文中的句内明细进入同轮格式修复，减少数字和标点重复。

<details>
<summary>R14-07 定向验收与真实 Chrome 证据</summary>

依据 v3 第 12 节的 R14-07、Word 合集 00B 和 00F、场景原集 S2-017 及 S2-025，并接续上页 R14-06 的路线和点选证据。Chrome 使用本仓库正式聊天页面和隔离运行库、真实 ModelArts deepseek-v4.1-flash-1017、max。

- 步行与天气。基线同问句 180.89 秒超时并触发五次高德地点查询，路线为 0。终验 `r_52a9d594731141fdacab966ddbbb4920` 用时 35.47 秒，OSM 返回 13,337 米、10,693 秒，Open-Meteo 返回 12 月 4 日贵阳 13.5–23.7 ℃、降雨概率 25%。页面展示路网估算口径与天气限制，明细无句内拼接或数字重复。
- 游览经验和追问。首轮 `r_089767fff07d4156825e6b9fccfa1d72` 为 **PARTIAL**，真实游记只支持甲秀楼至护国路的逛吃路线，页面明示没有景区内部走法。第二轮 `r_654e8518891841679c307be65c2d83d6` 用时 16.80 秒，保留甲秀楼一段，原帖和回执均沿用，工具调用从基线 1 次降到 0 次。
- 航班表单 `r_9adc10c80ef5417e8673ddebde4e5e5b`。预填上海至贵阳，提示确认日期等条件后再提交，实际航班供应商调用 0 次。刷新后页面回复一致。等待提示使用游客可读的查询状态。

终验三段用时 137.69 秒，浏览器与已采集证据的复核命令均退出 0。终验共 9 次真实模型成功响应和 2 次已发出的外部业务调用。包括基线和中间复验共 35 次成功模型响应、10 次外部业务调用，账单金额未返回。中间复验路线已成功，但页面仍有句内明细重复，终验再次用同一句话确认消除。相邻标点边界在定向测试中额外验证。

25 项定向测试 **PASS**，退出 0，耗时 14.549 秒。新用例先复现地点工具无法细化、旧游记引用丢失和句内明细重复。全量 **NOT_RUN**。

```powershell
$env:PYTHONPATH=(Resolve-Path 'tests/travel_agent/repair').Path
.\.venv-flight\Scripts\python.exe -B -X utf8 -m unittest `
  tests.travel_agent.repair.test_r14_multistep `
  tests.travel_agent.repair.test_r14_choice_action `
  tests.travel_agent.repair.test_r14_weather_knowledge `
  tests.travel_agent.repair.test_r13_routing.TaskRouting.test_named_entrance_can_be_refined_after_a_catalog_miss `
  tests.travel_agent.repair.test_r13_routing.TaskRouting.test_followup_can_cite_the_last_delivered_note_without_retrieval `
  tests.travel_agent.repair.test_r13_routing.TaskRouting.test_place_refinement_does_not_reopen_the_earlier_ambiguous_choices `
  tests.travel_agent.repair.test_r13_routing.TaskRouting.test_click_resumes_the_model_plan_and_reuses_the_completed_forecast `
  tests.travel_agent.repair.test_r13_routing.TaskRouting.test_ready_flight_form_keeps_the_agents_partial_for_unverified_bus `
  tests.travel_agent.repair.test_r13_routing.TaskRouting.test_route_and_forecast_do_not_expand_repeated_details_inside_sentences `
  tests.travel_agent.m19.test_m19.Module19.test_06_city_reference_route_uses_catalog_waypoints `
  tests.travel_agent.m19.test_m19.Module19.test_07_jiaxiu_route_is_explicitly_not_exact_user_location `
  tests.travel_agent.repair.test_r13_reply_composer.ComposerAPI.test_two_tools_keep_model_order `
  tests.travel_agent.repair.test_r13_reply_composer.ComposerAPI.test_weather_does_not_repeat_an_inline_evidence_block
```

```powershell
$caseDir = '.phase2-local/r14-07-experience-final'
$env:TRAVEL_DEMO_DEFAULTS = '1'
$env:TRAVEL_M07_WEATHER_ENTRY = (Get-Content -Encoding utf8 .mcp.json -Raw | ConvertFrom-Json).mcpServers.'open-meteo'.args[0]
.\.venv-flight\Scripts\python.exe -B -X utf8 "$caseDir\experience.py"
.\.venv-flight\Scripts\python.exe -B -X utf8 "$caseDir\verify-capture.py"
```

终验截图、完整回执与复核摘要为上述目录的 PNG、`evidence.json` 和 `verified.json`。基线与中间复验分别保存在 `.phase2-local/r14-07-experience-baseline/` 和 `.phase2-local/r14-07-experience-recheck/`。

</details>

2026-12-03 R14-06 第三项，地点候选点选后由主 Agent 续办 **PASS**。通过原有会话、版本、候选及有效期校验后，同一个点选回合交给主 Agent。模型取得用户确认的地点、原委托、登记的任务依赖和有效查询回执，自行决定是否调用工具或追问。已有独立结果直接复用，过期回执和选点变更影响的下游结果不再沿用。任务和证据随原候选回合限定在同一用户及会话。此轮点选回执中的短编号仅用于模型引用，最终回复保存原证据 ID。

<details>
<summary>R14-06 第三项验收记录</summary>

沿用 v3 第 12 节、Word 合集 00B 与 00F、S2-017 及本页 R14-06 第二项。原问题位于消息服务中，地点选项消费后直接返回确认文案，跳过主 Agent。继续沿用同一个运行循环和 TaskState。

正式 Chrome 同一场景最终用时 51.86 秒，退出 0。真实 ModelArts deepseek-v4.1-flash-1017，max。首轮 `r_fed7183ac2314860ab6247a85b92dd86` 查地点目录和 Open-Meteo，显示两个甲秀楼步行口及 12 月 4 日贵阳预报 13.5–23.7 ℃、降雨概率 25%，点选前路线调用 0 次。只点击浮玉桥南端入口，回合 `r_958d6601b8f941c08d7a78b5fc96e805` 由模型调用 OSM，返回贵阳北站到该入口 13,337 米、10,693 秒。点选回合天气和地点目录均未重复查询，正文引用原预报证据。会话只有首次委托和一次点选，刷新后最终回复一致。

最终场景共 4 次真实模型响应、2 次真实供应商业务调用、0 次注入。前两次同场景实跑分别在首轮终稿格式和点选续办证据 ID 校验处退出 1，真实回执均保留。计入复验共 13 次真实模型响应、5 次真实供应商业务调用，账单金额未返回。

定向测试 28 项 **PASS**，退出 0，耗时 16.109 秒。新增回归先复现确认后提前退出、网页限制丢失和点选后短证据 ID 无法解码。还验证了保留独立查询、重开受选点影响的下游目标。早期扩展检查 38 项有 8 个失败、5 个错误。对涉及的 7 个旧用例以内存载入基线 `448a566` 的实现逐项复跑，复现相同的 8 个失败、5 个错误。全量 **NOT_RUN**。

```powershell
.\.venv-flight\Scripts\python.exe -B -X utf8 -m unittest `
  tests.travel_agent.repair.test_r14_choice_action `
  tests.travel_agent.repair.test_r14_multistep `
  tests.travel_agent.repair.test_r08_goal_review `
  tests.travel_agent.repair.test_r02_loop `
  tests.travel_agent.repair.test_r14_weather_knowledge `
  tests.travel_agent.repair.test_r13_routing.TaskRouting.test_click_resumes_the_model_plan_and_reuses_the_completed_forecast `
  tests.travel_agent.repair.test_r13_routing.TaskRouting.test_place_ambiguity_delivers_the_whole_batch_and_the_models_choice `
  tests.travel_agent.repair.test_r13_routing.TaskRouting.test_place_refinement_does_not_reopen_the_earlier_ambiguous_choices `
  tests.travel_agent.repair.test_r13_routing.TaskRouting.test_place_choice_does_not_bypass_unverified_booking_guard `
  tests.travel_agent.repair.test_r13_routing.TaskRouting.test_explicit_place_choice_does_not_require_a_second_model_turn_for_punctuation `
  tests.travel_agent.repair.test_r13_routing.TaskRouting.test_mixed_read_and_form_keep_both_deliverables `
  tests.travel_agent.repair.test_r13_routing.TaskRouting.test_ready_flight_form_keeps_the_agents_partial_for_unverified_bus
```

```powershell
$caseDir = '.phase2-local/r14-06-place-click-resume-20261203-final'
$env:TRAVEL_DEMO_DEFAULTS = '1'
$env:TRAVEL_M07_WEATHER_ENTRY = (Get-Content -Encoding utf8 .mcp.json -Raw | ConvertFrom-Json).mcpServers.'open-meteo'.args[0]
.\.venv-flight\Scripts\python.exe -B -X utf8 "$caseDir\accept.py"
```

最终真实页面证据为上述目录的 `evidence.json` 及两轮截图。基线对照脚本及退出输出在 `.phase2-local/r14-06-place-click-resume-20261203-recheck/`。

</details>

2026-12-03 R14-06 第二项，正式聊天的地点歧义回读与继续决策 **PASS**。主循环执行完整批次并按原调用 ID 回传。模型自行细化地点或提交已经回读的候选 ID，服务端校验并展示。已登记地点的歧义保留为任务事实，同一查询可在依赖和预算限制内细化。混合文案触发事实校验时，保留核实内容和模型选定的有效候选。候选已明确时，缺问号可以直接补齐。26 项定向测试 **PASS**，全量 **NOT_RUN**。

<details>
<summary>R14-06 第二项运行与证据</summary>

来源为 v3 总计划第 12 节、Word 合集 `01_公共规范/00B_单智能体编排与运行时.docx` 和 `00F_真实测试成本与验收总则.docx`、`datasets/scenarios_120.jsonl` 的 S2-017，以及本页第一项的验收证据。

正式 Chrome 运行 67.67 秒，使用真实 ModelArts `deepseek-v4.1-flash-1017`、max。第一轮 `r_339ec934d81941f7847084550e5d0302`，模型读到目录返回的两个入口后交付可点选候选，路线和天气调用均为 0。点选南端 `r_28d3f9e29a404de1be92329ad138a0f9`，回执记录同一候选 ID。续问 `r_1a6786192e354d8d8cc9ef0bfac0542e` 把起点从贵阳东站改为贵阳北站。OSM 返回 13,337 米、10,693 秒。一次天气地点参数校验失败后，模型根据失败回执改用“贵阳”，Open-Meteo 返回 12 月 4 日贵阳市区 13.5–23.7 ℃、降雨概率 25%。页面显示已完成，路线和预报数字匹配回执。正文中备用证据文字重复，最终构建的刷新检查 **NOT_RUN**。

通过案例共 6 次真实模型成功响应、2 次真实供应商业务调用、0 次注入。计入同一场景的中间调试，共 15 次模型成功响应、4 次真实供应商业务调用。中间一次因目录先以景区类别唯一命中而未实际覆盖歧义，一次因缺问号导致格式修复只交付文字澄清，均保留原始证据。最终 Chrome 探针在页面已显示结果后，因硬匹配“天气”而页面使用“预报”退出 1。用同次已保存的 Chrome 正文、截图、回执和事件复核，退出 0。账单金额未返回。

定向命令退出 0，用时 14.377 秒。新回归先复现截断、旧歧义覆盖、候选正文校验和缺问号导致的候选丢失。独立代码复审 **PASS**。

```powershell
.\.venv-flight\Scripts\python.exe -B -X utf8 -m unittest `
  tests.travel_agent.repair.test_r14_multistep `
  tests.travel_agent.repair.test_r08_goal_review `
  tests.travel_agent.repair.test_r02_loop `
  tests.travel_agent.repair.test_r14_weather_knowledge `
  tests.travel_agent.repair.test_r14_choice_action `
  tests.travel_agent.repair.test_r13_routing.TaskRouting.test_place_ambiguity_delivers_the_whole_batch_and_the_models_choice `
  tests.travel_agent.repair.test_r13_routing.TaskRouting.test_place_refinement_does_not_reopen_the_earlier_ambiguous_choices `
  tests.travel_agent.repair.test_r13_routing.TaskRouting.test_place_choice_does_not_bypass_unverified_booking_guard `
  tests.travel_agent.repair.test_r13_routing.TaskRouting.test_explicit_place_choice_does_not_require_a_second_model_turn_for_punctuation `
  tests.travel_agent.repair.test_r13_routing.TaskRouting.test_mixed_read_and_form_keep_both_deliverables `
  tests.travel_agent.repair.test_r13_routing.TaskRouting.test_ready_flight_form_keeps_the_agents_partial_for_unverified_bus
```

真实测试脚本、三轮截图及复核摘要位于本地 `.phase2-local/r14-06-place-readback-20261203-accepted/`。

```powershell
$caseDir = '.phase2-local/r14-06-place-readback-20261203-accepted'
$env:TRAVEL_DEMO_DEFAULTS = '1'
$env:TRAVEL_M07_WEATHER_ENTRY = (Get-Content -Encoding utf8 .mcp.json -Raw | ConvertFrom-Json).mcpServers.'open-meteo'.args[0]
.\.venv-flight\Scripts\python.exe -B -X utf8 "$caseDir\accept.py"
.\.venv-flight\Scripts\python.exe -B -X utf8 "$caseDir\verify-capture.py"
```

地点点选会写入会话，在本次实跑中由下一条游客消息触发主 Agent 续办。静态核查还发现，预算档位在模型登记目标之前选定，恢复整份旧计划时缺少显式重开单个已完成目标的能力。

</details>

2026-12-03 R14-06 第一项，多步骤任务 **PASS**。Chrome 同一段对话中，主 Agent 把请求拆成游记、入口、天气和路线。先读甲秀楼游记，再从地点目录选浮玉桥北端步行口，另查贵阳市区天气。网页首轮交付三项，明确还缺起点，路线调用为 0。补充贵阳北站后，在原会话重答，OSM 返回步行 13,426 米、10,764 秒，网页显示已完成，游记和天气重查均为 0。18 项定向测试 **PASS**，全量 **NOT_RUN**。

<details>
<summary>R14-06 本次运行记录</summary>

v3《贵州旅游智能体_后续开发总计划_Agent快速原型执行版》R14-06 第一项。正式聊天原先无法从空任务状态登记模型拆出的目标。现在沿用主 Agent 和 TaskState，按真实回执放行依赖，续问沿用同会话的结果。中间实跑曾因知识库不认识目录地点 ID 而反复查询、超时，也曾把跳过旧查询计作失败。已补齐地点对应关系，区分旧结果和需要解析的新起点。

网页首轮 `r_9a0f223ed3f445c4b008eacf0092b9d1` 执行 157.42 秒。一次天气地点参数修正后成功，另一次网页原文读取因链接未授权被拦截。续问 `r_96d6594ba9c34de289823befb03855f2` 执行 95.10 秒，回执中起终点、步行模式、距离与时长和页面一致。两轮共收到真实 ModelArts 响应 10 次，含定位问题和重答的全部实跑共 61 次。模型及供应商均未返回账单金额。

Chrome 在独立的本地运行库中执行同一用例。首轮与最终续问的回执和截图保存在下列脚本同目录的 `journey` 中，最终核对退出码为 0。定向测试使用本地数据和注入工具，退出码为 0。

```powershell
$caseDir = "$env:USERPROFILE\.codex\visualizations\2026\12\03\01a239a0-54bb-7cd1-95ee-905a5a47bec0\multi-step-06\catalog-linked"
$env:TRAVEL_DEMO_DEFAULTS = '1'
$env:TRAVEL_M07_WEATHER_ENTRY = (Get-Content -Encoding utf8 .mcp.json -Raw | ConvertFrom-Json).mcpServers.'open-meteo'.args[0]
.\.venv-flight\Scripts\python.exe -B -X utf8 "$caseDir\verify.py"
.\.venv-flight\Scripts\python.exe -B -X utf8 "$caseDir\accept-verify.py"
.\.venv-flight\Scripts\python.exe -B -X utf8 -m unittest tests.travel_agent.repair.test_r14_multistep tests.travel_agent.repair.test_r08_goal_review tests.travel_agent.repair.test_r02_loop tests.travel_agent.repair.test_r14_weather_knowledge tests.travel_agent.repair.test_r13_routing.TaskRouting.test_mixed_read_and_form_keep_both_deliverables tests.travel_agent.repair.test_r13_routing.TaskRouting.test_ready_flight_form_keeps_the_agents_partial_for_unverified_bus
```

</details>

2026-12-03 R14-05E 天气与贵州知识 **PASS**。正式聊天同一条游客消息触发天气、游记检索和公告核验。Chrome 实跑 42.94 秒，退出 0。网页分别给出贵阳市区 12 月 4 日预报（13.5–23.6 ℃，降雨概率 25%）、知识库收录的游客行走顺序，以及黄果树官网当次读取的开园公告（07:30，适用期 2026-11-01 至 2027-02-28）。三项结果均带对应证据。修复组合提问中实时要求挡住游记检索、来源搜索掩盖已读公告的问题；缺项按查询分别说明。运行号 `r_76980f744e55471bbc8a92a2c4a7a344`，真实模型响应 3 次，账单金额未返回。13 项定向测试 **PASS**，全量 **NOT_RUN**。

2026-12-03 R14-05D 费用与本地服务。组合查询和费用口径 **PASS**。Chrome 正式聊天同一会话 5 轮，271.55 秒，退出 0。住宿确认前供应商调用为 0，确认后 RollingGo 返回两家酒店，每晚参考 288、297 元。高德返回餐馆人均参考 13–99 元。黄果树官方票价快照给出成人门票每人 150 元、观光车每人 50 元，两人已知小计 400 元。主 Agent 汇总时未重查，住宿、餐饮和打车仍列为待定。高德打车选点两次返回业务错误，页面如实说明缺价，本次真实整车报价 **BLOCKED**。费用定向用例 14 项 **PASS**，包含整车区间不计入确定总价；全量 **NOT_RUN**。修复了餐费缺项被漏算及重复说明入住人数导致房价丢失。网页汇总运行号 `r_d1098d97826f4807856daac7fab4e136`，模型成功响应 14 次，账单金额未返回。

2026-12-03 R14-05C 城际交通 **PASS**。正式入口的铁路、航班表单从仅保存条件改为确认后执行。Chrome 同一会话实查 12 月 8 日上海到贵阳，取回 8 趟列车和 5 班直飞航班。主 Agent 引用两组原始查询结果，比较 G205 与 HO1209 的时刻、席别和单人基础票价，说明税费及接驳缺项，比较时供应商调用为 0。网页流程 43.44 秒，退出 0。比较运行号 `r_a9f512ea03ca43cb9389ac139140a81a`。

2026-12-03 R14-05B 地图与地点 **PASS**。正式聊天搜贵阳北站，高德返回 10 个地点，主 Agent 回读后交付地图入口。地图复用候选标记，选贵阳北站为起点，点选附近下车位置经逆地理编码保存为终点，刷新后两端一致。Chrome 真实主流程 1 条，45.14 秒，退出 0。运行号 `r_0f72a57c66174fe0b3c6761713a00c75`。

2026-12-03 航班表单最小方案专项 **PASS**。主 Agent 按本轮交付物给出终稿。两句真实对话分别显示已完成和部分完成，明确给出日期确认步骤及机场大巴尚缺的方向，刷新后卡片一致。最终两轮各 19 项检查通过，补日期并确认前航班供应商调用均为 0。88 项定向回归通过，广回归及离线全量均无新增失败。工作保留在本地，等待用户确认。 [验收与中间失败记录](docs/architecture/R14-agent-form-verdict.md)

2026-12-03 用户已确认上一轮两处修复和前三项联合验收。航班表单回复状态专项 **PASS**。原失败轮回放复现了就绪卡与部分完成状态不一致。修后从 Chrome 发送原话，回复、刷新后的卡片、SSE 和 SQLite 均显示本轮交付完成。缺日期时后端返回 422，实际航班供应商查询为 0。89 项定向测试通过。本项等待用户确认。 [航班表单状态验收](docs/architecture/R14-flight-form-completion.md)

2026-12-03 “全团总预算”与跨正午局改修后重验 **PASS**。同一段真实 ModelArts 对话核对全团预算 4000 → 保持 4000 → 6000、11:00 到 12:30 的单站预览、明确确认及幂等、所选路线零重查、跨能力追问、Chrome 航班表单、历史重答与会话隔离。正式版本只有 r1、r2，第二天住宿和其余站点保留。85 项定向回归全部通过。工作保留在本地，等待用户确认。 [修复与联合验收](docs/architecture/R14-joint-budget-noon-repair.md)

2026-12-03 前三项修复联合验收 **FAIL**。真实同会话中，“全团总预算”首次声明和改口均漏存，已对照 HEAD 复现新增回归；11:00 至 12:30 的局改因模型选择上午范围未生成预览。候选旧结果零重查、跨能力追问、表单待确认与历史重答通过。受控同会话验证预览确认到 r2、候选续接及 Chrome 表单刷新成功。82 项定向回归通过，67 项广回归中的 17 个失败和 5 个错误均与上轮一致。本轮停在验收，待用户确认。 [联合验收记录](docs/architecture/R14-joint-conversation-acceptance.md)

2026-12-03 已保存行程局部修改单例 PASS。Chrome 正式聊天发送一次“酒店别动，把第二天下午改轻松一点”。华为 deepseek-v4.1-flash-1017 单次原生调用 choose_revision_candidate（12.407 秒，2093 tokens，费用未返回）。模型选择仅调整第二天下午黔灵山公园，14:00–15:40 → 14:30–15:30。预览时数据库只有 r1；点击一次确认，刷新后为 r2，正式版本共两份。住宿、其余站点和日期核对一致。使用隔离数据库和已有三日行程，运行编号 r_7017761209894697bfacf99c02075fd5。命令 `.venv-flight/Scripts/python.exe -X utf8 .phase2-local/scoped-edit-once.py`，退出码 0，未加测或复验。

2026-12-03 架构审计第二项“统一候选追问与表单交付”专项 PASS。真实 ModelArts 和隔离数据库验证跨能力回读、旧结果零重查及航班表单待确认，正式聊天 Chrome 验证出发日期待填及刷新恢复。广回归仍有 17 个既有失败和 5 个既有错误，新增失败与错误为 0。工作留在本地，等待用户确认。 [验收记录](docs/architecture/R14-selected-candidate-form-delivery.md)

2026-12-03 架构审计第三项“会话状态与候选持久化”专项 PASS。正式本地 HTTP、SQLite 和 Chrome 验证预算与人数写入、历史重答、取消恢复、按候选 ID 续接、幂等和会话隔离。64 项定向回归通过，67 项广回归与第二项的 17 个失败及 5 个错误逐项一致。真实模型和供应商调用均为 0。工作留在本地，等待用户确认。 [验收记录](docs/architecture/R14-conversation-state-and-candidates.md)

## 接手入口

- 第二阶段的当前验收状态见下表。先按 [原始文件清单](贵州旅游Agent_第二阶段开发与真实验收方案_Word合集/document_manifest.json) 定位规范与数据集，再查 [验收报告](docs/phase2/reviews/) 和 [执行证据](docs/phase2/evidence/)。
- R00–R12 修复记录见 [关卡索引](docs/repair/progress.json)。R12 首批五例已通过，扩展批次阶段性结果见 [审阅快照](docs/review/R12_CODE_REVIEW.md)，真实界面验收在该快照中尚未运行。
- 正式开发分支为 `codex/guizhou-travel-r13-natural-conversation`。已交付代码到 [R13-12](docs/review/R13-12.md)。后续 [架构纠偏](docs/architecture-correction/README.md) 的接手点是 R13-13A 审计。分支和资料整合见 [整合交接](docs/handoff/git-consolidation-20261202.md)。

- R14-02A：COMPLETED。[任务提交协议和验收](docs/architecture/R14-02A-task-submission.md)
- R14-02B：COMPLETED。SQLite v4 地图选点保存和恢复通过。28 项单元及集成回归、28 项真实 Chrome / HTTP / SQLite 检查和上关回归均通过。[地图选点持久化验收](docs/architecture/R14-02B-map-selection-persistence.md)
- R14-03A：COMPLETED。独立工作台与真实高德栅格底图通过 13 组正式 Chrome 验收，贵阳和青岩覆盖 z13–z15，累计 210 张真实瓦片。主聊天 CSP 相比接入前保持原样，地图及受影响回归通过。全量回归执行 424 项，54 个失败、12 个错误逐条复现于基线，新增失败与错误均为 0。本次按用户授权的地图及受影响回归门槛交付。[底图验收与全量对照](docs/architecture/R14-03A-amap-base-map.md)
- R14-03B：COMPLETED。真实 Chrome 验证四个高德 POI 的搜索、定位、双向选点和刷新恢复。45 项 Python 回归、13 组 POI Chrome 验收、28 项保存恢复和 13 组地图隔离回归通过。[接口、测试与证据](docs/architecture/R14-03B-amap-poi-search.md)

- R14-03C：COMPLETED。真实地图点击获取北站创新东路、甲秀楼浮玉桥地址，确认保存、刷新恢复、失败与取消、POI 混选及会话隔离通过。[选点验收](docs/architecture/R14-03C-amap-click-regeocode.md)

- R14-04A：PASS。E2 通过地点目录解析起终点和城市，用户可按名称或序号选择高德候选。服务端保留选点上下文，按原出发时间和车型续查，模型根据真实整车报价回答与比较。
  - 2026-12-02 正式聊天实测（ModelArts deepseek-v4.1-flash-1017，max）。北站西广场至甲秀楼北门返回 6 种车型，特惠快车 19.70–33.10 元、经济型 21.10–29.10 元。追问起步价差得到 1.40 元。北站西广场至青岩古镇北门指定 12 月 3 日 20:00，仅返回经济型 66.20–130.80 元。
  - 两个通过的会话共 9 次成功模型响应、5 次高德业务调用，逐轮耗时及调用记录在本地 `.phase2-local/r14-04a/{14ec15aa2,7e04634b0}/`。服务未返回账单金额。实测中修复了“经济型”与供应商车型名称的差异，以及正确报价被文案校验替换的问题。
  - 离线 M19B 18 项、打车回复回归 3 项通过。M19B 原用例补充了两次高德请求均使用同一时刻和车型的断言。

### R14-04B-1 统一聊天入口 · PASS

依据《贵州旅游智能体_后续开发总计划_Agent快速原型执行版_v3.docx》第 7 节，从已推送的 R14-04A（538b1b7）接手。正式消息经 `post_message → ChatService.launch → _run → run_agent`。自然聊天由模型选择回答、使用只读工具或建议表单。提交表单、手动 Skill、有效候选与确认操作沿用专项入口。

- 真实 ModelArts max，正式 HTTP 本地会话。问候 10.6 秒，模型直接答复；地点目录查询 9.9 秒，两轮模型之间实际执行一次 resolve_guizhou_place，答复甲秀楼在贵阳并带本轮证据；酒店条件 11.7 秒，由模型建议确认表单。三次共五个成功模型响应。命令 `.venv-flight/Scripts/python -B -X utf8 .phase2-local/r14-04b1/probe.py <三条问句>`，退出 0。本地证据目录 `.phase2-local/r14-04b1/09453a4e`。
- 单次授权实测，测试进程开启 TRAVEL_M08_AMAP。高德两次只读业务调用，选点、6 种整车报价成功。第一次报价文案使用已核实数据兜底，旧 probe 在模型文案断言退出 1。补全回复格式示例后，以同一次真报价回放，真实模型生成并经校验展示，quote_replay.py 退出 0。followup.py 从同一测试会话经服务入口追问，15.1 秒，模型正确回答差额 13.3 元，新增工具调用 0，退出 0。两项均位于 .phase2-local/r14-04b1，原始报价证据在 .phase2-local/r14-04a/2bf87211a。账单金额未知。
- 离线回归保留查询确认、过期、跨会话、车型与价格断言，路由断言改为检查模型先决策。补回已选候选上下文，并修复第二张表单被误判无进展的问题。`.venv-flight/Scripts/python -B -X utf8 -m unittest tests.travel_agent.repair.test_r13_structured_messages tests.travel_agent.repair.test_r13_routing tests.travel_agent.m19b.test_m19b`，41 项 PASS，40.8 秒，退出 0。

### R14-04B-2 工具结果回读 · PASS

依据 v3 第 7 节，接续 ef28d56。沿用工具调用、失败回执及按 tool_call_id 回传模型的主循环。修复自然聊天因未预解析起点而隐藏已授权路线工具的问题；路线参数在执行时解析并核对。工具完成进度事件仅发送状态和标识。

2026-12-02，执行一次正式 HTTP 查询：`.venv-flight/Scripts/python.exe -B -X utf8 .phase2-local/r14-04b1/probe.py "请查贵州地点目录，甲秀楼属于哪座城市？"`，退出 0，13.6 秒。真实 ModelArts max 两轮 HTTP 200，中间实际执行本地地点目录 1 次，模拟调用 0，外部业务供应商调用 0，模型账单未知。目录返回 region=贵阳，第二轮 readback_ids 包含原调用 chatcmpl-tool-89218e8246e2d801，最终回答贵阳市并引用同一观察证据。本轮提供的工具包含 route。证据在 .phase2-local/r14-04b1/24f350e1。路线执行及失败分支仅核对代码，未追加回归测试。

### R14-04B-3 连续多工具决策 · PASS

2026-12-02，从 9b4bf08 接续。地点目录现在随景区返回已收录的出入口与停车点，路线可使用同一景区下更精确的入口。遇到同名歧义时暂停并沿用已有候选卡。
真实 Chrome 聊天页执行一次贵阳北站至青岩古镇查询，命令 `.venv-flight/Scripts/python.exe -B -X utf8 .phase2-local/r14-04b3/verify.py`，退出 0，业务验收 FAIL。ModelArts max 成功响应 4 次；模型先查地点目录，再使用结果中的青岩古镇北门调用 OSM。两次工具均成功，驾车 36.196 公里、1956 秒。可核对回读 ID 与北门端点的证据在 .phase2-local/r14-04b3/2ade14ec/travel.sqlite3。用时 42.2 秒，账单金额未知，无注入测试。两次最终文案均触发 invalid_final_text，前端显示 33 分钟的兜底答案，状态 partial。随后补充了地点资料占位符支持和针对该错误的模型修正提示，未再次调用。
用户授权仅复验上述查询一次。同一命令退出 0，Chrome 页面显示已完成。3 次真实模型响应依次完成地点查询、读取北门结果后调用 OSM、读取路线后作答。一次目录调用、一次路线调用均 PASS，目的地 ID 与首个结果一致。回答 36.2 公里、约 33 分钟，与 36196 米、1956 秒相符；source=agent，执行 27.0 秒，费用未知。证据在 .phase2-local/r14-04b3/771485f8/travel.sqlite3。

### R14-04C-1 同一会话沿用旅行条件 · PASS

按 v3 第 8 节复用现有聊天历史和状态摘要，在模型上下文中明确游客原话、助手建议与工具结果的区别。2026-12-02 仅执行一段三轮正式 HTTP 对话，命令 `.venv-flight/Scripts/python.exe -B -X utf8 .phase2-local/r14-04c1/verify.py`，退出 0。真实 ModelArts max 各轮耗时 13.6、7.4、4.9 秒。核对第三轮模型请求保留前两轮用户原话，答复为两人、总预算 4000 元、人均 2000 元、2026 年 12 月 12 日出发。成功模型响应 3 次，业务供应商调用 0 次，模拟调用 0，模型费用未知。证据在 .phase2-local/r14-04c1/d14575ee。

### R14-04C-2 改口与候选选择 · PASS

接续 018b5fa。模型可引用本轮地点目录中的出入口 ID 生成候选卡，按本会话中的唯一名称或序号确认。首次实测改口后仅文字确认，结构化选择断言失败（退出 1）。修复后按授权仅复验同一段三轮对话。命令 `.venv-flight/Scripts/python.exe -B -X utf8 .phase2-local/r14-04c2/verify.py` 退出 0。青岩改为梵净山后只展示东、西门，SQLite 已保存 selected_id=fanjing-east，status=consumed，consumed_by 对应第三轮。三轮耗时 29.65、17.88、0.04 秒。真实模型响应 4 次，外部业务调用 0 次，离线测试 0，账单未知。证据 .phase2-local/r14-04c2/5a347f81。

### R14-04D-1 首批真实工具 · PASS

沿用地点目录和 OSM 路线工具，在模型可见说明中明确出入口名称、坐标缺项及路网结果单位。用 .phase2-local/r14-04d1/verify.py 经正式 HTTP 分别提交地点与路线查询各一条（.venv-flight Python -B -X utf8，退出 0）。真实模型分别回读甲秀楼位于贵阳、北站至青岩北门约 36.2 公里和 33 分钟。耗时 10.44、25.25 秒，模型成功响应 5 次，目录共调用 2 次（路线任务中模型自行核对一次），OSM 路线 1 次，离线测试 0，费用未知。证据 .phase2-local/r14-04d1/9e13bf83。

### R14-04D-2 多步骤旅游任务 · PASS

依据 v3 第 2、9 节。首轮 Chrome 实测（.phase2-local/r14-04d2/verify.py，进程退出 0，业务 FAIL）中，模型选了甲秀楼，组合地点名未解析，后续路线参数仍失败；网页没有可用车程。用时 39.6 秒，真实模型响应 6 次，未取得路线业务结果，费用未知。原始证据 .phase2-local/r14-04d2/cc03d1f1。

自然聊天的路线执行现按模型传入的地点和出行方式解析；补充目录 ID 及景区和入口组合名支持。参数错误回传真实原因，模型可在原有调用预算内调整参数，明确选点与供应商失败仍沿用现有机制。随后按用户授权仅复验一次原“午饭前逛老城区”案例（同一 verify.py，退出 0）。Chrome 显示已完成，3 次真实模型响应，知识库 1 次、目录 2 次、OSM 路线 1 次，28.4 秒。推荐甲秀楼，路线从贵阳北站到浮玉桥北端步行口，回执 12015 米、694 秒，与网页约 12 公里、12 分钟相符。早高峰预留 20–30 分钟是模型建议，未取得实时交通数据。费用未知。证据 .phase2-local/r14-04d2/7dee8642。

### R14-04E 刷新后选择候选地点 · PASS

运行一次 `.venv-flight/Scripts/python.exe -B -X utf8 .phase2-local/r14-04e/verify.py`。梵净山入口候选在刷新后仍可见，点击东门后响应缺少 run_id，未进入最后的追问。证据位于 `.phase2-local/r14-04e/9f4896cd/`，费用未知。

代码定位到消息接口只允许表单提交携带版本号。修复后，候选按钮携带会话版本提交。按授权仅复验上述对话一次，同一命令退出 0。刷新后点击东门，SQLite 中 selected_id=fanjing-east，status=consumed，consumed_by 对应“选梵净山东门”这一轮。追问得到“你刚才选的是梵净山东门。”本次证据在 `.phase2-local/r14-04e/fabd7a3f/`，费用未知。

### R14-04F · Agent Prototype 1.0 · PASS

按 v3 第 5、10 节交付。可运行代码基线为 `448d86b`。双击项目根目录的 `Open-Project.cmd`，服务就绪后打开 [旅行聊天页](http://127.0.0.1:8760/chat)。使用已配置的本机模型环境，在同一会话里可以直接提问、点选地点、继续追问。

| 原型能力 | 可用于演示的问法和实测结果 | 本地实测记录（位于 .phase2-local） |
| --- | --- | --- |
| 普通对话 | “打个招呼吧，一句话就好。”模型直接回答。 | r14-04b1/09453a4e |
| 单工具查询 | “请用地点目录查一下甲秀楼在哪个城市。”模型读取目录结果后回答贵阳。 | r14-04d1/9e13bf83 |
| 多工具任务 | “从贵阳北站出发，午饭前想逛一个老城区景点，去哪合适、路上要多久？”结合知识库、地点目录及路线结果，推荐甲秀楼，驾车约 12 公里、12 分钟。车程是路网估算。 | r14-04d2/7dee8642 |
| 多轮候选续接 | 查梵净山入口，刷新后点东门，再问“刚才我选的是哪个入口？”网页回答东门，与数据库保存的选择一致。 | r14-04e/fabd7a3f |

F 逐项读取了四组已有会话记录。后续 D-2 修改地点解析与路线失败反馈，已有 D-2 成功结果覆盖该路径；E 修改候选按钮和带会话版本的消息提交，已通过上述 Chrome 实测。F 仅更新交付记录，新增实时调用 0 次。

**原有入口**　[地图工作台](http://127.0.0.1:8760/map-workspace)保留地图搜索和选点，入口、页面和接口已核对，实测见 R14-03B/C。聊天中的打车选点、报价和价差追问保留，见 R14-04A/B-1 的高德实测。实时报价需要启用供应商配置，历史报价仅作演示。F 对这两项复用原记录，未重新调用供应商。

### R14-05A · 自然聊天生成行程草案 · PASS

最终真实验收 PASS（2026-12-02）。在基线 `768cf2e` 合并本地修复后，仅执行一次 `.venv-flight/Scripts/python.exe -B -X utf8 .phase2-local/r14-05a/verify.py`。游客要求 2026 年 12 月 12 日从贵阳出发，两位成人、一天、全团预算 1000 元，主要游览甲秀楼。两轮真实模型响应均为 `tool_choice=auto`，模型自主调用 `propose_trip_draft` 并读回结果。聊天显示甲秀楼草案卡。点击前正式行程 0 份，点击一次确认保存后为 1 份，数据库中保存记录和行程版本各 1 条。公告仍待核实。费用未知。本地证据位于 `.phase2-local/r14-05a/f700d96d/`。

以下为此前的开发与修复记录。

依据 v3 第 11 节。普通聊天可向模型提供草案工具，复用已有 TripPlanner、草案卡片和显式保存协议。一次 Chrome 验收使用独立本地账户，输入 12 月 12 日从贵阳出发、两位成人、一天、全团 1000 元、游览甲秀楼。命令 `.venv-flight/Scripts/python.exe -B -X utf8 .phase2-local/r14-05a/verify.py` 退出 1。模型读取 S1 规划规程，随后查询地点、天气、知识库，未调用草案工具，页面没有可保存的草案，确认保存环节 NOT_RUN。服务执行 38.5 秒，真实模型响应 5 次，外部请求计数 1，费用未知。证据在 `.phase2-local/r14-05a/e2b67cae/`。

首次修复要求模型在选定规划规程后调用草案工具，并单独计数本地草案操作。经授权，仅复验同一用例一次，同一命令退出 1。实测 19.3 秒，3 次真实模型响应、外部业务请求 0，费用未知。模型读取 S1 后，后续两次返回的工具调用均未匹配该轮提供的草案工具，后台拒绝执行。未生成草案，未点击保存。证据在 `.phase2-local/r14-05a/23628ef8/`。

按 v3 的模型自主选择原则，更新 S1 规程，说明如何调用现有草案工具，取消读取规程后由后端自动生成草案的分支。正式保存仍由用户确认触发。改后按授权仅复验同一原话一次，同一命令退出 1。证据 `.phase2-local/r14-05a/02f36358/`。真实模型响应 2 次，执行 29.3 秒，外部业务请求 0，费用未知。模型读取 S1 后返回的第二批工具调用未通过协议校验（invalid_call_protocol），整批未执行；日志未记录具体哪一项格式不符。库内草案和正式行程均为 0，保存环节 NOT_RUN。

本地静态修复：撤掉规划专用重试。聊天直接公开 TripPlanner 的 propose_trip_draft 名称和参数 Schema；S1/S2 仍是可读规程。模型调用时提交旅行条件和每日景点，规划器使用本次参数生成草案，执行结果按原 tool_call_id 回传，模型回答与前端行程卡分别交付。正式保存沿用卡片确认接口。修后复验 NOT_RUN，尚未推送。

上述修复后，经用户授权仅复验一次原甲秀楼一日游。相同命令退出 1，证据 `.phase2-local/r14-05a/2632c7e4/`。45.0 秒，5 次模型响应、3 次外部请求，费用未知。模型读取 S1，查询天气、公告和地点；前四次决策均提供了草案工具但未调用，第五次已进入最终回答阶段。数据库草案 0、正式行程 0，未点击保存。根据调用链修改 S1 规程，明确生成卡片的工具及其已负责的核验；未增加重试或调用额度。此改动尚未复验。

本次专项修复基于 `00f14d1`。历史记录 `.phase2-local/r14-05a/a90eb862/` 显示 S1、S2 的回执已返回模型，第二轮整批被拒。旧日志缺少该批的工具名与具体拒绝条件，无法倒推是哪项失败。已拆分协议错误、对齐草案参数和规程，并保留已生成的卡片。离线检查也确认，外部查询额度为 0、有剩余工具决策轮和本地草案额度时，草案工具仍可由模型自主选择。

本地检查 PASS。使用临时库、注入模型和供应商执行 `.venv-flight/Scripts/python.exe -B -X utf8 .phase2-local/r14-05a/offline_draft_protocol.py`（退出 0，4.9 秒），青岩草案落库、原 ID 回读、聊天文字与卡片均返回，正式行程 0。加 `--reject-final` 检查末轮复用旧 ID（退出 0，3.4 秒），能定位拒绝且草案仍可读取。真实模型和外部请求均为 0，费用 0。本次甲秀楼真实验收及点击保存 NOT_RUN，等待授权。

## 第二阶段模块状态

| 模块 | A | B | C |
| --- | --- | --- | --- |
| M13 | PASS | PASS | PASS |
| M14 | PASS | PASS | PASS |
| M15 | PASS | PASS | BLOCKED |
| M16 | PASS | PASS | PASS |
| M17 | PASS | PASS | PASS |
| M18 | PASS | PASS | BLOCKED |
| M19 | PASS | PASS | PASS |
| M20 | BLOCKED | BLOCKED | BLOCKED |
| M21 | BLOCKED | BLOCKED | BLOCKED |
| M22 | PASS | BLOCKED | PASS |
| M23 | BLOCKED | NOT_RUN | NOT_RUN |
| M24 | NOT_RUN | NOT_RUN | NOT_RUN |

M13A 独立技术验收 PASS。详见 docs/phase2/reviews/M13A-acceptance.md。


M13B 独立技术验收 PASS。详见 docs/phase2/reviews/M13B-acceptance.md。


M13C 独立验收 PASS。详见 docs/phase2/reviews/M13C-acceptance.md。


M14A 独立验收 PASS。详见 docs/phase2/reviews/M14A-acceptance.md。


M14B 独立验收 PASS。详见 docs/phase2/reviews/M14B-acceptance.md。


M14C 独立验收 PASS。详见 docs/phase2/reviews/M14C-acceptance.md。


M15A 独立验收 PASS。详见 docs/phase2/reviews/M15A-acceptance.md。


M15B 独立验收 PASS。详见 docs/phase2/reviews/M15B-acceptance.md。

M15C 独立技术验收 FAIL。真实自然问法通过情况与阻塞详见 docs/phase2/reviews/M15C-acceptance.md。

M15 自主复验已完成。M15A、M15B 通过。M15C 正向 14/15，北京飞贵阳供应商缺可用报价，保留 BLOCKED。详见 docs/phase2/reviews/M15-acceptance.md。

M16A 本地真实模型与搜索闭环 PASS。M16B 的自然复合问法及天气地图验收仍阻塞。M16C 的取消、并行隔离与限额检查通过，整关随 M16B 阻塞。见 docs/phase2/reviews/M16-acceptance.md。

M16 天气与地图已接线并真实单项通过。M16B、M16C 的最终实测仍 BLOCKED，Radeon 的网络传输在聊天复测中连续失败。详见 docs/phase2/reviews/M16BC-retest.md。

M16 三条原问法及取消、并发隔离已用真实 Radeon 复验通过。原北京票价仍无可用结果，M15C 保持 BLOCKED。见 docs/phase2/reviews/M16-final-retest.md。

M17 三关独立验收通过，真实 Radeon 通过 8 轮记忆、改口、旧表单、重启、隔离与授权撤回。详见 docs/phase2/reviews/M17-acceptance.md。

M18 前置知识库集成已交付。本地关键词与向量混合检索通过上游原始检索题 120/120、真实 Radeon 聊天 6/6。两套 120 题用途不同，不能用上游检索题替代第二阶段来源金标或 M24 聊天题。详见 [知识库接入](docs/phase2/reviews/teammate-rag-acceptance.md) 和 [向量复测](docs/phase2/reviews/teammate-rag-vector-retest.md)。

M18A 独立验收 PASS。六地区 24 个独立核心景点、115 份可读取团队资料，正式 Radeon 聊天 4/4 通过。详见 [M18A 验收](docs/phase2/reviews/M18A-acceptance.md)。M18B 实时原文与 Claim、M18C 来源金标保留 NOT_RUN。

M18B 独立技术验收 PASS。真实 Radeon 7/7，验证发现、HTML 原文、对应引文、日期及方向适用性、不足证据和显式 Parallel 摘录。M18C 来源金标未开始。详见 [M18B 验收](docs/phase2/reviews/M18B-acceptance.md)。

M18C 已完整实测，保持 BLOCKED。20 个候选仅 2 个具备完整参考金标，20/20 收到真实 Radeon 响应，0/20 完整通过。过期、冲突、反方向末班 3/3，缓存定向刷新独立通过。详见 [M18C 验收](docs/phase2/reviews/M18C-acceptance.md)。未进入 M19。

M18C 第二次独立复验维持 BLOCKED。旧完整批次离线重判 0/20 → 0/20。冻结有效金标 4/20。新完整批次 20/20 收到真实 Radeon 响应，合格来源、关键事实和完整交付分别为 2/20，均为 SG-08 与 SG-19。SG-20 已定位起终点，仍缺班次与适用日期。三条边界及真实缓存定向刷新通过。详见 [M18C 验收](docs/phase2/reviews/M18C-acceptance.md)。M19 未开始。

M18C 后端修复定版复验仍为 BLOCKED。原 20 题全部获得真实 Radeon 响应，合格来源、关键事实和完整交付均为 3/20（SG-08、SG-11、SG-19）。冻结金标 4/20，新增 SG-09 的官方冬季公告，SG-15 因官网口径冲突撤回正例资格。真实边界 3/3，缓存刷新通过。只留本地，M19 未开始。详见 [M18C 验收](docs/phase2/reviews/M18C-acceptance.md)。

M18C 补做官网目录定向修复，原问法 SG-09 能自动发现并读到黄果树冬季公告，真实 Radeon 定向通过。此次定向不计入历史完整批次，M18C 仍 BLOCKED，M19 未开始。

M18C 本地官方语料替代外部 MCP 的试验已接线。第一批 20 题中 16 题收到真实 Radeon 响应并调用本地核验，完整通过 2/20。最终试验语料 26 份，本地确定性检查 12/20 题抽出片段，原四道有效金标真实定向 4/4 通过，外部 MCP 调用 0。有效金标不足，仍为 BLOCKED，M19 未开始。见 [本地语料试验](docs/phase2/reviews/M18C-local-corpus-pilot.md)。

M18C 精细规则默认走本地官方语料并强制回读。新完整批次 20/20 得到真实 Radeon 回读，14/20 的请求含可引用片段，外部 MCP 0 次，按原冻结金标 4/20 完整通过。M18C 仍 BLOCKED，M19 未开始。见 [本地语料与回读验收](docs/phase2/reviews/M18C-local-corpus-pilot.md)。

用户同意先保留 M18C 的阻塞并继续 M19。M19A 已接通正式会话的 12306 只读接口，真实铁路正例与超预售窗用例 2/2。原题贵阳逐日天气和预报超窗复测通过，缺末班仍待核实。同日沪贵真实查到铁路与航班，门到门所需首末段、缓冲和接驳口径未完整核验。M19A 保留 BLOCKED，M19B/C 未开始。见 [M19A 验收](docs/phase2/reviews/M19A-acceptance.md)。
M19A 接手续作已补目录参考站、公共交通首段与末端公告核验、航班人数报价口径、双首段及最终答复守卫。S2-041 在指定 dirty 批次以备用 DeepSeek-V4.1-Flash、max 档通过业务语义断言，但含公告参数修复与服务端降级交付；S2-043 的当前铁路和车站首段真实通过，但航班持续 timeout，且后续主备模型出现 429/截止无响应，整关保持 BLOCKED。新增原题逐断言评分与批次清单，M19 离线 7/7、M07 10/10、M16 控制 8 项通过；当前五题全量定版批次未通过，M19B/C 未开始。详见 [M19A 验收](docs/phase2/reviews/M19A-acceptance.md)。

M19A 经 WLAN 隔离恢复 Radeon 后使用 max 复跑原五题。13/13 HTTP 200，原评分 3/5。独立复核仍是 3/5，具体通过题有一处互换。缺反向末班核实路径和同日比较的机场首段，继续 BLOCKED。见 [独立验收](docs/phase2/reviews/M19A-independent-review.md)。

M19A 复验 PASS。原五题在同一批次全部通过，12 次模型请求全部 HTTP 200，67,624 token、0.0058039072 pts，70.086 秒，正式行程写入 0。修复内容：S2-042 未确认末班给出具体核实渠道与替代；S2-039 识别共享月份逐日交付；S2-043 比较意图放宽到 6 步并规范化“国际机场”后缀，补到实际出发机场首段。S2-041 的公告参数由服务端按目录规范化，模型完成工具选择与结果回读。见 [M19A 复验](docs/phase2/reviews/M19A-acceptance.md#2026-11-30-复验)。

M19B 独立验收 PASS。高德打车两轮选点再报价、RollingGo 酒店搜索→房型→次日路段、黄果树官方家庭票价确定性算术均真实通过；4 个金额与资格负例通过。票价按官方政策：2 成人 300、8 岁儿童无学生证按 150、68 岁免票、观光车 4×50=200，合计 650；有学生证 500。见 [M19B 验收](docs/phase2/reviews/M19B-acceptance.md)。

M19C 独立验收 PASS。餐饮真实返回 5 家按直线距离排序，营业与辣度保持待核实；推广与独立到访分列。住宿次日路段、费用合计（已知 650、住宿未确认、总额 null）、营业与过敏负例通过。部分供应商失败保留已验证分项。见 [M19C 验收](docs/phase2/reviews/M19C-acceptance.md)。

M15C 飞常准定向复验通过。锁定原 flight-3 日期 2026-12-23，北京飞贵阳，原评分脚本与正式聊天均通过，真实回包及最终答案一致为国航 CA4166、单人经济舱 360 元（不含税费）。旧供应商报价阻塞已解除；新供应商下其余受影响的 M15C 原题未在本轮重跑，整关状态暂沿用旧批次。详见 [定向复验](docs/phase2/reviews/M15-acceptance.md#飞常准定向复验)。

M20 已接通两天演示闭环。真实 Radeon max 生成草稿，按现有规则核验；时间编辑、确认保存、幂等重试及重新读取通过。表单、持久草稿、换站和冲突禁止保存已在隔离 HTTP 入口实测。待补多地区真实分段交通及餐饮住宿报价、固定范围的全量原题与 M22 真实浏览器对接，仍按原口径标 BLOCKED。见 [M20 验收与网页对接](docs/phase2/reviews/M20-acceptance.md)。

M20 跨城与费用定向补测已接通。S2-051 和 S2-052 均返回完整天数的草稿，已真实读取列车、酒店、餐饮及部分费用。到站后接驳与全程费用仍有缺口，七天主批次 Radeon 超时后走目录降级。M20 继续 BLOCKED。见 [跨城复验](docs/phase2/reviews/M20-acceptance.md#跨城住宿及费用接线复验)。

M20 五天亲子游 S2-051 的荔波站接驳定向 PASS。真实 Radeon max 复跑原题，12 月 6 日 D1733 11:40 抵达荔波站后，从出站口按指引到上车区，打车至小七孔东大门停车场，高德实查约 15 分钟、整车参考 22 元，含预留约 12:25 到东门。贵阳连住三晚、荔波一晚。M20 整关仍为 BLOCKED，小七孔开放预约、部分市内交通、库存及总价还待核实。见 [五天复验](docs/phase2/reviews/M20-acceptance.md#五天亲子游的荔波站接驳定向复验)。

M20 五天亲子游第二轮定向 PASS。真实 Radeon DeepSeek-V4.1-Flash max 复跑 S2-051，答复给出小七孔常规开放和实名预约时段、东门到荔波酒店的荔波 11 路与打车备选、次日同一家酒店到瑶山古寨的打车路线。小七孔 12 月 6 日有无临时调整与预约余票仍待确认。M20 整关保持 BLOCKED，七天原题未跑。见 [五天预约与接驳复验](docs/phase2/reviews/M20-acceptance.md#五天亲子游的预约东门返酒店与次日接驳)。

M21 后端并行复验。用真实 Radeon max 生成并保存两天贵阳行程，定向通过改时间、取消、确认、幂等回执与旧版本拒绝。只复查第 2 天时，Open-Meteo 返回真实天气，景区开放保留待核实，原版本不变。自然语言局改、景点和住宿餐饮换选、二次提案与原题批次仍待完成。见 [M21 并行复验](docs/phase2/reviews/M21-backend-parallel-review.md)。

M21 新版聊天已接通景点、住宿、餐饮的局改预览，以及取消、确认、回执和定向复查。真实 Radeon max 实测通过景点和同区酒店确认保存，数据库核对未经请求的安排及锁定项保持原样。最近原题批次 3 PASS、4 FAIL、1 BLOCKED，主要因为 Radeon 首包超时、400/429 及受影响前置。锁定酒店拦截通过。M21 整关仍 BLOCKED。见 [M21 聊天验收](docs/phase2/reviews/M21-chat-acceptance.md)。

M23A 并行预检发现 8 个启用服务、13 个可发现工具，16 个 Skill 声明可读，正式 Skill 绑定仍缺。此批无供应商业务调用，M23A 保留 BLOCKED。见 [M23 预检](docs/phase2/reviews/M23-parallel-preflight.md)。

M23A 能力审计完成，维持 BLOCKED。正式 registry 实测：默认启动 5 个服务、8 个允许工具、34 个原始工具；M19 演示配置 8 个服务、13 个允许工具、50 个原始工具，其中 37 个未授权。16 个 Skill 全部只有清单声明、0 绑定，80 条声明测试 ID 在测试代码中 0 引用。13 个允许工具均能发现，但 `find_nearby_pois`、`web_fetch` 无真实成功记录，住宿/餐饮结果多数未回读模型。三个演示缺口：默认启动缺铁路/打车/住宿、旅行路书无聊天入口、住宿餐饮未回到模型。M23B/M23C 与 M24 未开始。见 [M23A 审计](docs/phase2/reviews/M23A-capability-audit.md)。

M22A 独立验收 PASS。正式本地聊天页（`/`、`/chat`）完成会话侧栏、新建/重命名/删除、历史、发送/停止、复制、重新生成、SSE 按 seq 消费与断线续传、刷新恢复、键盘与中文 IME、400px 与 200% 缩放、恶意 HTML 安全显示。两批真实 Chrome + 真实 Radeon 批次均 18/18 PASS；最近一批 18 次模型请求（15 次 HTTP 200、3 次超时/中断未回包），85,561 token、0.0075374768 pts、394.03 秒；8 个 run 的 seq 连续唯一，每 run 仅 1 个 `run.started` 和 1 个终态事件；无重复业务提交。见 [M22A 验收](docs/phase2/reviews/M22A-acceptance.md)。

M22C 独立验收 PASS。M20 真实三天亲子草稿（16.02 秒，partial，4 项待核实，2 条证据）在正式页编辑甲秀楼 11:15→11:25、重新校验、伪造确认 403、未接受 unknown 400、有效确认保存 r1。固定 r1 生成 HTML 3,337 字节、PDF 101,670 字节；PDF 4 页逐页检查无缺字/裁切，来源页保留 2 个可点击 https 链接；重启后 HTML/PDF SHA-256 不变；B 越权下载/读行程/导出均 404；PDF 浏览器不可用时回退同版本 HTML。共 19 PASS / 0 FAIL / 2 BLOCKED，2 次真实模型请求 4,116 token、0.0005259744 pts。见 [M22C 验收](docs/phase2/reviews/M22C-acceptance.md)。

M22B 维持 BLOCKED。已交付并通过真实触发的卡片为 itinerary、clarification、export_result；硬规则（无 raw JSON/Key、null 不行 0、已确认与待核实不被覆盖、伪造确认被拒）全部通过，恶意 HTML/危险链接安全批次通过。M21 patch_preview/recheck_report 未交付，M19/M16 的 weather、verification、transfer、cost_breakdown、candidates、pickup_choices、ack、bundle 在 v2 结果中没有类型化载荷，均保持 BLOCKED。见 [M22B 验收](docs/phase2/reviews/M22B-acceptance.md)。

M21 到 M22 网页定向闭环 PASS。真实 Radeon max 在正式网页生成行程及替换景点；打开 r1、取消不写入、确认只新增 r2、重复确认不新增、指定日期复查、PDF 下载和正文版本核验均通过。第 2 天上午、住宿、用餐及其他两天保持原样。补齐 M21 局改与复查卡片在正式网页的触发。M21/M22B 整关状态沿用原验收门槛。见 [网页闭环实测](docs/phase2/reviews/M21-M22-web-acceptance.md)。

华为 ModelArts MaaS 已作为正式聊天和后续测试的默认供应商。M20 15 题、M21 8 题及 M22 网页和导出均有真实记录，原判定状态保留。简单原题另用 medium 做定向复测，复杂原题已用 max 复测。见 [切换及复测](docs/phase2/reviews/ModelArts-M20-onward-retest.md)。

M22 修复了停止后续问串入已取消问题，以及聊天导出将行程号误识别为旧预览。真实华为 medium 复跑后，网页停止再续问未串题，聊天生成同一已保存版本的 HTML 和 PDF。天气追问与青岩门票预约仍有缺口。见 [复测报告](docs/phase2/reviews/ModelArts-M20-onward-retest.md)。

已修复贵阳天气追问地点丢失，真实华为 medium 验证同日天气工具刷新成功。五天亲子原题真实华为 max 在网页生成、保存、修改第 1 天文昌阁时间、确认 r2 和聊天下载 PDF 定向通过。换第五天景点仍受原接驳保护。见 [本地复测](docs/phase2/reviews/ModelArts-M20-onward-retest.md)。

首页输入框上方已接入手动 Skill 和 MCP 服务清单。真实 Chrome 测试用天气和行程混合输入验证手动天气只调用 Open-Meteo，再验证手动规划经华为 MaaS 出草稿、确认保存及手动导出下载 PDF。390px 页面无横向溢出。MCP 清单反映本次启动配置，工具调用成功仍以实际结果为准。原始测试留在 .phase2-local/manual-skill-test。

首页可展开完整 Skill 注册清单。真实 Chrome 核对了 16 项清单状态、3 项手动入口和 390px 布局。演示会话运行记录使用 .phase2-local/demo/travel.sqlite3，单独实测记录留在 .phase2-local/manual-skill-test。

R00 离线验收 PASS。R 系列进度及证据索引见 docs/repair/progress.json；51 项现有 M20 回归通过。未执行模型、供应商或界面验收。

R01 离线验收 PASS。配置优先级、能力状态和脱敏事件的 10 项必需断言及受影响回归全部通过。证据见 docs/repair/progress.json。

R02 离线和真实模型本地工具协议门禁 PASS。九次独立试验通过，业务供应商请求 0。协议记录、离线回归与预算见 docs/repair/progress.json。

R03 离线和本地 MCP 进程验收 PASS。覆盖输出结构、连接复用及取消、派发预算和诊断脱敏。该关没有调用真实业务供应商。运行证据见 docs/repair/progress.json。

R04 多目标聊天离线验收 PASS。正式消息 API 注入用例 12 项，受影响回归 124 项，未执行真实模型、真实供应商或浏览器。本轮按用户要求停在 R04，R05 尚未开始。见 docs/repair/r04.md 和 docs/repair/progress.json。

R05 规程读取及交付链路离线 PASS。10 项必测及 145 次回归执行通过，模型及供应商使用注入。规程 16 项可读，独立绑定 0 项。证据见 docs/repair/r05.md。等待继续 R06.1。

R05 并行审查后复验 PASS。10 项必测，157 次回归，另有 1 项 Node DOM 测试。见 docs/repair/r05.md。下一关 R06.1。

R06 公告与政策原文来源离线验收 PASS。11 条必测断言执行 17 个用例，199 次回归执行通过。真实模型和供应商调用为零。证据见 docs/repair/r06.md。本轮停在 R06，通过后续接手点为 R07.1。

R07 搜索来源授权和原文交付离线验收 PASS。10 条必测断言覆盖 20 个用例，223 次回归执行通过。真实模型和网页请求为零。见 docs/repair/r07.md。本轮停在 R07，下一接手点为 R08.1。

R08 目标驱动工具循环与分层预算离线验收 PASS。12 条必测断言覆盖 19 个用例，266 次回归执行通过。真实模型及供应商请求均为零。见 docs/repair/r08.md。停在 R08，下一接手点 R09.1。

R09 参数修复、重试与结果复用离线验收 PASS。13 条必测断言覆盖 24 个用例，309 次回归执行通过。真实模型及供应商请求均为零。见 docs/repair/r09.md。停在 R09，下一接手点 R10.1。

R10 北京时间、会话条件与可追溯证据离线验收 PASS。14 条必测断言覆盖 17 个用例，393 次回归执行通过。真实模型及供应商请求均为零。见 docs/repair/r10.md。停在 R10，下一接手点 R11.1。

R11 结果交付与两条产品路径离线验收 PASS。15 条必测断言通过，其中 20 个定向用例和 411 个受影响回归用例通过。真实模型及供应商请求均为零。见 docs/repair/r11.md。停在 R11，下一接手点 R12.1。

R12.2 首批真实验收 A04、A06、A10 通过。A12 缺目标日公告，80 次外部派发已经用完。A23 尚未在线执行。见 docs/repair/r12-pilot.md。

R12 本地接续完成。526 项离线回归和 8 项 Chrome 注入通过。首批实测仍为 A04/A06/A10 通过、A12 公告未通过、A23 未在线运行，待追加额度。见 docs/repair/r12-continuation.md。

R12.2 首批续跑 PASS。本批真实模型请求 13 次，可观测外部派发 24 次。仅执行 A12/A23，见 docs/repair/r12-resume.md。
### R14-05A 行程草案工具调用修正 · 历史记录

基于远端基线 `00f14d139d9c7f1262b8b9148486a2c4ad36f013`。调整核心 Agent 提示词，明确 S1/S2 是补充规程而非草案工具前置步骤；行程委托可直接使用 `propose_trip_draft`，不要求先查齐天气、公告或票价。将草案工具排在模型工具列表前部但不强制调用，并补充工具参数字段说明。完善工具批次协议拒绝的结构诊断（调用类型、function 对象、名称、arguments 类型），将拒绝原因明确写入运行 trace。未增加模型调用次数、工具预算、重试或固定路由。该次修正时真实验收为 NOT_RUN。后续验收结果见上方 R14-05A 的 PASS 记录。
