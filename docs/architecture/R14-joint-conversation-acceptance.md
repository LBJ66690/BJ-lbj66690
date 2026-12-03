# 前三项修复联合验收

2026-12-03，Asia/Shanghai。**联合验收 FAIL**。真实主 Agent 与隔离 SQLite 的连续对话发现一项可对照 HEAD 确认的预算回归，以及一次跨正午的局改预览失败。仅做验收，本轮的项目文档为本文与 `DEV_PROGRESS.md`。业务代码和现有测试均使用开始验收时的工作树内容。

## 同一段真实对话

正式认证消息、SSE、状态、结果、重答和确认接口均使用项目实现。旅行主 Agent 为华为 ModelArts `deepseek-v4.1-flash-1017`，思考档 max。会话 `4559245f-fa98-47d7-9fcd-c650529940a5` 内建有一份隔离测试行程。正式 HTTP 路由由 ASGI 测试客户端驱动，Chrome 通过本机 HTTP 读取同一数据库。路线供应方返回注入的步行 15 分钟，地点目录在本地实际执行。 [逐轮记录](../../.phase2-local/r14-joint-acceptance/5045df2b/results.json) · [原始记录复核](../../.phase2-local/r14-joint-acceptance/live-verdict.json)

| 检查 | 结果 | 实际证据 |
| --- | --- | --- |
| 初始预算和明确改口 | FAIL | “我们两个人，这趟全团总预算4000元”和“这次确定改口，全团总预算改成6000元”分别得到正确的人均 2000、3000 元。SQLite 记录了人数 2，两轮均缺少预算字段。 |
| 局改预览 | FAIL | 原话指定第二天第一站 11:00 到、12:30 离开，酒店照旧。模型选对黔灵山公园和两个时间，却提交 `period=morning`。后端按上午截止 12:00 返回澄清。模型读到回执后再次选择本轮已撤下的预览工具，最终未交付预览。原始工具调用及回读 ID 见逐轮记录。 |
| 预览写入与确认 | PASS / NOT_RUN | 真实会话结束时仍只有 r1。因未产生 proposal，本次真实运行的确认步骤为 NOT_RUN。下节的成功确认使用独立隔离数据。 |
| 候选选择与追问 | PASS | 使用来源查询 ID 和候选 ID 点选路线。先说“先别把预算改成5000元”并询问旧结果，答复 15 分钟，沿用原证据，新增工具调用 0。接着追问终点所在城市，实际执行一次地点目录并回读同一个调用 ID，答复同时引用路线和甲秀楼属于贵阳的证据。 |
| 航班表单 | PASS | 卡片为 `flight_search / ready`，缺少出发日期。该轮的表单打开接口成功，话术提示补日期、确认后提交，实际航班查询 0。后来改谈预算，当前会话已清除旧建议，Chrome 收到 `expired`。HEAD 已有切换话题清理建议的规则。 |
| 旧轮重答与取消恢复 | PASS | 改口后重答最早的消息，模型只看到原轮历史，答复 4000/2000 元；同一重答请求返回同一回执，当前状态逐字段相等。另一次先暂停模型发送以稳定制造取消，再经真实重答恢复成功。后续模型输入和历史列表各保留一条“我们喜欢安静的小巷”。本次真实答对金额用到了聊天历史；已持久化预算的旧轮隔离由下节独立验证。 |
| 会话隔离 | PASS | 同账号第二个空会话引用原候选被拒绝，消息、预算、所选候选和行程引用均未传入。 |

