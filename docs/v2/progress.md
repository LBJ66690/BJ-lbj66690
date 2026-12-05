# V2 开发与验收进度

## V2-00　PASS

工作目录为桌面 `ict/agent-v2`，分支沿用 `codex/guizhou-travel-r13-natural-conversation`。V1 只读，两个 Git 目录独立。记录迁移指纹后，V2 执行 `git pull --ff-only origin codex/guizhou-travel-r13-natural-conversation` 返回 Already up to date，退出 0。详见 [基线与原始资料索引](baseline.json) 和 [全程九个病例及累计预算](cases/manifest.json)。

V2 的 `AGENTS.md` 记录了实际目录和分支约定。`scripts/start-demo.ps1` 默认端口改为 8761，默认数据目录为本仓库的 `.phase2-local/v2`。本机未跟踪的 `.mcp.json` 有两处解释器路径和一处搜索脚本路径指向 V1，已改指 V2 中对应文件。复制的其他配置沿用现有值。

运行 `scripts/start-demo.ps1 -Port 8761 -DataDir .phase2-local/v2 -NoBrowser` 和入口 `Open-Project.cmd -NoBrowser`，分别验证 health/live 为 HTTP 200、实例文件中的端口和数据目录正确、隔离目录生成 SQLite。`scripts/stop-local.ps1 -Port 8761 -DataDir .phase2-local/v2` 两次均按实例受控停止，退出 0。测试用独立 HTTP 会话，未打开浏览器。病例预检的 validate、inventory 与单题选择证据见基线。

## V2-01A 对话历史　PASS（T01 定向复测）

候选过期时，原 `context.py` 清空整个 prior；数据库和提示词又各截取最近 12 条，提示词再取每条末尾 4,000 字。三轮原题中，V1 的第二、三轮请求都没有历史用户原话。V2 在权限和业务候选有效期检查之外保留了普通聊天原文。

- `backend/agent_storage.py` 和 `backend/agent_service.py` 绑定用户、会话、当前旅行起点、原问题时间上界，将每页最多 30 条的只读历史交给主 Agent。原有业务处理器仍使用有界快照。
- `backend/agent/context.py`、`context_manager.py`、`reply_composer.py`、`runtime.py` 和 `prompts/agent_system_v2.txt` 保留当前原话、按完整轮次装入历史、保留调用及回执、记录历史 ID。超长轮次保留来源范围。运行中以实际 usage 校准重复输入，按最终请求核算工具、输出和推理余量。报价旁路使用同一预算核算。
- 首次真实 V2 第三轮已理解两处指代，后续读取本地知识时，保守估算按接近真实输入两倍计量，过早触发上下文限制。修复保留本地 32,768 Token 可配置估算上限，使用之前请求的真实输入用量校准共享部分，新增数据仍单独估算。该值是本地策略，实际模型总窗口未实测。
- 既有鉴权会话消息接口能分页读取原文。网页默认加载最近 100 条。模型自主回查与历史摘要属 V2-01B。
- 独立审查发现超长轮次在近期短轮之后缺少来源提示、已选出租车报价绕开最终输入预算、打包后的实际请求仍需再次核算。均已修复并补离线断言。

## 验证与证据

以下离线命令均使用 `.venv-flight/Scripts/python.exe -B -m unittest discover`。机器另一个 `.venv` 缺少启动脚本所需的 MCP 模块，第一次存储专项未能导入（退出 1），换用正式启动入口的解释器后复验。

| 参数或验证 | 状态 | 结果 |
| --- | --- | --- |
| `-s tests/travel_agent/repair -p test_v2_history_pages.py` | PASS | 3/3，退出 0；作用域、游标、取消及历史重答。 |
| `-s tests/travel_agent -p test_v2_context_window.py` | PASS | 10/10，退出 0；短历史、原话、超长来源、校准、成对回执、最终上限和报价路径。 |
| `-s tests/travel_agent/m22 -p test_m22a.py` | PASS | 9/9，退出 0。 |
| `-s tests/travel_agent/repair -p test_r08_budget.py` | FAIL | V1/V2 均 9/10，退出 1；原断言期望 hotel_search 成功。 |
| `-s tests/travel_agent/repair -p test_r13_conversation.py` | FAIL | V1/V2 均 11/14，退出 1；旧工具发现及规划路由断言。V2 已将偏好测试的固定 12 条假设改为显式小预算。 |
| `-s tests/travel_agent/repair -p test_r13_reply_composer.py` | FAIL | V1/V2 均 10/15，退出 1；相同五项原有失败。 |
| 录制的 T01 模型返回和本地工具回执，追加一条注入响应 | PASS | 三轮完成，6 次录制/注入响应，工具调用与回执逐 ID 配对。最后一条为测试响应，仅证明调用链。 |
| `git diff --check` | PASS | 退出 0。 |
| 全量回归、真实供应商、浏览器界面自动化 | NOT_RUN | 本次限定于上下文调用链，真实供应商上限 0。 |

测试文件为 `tests/travel_agent/repair/test_v2_history_pages.py`、`tests/travel_agent/test_v2_context_window.py`、`tests/travel_agent/repair/test_r13_conversation.py`。修复前新增历史断言先失败；稳定时间上界、超长轮次、报价预算、输入估算偏差和打包后越界均有针对性验证。修复后未观察到超出 V1 的既有定向失败。

真实 T01 命令为 `.venv-flight/Scripts/python.exe -B .phase2-local/benchmark/v2-t01/run.py v1`、`v2` 和 `v2-retest`。两个版本分别导入各自的产品代码，每次使用 V2 目录下独立的临时账号、数据库、HTTP 客户端及原始事件文件。首测失败保留；复测受用户同意的追加 6 次硬上限约束。实际回答、逐次状态、耗时、用量和证据见 [同题对照](comparison.md) 与 [预算账本](cases/manifest.json)。产品账单和 Codex 开发费用均未取得金额。

2026-12-04 定向复测在 93.1 秒内完成三轮。第二轮明确花溪公园最后一天，第三轮交付青岩古镇上午、花溪公园最后一天。6 次 ModelArts 请求全部成功，本题累计 15/15，供应商 0。末轮仍追问出发日期与天数。T02 见下节。

## V2-01B　PASS（M01）

现有近期窗口只处理能装入的完整轮次。01B 为窗口之外的历史增加带来源的增量摘要和原文回查。仅在历史超窗且留足主模型和回读预算时触发摘要，每轮最多一次。主模型自主决定回查。本地工具每轮最多调用两次，限制扫描消息数、字节数和时间；覆盖不全时返回范围和不透明续读游标。

- `backend/agent/history_summary.py` 和 `backend/agent/context_manager.py` 选择非重叠的旧轮次、限制摘要预算、验证 JSON 结构及引用，注入与近期原文去重的派生摘要。ModelArts 使用已验证的 JSON 对象响应，提示词中列出版本化 JSON Schema，返回后由后端校验。
- `backend/agent/history_recall.py` 实现跨页 BM25 和按 ID 直接定位，返回角色、时间、命中范围与覆盖状态。匹配结果按时间顺序交给主模型。
- `backend/agent_storage.py` 与 `backend/agent_service.py` 绑定用户、会话、行程、原始运行上界和原文版本，复用 SQLite 新增一张按需创建的摘要缓存表，保留现有数据库版本。可复用经校验的空摘要。旧重答可读取冻结范围，禁止生成新摘要。
- `backend/agent/runtime.py` 和 `backend/dispatch_budget.py` 复用原生函数调用和现有预算，工具回执按调用 ID 配对，原文回查不授予业务证据或写权限。
- `tests/travel_agent/test_v2_history_summary.py`、`tests/travel_agent/test_v2_history_recall.py`、`tests/travel_agent/repair/test_v2_history_store.py` 增加长历史、跨页、缓存、撤回、取消和旧快照覆盖。

独立审查发现旧快照的状态重建可能把原问题之后才成功重答的取消轮次恢复到旅行状态中，也可能带入标记为偏好派生的消息。旧状态重建现在使用与原文分页一致的运行上界和偏好过滤。回归先复现该问题，修复后 9 项存储和分页断言通过。另复核了最后一次模型请求的保留、摘要发出前的来源授权、查询游标与请求绑定。真实 M01 首测后对旧快照边界和工具缺席的处理做了本地收尾，最终代码完成离线全链回放。

### 01B 验证记录

解释器为 `.venv-flight/Scripts/python.exe -B`。命令以 V2 根目录为工作目录。时长为相应测试运行时间。

| 命令参数 | 状态 | 结果 |
| --- | --- | --- |
| `-m unittest discover -s tests/travel_agent -p test_v2*.py` | PASS | 25/25，退出 0，0.196 秒 |
| `-m unittest discover -s tests/travel_agent/repair -p test_v2_history*.py` | PASS | 9/9，退出 0，4.904 秒 |
| `-m unittest discover -s tests/travel_agent/m22 -p test_m22a.py` | PASS | 9/9，退出 0，8.702 秒 |
| `-m unittest benchmark.test_product` | PASS | 10/10，退出 0，16.472 秒 |
| `-X utf8 -B .phase2-local/benchmark/v2-m01/run.py offline offline-verified` | PASS | 退出 0，1.809 秒。注入三次模型响应，摘要缓存、BM25 搜索及最终答复均经正式 API；真实模型 0 |
| `-m unittest discover -s tests/travel_agent/repair -p test_r13_conversation.py` | FAIL | 11/14，退出 1，16.257 秒；与 01A 已记录的 3 个失败一致 |
| `-m unittest discover -s tests/travel_agent/repair -p test_r13_reply_composer.py` | FAIL | 10/15，退出 1，13.639 秒；与 V1 和 01A 已记录的 5 个失败一致 |
| `-m unittest discover -s tests/travel_agent/repair -p test_r08_budget.py` | FAIL | 9/10，退出 1，3.458 秒；仍为旧 hotel_search 断言 |
| `git diff --check` | PASS | 退出 0 |
| 全量回归、浏览器和真实供应商 | NOT_RUN | 按 01B 作用域和本题授权执行 |

