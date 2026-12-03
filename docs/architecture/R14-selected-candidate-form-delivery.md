# 已选候选追问与表单交付验收

2026-12-03。范围为架构审计的第二项，沿用指定开发分支和正式聊天入口。在隔离测试数据库核对结果。开发工作树保留既有改动。

## 根因与修复

- `ChatService` 原先把有效候选追问交给固定文案或禁用工具的模型路径。现在携带已验证候选、查询时间、有效期和证据进入主 Agent。只解释旧结果时可直接引用旧证据，模型重复调用同端点、同模式的有效路线时复用原结果。跨能力续查使用现有授权工具和回读流程。显式选择与重查继续按候选 ID 校验会话和作用域。候选不明确或过期时，主 Agent 仅获得澄清提示并可继续处理用户的新请求。
- `run_agent` 原先按提问关键词要求已执行特定供应商工具，覆盖已生成表单。正式聊天现在按实际表单回执和观察交付。航班、铁路与酒店仍需游客确认并提交，终稿失败时保留可提交表单和确认说明。继续检查无证据的票价、库存、混合天气数值与旧路线耗时。
- 依据包括原始 Word 合集的 00B《单智能体编排与运行时》、00C《后端接口数据与并发契约》、M16《单Agent循环与系统提示词》、M17《会话记忆与上下文》及 M19《交通费用住宿餐饮》，并核对 `datasets/dataset_contract.json` 的隔离、证据和确认要求。上一项证据见 [局改预览回读](R14-saved-trip-preview-readback.md)。需求见 [架构审计](AGENT_ARCHITECTURE_AUDIT.md)。

## 修改文件

- 后端入口、候选上下文和参数校验。[agent_service.py](../../backend/agent_service.py) [form_queries.py](../../backend/agent/form_queries.py) [transport.py](../../backend/agent/transport.py)
- 主循环、回复校验和历史证据。[runtime.py](../../backend/agent/runtime.py) [reply_composer.py](../../backend/agent/reply_composer.py) [protocol.py](../../backend/agent/protocol.py) [forecast_delivery.py](../../backend/agent/forecast_delivery.py)
- 正式消息接口回归和进度。[test_r13_routing.py](../../tests/travel_agent/repair/test_r13_routing.py) [test_r13_structured_messages.py](../../tests/travel_agent/repair/test_r13_structured_messages.py) [DEV_PROGRESS.md](../../DEV_PROGRESS.md)

## 定向回归

以下 Python 命令使用 `.venv-flight/Scripts/python.exe -B -X utf8`。关闭定向回归进程的高德凭据与餐饮开关，模型和业务供应商使用本地注入。

| 检查 | 结果 |
| --- | --- |
| 两个核心缺陷修前复现 | `FAIL`。分别为表单状态被改成 partial，以及自然跨能力请求缺候选证据。2 项，2.895 秒，退出 1。 |
| 独立审查后的缺陷修前复现 | `FAIL`。已生成表单仍声称查到余票，混合交付写入错误温度，否定旧候选后阻断新天气请求，解释旧路线时重复派发。相关测试经针对性修复后纳入定向通过记录。 |
| 定向消息与模型循环 | `PASS`。25 项，38.956 秒，退出 0。覆盖显式选择与重查、跨会话拒绝、过期、旧结果零查询、多能力续查、改口、航班与铁路比较、表单与供应商边界、终稿错误保全及上一项已保存行程预览。 |
| 酒店能力提示修订后 | `PASS`。酒店未授权调用拦截、航班与酒店续接、铁路候选追问 3 项，11.822 秒，退出 0。 |
| 打车回归 | `PASS`。`-m unittest tests.travel_agent.m19b.test_m19b` 18 项，0.077 秒，退出 0。 |
| 正式聊天 Chrome | `PASS`。`.phase2-local/r14-candidate-form/browser-check.py`，5.99 秒，退出 0。Chrome 发送航班请求，确认文案、待填出发日期和可打开卡片，刷新后状态一致。使用注入模型，外部供应商 0 次。 |
| 既有独立 Chrome DOM 用例 | `FAIL`。`-m unittest -v tests.travel_agent.repair.test_r13_reply_browser`，0.643 秒，退出 1，未出现预期的 DOM 通过标记。本轮未修改该用例或前端文件。 |

