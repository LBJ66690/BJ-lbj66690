# R13-13：统一 Agent 主入口（A/B/C 三个子门禁）

- 状态：`PENDING`
- 当前执行子阶段：`13A`
- 分支：`codex/guizhou-travel-r13-natural-conversation`

## 目标

普通聊天和前端复杂任务表单必须进入同一个 `run_agent()` 主循环。表单只提交用户确认的参数；模型读取任务上下文、选择 Skill、调用工具、读取工具结果并生成最终回答。不能存在第二套“表单直连供应商+固定摘要”执行系统。

## 13A：只读完整调用链审计（先做，不改源码）

### 必查文件和函数

- `backend/app.py::post_message`：`text`、`task_request`、`result_action`、`skill`、reasoning 参数验证；run/SSE/regenerate/cancel 入口。
- `backend/agent_storage.py::start`、`can_send_without_model`、`_local_answer_available`、`regenerate`、`finish`。
- `backend/agent_service.py::ChatService._run`：从入口到每个 return 的完整分支；内部 `structured()`、`query_tools()`；`task_request`、`flight_guidance()`、`memory.candidate_opinion()`、`task_requests()` 等所有提前返回。
- `backend/agent/runtime.py::run_agent`：`native_specs()`、模型循环、tool_calls、结果回填、final 解码、repair、stop/fallback。
- `backend/agent/form_queries.py::execute_query`、`query_summary`、`flight_guidance`、`resolve_action`、`selected_result`。
- `backend/agent/reply_composer.py::messages`、`compose`、`grounded_text`、`query_delivery`、`quote_draft`。
- `backend/agent/context.py::text_only_intent`、`context`。
- `backend/agent/chat_conditions.py::structured_intent`、`task_requests`、`structured_parts`、`suggestion_inputs`。
- `backend/agent/memory.py::candidate_opinion`、偏好和候选上下文读取。
- `backend/skills/runtime.py::skill_index`、`read_skill`；`backend/skills/registry.py::load_registry`、`load_runtime_registry`。
- `skills/manifest.json` 的 S1-S9、E1-E7。
- `frontend/chat/tasks/task-home.js::openTask`、`readTask`；`task-suggestion.js::suggestionCard`；各表单 `prompt()`/`parameters()`。
- `backend/providers/radeon_runtime.py::turn`、`backend/providers/modelarts_runtime.py::_body`。

### 13A 必须产出

新增 `docs/architecture-correction/audit/R13-13A-call-graph.md`：
1. 普通聊天、自然语言复合请求、航班/铁路/酒店/地图表单、候选追问、regenerate、模型不可用的调用图。
2. `ChatService._run()` 每个提前 return 表：触发条件、是否调用真实模型/供应商、assistant_text 来源、是否覆盖模型答案。
3. 所有模板、固定摘要、正则语义分类、句式白名单接管点。
4. 所有模型真实调用点、模型 final turn 的定义。
5. 16 个 Skill 的文档/Schema/能力/入口/测试状态，不得把 readable 说成 executable。
6. 与目标架构冲突的旧测试。
7. 13B 的精确函数级实施顺序。
所有结论带当前 HEAD 的文件、函数和行号。

### 13A 验收

- 所有消息入口和提前返回均已追踪，无遗漏。
- 所有绕过 `run_agent()` 的自然语言回答均列出。
- 区分安全校验和不合理的语言接管。
- 16 个 Skill 状态逐项核实。
- 输出可执行的 13B 修改计划。
- Git diff 为空；本子阶段没有源码修改。

13A 完成后：更新本文件 13A 状态、README；只提交审计报告；推送并汇报，等待用户确认后才做 13B。

## 13B：统一普通聊天与表单进入 run_agent()

### 精确修改位置

**`backend/app.py::post_message`**
- 保留 `structured_tasks.validate_request()`、所有权、If-Match、suggestion ID、幂等和版本校验。
- API 层不直接调供应商、不生成用户回答。

