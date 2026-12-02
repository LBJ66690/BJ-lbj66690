# R14-02A 复杂 Skill 任务提交与持久化

日期 2026-12-02（Asia/Shanghai）。原始审计基线 `9174f6c43e4c0de42eeddd31616766fccc4d58cd`，分支 `codex/guizhou-travel-r13-natural-conversation`。`git pull --ff-only origin codex/guizhou-travel-r13-natural-conversation` 退出 0。

本阶段交付航班、铁路、酒店表单的登录态授权、参数校验、任务记录和恢复。普通聊天、候选动作和地图路线沿用现有 API 和 SSE。对正式启动的航班、铁路和酒店表单，HTTP 202 只表示条件已确认并保存。铁路表单站点选项在本阶段读取本地目录。真实供应商执行留给各自后续关卡。

基线依据为 [R14-01 总报告](R14-01-project-audit.md)、[数据库](audit/database-audit.md)、[前端](audit/frontend-audit.md)、[Agent 与 Skill](audit/agent-skill-audit.md)、[测试与环境](audit/test-environment-audit.md) 及 [R13-12 验收](../review/R13-12.md)。3 个子代理第一轮分别审查前端、API、数据库与安全，前端子代理第二轮补充测试和真实 Chrome 设计。主代理独立完成源码、验收和 Git。

## 端到端协议

| 文件 | 关键函数 | 交付 |
| --- | --- | --- |
| [backend/structured_tasks.py](../../backend/structured_tasks.py) | `validate_entry_point`、`validate_request`、`build_task_snapshot`、`station_options` | 严格校验来源和现有 Schema。服务端组装版本化任务快照，保留完整参数。 |
| [backend/app.py](../../backend/app.py) | `get_conversation_state`、`_form_version`、`post_message`、`regenerate_run` | 复用既有状态、消息和运行路径。签发并验证表单凭据，继续检查 CSRF、If-Match、建议引用和所有权。 |
| [backend/agent_storage.py](../../backend/agent_storage.py) | `start`、`_insert_run`、`_run_task_fields`、`runs`、`run_snapshot`、`regenerate` | 原子保存一条用户消息、一次运行、状态版本及 SSE 事件。运行读取返回受所有权限制的快照。同请求重放原运行，参数变化冲突。 |
| [frontend/chat/chat.js](../../frontend/chat/chat.js) | `api`、`submit`、`submitTravelTask`、`assistantNode` | 表单提交明确带上来源、思考档和授权。接收正式 202，继续用现有 SSE 和运行恢复。 |
| [frontend/chat/tasks/task-home.js](../../frontend/chat/tasks/task-home.js)、[task-suggestion.js](../../frontend/chat/tasks/task-suggestion.js) | `openTask`、`mountTask`、`saveDraft`、`suggestionCard` | 使用打开时的版本。保留未提交草稿、请求 ID 和网络失败输入，恢复后依据服务端记录显示已提交状态。 |

1. 用户打开表单。浏览器请求 `GET /api/v2/conversations/{conversation_id}/state?form_type=flight_search`。来自建议时多传 `suggestion_id`。所有权和建议状态通过后，服务端返回 `form_context: {version, token}`。凭据由服务端进程密钥签名，绑定登录会话、属主、会话 ID、表单类型、建议和服务端版本，有效期 30 分钟，仅用于本次表单上下文。
2. 用户点击提交。仍使用 `POST /api/v2/conversations/{conversation_id}/messages`。带本机会话 Cookie、同源校验、CSRF、`X-Task-Form: <token>`、`If-Match: "<version>"`。建议提交另带 `X-Task-Suggestion`。普通消息和候选动作旧客户端可省略 `entry_point`，兼容推导；旧任务客户端可省略这个声明字段，但新提交仍须提供有效凭据。
3. 服务器验证 `task_type`、参数、来源及凭据。浏览器只有请求来源、任务条件、思考档和请求 ID 等声明权。请求体中任意伪造 `confirmed_at`、`schema_version` 或 `reference_version` 的字段均拒绝。正式可选思考档为 `low`、`medium`、`high`、`xhigh`、`max`，可省略并沿用本机配置。
4. HTTP 202 是 `{"run_id":"r","message_id":"m","events_url":"/api/v2/runs/r/events"}`。记录型执行 SSE 依次为 `run.started` 和 `run.completed`；run 状态对应提交完成，结果业务状态为 `task_submission/recorded`。既有 `GET /api/v2/runs/{run_id}` 和 `GET /api/v2/conversations/{conversation_id}/runs` 均可读取原快照。不能从 recorded run 重新生成供应商执行。

### 请求样例

```json
{"client_request_id":"chat-1","entry_point":"chat","text":"想去贵阳看看"}
```

```json
{"client_request_id":"flight-1","entry_point":"frontend_form","reasoning_effort":"max","task_request":{"task_type":"flight_search","parameters":{"origin":"上海","destination":"贵阳","depart_date":"2026-12-04","adults":2,"cabin":"economy","currency":"CNY","max_results":3,"nonstop":true}}}
```