25 项使用 `PYTHONPATH=tests/travel_agent/repair` 后运行 `-m unittest -v`，参数为下列用例。

```text
test_r13_routing.TaskRouting.test_native_form_readback_is_delivered_as_pending_confirmation
test_r13_routing.TaskRouting.test_mixed_read_and_form_keep_both_deliverables
test_r13_routing.TaskRouting.test_unverified_booking_claim_cannot_contradict_confirmation
test_r13_routing.TaskRouting.test_negated_candidate_reference_does_not_block_new_read
test_r13_routing.TaskRouting.test_form_is_still_confirmable_when_final_model_reply_fails
test_r13_routing.TaskRouting.test_discussion_and_model_proposed_booking_tools_never_dispatch
test_r13_routing.TaskRouting.test_unoffered_hotel_call_during_a_weather_lookup_cannot_reach_supplier
test_r13_structured_messages
test_r02_loop
test_r11_plan.PlannedTrips.test_saved_trip_preview_returns_to_model_before_explicit_commit
```

广回归 `-m unittest test_r02_loop test_r03_registry test_r03_stdio test_r13_routing test_r13_reply_composer test_r13_structured_messages test_r13_task_handoff test_r14_02b_map_selection` 整体仍为 `FAIL`。改前 61 项，147.033 秒，17 个失败和 6 个错误。改后 67 项，85.464 秒，17 个失败和 5 个错误，均退出 1。按失败和错误的测试标识对照，改后新增 0 个，航班候选续接的原有错误消失。早期广回归的旧规划夹具继承了本机配置，日志确认至少两次高德只读地点搜索，账单未知。后续广回归及定向测试已屏蔽该配置。

## 真实 ModelArts

模型 `deepseek-v4.1-flash-1017`，思考档 max。正式消息接口与真实模型连接，路径的历史路线由隔离数据库中的注入路线响应建立，新的地点目录查询实际执行本地工具。以下三项由 `.phase2-local/r14-candidate-form/check-recorded.py` 读取原始数据库复核，退出 0。

| 检查 | 结果 |
| --- | --- |
| 跨能力追问 | `PASS`。`9b7f4869`，10.182 秒，2 次模型请求。保留旧路线的 15 分钟估时，实际查询地点目录 1 次并回读同一调用 ID，查得甲秀楼属于贵阳，终稿同时引用两份证据。 |
| 只解释旧路线 | `PASS`。`812b9695`，7.667 秒，1 次模型请求。回答 15 分钟，引用旧证据，新增工具调用 0 次。 |
| 航班表单 | `PASS`。`31a7d686`，40.55 秒，2 次模型请求。回读航班表单与同轮地点目录，结果为 completed，实际卡片 ready，答复提示补充出发日期、确认后提交。该轮没有航班供应商调用。 |

真实探针分别执行 `.phase2-local/r14-candidate-form/verify.py`、`verify-retest.py` 和 `verify-cross.py`。前两次命令退出 1，跨能力与初次表单曾因终稿格式错误或探针限额留在 partial。跨能力最后一轮的业务断言通过，探针末尾残留表单断言导致退出 1，已删除残留断言并通过上面的原始数据库复核，未再发模型请求。累计 12 次真实模型请求、128,626 tokens，真实探针外部旅游供应商 0 次，模型账单金额未返回。

真实航班、酒店供应商提交为 `NOT_RUN`。贵阳龙洞堡机场现有目录未提供可用于路线的坐标，航班到达城市天气使用贵阳市区已有预报网格，未把市区预报当机场实测。