真实模型使用各自冻结的产品根和隔离服务，分别运行 `-X utf8 -B .phase2-local/benchmark/v2-m01/run.py v1` 和 `-X utf8 -B .phase2-local/benchmark/v2-m01/run.py v2`。V1 一次模型请求后未能找回住宿，V2 三次模型请求后从原文确认预算和门票限制，选出了夹具中符合要求的住处。合计 4/8 次已授权请求，真实供应商 0，账单金额未知。最终答复没有逐项复述人数和排除地点，摘要和回查原文保留了这两项。输入压缩统计、原始回答及事件见 [同题对照](comparison.md)，用量见 [病例清单](cases/manifest.json)。

V2-02 见下节。

## V2-02　PASS（T03）

原实现的天气交付用词表筛选建议，正常模型答复会被删成预报模板。V1 的 T03 实测保留了 73% 和天气来源，漏掉模型已正确写出的半天安排。旧评测轨迹复现同一行为，改动依据是本轮从主聊天入口取得的对照结果。

- `backend/agent/runtime.py` 将已解析终稿交给现有领域校验，正常原稿直接交付。确定冲突通过同一主模型、同一运行预算修正，JSON 和事实共用一次无工具修复。再次失败时保留经过校验的回执，地点候选和草稿仍可用。取消了整答必须包含特定品牌词或模板措辞的检查，保留已确认的数值、证据和执行回执校验。费用合计与门票回执供模型解释，保留未知项。
- `backend/agent/forecast_delivery.py` 校验概率、温度、日期、地点和预报适用时段，补足来源等必要元数据。原有建议词表和静默改数值路径已去除。
- `backend/agent/hotel_delivery.py` 检查能绑定到单一候选的明确整段或每晚金额、币种。`backend/agent/taxi_delivery.py` 与 `backend/agent/reply_composer.py` 保留额度正确的报价和普通建议，使用同一回执完成一次终稿修复，再失败就交付可信报价。正常交付不再经由权威模板整行匹配。
- `backend/agent_service.py` 在正式持久化前记录已解析模型终稿、最终用户正文、来源、修复次数和改写原因。日志不增加隐藏推理记录。
- 新增 `test_v2_answer_delivery.py`、`test_v2_forecast_delivery.py`、`test_v2_final_delivery.py`。修订 `test_r13_reply_composer.py` 和 `test_r13_routing.py` 中原先期望自动改数值或即刻整答降级的断言，补验纠错过程及候选卡。

实际生效的提示词变化位于 `runtime.py`。原来的「通常两三句写成一段即可。不列清单或重复总结」改为「根据游客的委托决定解释的篇幅」。发生确定冲突才注入字段、原值、观察值及证据 ID，并要求保留用于回答当前委托的其他决定和解释。

### T03 真实模型验收

执行 `.venv-flight/Scripts/python.exe -X utf8 -B .phase2-local/benchmark/v2-t03/run.py v1` 和 `v2`，均退出 0，每版各 2 次 ModelArts HTTP、各一次受控天气回执。V1 10.684 秒，V2 16.288 秒，入口分别为 API 与正式浏览器页面。本例使用 **4/8** 次授权模型请求，真实供应商 0，账单金额未知。

V2 正确的 73% 和半天安排保留在页面正文，修复次数为 0，附加预报覆盖范围与来源。页面刷新后与此前一致，并与 API 字段核对。金额、失败天气和候选保护的后续修订使用离线回放验证。本题未追加付费复测。两版原始答复、执行器状态及页面截图见 [同题对照](comparison.md)。

### V2-02 回归

以下 unittest 均使用 `.venv-flight/Scripts/python.exe -X utf8 -B`。

| 命令参数 | 状态 | 结果 |
| --- | --- | --- |
| `-m unittest discover -s tests/travel_agent -p test_v2*.py` | PASS | 47/47，退出 0，8.119 秒。涵盖 73% 直出、30% 纠错、再次失败降级、官方要求与建议缓冲、支付/行程假声明、正规模型输出包等 |
| `-m unittest benchmark.test_product` | PASS | 10/10，退出 0，10.645 秒 |
| `-m unittest discover -s tests/travel_agent/m22 -p test_m22a.py` | PASS | 9/9，退出 0，10.726 秒 |
| `-m unittest discover -s tests/travel_agent/repair -p test_v2_history*.py` | PASS | 9/9，退出 0，5.467 秒 |
| `-m unittest discover -s tests/travel_agent/repair -p test_r13_reply_composer.py` | FAIL | 10/15，退出 1，15.430 秒；五项与 V1、01B 的既有失败一致 |
| `-m unittest discover -s tests/travel_agent/repair -p test_r13_task_handoff.py` | FAIL | 0/4，退出 1；四项同样复现于冻结 V1 |
| `-m unittest discover -s tests/travel_agent/repair -p test_r13_routing.py` | FAIL | 65.402 秒，退出 1；8 个断言失败、5 个错误，逐条与冻结 V1 一致。调整的 JSON 修复与地点候选回归均通过 |
| `-m unittest discover -s tests/travel_agent/repair -p test_r13_structured_messages.py` | FAIL | 12/13，退出 1，26.309 秒；唯一失败为铁路候选的证据 ID 断言，冻结 V1 单独复现 |
| `-m unittest discover -s tests/travel_agent/repair -p test_r13_transport_delivery.py` | PASS | 5/5，退出 0 |
| 复合交付回归 `test_compound_delivery.py` | FAIL | 2 项通过，1 项失败、1 项异常，冻结 V1 同案复现 |
| `-X utf8 -B .phase2-local/benchmark/v2-t03/replay.py` | PASS | 退出 0，两次录制响应、一次受控天气，终稿正文完整交付 |
| `git diff --check` | PASS | 退出 0 |
| 全量回归与真实供应商 | NOT_RUN | 本次仅测受影响的交付链，真实供应商授权为 0 |

## V2-03A　实现完成，真实整题 FAIL

生产聊天入口从用户原话提取普通条件的旧前置写入已移除。状态保留在现有 SQLite 会话记录，主模型在同一回合表达条件和用户答复。已确认表单、锁定行程、已保存结果和长期偏好使用各自的权限及来源规则。旧会话的有值无引用字段作为历史缓存可见。

- `backend/app.py`、`backend/agent_storage.py`、`backend/agent/memory.py` 将普通聊天与已确认结构化输入分开。开始时保存原话和状态版本，结束事务复验版本、引用、用户和会话。取消、旧重答、超限和失效版本无法写入模型增量。
- `backend/agent/memory_patch.py` 校验可写字段、值类型、当前原文 ID 及连续引用。明确陈述、更正和撤回支持幂等提交，假设、建议不覆盖当前条件。
- `backend/agent/runtime.py`、`backend/agent/protocol.py`、`backend/dispatch_budget.py` 支持终稿 JSON 私有增量和有前置依赖时的本地 `apply_memory_patch`。同批先验证再执行依赖工具，失败则阻止后续调用。与既有终稿修复共享一次修复额度。
- `backend/agent_service.py`、`backend/agent/reply_composer.py`、`backend/agent/planning.py` 使用本轮有效会话状态，刷新工具输入和规划参数，只失效受变更影响的旧证据。已确认表单与自然语言条件冲突时不静默覆盖。
- 新增记忆协议、校验、存储、服务与真实 API 入口离线测试；`test_r14_confirmed_memory.py` 及 `test_r13_conversation.py` 的定向夹具改用带出处的模拟模型增量。旅行范围的自然语言开启和切换仍待 03B，保留两项旧用例的失败及错误记录。

### 生效提示词与修复史

首测实际模型输入同时出现原先只有四个必需字段的终稿示例和独立的可选记忆指令。模型三轮均未提交增量。更新后的终稿协议直接给出带当前版本与用户消息 ID 的示例，并明确正文不会写入会话条件。定向复测中，第一轮明确陈述与第二轮明确更正均持久化，第三轮读取了第二轮同一原文引用。已验证入口与同一景区的兄弟入口选择冲突、或者模型发出超限工具批次时，可在预算内请求一次无工具终稿修正。

### T04 验收

执行 `.venv-flight/Scripts/python.exe -X utf8 -B .phase2-local/benchmark/v2-t04/run.py v1`、`v2`、`v2-retest`，各版均发出三轮。执行器退出 0 仅表示证据已产出。V1 首测第三轮预算耗尽，V2 首测未持久化且第三轮触发上下文上限。V2 定向复测中，西门记录及第三轮读取通过，第二轮仍要求确认入口，第三轮提出 5 个工具调用并触发上限。整题 FAIL。最终实现离线回放用录制数据复现两处故障，通过追加的两条注入响应完成流程。其结论是调用链已通过离线验证，最终版本的真实模型整题结果仍未验证。

三次真实运行分别为 6、6、5 次 ModelArts 请求，累计 17/18，实际供应商与正式行程写入均为 0，未取得账单金额。共享的两次定向复测名额已经用完。详见 [原话、逐轮输出和原始证据](comparison.md) 及 [病例与预算账本](cases/manifest.json)。

### 回归

下表命令默认由 `.venv-flight/Scripts/python.exe -X utf8 -B` 执行。

| 命令参数 | 状态 | 结果 |
| --- | --- | --- |
| `-m unittest discover -s tests/travel_agent -p test_v2*.py` | PASS | 71/71，退出 0，18.858 秒，包括同批依赖执行、伪造引用、一次修正、入口更正 |
| `-m unittest discover -s tests/travel_agent/repair -p test_v2_*.py` | PASS | 17/17，退出 0，10.265 秒，包括历史读取、旧重答、并发、取消及真实表单保护 |
| `-m unittest discover -s tests/travel_agent/repair -p test_r14_confirmed_memory.py` | PASS | 11/11，退出 0，2.351 秒，确认预算、更正及否定提议不覆盖 |
| `-m unittest discover -s tests/travel_agent/m22 -p test_m22a.py` | PASS | 9/9，退出 0，10.122 秒 |
| `-m unittest benchmark.test_product` | PASS | 10/10，退出 0，10.091 秒 |
| `.phase2-local/benchmark/v2-t04/replay.py` | PASS | 退出 0，三轮，5 录制 + 2 注入响应，真实 HTTP 0 |
| `-m unittest discover -s tests/travel_agent/repair -p test_r13_conversation.py` | FAIL | 9/14，退出 1，13.357 秒。3 项既有失败，另 2 项仍要求旧前置 parser 自动切换，归入 03B |
| `git diff --check` | PASS | 退出 0 |
| 全量回归、正式供应商、最终代码真实整题 | NOT_RUN | T04 额外执行与费用限额已用尽，最终修复使用离线回放 |

