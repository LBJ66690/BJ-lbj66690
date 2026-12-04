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