```json
{"client_request_id":"rail-1","entry_point":"frontend_form","task_request":{"task_type":"rail_search","parameters":{"origin_city":"上海","origin":"shanghai-hongqiao","destination_city":"贵阳","destination":"guiyang-north","date":"2026-12-04","adults":2,"children":0}}}
```

```json
{"client_request_id":"hotel-1","entry_point":"frontend_form","task_request":{"task_type":"hotel_search","parameters":{"place_id":"jiaxiulou","check_in":"2026-12-04","nights":2,"adults":2,"rooms":1,"children":1,"child_ages":[8]}}}
```

## SQLite v4

现有 `messages` 保存用户消息与回执，`runs.request_options` 同时保存原 `task_request`、思考档等语义字段与 `task_snapshot`，`runs.result_json` 保存结构化回执，`conversation_state` 保存版本和建议状态，`run_events` 保存 SSE。沿用 `BEGIN IMMEDIATE` 和 `(owner_id,conversation_id,client_request_id)` 唯一约束。现有表、列和迁移版本保持 v4。

`task_snapshot` 示例（服务端时间示意）：

```json
{"entry_point":"frontend_form","schema_version":1,"task_type":"flight_search","parameters":{"origin":"上海","destination":"贵阳","depart_date":"2026-12-04","adults":2,"cabin":"economy","currency":"CNY","max_results":3,"nonstop":true},"confirmation":{"confirmed":true,"confirmed_at":"2026-12-02T07:00:00+00:00","source":"frontend_form"},"reference_version":0,"trip_context_id":1}
```

`confirmed_at` 从事务中的服务器 UTC 时钟取得。`reference_version` 为事务读取的会话状态版本，检查通过后版本递增。幂等比较排除服务器生成字段，完全匹配的已授权重放在当前版本检查之前返回原 run。不同日期复用同 ID、同会话已运行或其他页面抢先提交均返回 409。历史 v4 运行仍可读取原始结果，缺少快照的历史行维持原口径。会话和运行接口均按登录账户授权。

## 验收记录

| 命令或分组 | 状态 | 退出码、数量及耗时 |
| --- | --- | --- |
| `$env:PYTHONPATH='tests/travel_agent/repair'` 后 `.\.venv-flight\Scripts\python.exe -B -X utf8 -m unittest test_r14_02a_storage test_r13_structured_messages test_r13_task_handoff test_r13_routing test_r13_hotel_draft test_r13_conversation test_r11_plan test_r11_stream test_r05_skills.SkillContracts test_r05_skills.SkillChat` | PASS | 退出 0，72/72，80.616 秒。含旧 v4 运行读取、活跃运行阻塞、授权类型及会话不可跨用、原表单查询权界和提交流程。 |
| `node --check` 分别执行 `frontend/chat/chat.js`、`frontend/chat/tasks/task-home.js`、`frontend/chat/tasks/task-suggestion.js` | PASS | 退出均为 0，3/3，无失败。 |
| `.\.venv\Scripts\python.exe -B -X utf8 tests/travel_agent/repair/r14_02a_acceptance.py` | PASS | 退出 0，30/30，12.610 秒。Chrome 158.0.8127.37。内部 `start-local.ps1` 和 `stop-local.ps1` 各退出 0。 |
| `r13_workbench_browser.py <loopback> <Chrome> <out>` 与 `r13_11_suggestion_browser.py <loopback> <Chrome> <out>` | PASS | 两项各退出 0，11.725 秒与 18.304 秒。独立真实 Chrome 和正式 HTTP 路由，模型和供应商使用注入夹具。 |
| 更宽的历史测试导入 `TouristPhrasing.test_flight`、`test_hotel` | FAIL（既有） | R14-01 基线通过 `git show` 装载相同模块复跑，退出 1，0/2，1.197 秒。两条旧断言要求普通聊天时直接调用供应商，与已落地的表单建议入口冲突。旧断言保留。 |

真实端到端包含航班双击与刷新、铁路车站联动、酒店断网后同请求重试、不同请求 ID 并发得到 202/409、陈旧标签输入保留、精确重放、原 ID 改日期冲突、12 条无效载荷、3 条伪造来源或缺少凭据、4 条跨账户隔离、普通聊天航班建议、记录型任务不能重新生成。直接读取真实 SQLite 得到 5 条运行和 5 条用户消息（4 条任务记录与 1 条普通聊天），完整性 `ok`，迁移版本 4。运行内真实 model、tool 事件为 0，表单凭据从未写入 SQLite。

修复记录包括回归夹具沿用原表单凭据重放、浏览器空会话入口选择、按正式 API 的 422 分类以及 Windows 上在清理前关闭只读 SQLite 连接。正式验收结束后所有启动实例受控停止。

本阶段没有执行真实模型和供应商查询，因为本阶段仅实现任务契约。真实工作台验收使用独立临时数据目录、随机回环端口、临时账号和真实 Chrome；过程开始和停止均用项目现有脚本。注入回归可由测试工厂显式保留旧执行路径，正式 Windows 启动入口默认按本阶段边界记录任务。没有变更 Prompt、模型循环、供应商入参或迁移。

R14-02B 等待用户确认后开始。