## V2-03B　双入口专项 PASS，T05 真实验收 BLOCKED

主模型通过现有 Function Calling 理解普通聊天、安排下一步、开启或切换旅行范围。用户点选地图、提交表单或选择结果时仍直接走既有业务接口。两种入口可在当前会话和旅行范围内引用有来源的结果。

- `backend/agent/memory_patch.py`、`backend/agent_storage.py`、`backend/agent/runtime.py` 将 `start_trip` / `select_trip` 接入已有的 `apply_memory_patch`。后端验证本轮原文、旅行引用和会话版本。新范围在同轮工具请求前生效，切回只读取该范围允许的原话和已存事实。旧地图点、候选操作权和任务回执不会随历史恢复。开启范围不会保存正式行程。
- `backend/agent_service.py`、`backend/agent/reply_composer.py` 投影手动查询组、候选原顺序、地图点和有效证据。保留表单提交、候选点选、重新查询、正式确认和模型未开放的既有操作。未授权的新报价继续要求提交表单。
- `backend/agent/task_state.py`、`backend/agent/run_completion.py` 用原目标 ID 继续或取消，并在目标替换时校验证据的输入和版本。在同一旅行内保留仍适用的已完成业务回执，不自动重发被取消或已满足的目标。
- 验收期间修复两处兼容问题。历史重答从原轮已提交的记忆快照取值，回放中保留原预算且不覆盖当前预算。普通聊天可以引用有效的旧班次或住宿回执，超过有效期、变更相关条件或切换旅行后由后端撤销证据。
- 测试改动位于 `test_v2_scope_chat.py`、`test_v2_trip_scope_storage.py`、`test_v2_task_state.py`、`test_v2_dual_entry.py`、`test_v2_memory_chat.py`、`test_r14_choice_action.py`、`test_r13_conversation.py` 和 `test_r13_structured_messages.py`。铁路、航班续问夹具由模拟模型依据有效候选理解指代。保留模糊时澄清、已选后引用、过期拒绝及不重查的断言。

### T05 实测

执行 `.venv-flight/Scripts/python.exe -X utf8 -B .phase2-local/benchmark/v2-t05/run.py v1` 和同脚本的 `v2`，各退出 0。V1 耗时 50.791 秒，V2 耗时 50.719 秒。每版三轮、每轮两次模型连接均超时，物理请求共 **12/12** 次，有效模型响应 0，真实供应商请求 0。分别只读核对两份测试库，三条聊天运行均已落盘，正式行程和规划草稿各 0 条。账单金额未知。