**`backend/agent_storage.py::start`、`can_send_without_model`、`_local_answer_available`**
- 保留事务、权限、幂等、版本和任务参数持久化。
- 正常聊天/查询/建议/候选追问不能因为本地缓存或 flight guidance 可用而跳过模型。
- 缓存只作为模型可读的历史观察，不得冒充本轮执行。
- 纯取消/状态控制可以不调用模型，但不得生成伪装的自然语言 Agent 答案。

**`backend/agent_service.py::ChatService._run`**
- 将原始问题、历史、记忆、已验证 task_request、候选引用/result_action、Skill hint、预算、权限组装为统一 AgentRequest。
- 移除 `if task_request: return structured(...)` 的独立回答路径。
- `structured()` 若保留，只能校验/规范化参数和构造上下文，不得执行独立 Agent。
- `flight_guidance()`、`candidate_opinion()` 不得在主 Agent 前直接生成自然语言答案；其可信事实转成模型可读的观察上下文。
- 所有需要回答的分支进入统一 `run_agent()`。
- 候选有效期、会话/旅行 scope、权限仍在服务端核验。

**`backend/agent/runtime.py::run_agent`**
- 接收经过服务端校验的 task_request、result_action、selected_candidate_context/task_context（具体签名按 13A 审计确定）。
- 普通聊天和表单共享 messages、真实 model.turn、tool_calls、结果回读、final decode、事件 trace。
- 表单参数注入模型上下文，标明用户确认状态/来源。
- 不允许 task_request 存在就跳过模型。
- 模型缺失时明确 MODEL_UNAVAILABLE。

**`backend/agent/form_queries.py::execute_query`**
- 保留/拆分参数规范化、工具发现、供应商适配、`cards_for()`、地图数据和候选卡构造。
- 不再作为独立自然语言执行入口；供应商调用必须经过 Agent 授权工具分派层。
- `query_summary()` 退出正常成功答复主链。

### 13B 测试

- 普通聊天调用统一 run_agent。
- 航班/酒店/铁路/地图表单都调用同一个 run_agent，且模型上下文含完整已确认参数。
- 选中候选追问调用模型，历史证据进入上下文。
- 缓存命中仍由模型阅读并回答。
- 模型不可用时不能返回模板成功答复。
- 未授权 task_type、伪造 candidate ID、过期版本、跨会话 suggestion 被拒绝。
- 取消、幂等、重复提交、并发版本冲突回归通过。
- 修改旧测试：凡断言“表单/追问模型调用为 0”改为验证真实 Agent 路径；保留权限和安全断言。

### 13B 通过标准

普通聊天、表单和候选追问都进入同一 run_agent；参数准确进入模型；所有安全回归通过；没有模板伪装成功。

## 13C：真实模型最小闭环门禁

使用实际 Provider/Model ID，通过正式消息 API 执行：
1. 普通闲聊；
2. 航班表单；
3. 酒店表单；
4. 已选候选追问。

每轮保存 model.started/model.responded；表单轮必须有模型决策→真实工具调用→工具结果回读→模型 final turn。候选追问可不调用新供应商，但必须由真实模型读取历史 evidence 后回答。

| 场景 | 必须证据 |
|---|---|
| 闲聊 | >=1 次真实模型请求，供应商调用 0 |
| 航班/酒店表单 | 真实模型请求、对应真实工具调用、结果回读、后续 final 模型响应 |
| 候选追问 | >=1 次真实模型请求，历史观察/evidence 可追踪 |
| 模型不可用 | 0 次模型调用，明确错误，不允许模板成功答复 |

Mock、fixture、缓存模型不计入真实模型数量。若模型工具调用和 final answer 分属不同回合，必须证明事件先后关系。

## 每个子阶段的提交和汇报

13A、13B、13C 分别独立更新状态、提交和推送。每次聊天汇报：修改函数、调用链变化、测试通过/失败数、真实 Provider/Model ID、模型/工具/回读/final 事件、reply_source、commit SHA、远端 HEAD、遗留问题。全部通过后才允许 R13-14。