首次探针将“确认后应有 r2”与“零供应商提交”写在同一断言中，并在话题已经切换后要求旧卡仍可打开。最终逐项从原 SQLite 核对写入、供应商调用和旧卡状态。预览应按卡片、回读和确认状态判定：可确认的有效预览在当前协议下返回 `partial / patch_preview`。按这些条件复核，真实预览失败和预算缺失仍可复现。 [存储规则](../../backend/agent_storage.py#L429) · [逐项复核脚本](../../.phase2-local/r14-joint-acceptance/check_live.py)

## 一段受控对话中的成功路径

会话 `c49a4d9d-6b1d-43ed-bb17-6914a6e4e07a`，使用已验收的三日行程样本，其中第二天有住宿。只读原样本，在隔离库生成测试行程。对同一句 11:00 至 12:30 的指令，注入使用全天范围的模型决策，复核后续所有步骤。一次连续运行耗时 6.89 秒，退出 0，8 次注入模型响应、1 次注入路线、真实模型和外部旅游供应商均为 0。 [运行日志](../../.phase2-local/r14-joint-acceptance/control-v5.log) · [探针](../../.phase2-local/r14-joint-acceptance/control.py)

1. 正式接口返回单站预览，模型收到原工具 ID。预览阶段正式行程与原件逐字段一致。显式确认并用同一幂等键重发后只有 r1、r2。第二天第一站的时间改为 11:00 至 12:30，其他日期、同日其他站和原住宿核对一致。
2. 同一会话按 ID 选择路线并追问旧耗时，零重查。“总预算4000元”有正式槽位，“先别把预算改成5000元”保留原金额和来源，明确改为 6000 元后写入成功。重答第一轮时模型获得 4000 元的原快照，当前 6000 元和其他状态均保留。
3. 同一会话生成航班确认表单。Chrome 读取实际回复，页面刷新后仍显示原话和待填出发日期，点开得到真实查询面板，日期输入为空；未点击提交。

探针准备过程中共四次退出 1，依次修正了夹具建行程时尚未设置模拟阶段、误要求待确认预览返回 completed、轻量样本缺住宿字段，以及把整个系统提示中的任意“6000”都视为当轮槽位。最终使用有住宿的既有样本，按用户消息边界与已确认槽位分别断言。业务代码没有参与这些改动。

## 既有失败与新增回归

- **已确认新增 1 项。** 同一 Python 进程分别执行 `git show HEAD:backend/agent/memory.py` 和工作树版本，对同一组原话提取状态。HEAD 能写入“全团总预算”的初始值与改口值，工作树漏写两者。“全团预算”和“总预算”在两版中均能写入；“先别把预算改成5000元”在当前版正确被拒。工作树用整句匹配确认预算，标签覆盖“全团预算”和“总预算”，遗漏了“全团总预算”的组合。 [对照结果](../../.phase2-local/r14-joint-acceptance/budget-head-comparison.json) · [预算标签](../../backend/agent/memory.py#L127) · [匹配位置](../../backend/agent/memory.py#L188)
- **本轮真实局改失败，回归归属未确定。** 真实请求明确跨正午，实际参数组合在上午范围内无法成立。HEAD 已有相同的时段边界校验。没有旧版模型在完全相同会话上作出相同选择的对照。 [后端时段校验](../../backend/agent/revisions.py#L693) · [当轮工具可见范围](../../backend/agent/runtime.py#L1250)
- **广回归整体 FAIL，新增 0，消失 0。** 67 项，87.399 秒，退出 1。与上轮逐条比较测试标识及参数化子用例，17 个失败、5 个错误完全相同。分布为路由 8 FAIL、5 ERROR，回复生成 5 FAIL，表单衔接 4 FAIL。此结果限于这套既有用例。 [逐条基线差集](../../.phase2-local/r14-joint-acceptance/baseline-comparison.json) · [广回归日志](../../.phase2-local/r14-joint-acceptance/broad.log)
- **定向回归 PASS。** 82 项，71.165 秒，退出 0，无跳过，覆盖局改回读、单版本确认、原住宿保护、候选与表单、取消、重答、浏览器交互及跨会话拒绝。首轮未给 Chromium 路径，2 个浏览器用例 SKIPPED；指定已安装的 Chrome 后完整复跑。 [定向日志](../../.phase2-local/r14-joint-acceptance/focus-chrome.log)

## 复跑命令与费用

以下命令在仓库根目录使用 `.venv-flight/Scripts/python.exe -B -X utf8`。共同进程配置为 `PYTHONPATH=.;tests/travel_agent/repair;tests/travel_agent/m19b;tests/travel_agent/m09;tests/travel_agent`、`AMAP_KEY` 设为单个空格，以及 `TRAVEL_M08_FOOD=0`、`TRAVEL_M19_FOOD=0`。最终定向复跑另设 `TRAVEL_TEST_CHROMIUM=C:/Program Files/Google/Chrome/Application/chrome.exe`。

| 脚本或参数 | 退出码及计费 |
| --- | --- |
| `.phase2-local/r14-joint-acceptance/verify.py` | 1，148.44 秒。共 13 次真实 ModelArts 请求、13 个响应、134,913 tokens（含建行程），供应商没有返回模型账单。外部旅游供应商调用 0。 |
| `.phase2-local/r14-joint-acceptance/check_live.py 5045df2b` | 1，只读复核原始数据库，业务断言 FAIL。新增模型、供应商调用和费用均为 0。 |
| `.phase2-local/r14-joint-acceptance/control.py` | 0，6.89 秒。夹具与 Chrome 的成功路径，外部调用费用 0。 |
| `-m unittest -v test_r02_loop test_r03_registry test_r03_stdio test_r13_routing test_r13_reply_composer test_r13_structured_messages test_r13_task_handoff test_r14_02b_map_selection` | 1，67 项，87.399 秒。 |
| `-m unittest -v tests.travel_agent.m22.test_m22a test_r14_choice_action test_r14_confirmed_memory test_r13_reply_browser test_r13_structured_messages test_r14_02b_map_selection test_r11_stream.ChatLifecycle.test_t11_14_cancelled_run_events_cannot_replace_new_pending_answer tests.travel_agent.m19b.test_m19b test_r11_plan.PlannedTrips.test_saved_trip_preview_returns_to_model_before_explicit_commit test_r11_plan.PlannedTrips.test_selected_route_from_one_saved_trip_cannot_attach_to_another test_r13_routing.TaskRouting.test_native_form_readback_is_delivered_as_pending_confirmation test_r13_routing.TaskRouting.test_mixed_read_and_form_keep_both_deliverables test_r13_routing.TaskRouting.test_unverified_booking_claim_cannot_contradict_confirmation test_r13_routing.TaskRouting.test_negated_candidate_reference_does_not_block_new_read test_r13_routing.TaskRouting.test_form_is_still_confirmable_when_final_model_reply_fails test_r13_routing.TaskRouting.test_discussion_and_model_proposed_booking_tools_never_dispatch test_r13_routing.TaskRouting.test_unoffered_hotel_call_during_a_weather_lookup_cannot_reach_supplier test_r02_loop test_m09.Module09.test_01_chat_and_preview_zero_business_writes test_m09.Module09.test_02_one_revision_preserves_first_day_and_full_return_lock test_m09.Module09.test_05_concurrent_tabs_one_wins_other_is_409 test_m09.Module09.test_06_response_lost_status_lookup_retry_and_key_rebinding test_m09.Module09.test_07_cross_owner_and_expiry_are_no_write` | 0，82 项，71.165 秒。 |

原始规范来自 Word 合集的 00B、00C、M16、M17、M19、M21 和数据集契约。工作分支为 `codex/guizhou-travel-r13-natural-conversation`，HEAD 为 `3d4a13f`。开始前快进拉取返回已是最新。供应商正式查询和业务数据写入为 NOT_RUN。 [规范索引](../../贵州旅游Agent_第二阶段开发与真实验收方案_Word合集/document_manifest.json) · [数据集契约](../../贵州旅游Agent_第二阶段开发与真实验收方案_Word合集/datasets/dataset_contract.json) · [第一项](R14-saved-trip-preview-readback.md) · [第二项](R14-selected-candidate-form-delivery.md) · [第三项](R14-conversation-state-and-candidates.md)