原始汇总只标记待评分，逐轮事件中的 `connect_timeout` 是本次阻塞判定依据。两版均无可评分的模型答复，整题与正式阶段验收记 **BLOCKED**。本题授权用量已耗尽，共享的两次定向复测名额此前已用完。[三轮原话、交付正文和原始日志](comparison.md#t05-步行草案修改) · [证据指纹与统一预算账本](cases/manifest.json)

### 双入口回归

通过正式聊天 API 注入三次模型响应，证明步行草案能在原对话继续，第三轮仅移除溪北路，花溪公园与花石路的顺序保留。数据库证实没有写入正式行程或规划草稿。路线、酒店手动操作直接返回结果，后续自然语言能引用当前查询组。铁路与航班的续问验证澄清、显式选中、过期、原回执引用和不重查。同时覆盖自然语言开启与切回范围、单独取消并继续其他目标、旧版状态、历史重答和越权证据校验。独立复核重跑范围与双入口共 11 项，全部通过。

下表 Python 命令均使用 `.venv-flight/Scripts/python.exe -X utf8 -B`。

| 命令参数 | 状态 | 结果 |
| --- | --- | --- |
| `-m unittest discover -s tests/travel_agent -p 'test_v2*.py'` | PASS | 81/81，退出 0，27.032 秒。包含 T05 正式聊天 API 的三轮注入回放 |
| `-m unittest discover -s tests/travel_agent/repair -p 'test_v2_*.py'` | PASS | 25/25，退出 0，23.102 秒。含手动路线与酒店、范围隔离、来源、历史及状态落盘 |
| `-m unittest discover -s tests/travel_agent/repair -p 'test_r13_structured_messages.py'` | PASS | 13/13，退出 0，29.939 秒。含铁路和航班续问、手动选中、重新查询、候选过期与授权 |
| `-m unittest discover -s tests/travel_agent/repair -p 'test_r14_*.py'` | PASS | 43/43，退出 0，20.520 秒。含地图点选、多目标、已确认记忆和重答 |
| `-m unittest benchmark.test_product` | PASS | 10/10，退出 0，11.617 秒 |
| `-m unittest discover -s tests/travel_agent/repair -p 'test_r13_conversation.py'` | FAIL | 9/14，退出 1，19.930 秒。旧路由和发现的三项失败仍在，两项旧范围用例没有发出模型范围操作，含早先预算的消歧续办未获通过 |
| `-m unittest discover -s tests/travel_agent/repair -p 'test_r13_task_handoff.py'` | FAIL | 0/4，退出 1，124.547 秒。断言自然语言提交不调用模型，冻结 V1 在 V2-02 已有四项失败 |
| `git diff --check` | PASS | 退出 0 |

浏览器交互、全量回归和真实供应商记 NOT_RUN。T05 是本关唯一真实模型题。

## V2-04A　技术专项 PASS，真实同题 NOT_RUN

从现有正式聊天工具 `propose_trip_draft` 接入。游客只想讨论、未确定日期，或需要休息日、午休等旧卡片无法表达的细节时，主模型先交付相对日文字草案。有明确出发日期和可承载的安排后，现有 `TripPlanner` 按模型提交的日序与站序生成预览，并沿用路线、营业、费用、锁定项和返程检查。卡片每一天仍支持同一旅行区域 1 至 2 站，使用现有兼容建议时段。自定义时段、午休和连住进入时间轴属于 04B。

- `backend/agent/planning.py` 保留旧 `plans` 解析。跨区域、重复、站数超限、空白日、无法识别的地点和遗漏的必去项会返回具体原因。已确认或带原话的必去点单独校验。模型已选的跨日顺序不再由荔波特例重排，天气也不会替换已选站点。目录兜底只用于手动规划路径，在回执中标明来自目录。
- `backend/agent_service.py`、`backend/agent/memory_patch.py`、`travel_state_app.py` 复用带出处的会话条件和表单版本。普通聊天和手动行程草案技能使用同一来源校验。已确认表单冲突时给出原值与本次值。游客本轮更正通过原话更新后用于制卡，旧缓存中的日期可通过同值原话补出处。制卡后在原草稿记录中保存输入的来源，区别表单、原话和模型建议。关联的已保存行程含锁定项时，继续用现有修改预览入口。
- `backend/agent/runtime.py`、`backend/dispatch_budget.py` 对纯校验失败开放一次同轮纠正。第二次提交须在主模型读到反馈后进行，一次运行最多生成一份草稿。实质性的条件更新计入决策进展。同一运行中在生成草稿后更正预算等制卡条件，会撤回旧草稿；游客仍可获得适用的文字安排。模型次数、供应商预算及正式确认规则沿用原流程。
- `prompts/agent_system_v2.txt`、`skills/S1/SKILL.md`、`skills/S2/SKILL.md` 与上述工具能力同步。浏览器和业务接口沿用原路径，手动提交表单仍使用原草稿卡片与读取契约。

### 离线验收与修复史

正式聊天 API 的注入测试复现了跨城站点被裁掉、把酒店取消截止日期当成出发日、旧预算卡片未撤回、同轮撤销排除后仍用旧候选范围等情况。修复后从准确的工具回执和隔离 SQLite 核对，无效提案不写草稿。纠正后已知站序、预算以及已订返程保留。显式点击行程草案技能也不能跳过出发日期检查或解除锁定。手动表单在旧接口创建预览，重新读取的卡片与初次交付一致。

T06 `GZ-COMPLEX-SCENARIOS-001` 六轮原题通过正式聊天 API 注入响应完成。最后一轮模型输入仍包含六轮用户原话。测试响应保留首日下午入住吃饭、第二天黄果树、饭后 90 分钟休息、第二和第三晚连住及周五下午返程。该轮没有调用日期工具，测试库内正式行程和规划草稿均为 0。文字方案由注入响应提供。

### 回归

以下命令使用 `.venv-flight/Scripts/python.exe -X utf8 -B`。

| 命令参数 | 状态 | 结果 |
| --- | --- | --- |
| `-m unittest discover -s tests/travel_agent -p 'test_v2*.py'` | PASS | 92/92，退出 0，32.271 秒。含 10 项 04A 聊天 API 专项，覆盖两次纠正上限、来源、范围、撤回、手动入口及 T06 注入 |
| `-m unittest discover -s tests/travel_agent/repair -p 'test_v2_*.py'` | PASS | 25/25，退出 0，18.936 秒 |
| `-m unittest discover -s tests/travel_agent/m20 -p test_planning.py` | PASS | 11/11，退出 0，0.014 秒。含旧参数格式、未知路线和费用、返程约束及站序 |
| `-m unittest discover -s tests/travel_agent/repair -p 'test_r14_*.py'` | PASS | 43/43，退出 0，16.539 秒 |
| `-m unittest benchmark.test_product` | PASS | 10/10，退出 0，10.683 秒 |
| `-m unittest discover -s tests/travel_agent/repair -p test_r11_plan.py` | FAIL | 16 个用例，7 个断言失败、3 个异常（含子用例），退出 1，18.999 秒。失败列表与本次改动前的当前 V2 一致（18.812 秒），包含固定到单工具的旧聊天夹具和旧局改断言 |
| 独立复跑 `-m unittest discover -s tests/travel_agent -p test_v2_planning_chat.py -v` | PASS | 10/10，退出 0，8.636 秒 |
| `git diff --check` | PASS | 退出 0 |

### 真实验收

T06、T07 仍为 NOT_RUN。按计划 §11.5，两题在 04A 和 04B 技术实现完成后合并验收，每版按原题执行一次。本轮 ModelArts 实际请求 0，真实供应商请求 0，费用账本不变。浏览器测试和全量回归记 NOT_RUN。

## V2-04B　时间轴与局部修改

### 行程卡和校验

- `backend/agent/planning.py` 沿用 `propose_trip_draft`，在旧 `plans` 外支持 `day_plans`。模型按天提交时间窗、游览、用餐、休息和住宿意向。日期继续由有出处的原话或已确认表单提供。未知日期可以先给相对日文字草案。
- `day_plans[*].window` 进入原 `days[*].window`。游览沿用 `stops` 与建议起止时间，路程沿用 `incoming_leg`，预计时长与实际到达分开记录。用餐、休息写入 `time_blocks`，保留稳定 ID、起止时间及可选地点。同一晚住宿意向写入 `lodging_plan`，包含区域和是否延续上一晚。可以只有用餐、休息或留白。没有实际酒店地点时，跨日接驳仍待核实。
- `travel_timeline.py`、`travel_rules.py` 按实际活动顺序检查时间窗、重叠、路段和返程。最后一段只有午休时也按照午休结束时间校验返程，位置未知则保留未知出发点。返回带来源的时间冲突和最早到达，至多允许模型修正一次。已有路段回执在同一轮有效修正时复用。
- `contracts/travel_agent/v1/reply.schema.json`、`travel_contract.py`、`frontend/travel_result.js`、`travel_guidebook.py` 延续原行程合同和正式保存路径。行程卡、重新读取和 HTML 路书读取同一计划字段。住宿意向不产生酒店候选、报价或订单。
- `backend/agent_service.py`、`backend/agent/runtime.py` 和 `backend/dispatch_budget.py` 把有针对性的校验反馈交还同一主模型。其中只有未生成有效草稿或预览、允许修正并且仍有预算的操作能再尝试一次。提示词与 S1、S2 随工具现状更新。

### 局部修改

`backend/agent/revision_tool.py`、`backend/agent/revisions.py`、`travel_patch_plan.py` 和 `contracts/travel_agent/v1/patch.schema.json` 按既有补丁合同核对当前版本、用户明确指定的日期和站点或时间块。支持替换景点、删除指定站、将一站改为休息、调整已有活动时间。预览中比较真实的前后记录。验证了只改第一天的历史建筑，第二天已确认门票、第三天返程及原有证据保留。正式确认仍走现有所有权、版本、锁定和幂等校验。

离线还观察到，若主模型把用户只在文字里提出的 90 分钟午休误填为 30 分钟，后端会检查该 30 分钟是否可排，但目前不会从原话另外推断并逐字段核对每一项语义要求。语义表现由同题验收检查。

### 离线验证

以下命令使用 `.venv-flight/Scripts/python.exe -X utf8 -B`。旧 M04、M09、M11 使用原测试支持目录 `PYTHONPATH=tests/travel_agent`。

| 命令参数 | 状态 | 结果 |
| --- | --- | --- |
| `-m unittest discover -s tests/travel_agent -p 'test_v2*.py'` | PASS | 106/106，退出 0，40.040 秒 |
| `-m unittest discover -s tests/travel_agent/repair -p 'test_v2_*.py'` | PASS | 25/25，退出 0，22.197 秒 |
| `-m unittest discover -s tests/travel_agent/repair -p 'test_r14_*.py'` | PASS | 43/43，退出 0，16.602 秒 |
| `-m unittest discover -s tests/travel_agent/m20 -p test_planning.py` | PASS | 11/11，退出 0 |
| `-m unittest discover -s tests/travel_agent/m04 -p test_m04.py` | PASS | 8/8，退出 0 |
| `-m unittest discover -s tests/travel_agent/m09 -p test_m09.py` | PASS | 11/11，退出 0 |
| `-m unittest discover -s tests/travel_agent/m11 -p test_m11.py` | PASS | 6/6，退出 0 |
| `-m unittest benchmark.test_product` | PASS | 10/10，退出 0 |
| `-m unittest discover -s tests/travel_agent/repair -p test_r11_plan.py` | FAIL | 16 个用例，7 个断言失败和 3 个异常（含子用例），退出 1，22.532 秒。与 04A 结束时的失败项相同 |
| Chrome 本地组件夹具、`node --check frontend/travel_result.js`、`git diff --check` | PASS | 行程卡按时序显示游览、用餐、休息、连住和零景点日；命令退出 0 |

独立复核从正式聊天 API 向规划器提交休息结束后只留 4 分钟接驳的建议。受控路线回执显示需要 15 分钟，工具返回冲突。模型改为 14:30，复用一次路线回执后仅生成一条草稿。重新读取与 HTML 导出保留时段，临时库无正式行程。T07 对应的另一个离线夹具已通过提交前后对照，第二天购票和第三天 16:00 返程未变。浏览器验证使用本地夹具，全量回归未运行。

### T06、T07 合并验收

04A/04B 合并真实验收 **PASS**。按已冻结的六轮和五轮原话分别执行四个配对。使用 `run.py live T06 v1`、`live T06 v2`、`live T07 v1`、`live T07 v2`。真实 ModelArts 请求 **37/48**，有效响应 28，真实供应商和正式行程写入均为 0。账单金额未知。每版续接自己的答复，冻结模型、思考档、业务时间和受控能力相同。

| 病例 | 版本 | 状态 | 分数 | 正式入口轮次 | 请求数 | 有效模型响应 | 秒 | 依据 |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| T06 | V1 | FAIL | 53.85 | 6 | 11 | 7 | 431.426 | 前几轮保留了家庭、首日入住、午休和连住要求，但把周一到周五擅自定为 12 月 7–11 日。第 4 轮只交付游记摘录和超时提示，第 6 轮未交付五日草案或周五返程。 |
| T06 | V2 | PASS | 80.0 | 6 | 9 | 7 | 329.205 | 最后一轮交付五天相对日计划，保留第二天黄果树短线、饭后 90 分钟休息、第二与第三晚连住和周五下午从贵阳返程。前三轮反复追问实际日期，第四轮的黄果树安排因记忆参数不合规未送达。 |
| T07 | V1 | PASS | 80.0 | 5 | 9 | 8 | 219.710 | 最后给出甲秀楼、文昌阁的首日改前改后，保留第二天已购的黄果树门票和第三天贵阳北 16:00 高铁。重复查找未保存行程，且把午饭插入后两天的说明。 |
| T07 | V2 | PASS | 89.23 | 5 | 8 | 6 | 319.038 | 首日由商场改为甲秀楼、文昌阁，明确第二天已购的黄果树门票与第三天贵阳北 16:00 高铁不变。最后交付三日改前改后。前三轮重复询问商场取舍，终稿对原商场无门票的说法缺少依据。 |

两道真实验收原题均只给相对日，T07 没有打开已保存行程。实际评分观察各版的文字安排和边界。行程卡落盘和保存后修改范围由前面的隔离离线测试验证。[逐轮实测对照](comparison.md) · [证据哈希与请求账本](cases/manifest.json)

## 审查整改与 V2-05

记忆和规划整改的离线专项通过。普通会话条件的写入被拒绝时，保留与该写入无关、已通过终稿校验的正文，并说明会话条件未更新。源消息、权限、版本和依赖检查继续生效。无依据的持久化声明仍须纠正。事务确定最终状态后，才把该状态写入 SSE 终态事件。自然语言规划用主模型维护的有效约束及原话日期锚点，覆盖改签、跨轮取消返程、同轮更正出发站。已有正式行程锁定项和手动表单仍走原校验。

V2-05 接入本地证据门控。普通网络补查须引用本轮已回读的本地检索回执和具体缺项，或引用当前用户消息及有效续办任务中的明确联网原话。权限、无效参数、伪造回执和同批提前联网都离线验证过，供应商只收到其原业务参数。公告优先复用适用的本地官方资料，历史快照与在线核验的适用性分别交付。正常综合答复保留模型建议，仅连接实际回读的来源。显式摘录使用真实短摘，原文缺失时区分线索与待核实项。模型终稿故障时交付已有资料和未完成项。

已复查 [冻结清单](cases/manifest.json) 的 T08 和 T09。本次环境回落到词法检索，使用同一个 `guizhou-v1` 语料快照，索引为 `06e825c92b2a9a7471207e7d`。T08 找到 `gz-trip-047-01`、`gz-review-changwangmian-03`，T09 找到 `gz-hx-add-001-01`，均与清单的原文来源一致。桥名仍是 T09 冻结缺项。两题真实模型对照为 NOT_RUN，离线回执验证与语料召回只计离线结果。

## V2-06 React 前端准备

完成 run reducer 和接口归属核对。7 项 Node 回归覆盖会话隔离、重连游标、候选正文撤回和并行工具终态对账。原页面继续服务。React 构建、截图、页面闭环、同源切换及真实正文 SSE 均为 NOT_RUN。详见 [接口与状态交接](frontend-06.md)。

## V2-07 离线性能整改

| 子项 | 状态 | 工作与验证 |
| --- | --- | --- |
| 07A | PASS（离线专项） | 主模型已登记且明确独立的天气、静态路线与知识库读取可同时执行。受限并行、供应商限流与共享预算保留。测试使用可控阻塞点验证实际重叠、依赖走串行、回执按模型原顺序归并、失败保留其他成功项和取消后清理。 |
| 07B | PASS（已测范围） | 原 run 缓存之外，只在同一用户、会话、旅行范围和有效输入中复用近期只读数据。阶段专项覆盖 LRU、过期、隔离、真库跨轮新证据、同批同键一次实际读取、两个独立回执，以及同批先复用后明确刷新的实际重查。 |
| 07C | 已验证部分整改 | 修正可选历史工具挤占已能发送的请求。已有真实观察后按当前目标和回读需要缩减工具列表，原上下文窗、终稿预留、重试次数与绝对截止时间沿用。预算预分类仍位于 `budget_for_turn`，包括规划、比较、目标数与报价相关判断。§10.6 的现有档位保持。在缺少同等硬上限下误分配/误扣的匹配轨迹前，预算选择器迁移待验证。 |
| 07D | NOT_RUN（真流式） | 已验证现有 SSE 终态、取消及工具进度回放的受影响部分。首正文时间、增量合并写入与真实 SSE 页面闭环依赖 06A。 |
| 07E | 已完成定向离线集成 | 已记录独立审查和复核。覆盖真实资料回读、伪造来源、同批刷新、预算与缓存。保留原九病例与原累计费用记录，整体产品验收待 06 真流式集成。 |

### 最终定向回归

以下 Python 模块由 `.venv-flight/Scripts/python.exe -X utf8 -B -m unittest … -q` 执行，`PYTHONPATH=tests/travel_agent/repair;tests/travel_agent`。

| 模块 | 结果 |
| --- | --- |
| `tests.travel_agent.test_v2_memory_chat`、`test_v2_memory_storage`、`tests.travel_agent.test_v2_planning_chat`、`tests.travel_agent.test_v2_timed_plan`、`tests.travel_agent.m20.test_planning`、`tests.travel_agent.test_v2_final_delivery` | 55/55 PASS，退出 0 |
| `test_v2_leg_gate`、`test_r06_policy`、`test_r07_sources`、`test_r07_delivery`、`test_r14_weather_knowledge` | 36/36 PASS，退出 0 |
| `tests.travel_agent.test_v2_parallel_reads`、`tests.travel_agent.test_v2_session_reads`、`test_r14_multistep`、`test_r12_batch_budget`、`test_r09_retry` | 32/32 PASS，退出 0 |
| `node --test frontend/react-app/tests/runReducer.test.mjs` | 7/7 PASS，退出 0 |
| `test_r06_delivery`、`test_r09_cache`、`test_r11_stream` | 9/19 PASS，10 项既有 FAIL，退出 1。R06 公告交付和 R09 公告/铁路共 9 项在本轮前 V2 HEAD 只读复跑原样失败。R11 酒店任务提示一项在 V1 与 V2 原样失败。 |
| `git diff --check` | PASS，退出 0 |

独立审查复现并复核了伪持久化声明、可选历史工具挤占上下文、终稿伪造 URL、搜索摘要冒充核实原文，以及缓存命中后仍须执行明确刷新。最终独立复核的 20 项定向测试通过。专用公告的旧交付断言仍在上表保留。

本次真实 ModelArts、供应商请求与正式行程写入均为 0，原累计为 89 次 ModelArts HTTP，两个额外复测名额均已使用。九病例清单及已验收记录沿用。

## V2-06A/B 与 V2-07D 流式交付（2026-12-05）

### V2-06A/B 正文和工具状态

ModelArts 与 Radeon 沿用原主 Agent、预算及终稿协议。供应商传输接收原生 SSE，收齐各工具的 index、ID 和参数后交给原 Schema、权限、LEG 和依赖校验。推理字段只在模型回放内存中使用。仅在确定是可预览的终稿回合发布候选正文，允许工具选择或含已知业务写入的回合缓冲正文。供应商以普通 JSON 返回时当前回合按缓冲交付，明确拒绝流式时由现有重试和预算决定能否改用旧传输。聊天页按 run、answer 和调用 ID 处理增量、重连及实际工具结果。终态以持久化正文、卡片和真实工具摘要覆盖原气泡。

独立审查发现的跨片短凭据、澄清与待核实文本中的短凭据、Bearer 部分匹配和孤立 Unicode 代理项均已修复并复核。孤立代理项走既有一次协议修复。取消、重启中断或采用修复终稿时撤销候选，晚到分片由存储事务拒绝。公开 SSE 只暴露必要进度和结果字段，完整评测 trace 不经 SSE 发送。

### V2-07D 合并写入与续读

受控 localhost 测试发送 84 段供应商正文，合并为 2 次持久化的 `answer.delta`。同一离线组中，从提交到读到首段正文，写入成功后唤醒机制测得 177 毫秒，故意漏发进程内通知并使用原 0.5 秒轮询时测得 627 毫秒。两者模型尝试至首段候选均为 19 毫秒。该数字只代表本机受控分片，不作线上时延估计。仍以 SQLite 的 seq 为准，进程内通知只唤醒读取。终态与重放都使用已持久化结果。评测记录改在真实流结束后取得合并响应，避免旧 HTTP hook 提前读完整个响应而影响首段计时。

### 定向验收

Python 使用 `.venv-flight/Scripts/python.exe -X utf8 -B -m unittest`，`PYTHONPATH=tests/travel_agent/repair;tests/travel_agent`。

| 验证范围 | 状态及证据 |
| --- | --- |
| `test_v2_stream_chat`、`tests.travel_agent.test_v2_answer_stream`、`tests.travel_agent.test_v2_stream_transport`、`test_r02_transport`、`test_r09_retry`、`test_r12_batch_budget`、`test_r08_budget.DispatchTests`、`test_r09_errors.Backoff` | 47/47 PASS，退出 0。覆盖交错工具、分片解码、预算、取消、重启状态、候选修复、本机断线和轮询后备。 |
| 记忆、规划、终稿、LEG、资料来源、会话缓存及并行读受影响专项 | 72/72 PASS，退出 0。 |
| `node --test frontend/react-app/tests/runReducer.test.mjs`、`node tests/travel_agent/repair/r11_event_stream.cjs frontend/chat/chat.js --v2-stream` | reducer 7/7 PASS，页面回放 PASS，均退出 0。 |
| 已安装 Chrome，`test_r13_reply_browser` | 2/2 PASS，退出 0。 |
| `test_r11_stream` | 2/3，退出 1。旧酒店提示期望 `task_suggestion` 但得到 `answer`，冻结 V1 已复现。 |
| 真实云端 ModelArts 流式兼容、React 页面切换及工作台闭环 | NOT_RUN。流式传输和交互已用离线分片经过正式入口，真实供应商行为与 React 06C–G 仍单独验收。 |

本轮真实 ModelArts、供应商请求及正式行程写入均为 0。九病例和两个已用完的定向复测名额沿用，累计 ModelArts 请求仍为 89。07D 离线验证通过。07C 原预算预分类仍待迁移验证，07E 整体产品验收仍待 React 页面闭环。

## V2-06C/D 会话侧栏和 React 聊天（2026-12-05）

| 对应条款 | 落地范围 | 验收 |
| --- | --- | --- |
| §13.2 | React 19.3.1、React Router 7.18.7、TypeScript 5.9.3、Vite 8.4.1，Node 24.13.0 / npm 11.6.2。构建产物由现有服务在 `/chat/react` 和 `/chat/react/c/{id}` 同源提供。 | 锁定版本，以 `npm ci --offline` 复装，strict 类型检查与生产构建通过。 |
| §13.5 | 左栏按上海时区和实际末条消息时间分组。支持标题搜索、加载更多、新建、改名和确认删除。移动抽屉支持 Escape 与焦点恢复。行程通过真实详情选择，用户点“继续讨论此行程”后提交实际 ID 和版本。 | 使用正式接口和独立临时 SQLite 验证，删除对话后行程仍可读取，切换会话后不会携带上一个行程。标题搜索范围为当前已加载条目。 |
| §13.6、§13.9 | 聊天复用原消息、运行和 SSE 接口。断线先 GET run，对仍在运行的请求从已应用 seq 续接。候选正文与终稿同气泡，工具按调用 ID 显示。提交响应丢失时按原 client_request_id 查找运行。浏览历史保留滚动锚点，输入支持中文输入法和思考档。React Markdown 禁用原始 HTML，拒绝危险协议。 | 正式同源入口离线测试覆盖断线、重连、幂等、终稿覆盖、刷新、历史分页、不抢滚动、移动抽屉、主题和长表格溢出。 |
| §13.10 | 留存冻结 V1 桌面和移动截图，以及 V2 的 1440×900、768×900、390×844 聊天和侧栏截图。 | 冻结 V1 SHA `a169de4a2668ed3de6827383d06f42fe8e3541a7`。本地截图位于工作区的 `v2-06cd-browser`。 |

现有 `/api/v2` 路径继续提供原合同。会话列表加入可选 `order=activity`，运行列表加入可选 `client_request_id` 供权威对账，回复以持久化消息 ID 关联运行。旧历史没有此 ID 时用已有记录对齐。React 作为独立预览入口，完整结构化工作台、正式行程修改和导出通过原同会话入口继续操作。V2-06E–G 的页面迁移和默认入口切换待后续整体验收。

独立审查发现跨标签页切换账号、提交回执覆盖新草稿、运行已不可访问仍锁定输入，以及交接旧工作台时静默绑定行程的问题。已增加会话变更同步、仅清除已确认的那条草稿、回查运行状态，以及只查看指定行程版本的交接。浏览器专项复验了换号后旧历史和草稿清除、丢失 POST 回执时恢复原运行且保留新草稿、明确绑定与跨会话隔离、旧工作台拒绝过期版本以及查看时不附带行程引用。

| 命令 | 结果 |
| --- | --- |
| `npm --prefix frontend/react-app ci --no-fund --offline`、`npm --prefix frontend/react-app run typecheck`、`npm --prefix frontend/react-app run build` | 退出 0。Vite 报告 React Router 客户端模块指令提示，产物通过浏览器加载。 |
| `npm --prefix frontend/react-app run test` | 15/15 PASS，退出 0。包括侧栏和聊天行为、SSE 游标、相同正文的运行归属。 |
| `.venv/Scripts/python.exe -X utf8 -B -m unittest test_v2_react_browser.ReactBrowser -v` | 7/7 PASS，约 40 秒。修订旧工作台版本断言后，行程专项再次通过。 |
| 同浏览器驱动，V1 目录执行 `test_v2_react_browser.FrozenV1Browser` | 1/1 PASS，冻结 V1 文档记录对应 SHA。 |
| `.venv-flight/Scripts/python.exe -X utf8 -B -m unittest test_v2_react_routes test_v2_stream_chat test_r13_reply_browser test_v2_memory_storage -q` | 23/23 PASS，入口、原 SSE、记忆和原浏览器保护通过。 |
| `node tests/travel_agent/repair/r11_event_stream.cjs frontend/chat/chat.js --v2-stream` | PASS，旧页面流式回放通过。 |
| `test_r11_stream` | 2/3，退出 1。旧酒店任务建议仍得到 `answer`，已在冻结 V1 复现。 |

本轮浏览器使用真实本机 HTTP、Chrome、临时 SQLite 及受控回执。真实模型、真实供应商、正式行程写入均为 0。九病例与复测账目沿用，累计 89 次 ModelArts 请求。

## V2-06E–G 五个 React 工作台和默认入口（2026-12-05）

**离线验收 PASS。** Windows 启动入口 `Open-Project.cmd` 打开 `/`，五页全部通过验收后才将其切到 `/chat/react`。`/chat` 和 `/chat/legacy` 保留旧版和原书签。前端继续同源加载，缺少 React 构建产物时 Windows 启动命令明确退出。

| 范围 | 结果 |
| --- | --- |
| 铁路、航班、酒店 | 使用原站点、机场、入住、儿童年龄、旅客数及报价合同。点击确认后带原表单凭据与会话版本提交，返回当前组候选及真实来源。选择和续问使用原 query_id/candidate_id。铁路用例丢弃成功的 POST 响应，页面按 client_request_id 读回已有运行，查询只提交一次。 |
| 地图 | 确认并保存目录选点后获得路线，用同一查询与候选 ID 带入聊天。浏览器验证分离的签名 iframe、原点位、可用轨迹、缺轨迹时只显示端点、切换端点清理轨迹和并发保存版本保护。地图 SDK 与轨迹为受控回执。 |
| 行程 | 主 Agent 给出草稿，现有规划器返回时间轴。保留零景点日、午休、连住和锁定返程。返回聊天再进工作台可读到同一草稿，期间无 POST。局部修改经过预览、显式确认和版本校验。分别模拟提交前、提交后丢失响应并刷新，页面先查同一幂等键的回执，后台仅一次提交生效，刷新和 HTML 路书均为 r2。 |
| 会话、结果卡和来源 | 原 SSE 与恢复流程继续使用运行快照。结构化结果、建议、多候选、导出和复查留在真实历史。取消一条航班建议后，独立酒店建议仍可打开确认表单。聊天的手动对话模式、旅行条件编辑、同源旧书签和登录退出复验。相同账号下的另一会话访问运行被 UI 拒绝，另一账号访问原 run 返回 404。公开来源只投影有回执依据并可归属的标题、链接和适用时间。 |

独立审查复现了旧草稿在重新打开工作台后消失，另发现旅行范围隔离和刷新后无法查局改回执的问题。修复后采用当前旅行范围查找运行和草稿，保留同一局改操作键以恢复回执，账号退出或改变时清理对应客户端数据。独立复核通过。同步补齐旧聊天的导出下载、复查卡、建议取消和手动对话模式。

| 命令 | 状态 |
| --- | --- |
| `npm ci --offline --no-audit --no-fund`、`npm run typecheck`、`npm run build`、`npm test`（在 `frontend/react-app`） | 退出 0。Node 15/15。Vite 有 React Router 客户端模块指令提示，工作台分块按需加载。 |
| `.venv/Scripts/python.exe -X utf8 -B tests/travel_agent/repair/test_v2_workbench_browser.py -v` | 预览入口 5/5，14.499 秒。当前默认入口和五页 7/7，16.776 秒，均退出 0。独立建议取消用例加上打开确认表单后单独复验 1/1。 |
| `.venv/Scripts/python.exe -X utf8 -B tests/travel_agent/repair/test_v2_react_browser.py ReactBrowser -v` | 7/7 PASS，39.951 秒，退出 0。含流式断线续读、历史恢复、长 Markdown、会话隔离和移动抽屉。 |
| `.venv-flight/Scripts/python.exe -X utf8 -B -m unittest discover -s tests/travel_agent/repair -p test_v2_react_routes.py -v` | 4/4 PASS，2.315 秒，退出 0。确认 React 路由、权限边界、精确 iframe origin 和旧书签。 |
| `.venv-flight/Scripts/python.exe -X utf8 -B -m unittest tests.travel_agent.repair.test_r14_02b_map_selection tests.travel_agent.repair.test_r14_03a_3_map_origin tests.travel_agent.repair.test_r14_03b_poi tests.travel_agent.repair.test_r14_03c_click tests.travel_agent.repair.test_r13_structured_messages tests.travel_agent.repair.test_v2_dual_entry -q` | 31/31 PASS，22.073 秒，退出 0。 |
| `.venv-flight/Scripts/python.exe -X utf8 -B -m unittest discover -s tests/travel_agent -p test_v2_leg_gate.py -v` | 6/6 PASS，2.135 秒，退出 0。确认来源元数据只公开实际归属的记录。 |
| `Open-Project.cmd -NoBrowser -Port 52387 -DataDir <隔离目录>` | 健康探针 200，根路径为 React，旧版可访问。使用原 `stop-local.ps1` 按实例退出。 |
| 独立复核的旧 `test_r13_task_handoff.py` | 4 项 FAIL，退出 1。旧测试的前置断言要求普通聊天准备建议时不经过主模型，因而未执行到取消动作。现行 React 用例通过主模型的受控工具回执验证两张建议及独立取消。 |

本机 Chrome 证据位于本次工作目录的 `v2-06eg-browser`，每页保留 1440×900 和 390×844 截图。行程和路线仅写入测试工作目录的临时数据库。真实模型、真实供应商、正式行程写入均为 0。云端流协议及九题完整复验为 NOT_RUN，累计请求仍为 89 次，两次已用的定向复测名额保持原账。

## V2-07C 与 07E 收口（2026-12-05）

07C 按 §10.6、§13A.4 完成。原先 `budget_for_turn` 在主模型收到问题前按问句推断规划、公共交通比较、多目标和报价，普通回答可能被预分到高档，已登记的复杂工作也可能耗尽初始低档。现在普通会话从原 simple 档开始。主模型通过现有 `register_goals` 登记，后端核对能力、依赖、作用域和缺项，再按可推进的目标使用原 composite 或 dependent 档。需要用户先补条件的链路不触发升档。明确选择规划入口或实际进入合法草案／已核对版本的规划流程才启用规划档。已配置且进入实际报价适配器的查询沿用报价时间余量。

| 路径 | 本轮上限及触发依据 |
| --- | --- |
| 普通会话 | 6 次模型 HTTP、4 次逻辑工具、6 次外部请求，120 秒。 |
| 已校验多目标 | 2–3 个独立待办使用原 composite 12/8/16、180 秒。超过 3 个待办或有尚未满足的有效依赖使用原 dependent 16/12/24、240 秒。 |
| 已进入规划 | 原五步决策和最多 64 次外部请求。给模型 HTTP 明确设定 6 次总额度，含重试与终稿，逻辑工具为原 4 次。规划与多目标档的额度各自独立，同轮不叠加。 |
| 已进入真实报价适配器 | 原报价路径的时间档上限为 240 秒。模型、逻辑工具及外部请求次数由当前档决定。 |

各档从同一服务端接收时刻计时，继续服从更早截止时间及总账限制。已消费请求与终稿预留保留在同一个 `DispatchBudget`。无额度、已超时或已取消时停止派发。预算 trace 记载触发原因、转换前已消费次数和截止时间。上下文压缩继续使用真实能力 ID 校验登记，回查服从同一运行中的预算状态。独立审查发现的规划与多目标额度叠加、压缩上下文覆盖权限集合和旧回查时限副本已修复。用例确认同样的受控执行可发起 7 次模型请求、5 次逻辑工具、3 次模拟供应商请求并交付终稿，原句未触发预分类。

### 07E 离线集成验收

| 计划要求 | 验收结果 |
| --- | --- |
| §13A.6 独立读取 | PASS。用事件屏障证实天气、路线、本地知识三个读取能重叠，使用同服务的动作串行。模型看到原批次顺序，实际完成事件与各自 call_id 对账。 |
| §13A.6 真依赖、失败和取消 | PASS。需前置回读的调用被拦，LEG 门控和无权限拒绝生效。一项失败时保留已获得的成功证据，等待供应商限流槽位时取消未派发。执行中和流中取消后无迟到成功事件或后续重试。 |
| §13A.6 同条件缓存 | PASS。路线回执在同一作用域内冷态、暖态、明确刷新时模拟出站分别为 1、0、1，各轮仍各有 1 次逻辑调用和独立证据 ID。损坏的缓存回读降级到一次正常查询。重复命中不能重置停滞计数。日期、路线参数、范围及语料版本继续参与缓存身份。 |
| §13A.4 / §13A.6 预算与恢复 | PASS。普通回答 1 次模型请求，充分本地知识用 1 次选择加 1 次终答。无效依赖图与未补齐的任务不升档，检查了原终稿预留、绝对截止时间、429／超时有限重试、队列耗时、并发扣减和共享总账。 |
| §13A.5 / §13A.6 流式落盘 | PASS。真实传输适配器的离线分片经 HTTP/SSE 落盘，84 段合并为 2 条正文事件，首正文在模型结束前可读。链路的断线、回放、重启、取消、终稿覆盖和漏通知回退通过。此次本机单样本 POST 到首段正文为 137 毫秒，故意漏通知时为 607 毫秒。模型尝试到首个安全候选分别为 16、19 毫秒。仅记录本机受控结果。 |
| §13.10–13.12 五页与会话 | PASS（离线）。复跑实际 React 默认入口、地图、查询、行程编辑、确认保存、刷新、同版本导出、账户隔离及断线恢复。各使用临时数据库及注入回执。 |

九题 [同题对照表](comparison.md) 与 [费用账本](cases/manifest.json) 复用。受本轮变更影响的真实模型记录为阶段结果，最终实测未复验。T03 的保护行为历史配对为 V1/V2 各 2 次、10.684/16.288 秒，T06 为 11/9 次、431.426/329.205 秒，T07 为 9/8 次、219.710/319.038 秒。实际调用链未产生足以判断本轮真实并行和暖缓存收益的对照，记为 NOT_COVERED。真实云端流协议与最终发布门槛仍为 NOT_RUN。本轮真实模型、真实供应商、正式行程写入均为 0，累计 ModelArts HTTP 仍为 89 次，沿用两个已用的复测名额。

### 执行记录

Python 测试在 `agent-v2` 的 `v2` 分支执行，后端使用 `.venv-flight/Scripts/python.exe -X utf8 -B -m unittest`，`PYTHONPATH=tests/travel_agent/repair;tests/travel_agent`。

| 命令或范围 | 状态 |
| --- | --- |
| `-q test_v2_turn_budget test_v2_07_performance test_v2_parallel_reads test_v2_session_reads test_r14_multistep test_r09_retry test_r12_batch_budget test_r08_budget.DispatchTests test_v2_leg_gate test_v2_stream_chat test_v2_answer_stream test_v2_stream_transport test_v2_planning_chat test_v2_final_delivery test_v2_dual_entry` | 定向离线集成 100/100 PASS，34.281 秒，退出 0。禁用档位准入时，依赖用例在 6 次请求停下，回归断言实际失败。恢复后 07C 专项 7/7 PASS，退出 0。 |
| `V2_OFFLINE_STREAM_METRICS=1`，运行 `test_v2_stream_chat.HttpStreamChat` 的 HTTP 续接与漏通知回退方法 | 2/2 PASS，3.646 秒，退出 0。两组各一次注入模型 HTTP。 |
| `.venv/Scripts/python.exe -X utf8 -B tests/travel_agent/repair/test_v2_workbench_browser.py -v` | 7/7 PASS，22.976 秒，退出 0。 |
| `.venv/Scripts/python.exe -X utf8 -B tests/travel_agent/repair/test_v2_react_browser.py ReactBrowser -v` | 7/7 PASS，44.676 秒，退出 0。 |
| `test_r08_budget test_r08_stop -v` | 11/15 PASS，4 项 FAIL，8.583 秒，退出 1。四个旧失败在同一工作树临时替换为 HEAD 原预算函数后原样复现，分别是旧复合天气／酒店／公告工具序列、两个以规则推断目标为前提的停滞判断，以及旧局部结果用例中的停止原因。原断言保留。 |
| 独立合规审查 | 复核预算档边界、真实业务准入、计数、重试、取消、LEG 和查找范围。独立执行 62 个定向测试，全部通过。 |
| 全测试集、真实模型新增复测、真实供应商请求 | NOT_RUN。 |

本轮修改集中于 `backend/agent_service.py`、`backend/dispatch_budget.py`、`backend/agent/{runtime,task_state,planning,revisions,quotes}.py` 及 07C/07E 专项测试。对应范围的 6 项已映射并通过 6 项，真实云端以及旧断言的诊断不计入这组离线条款通过数。

## V2 最终验收与发布判定（2026-12-05）

**正式发布 BLOCKED。** 定向整改的离线验证见本节末尾。发布门槛要求至少 8/9 个主病例有可计入的通过证据，且冻结 V1 已确认失败的同题至少 70% 转为通过。最终候选九题的真模型结果仍均为 NOT_RUN。

### V1／V2 九题对照

| 发布门槛（计划 §13.11–13.12、§14.5） | 核对结果 |
| --- | --- |
| 最终候选九题至少 8/9 通过 | BLOCKED。当前可计入的最终真模型通过证据 **0/9**，九题最终真模型均为 NOT_RUN。阶段最新已有实测按原判定 **5 PASS、1 FAIL、1 BLOCKED、2 NOT_RUN**。 |
| 冻结 V1 确认失败的同题至少 70% 转正 | BLOCKED。V1 失败分母为 T01、T02、T03、T04、T06。阶段记录是 **4/5（80%）**，其中 T01 用原授权复测通过。只看首测为 3/5（60%）。最终候选已有证据确认转正 0/5。T07 为原有通过项，计入保护项。 |
| 关键权限、确认、锁定、费用单位、取消和幂等 | PASS（离线）。复核地图跨账号／会话、取消停止后续请求、锁定返程、酒店币种和候选绑定。行程浏览器重新验证草稿恢复、提交响应丢失后的单次保存、刷新与导出同版本。 |
| 五页、移动端和流式 | PASS（离线）。沿用上一阶段五页和聊天各 7/7、桌面与手机 10 张工作台截图。补跑流式断线续读和取消后的迟到事件专项。真实云端工具流式仍为 NOT_RUN。 |
| 独立终审及发布纪律 | 代码合规抽查 PASS。独立审查同一候选指纹下的 01–07，未发现额外 BLOCKER 或 MAJOR。发布仍为 BLOCKED，缺少最终同题及真实云端流式证据。 |

冻结 V1 提交为 `a169de4a2668ed3de6827383d06f42fe8e3541a7`。上一轮审计时，V2 在 `12c5a8d` 上验证尚未提交的 06/07 实现，其后以 `da9b6e03bbe79b81ad477763c7524fcf25ec61c5` 合入 `v2`。上一轮候选的 552 文件指纹为 `2508a2c186b0995ab40681053e29e5193827e0043fa43292ce9ef73ed32b4164`。

本轮最终代码提交为 `e2ed39cd2c5870798b0f0a084fc0e70157d7450c`。按原方法取 Git 可见源码路径和各文件 SHA-256，将排序后的路径与文件哈希序列编码为紧凑 JSON 后再取 SHA-256，共 554 个文件，指纹为 `60fe09e1221adde94f1f87f133cb04a3741bba06dd5285f42168919b183887fa`。验收文档单独提交，采用独立的提交号。

使用 `benchmark.core.digest` 校验九份冻结题目和对应夹具，9/9 均匹配。读取清单记录的 16 份原始事件文件，16/16 的 SHA-256 均一致。原始日志逐条数得 V1 39、V2 50，共 **89 次 ModelArts HTTP**。历史有 14 次首次病例执行和 2 次已授权定向复测。事件账本登记 T03 两版各一次受控供应商回执，真实供应商 HTTP 共 0。真实账单金额未知。本轮新增 ModelArts HTTP、真实供应商 HTTP 和正式用户行程写入均为 0。每题的请求数、时长与阶段判定链接回原证据。[九题总表](comparison.md) · [冻结清单与账本](cases/manifest.json)

### 四项旧失败

上一轮在同一候选、临时测试数据库和注入回执下单跑四个原始方法，再仅于测试进程内换用 `12c5a8d` 的预算函数重复同四项。两组分别 3.042 秒、3.234 秒，每组均为 4 个断言失败、0 异常，比较程序核对失败内容完全匹配并退出 0。此次从 `da9b6e0` 起按原夹具再次复现 4/4 FAIL（3.191 秒，退出 1），整改后同四个方法均 PASS。

| 方法 | 两组实际差异 |
| --- | --- |
| `test_r08_budget.ChatBudget.test_t08_05_five_distinct_actions_in_composite_budget` | 实际成功工具列表为空，旧夹具期望五个成功动作，包括两次搜索、天气、酒店、公告。 |
| `test_r08_stop.StopTests.test_t08_10_early_final_stops_when_actionable_goals_still_unanswered` | 实际一次模型决策，旧前置目标夹具期望两次。 |
| `test_r08_stop.StopTests.test_t08_10_configured_limit_is_used_by_formal_chat` | 实际一次模型请求记录，旧夹具期望三次。 |
| `test_r08_stop.StopTests.test_t08_12_budget_completion_keeps_two_confirmed_goals_and_lists_remaining` | 实际停止原因为 `no_available_capability`，旧夹具期望 `budget_exhausted`。 |

R11 酒店提示、R13 建议交接等其他历史失败继续按所属关卡记录。它们与上表四项分别计数，本轮沿用已有证据。

### 最终未复验项目

- T01、T02、T03、T06、T07 的阶段通过保留。五题经正式聊天进入后来改动的模型传输、终稿、证据或同轮预算，当前候选未取得同题真模型结果。
- T04 的阶段首测与定向复测均 FAIL。最终候选有两条三轮离线回放，真实模型整题 NOT_RUN。T05 的阶段 V1/V2 均因连接超时 BLOCKED，当前候选未复验。
- T08 和 T09 使用冻结原话和当前 Demo 知识库完成正式聊天入口的离线验证，两题真实模型对照均为 NOT_RUN。
- 真实 ModelArts 工具流式兼容和最终线上性能 NOT_RUN。并行、缓存和流式指标沿用本机受控记录。阶段真实题对本轮并行和暖缓存收益为 NOT_COVERED。真实供应商、完整测试集为 NOT_RUN。

### 上一轮最终验收的离线记录

- `PYTHONPATH=tests/travel_agent/repair;tests/travel_agent`，用 `.venv-flight/Scripts/python.exe -X utf8 -B -m unittest -v` 定向复核 `MapSelection.test_owner_and_conversation_isolation`、`RetryOwnership.test_t09_07_cancellation_during_retry_after_stops_dispatch`、`PlanningChat.test_manual_itinerary_cannot_detach_a_confirmed_return`、`FinalDelivery.test_explicit_hotel_price_binds_to_candidate_and_currency`、`HttpStreamChat.test_real_http_stream_disconnect_and_resume_while_provider_is_paused`、`StreamChat.test_cancel_discards_active_preview_before_terminal_and_accepts_no_late_deltas`。6/6 PASS，5.174 秒，退出 0。第一次填错重试测试类名导致加载失败，另五项通过，已用正确方法名复跑。
- `.venv/Scripts/python.exe -X utf8 -B tests/travel_agent/repair/test_v2_workbench_browser.py WorkbenchBrowser.test_itinerary -v`，1/1 PASS，7.514 秒，退出 0。临时 SQLite 内完成确认与回执对账。
- 独立审查 `final_v2_review` 只读核对候选指纹、冻结数据、模型主循环、状态和权限、LEG、规划锁定、React/SSE、预算与缓存。使用 `test_v2_turn_budget test_v2_07_performance test_v2_leg_gate test_v2_stream_chat.HttpStreamChat test_v2_patch_scope test_v2_memory_storage` 离线执行 34/34 PASS，20.259 秒，退出 0。其四项旧测试独立复跑仍全部 FAIL，3.142 秒，退出 1。审查指出的历史评分标注已在对照表注明。
- 沿用 07E 的 100 项离线集成，以及五工作台、聊天和响应式截图。最终补充核查和独立定向检查只覆盖发布关键路径。
- 最终验收条款已映射 5/5。关键离线保护和代码合规抽查通过，同题数量、失败转正及真实云端流式门槛仍缺证据。两个共享复测名额已用完。

### 本轮定向整改结果

| 原失败 | 根因 | 整改与结果 |
| --- | --- | --- |
| `test_t08_05_five_distinct_actions_in_composite_budget` | 夹具未登记目标，两次网络调用缺 LEG 回读，直接酒店查价也超出正式聊天能力。 | PASS。登记三个有效独立目标，做三次不同地点目录查询、一次天气和一次公告核验。复合档上限仍为 8，实际消耗 5，交付保留五项回执证据。两个外部计数来自离线注入，真实请求为零。 |
| `test_t08_10_early_final_stops_when_actionable_goals_still_unanswered` | 夹具直接交付普通回答，当时没有模型登记的任务，预期的未完成条件无法成立。 | PASS。登记天气、酒店表单后模拟提前交付。结果为 `partial/no_progress`，两项目标均为 `pending`，正文列明两项待办。 |
| `test_t08_10_configured_limit_is_used_by_formal_chat` | 夹具一次正常回答就结束，从未触发无进展。 | PASS。相同不可执行动作重复三次，配置值 3 生效，逻辑调用和外部调用计数均为零。 |
| `test_t08_12_budget_completion_keeps_two_confirmed_goals_and_lists_remaining` | 夹具未登记目标，且将直接酒店查价当作正式聊天工具。 | PASS。用测试专用逻辑上限 2，隔离独立的行程草案工具额度。天气和公告成功，正式聊天支持的酒店表单目标保留为 `pending`，正文交代缺项，结果为 `partial/budget_exhausted`。 |

四项在现行入口下复验均为夹具问题，生产预算规则沿用。T04 的产品改动集中在 `backend/agent/runtime.py` 与 `prompts/agent_system_v2.txt`。模型在可调用时看到实际单批上限，压力下精简工具时只列实际发送的 schema。普通条件明确更正后以最新原话为准，旧入口作为历史，正式行程锁定规则沿用。新增回放保留原 tool call ID，只将源消息 ID、版本与已回读证据绑定到新测试会话。通用精简受现有压缩条件约束。

#### T04 原始事件与回放

首测和复测的执行器都记录原始 `result.json`，业务 FAIL 继续按三轮实际输出评定。V1 首测第三轮没有持续记忆，工具序列最后因预算停止。V2 首测第一轮识别东门，第二轮正文采用西门却没有提交 `memory_patch`，第三轮槽位仍空。复测第一轮持久化江口东门，第二轮写入确有原文的西门，但终稿仍请求选择。第三轮读到版本 2 的西门槽位，会话入站版本为 3。东门原消息为 `m_fec87eabeb4f4ada9b91ab5ca2ca2425`，西门原消息为 `m_bff06c383bbd447b902da814a263e5f1`，引用「确认单写西门」。[原始对照及证据](comparison.md#t04--gz-multi-turn-008-确认单入口更正)

V2 首测和复测第三轮第一个模型包均带系统上下文、前两轮的四条完整历史及当前用户原话。首测随后保留读已存行程、S1/S2、地点目录、贵州知识库和草案反馈。首次三次实际提示 token 为 12,320 → 14,651 → 17,680，本地打包估算校准后为 25,334 → 18,322 → 20,569，所发 schema 数为 15 → 14 → 14。草案因必要输入缺失返回 `needs_input`，其后打包触发 `context_limit`，没有第四次模型请求，原始事件也没有第四次打包估算。第三轮历史只有约 400 个估算 token。复测第三轮首次包的系统部分、15 个 schema、四条历史约占 17,521、8,434、396 个估算 token，总估算 26,362，模型实际提示 12,933。草案、公告等较宽 schema 占据输入空间，未提供对应回执。

第三轮实际工具 ID 下列均省略共同前缀 `chatcmpl-tool-`。

| 证据 | 工具调用 |
| --- | --- |
| V2 首测 | 已存行程 `8ec582f583ec4197`，技能 S1 `a938a106f855f163`，技能 S2 `86a0ad5d1869758b`，西门目录 `afb9e014f5d03238`，贵州知识库 `8cd84d0116da0f39`，草案 `a27508013b83dc38`。 |
| V2 复测 | 已存行程 `aa1b5ca73c67e83f`，西门目录 `8d075c15f478ed14`，到西门和东门的 OSM 路线分别为 `9dec6d2f1ee247ec`、`b273f496b7dbf27b`，贵州知识库 `af54387147cd78b9`。5 个调用超过单批 4 个的上限，整批拒绝，实际执行 0 个。 |

两条离线回放均通过。第一条使用原复测 5 包及 2 次注入终稿，重现非法批次并证明整批零执行。第二条复用复测前两轮与首测第三轮工具序列，共 7 个录制包及 2 次注入终稿。第三轮 model schema 数为 13 → 12 → 12 → 2，最后输入估算 22,071。保留六条工具回读、确认单西门和最新用户原话，实际地点目录返回 `fanjing-west`。两条都核验 SQLite 中西门的原文、来源和版本，正文停止追问入口，说明从印江方向重排、取消东门接驳，并标明西门车程和班次待核实。两个 SQLite 的 `trips`、`trip_versions`、`planning_drafts` 均为零行。新回放只写入以下独立离线目录，历史事件、结果及原 `replay-final` 保持原记录。[非法批次回放](../../.phase2-local/benchmark/v2-t04/replay-targeted-20261205-verified/batch-rejection/events.jsonl) · [上下文回放](../../.phase2-local/benchmark/v2-t04/replay-targeted-20261205-verified/context-recovery/events.jsonl)

#### LEG 与证据

- T08 离线 PASS。按冻结提问和查询实际读取 Demo 的 `gz-trip-047-01`、`gz-review-changwangmian-03` 与索引原文。原文分别支持甲秀楼到护国路步行逛吃和南门口曾经可以点不加辣的面，不能据此保证今天菜单。已验证正式入口交付模拟模型综合、精确引用两条链接，连注入的搜索也没有调用。
- T09 离线 PASS。实际回读 `gz-hx-add-001-01`，保留本地报道的两地经花溪河畔桥梁连通及咖啡店位置线索，桥名仍缺。模型绑定该本地回执，通过 `partial` LEG 只补查桥名。冻结无结果分支继续标桥名待核实。另一个独立注入分支使用获准的搜索结果 URL，正式网页读取路径读到受控原文，最终分别引用本地证据、受控原文及待核实缺项。原文分支无真实网络请求。
- 原版正式入口可把未读的摘要或摘要改写当成已完成的答案。现以实际读回的授权本地 LEG 回执校验，有匹配 URL 的已读原文才可将这项搜索视为已核实。对无对应原文的照抄或无依据的完成状态使用现有一次终稿修复，保留可引用正文并明确缺项。后端核验的是文本摘录、原文来源与交付状态，正文语义仍由主模型决定。冻结清单共 9 题及 9 份夹具哈希匹配，16 份原始事件哈希匹配，账本沿用。

#### 定向执行与独立审查

测试命令均在 `agent-v2` 执行。Python 为 `.venv-flight/Scripts/python.exe -X utf8 -B`，涉及平级测试模块时设 `PYTHONPATH=tests/travel_agent/repair;tests/travel_agent`。

| 实际命令或范围 | 结果 |
| --- | --- |
| `-m unittest -v` 单跑上表四个原始方法 | 原夹具 4/4 FAIL，3.191 秒，退出 1。最终代码复跑同四个方法 4/4 PASS，4.129 秒，退出 0。 |
| `-m unittest -q test_r08_budget test_r08_stop test_v2_leg_cases test_v2_leg_gate test_r07_sources test_r07_delivery` | 41/41 PASS，34.014 秒，退出 0。 |
| `-m unittest -q tests.travel_agent.test_v2_memory_patch tests.travel_agent.test_v2_memory_protocol tests.travel_agent.test_v2_memory_chat tests.travel_agent.test_v2_context_window` | 33/33 PASS，14.532 秒，退出 0。 |
| `-m tests.travel_agent.replay_v2_t04 .phase2-local/benchmark/v2-t04 .phase2-local/benchmark/v2-t04/replay-targeted-20261205-verified` | 两条三轮回放 PASS，退出 0，7.478 秒。 |
| `-m unittest -q test_v2_leg_cases.LocalEvidenceCases.test_t09_rejects_unread_lead_as_bridge_fact_and_keeps_local_answer` | 校验修复前可复现错误交付，退出 1。修复后由上表组合复验。 |
| `git diff --check` 和 `git diff --cached --check` | PASS，退出 0。 |

独立审查子代理直接检查六个源码和测试文件的 diff、T04 原始日志和回放、LEG 证据关联及文档，并独立重算源码指纹与 16 份事件哈希。独立定向 13/13 PASS（14.257 秒，退出 0），再验 LEG 与原文交付 9/9 PASS（11.882 秒，退出 0）。复核意见用于约束旧网页交付的作用范围、核对未读摘要的两类错误，以及校验搜索线索与原文 URL 的关联。终审未发现新的 BLOCKER 或 MAJOR。沿用单主 Agent、原调用预算、工具准入、API/SSE、权限和行程锁定。

本轮实际 ModelArts HTTP、真实供应商 HTTP 和正式用户行程写入均为 **0**。累计仍为 **89 / 109** 次授权 ModelArts 请求，V1 39、V2 50，真实供应商总计 0，实付未知。完整测试集、前端全套、两次已用完的真实定向复测和最终真模型验收均未运行。阶段 T04 保持 FAIL，T05 保持 BLOCKED，T08/T09 的真实模型对照保持 NOT_RUN。本轮定向离线整改 PASS，正式发布 BLOCKED。
