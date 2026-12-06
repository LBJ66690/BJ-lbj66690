# V3 开发进度

## V3-00 独立目录和基线

基准 HEAD 为 `7595df8409723cfe7f1ce194d84d4ad9c2a2c428`。在 `C:/Users/谭友俊/Desktop/ict/BJ-lbj66690-v3` 使用 `v3`。初始化内容为 `docs/v3/`，此阶段无业务函数改动。

进入 V3 前，用 `git ls-remote origin refs/heads/v2 refs/heads/v3` 核对远端，用 `git diff --no-ext-diff HEAD -- backend/agent/runtime.py tests/travel_agent/test_v2_memory_chat.py` 的字节流计算已归档补丁的 SHA-256，并用 `Get-FileHash -Algorithm SHA256` 验证本地运行时与真实浏览器报告一致。核对退出码均为 0。详见 [基线](BASELINE.md)。

离线产品测试 NOT_RUN，真实浏览器四组 NOT_RUN。ModelArts、真实供应商与正式行程写入增量均为 0。首个提交只包含 V3 文档与空模型账本。V3-01 将在独立目录应用补丁并复验。

## V3-01 终稿、记忆和知识检索修复

阶段起点为 `02a0b7e99b2b38a786f0c5b7f28d9f91d13be843`。工作目录为同一独立 V3 checkout。本阶段移植 V2 已核对的两文件补丁，随后修复以下行为。

- `backend/agent/runtime.py` 的 `run_agent` 以同一组有效 Schema 打包、发送并校验。离线复现中的终稿从工具选项为 `none` 但仍传 2 个 Schema，改为工具字段为空并保留用户原话和本地回执。无用 Schema 的预算为 0。
- `backend/agent/context_manager.py` 的打包从实际候选计算提示词、工具、证据、当前消息和历史分项。传输预算继续以实际物理出站的 `max_tokens` 计量。ModelArts 正常请求维持已有 5,696 上限，仅在截断修复使用一次有界的低推理模式，显式关闭思考仍沿用关闭设置。截断工具不执行。 [华为云 MaaS 标准 API V2](https://support.huaweicloud.com/model-call-maas/model-call-019.html)
- `memory_patch.py` 的模型 Schema、`protocol.py` 的终稿说明和确定性校验使用字段专属类型。地点集合继续保存为原有字符串格式，保留来源、版本、锁定和事务校验。失败值可确认到字段级，详见 [脱敏证据](evidence/memory-invalid-value.md)。
- `knowledge.py` 的 `KnowledgeBase.search` 保留工具传入的显式查询范围，以被查询事实判断时效。真实 V2 原句离线复现从跳过改为本地 1 项命中。检索状态与证据状态经 `ObservationStore` 单独送给模型。终稿会修复无证据的官方缺席断言或把历史资料当现况的说法。普通 LEG 补查拒绝未执行的本地检索，真实查过但无命中仍按原权限流程核验。

离线联合验证 95 PASS，退出码 0，耗时 25.599 秒。现有 Python 3.13 环境从 V3 根目录运行，`PYTHONPATH=tests/travel_agent/repair;tests/travel_agent`。仅复用原本机两项 stdio 工具的入口路径配置，离线用例的模型、天气与路线回执由测试夹具提供。

```text
python -X utf8 -B -m unittest -q test_v3_final_delivery test_v2_answer_delivery test_v2_final_delivery test_v2_memory_chat test_v2_context_window test_r02_transport test_v2_stream_transport test_v2_memory_patch test_v2_memory_protocol test_v2_leg_gate test_v2_leg_cases test_r14_weather_knowledge test_v2_memory_service
```

独立审查复查 16 PASS，退出码 0，清除了混合查询和 LEG 准入问题。旧 `test_r02_loop.LoopTests.test_t02_07_final_repair_reuses_observation` 在分支基线同样失败，断言要求显式字符串 `none`，实际请求省略无工具终稿的 `tool_choice`。未执行全量历史回归。ModelArts、真实供应商及正式行程写入增量均为 0。P0 真实验收 NOT_RUN。

## V3-02 专业工具按需披露

阶段起点 `7b9200a91f334989c3bfacb3a18477f8192fe520`。修改 `backend/tools/capabilities.py` 的目录与发现校验，以及 `backend/agent/runtime.py` 的初始可见工具集、请求打包、披露事件和终稿阶段。服务入口把用户显式选择的行程模式传给运行时，保留直接草案入口。

普通聊天从实际可用的知识库、地点解析、天气和必要控制工具开始。专业目录只描述可授权能力，必填字段以模型实际 Schema 为准。单次最多发现五项，每轮最多两次。工具定义从后续请求起可见，按当前请求的实际可见集合校验。重复发现不重复暴露，发现不会执行供应商。上下文不足时去除未提供工具的目录和提示，最后尝试零 Schema 打包。普通问候可以在单次 L0 请求直接完成。模型读完资料后选择结束时，独立终稿只带用户原话、有效条件和回执。

在 V3 checkout 复用已安装 Python 和本机离线 MCP 测试夹具。联合定向测试分组为 47、35、28 项，分别耗时 9.653、28.812、22.757 秒，退出码均为 0。增加仅有发现工具的上下文边界后，V3 专项 14 项通过，退出码 0。主要命令如下。

```text
python -X utf8 -B -m unittest test_v3_capabilities test_v3_runtime_disclosure test_r13_mcp_config test_v2_parallel_reads test_v2_turn_budget test_v2_leg_gate test_v2_leg_cases
python -X utf8 -B -m unittest test_v2_memory_chat test_v2_memory_service test_v2_planning_chat test_v2_history_recall
python -X utf8 -B -m unittest test_v2_scope_chat test_v2_stream_chat test_v2_answer_delivery test_v2_final_delivery
```

独立审查复现了压缩时遗留目录和仅有发现 Schema 时无法降级的问题。修复后专项断言实际模型输入，覆盖隐藏别名、同批抢跑、重复发现和终稿零 Schema。独立目录、权限、已登记依赖、锁定与正式工作台路径已定向核查。旧 R04 夹具的失败与本阶段起点一致，未重跑全量历史回归。真实模型、真实供应商和正式行程写入增量为 0。P0 真实验收 NOT_RUN。

## V3-03 Skill 正文按需读取

阶段起点 `05c88aedfd1d35e7d38570ffbf354aa030bc1011`。修改 `backend/skills/runtime.py` 的 `skill_index`、`read_skill`，以及 `backend/agent/runtime.py` 的每次请求目录、读取事件和 Skill 回读证据。

运行内目录仅含 ID、名称、精简说明、可读状态和缺少的能力。读取 Schema 只列当前可读 ID，正文只从模型主动调用后进入上下文，单轮上限两次。回执保留安全路径、版本、全文哈希、实际返回字节数和截断状态。现有 16 篇正文均小于 8,192 字节，因此沿用既有有界读取机制。审查同时捕获了已发现的保存行程查询误用任务目标映射的问题，修复后验证其可派发，且不会伪造任务目标。

使用现有 Python 3.13 在 V3 根目录运行，`PYTHONPATH=tests/travel_agent/repair;tests/travel_agent`。联合验证 18 PASS，退出码 0，耗时 3.854 秒。覆盖普通问候零读取、主动只读所选规程、禁用规程拒读、UTF-8 截断、保存行程能力、发现权限与终稿打包。

```text
python -X utf8 -B -m unittest -q test_v3_skill_disclosure test_r05_skills.SkillContracts test_r05_skills.SkillChat.test_t05_04 test_r05_skills.SkillChat.test_t05_05 test_r05_skills.SkillChat.test_t05_06 test_r05_skills.SkillChat.test_t05_10 test_v3_runtime_disclosure
```

独立审查在 `05c88ae` 与当前工作区分别运行旧 R05 全模块，15 项中出现相同的 6 项失败及 2 项子测试错误，属于既有问题。本阶段真实模型、真实供应商和正式行程写入增量为 0。P0 真实验收 NOT_RUN。

## V3-04 知识摘要、原文分页和会话证据

阶段起点 `189a904697c85d91f75efa9d717b8afaa8b64856`。修改 `ObservationStore.accept/_page/read/invalidate`、`run_agent` 的读取和引用记录、LEG 准入以及 `place_choice_context` 的历史回执恢复。

知识库初始回执最多两条短摘录、来源、适用范围、检索状态和证据 ID。原文从同轮游标继续读取。每详情页最多两条，默认四条命中可在两次读页额度内读全。向模型发送的文字有长度限制，保留可追溯的来源和原文哈希。终稿分别记录实际读回的摘要与详情、采用的证据 ID。未回读的本轮观察不能用作引用。真实网页原文与搜索线索继续采用既有证据边界。

记忆或任务范围撤销证据时，分页游标与可补查回执一并失效，审计归档保留。地点点选续办恢复时过滤已标记失效的归档，包括本次选择来源和更早的运行。普通 LEG 需要执行过的本地检索回执与模型回读，检索不可用与未执行均不能用于普通补查。

使用现有 Python 3.13 自 V3 根目录执行，`PYTHONPATH=tests/travel_agent/repair;tests/travel_agent`。联合定向测试 54 PASS，退出码 0，耗时 22.744 秒。独立审查触发的点选与分页问题均在修复前复现，复查 19 PASS，退出码 0。旧 R10 的 1 项失败与 4 项错误在此阶段基线同样出现。

```text
python -X utf8 -B -m unittest -q test_v3_observation_pages test_v3_observation_runtime test_v3_final_delivery test_v2_leg_gate test_v2_leg_cases test_v2_history_recall test_v2_scope_chat test_v2_memory_chat test_r14_weather_knowledge
python -X utf8 -B -m unittest -q test_v3_observation_pages test_v3_observation_runtime test_v2_memory_storage
```

真实模型、真实供应商和正式行程写入增量为 0。P0 真实验收 NOT_RUN。

## V3-05 React 真实活动与流式交付

阶段起点 `a43ded80caebc7f791edd2f030afc6b78b535226`。后端在实际发现、Schema 已加载、规程读取、证据展开和答复持久化时发送对应事件。公开事件只带由后端映射的用户可读标签。普通工具事件、正文增量和终态保持现有协议。

React 在现有工具进度面板接收活动。按用户、会话和运行边界以及事件序号去重。若断线时已完成，终态快照从真实持久化事件补回未接收标签。只有运行终态会完成回复气泡，整理完成事件本身不替换正文。

- 后端活动脱敏、流式交付和运行时专项 25 PASS，退出码 0，耗时 8.422 秒。使用 V3 根目录和现有 Python 3.13，`PYTHONPATH=tests/travel_agent/repair;tests/travel_agent`。测试模块为 `test_v3_activity_events test_v2_stream_chat test_v3_runtime_disclosure test_v3_skill_disclosure test_v3_observation_runtime`。
- React 的 `npm.cmd test` 17 PASS，`npm.cmd run typecheck` 及 `npm.cmd run build` 退出码均为 0。复用本机已安装的依赖。构建输出两条已有 React Router 指令警告。
- 真实本机 Chromium 在受控回执和临时 SQLite 下跑通 7 项 React 离线浏览器用例，退出码 0，耗时 38.205 秒，覆盖 1440、768、390 像素宽度。活动断线续读与快照先终止两项最终专项复验 2 PASS，退出码 0，耗时 10.063 秒。核对快照完成而未打开 SSE 时仍能显示实际标签，以及流中重连仍只有一个回复气泡。
- 独立审查复查终态快照场景，后端 4 PASS、React reducer 9 PASS。活动标签不含内部能力 ID、原始 Schema 或私有参数。

离线浏览器命令为 `python -X utf8 -B tests/travel_agent/repair/test_v2_react_browser.py -v ReactBrowser`，后端由 `TRAVEL_REACT_SERVER_PYTHON` 指定现有 Python 3.13 环境。真实模型、真实供应商和正式行程写入增量均为 0。用户已批准 V3-06 第一轮四组 P0，90 次真实 ModelArts 物理请求上限，真实供应商预算为 0。

## V3-06 P0-01 定向修复

初轮第三条消息的本地资料已正确查回。模型仍在综合正文后附了知识库资料标记，导致 `ReplyComposer.expand_facts` 拒绝整个正文，页面只显示索引。修复由 `reply_composer.py` 验证引用后移除标记，沿用已回读资料的来源附注。由 `protocol.py` 指导模型直接概括并提交证据 ID。回归落在 `test_v3_final_delivery.py`，修前退出码 1，修后联合 37 项通过，退出码 0，耗时 8.148 秒。验收运行器 6 项通过，独立复核 15 项通过。

本次只复测 P0-01，真实四轮 PASS。9 次 ModelArts HTTP，真实外部供应商调用和正式行程写入均为 0。使用原题、实际本地知识库与 React 页面，核对终稿和来源。估算 ¥0.180456。详见 [定向复测](evidence/p0-01-retest-20261206.md)。

## V3-06 终稿去重定向修复

将证据回读后的决定改为由模型继续查证或发出作答指令。收到作答指令后，模型才收到零工具 Schema 的正文请求。离线回归 83 项 PASS。真实 P0-01 第三轮去重和零 Schema 均 PASS，终稿 JSON 校验 FAIL，页面回退到资料列表。其余三轮 PASS。实测使用 9 次 ModelArts 请求，累计 56 次。本次变更保留在本地。详见 [去重实测](evidence/p0-01-final-only-20261206.md)。

## V3-06 第三轮终稿 JSON 定向修复

在已读工具回执之后恢复明确的终稿 JSON 指令。保留模型自行结束查证、单次零工具 Schema 终稿和现有校验。离线 83 项 PASS。真实 P0-01 四轮 PASS，第三轮生成一次终稿，物理 Schema 为 0，修复请求 0 次。全组 8 次 ModelArts HTTP，新增估算 ¥0.145622，累计 64 次。详见 [JSON 复验](evidence/p0-01-final-json-20261206.md)。

## V3-06 P0-02 西门交通证据定向修复

两次真实复测识别并拦截了把历史接驳写成当日安排的问题。第二次第四轮 PASS，第三轮仍因历史表述被误拦而 FAIL。纠正误拦后，85 项离线通过，第二次实测的第三轮修复稿完整离线回放通过。最终改动的定向真实验证待确认。两次真实共 16 次 ModelArts HTTP，估算 ¥0.542465，累计 80 次。详见 [西门交通定向验收](evidence/p0-02-west-transport-20261206.md)。

## V3-06 P0-02 撤销观光车关键词校验

基线 `37ae23d5bdd957eb6d57e40d9c279a943c6f566e`。历史接驳表述曾被新增的关键词校验误拦。按本轮要求，撤去该校验及其专用回归，生产改动只保留 `backend/agent/protocol.py` 的终稿提示，区分历史经历、本次可确认的交通和对应待核实项。正式入口回归继续核对西门更正、历史资料回读和沿用、第三轮终稿零工具 Schema，并确认正确正文无需修复。

离线用项目 Python 3.13 执行 `-X utf8 -B -m unittest -q test_v2_memory_chat test_v3_final_delivery test_v3_runtime_disclosure`，25 项 PASS，退出码 0，耗时 12.386 秒。真实模型测试 NOT_RUN，ModelArts 与外部供应商增量均为 0。P0-02 真实验收仍待完成，保留此前实测失败记录。技能原文与仓库入口见 `AGENTS.md`。

## V3-06 撤销本地知识终稿字词判断

基线 `37ae23d5bdd957eb6d57e40d9c279a943c6f566e`。撤掉「官方没有」字词拦截，以及用任意当前回执放行的时效字词判定。终稿提示按各结论的实际已读证据回答。内部回读、引用和适用范围检查保留。修前两条定向回归 FAIL，修后 31 项离线 PASS，退出码 0，耗时 1.865 秒。

真实 React 两题均查到并读回本地证据，回读后模型重复调用当前请求已移出的工具，停在 `no_progress`。页面只显示索引，两题 FAIL。实际终稿请求为 0 次，真实终稿内容及零工具 Schema 未验。物理请求 8 次，新增估算 ¥0.15985816，V3 累计 88 次。外部供应商请求与正式行程写入均为 0。改动和验证证据留在本地，前置工具决策问题未改。详见 [定向实测](evidence/p1-03-knowledge-scope-20261206.md)。

## V3-06 已读详情后的预算内作答切换

基线 `37ae23d5bdd957eb6d57e40d9c279a943c6f566e`。压缩后只剩控制工具且有有效已读详情时，沿用一次零工具终稿和原证据校验。新增定向用例修前 FAIL，退出码 1，修后联合 51 项 PASS，退出码 0，耗时 15.455 秒。

黄果树原话真实复测一次，业务 FAIL。工具压缩分支未触发。模型生成了一次零 Schema 终稿且通过校验，现有分页预算终止标记仍让页面退回资料索引。真实物理请求 4 次，新增估算 ¥0.0820672，累计 92 次。真实外部供应商与正式行程写入均为 0，停在这一项。详见 [交付结果摘要](evidence/p1-03-compaction-readback-20261206.md)。

## V3-06 黄果树原话的证据分页预算对照

只在隔离测试进程中将分页次数从 2 设为无上限，现有生产代码与其余预算未改。离线检查 PASS，退出码 0。一次真实运行中模型实际读取两页，另一路径耗尽 4 次逻辑工具额度。模型生成一次零工具终稿并通过校验，交付仍退回索引，业务 FAIL。本次 5 次物理请求，新增估算 ¥0.0971732，累计 97 次。外部旅游供应商与正式行程写入均为 0。详见 [预算对照与交付结果摘要](evidence/p1-03-read-unlimited-20261206.md)。

## V3-06 正文交付与参考资料展示

用户截图中的后端路径在已校验知识终稿之后，仍因工具预算耗尽退回资料索引。正常路径也会把标题和链接重复拼进正文。现让同轮已读资料支持的有效终稿在工具预算耗尽时按部分结果交付。将引用元数据放在既有的 `sources` 字段，复用 React「参考资料」。跨轮游记沿用同时读取已保存的结构化来源与旧正文的链接，保留证据及会话校验。正文省略自动拼接的资料项和查询次数提示。

正式消息路径新增回归修前 FAIL、退出码 1。修后用项目 Python 3.13、`PYTHONPATH=tests/travel_agent/repair;tests/travel_agent;.` 执行 `-X utf8 -B -m unittest -q test_v2_final_delivery test_v3_final_delivery test_v3_observation_runtime test_v3_runtime_disclosure test_v2_memory_chat test_v2_leg_gate test_v3_observation_pages`，52 项 PASS，退出码 0，16.342 秒。用原话通过离线 React 跑了截图路径，正文等于已校验回答，展开后有可点击来源，正文无引用链接，页面流程 PASS，退出码 0。记录在 `.phase2-local/v3-06-offline-20261206-knowledge-delivery-ui`。真实模型与供应商测试 NOT_RUN，真实请求增量及正式行程写入为 0。

## V3-06 五天亲子游演示复跑

经用户授权，使用当前 V3 工作区、真实 ModelArts 与本机 React，在隔离账号的三个独立会话各发送 P0-04 六句原话。浏览器执行 PASS，共保留 18 轮可见正文和截图。第 1、2 组完整交付草案，第六轮各先截断一次、经零工具请求完成，页面用时 65.250 秒、64.266 秒。第 3 组第四轮终稿校验未通过，第六轮因 context_limit 未生成草案，页面用时 44.219 秒。第三组首轮也自行落到具体日期。完整草案交付 2/3，演示稳定性未通过。

本批 28 次真实模型 HTTP，累计 125 次，费用估算 ¥1.08699232，外部旅游供应商调用与正式行程写入均为 0。产品代码、运行时配置和原账号历史未改。证据见本地私有目录 \`.phase2-local/v3-06-live-20261206-family-demo-repeat-03\`，完整截图从已保存会话重新打开浏览器截取，未新增模型请求。

## V3-06 五天亲子游第六轮上下文修复

历史失败的零工具终稿本地估算输入 31,451（工具调用及回执 18,996、系统提示 12,400、当前问题 55、旧聊天和工具定义均为 0），另预留 5,696 输出和 512 安全余量，超过 32,768。前一请求由 ModelArts 报告 12,904 输入。切换到零工具时，打包器因请求部件变化放弃了实报，重新以字节粗估整包。

只改 `ContextManager.input_estimate/_pack_recent` 的零工具、有本轮工具回执的延续请求。已有模型用量按原请求保守保留，新消息及变更提示另估，窗口与预留保持原值。所有用户条件、回执和引用验证保留。新增回归修前 FAIL，退出码 1。修后 `-X utf8 -B -m unittest -q test_v2_context_window test_v3_runtime_disclosure test_v3_observation_runtime test_v3_final_delivery test_v2_memory_chat test_v2_planning_chat test_v2_turn_budget` 共 63 项 PASS，退出码 0，30.437 秒。

一次授权批次通过 React、真实 ModelArts 跑原话三组，共 18 轮。三组第六轮完整出草案，终稿 Schema 均为 0，前五轮全部十条历史消息均在终稿上下文中。第 2、3 组终稿走新估算，后者从字节粗估 24,278 调整为 12,617，ModelArts 实报 9,986。三组实测没有恰好复现历史样本的 31,451 字节粗估量；边界由离线回归覆盖。第 1、3 组最终轮有一次输出截断修复，三组最后一轮耗时 57.3、58.2、75.3 秒。真实请求 27 次，费用估算 ¥1.10760448，累计 152 次。外部旅游供应商调用、正式行程写入均为 0。私有证据见 `.phase2-local/v3-06-live-20261206-family-demo-context-fix`。

## V3-06 演示前应用窗口配置

按用户要求将 ContextManager 的默认应用上下文窗口设为 262,144 Token。保留现有历史目标、工具和模型请求配额、输出预留，以及环境变量显式覆盖。原 32K 超限回归显式使用历史窗口以保留其边界测试。离线验证默认值、覆盖值与历史目标。项目 Python 3.13 执行 python -X utf8 -B -m unittest -q test_v2_context_window，13 项 PASS，退出码 0。长对话计划待确认，浏览器与真实模型 NOT_RUN，本轮外部调用增量 0。

## V3-06 256K 单会话十二轮演示验收

按用户授权，在隔离 Chrome React 和测试账号用同一会话发送 12 条文字消息，后六句逐字沿用 P0-04。实际应用窗口为 262,144 Token。只查不订，保留现有单轮执行保护，未重发任何失败轮。实际提交 1 次酒店确认；铁路表单缺重庆城市与重庆西站，未发出真实查票请求。

天气 1 次、餐饮高德 2 次、OSM 路线 2 次、RollingGo 3 次返回，外部供应商共 8 次。第 2 轮终稿 JSON 不合格，第 3 轮候选有重复，第 7 轮记忆证据冲突，第 10 轮超时。第 12 轮生成完整五天草案，页面耗时 59.03 秒，一次截断修复，最终 Schema 0，带回前 24 条历史消息，刷新正文一致。第二天无法保证完整 90 分钟午休，第五天未安排午休，并将贵阳北写成已确定到站。整段现场演示未通过。真实模型 38 次，估算 ¥1.16918504，V3 累计 190 次，正式行程与版本写入为 0。12 轮正文、浏览器截图及两项表单证据保存在本机私有目录 .phase2-local/v3-06-live-20261206-family-journey-12。该次只做验收记录，业务代码未改。

## B01 第 7 轮旧酒店报价失效时保留新增条件

基线 37ae23d5bdd957eb6d57e40d9c279a943c6f566e。正式聊天入口离线回归先以两成人旧酒店查询和第 7 轮原话复现，2 项 FAIL、退出码 1。旧报价的引用随人数变更撤销，终稿校验因此要求重写，重写仍引用旧证据时整轮终止，已经通过原话校验的新条件未持久化。

本项调整 backend/agent/runtime.py 的 run_agent 和 backend/agent/reply_composer.py 的 messages。带未选定旧酒店回执时沿用模型的作答阶段选择，进入零工具终稿。若合规的会话条件更新导致所引用旧酒店证据失效，仍拦下原终稿，让有效条件沿原事务校验保存。结合旧报价适用范围提示，正确终稿直接交付。证据回读、适用范围、原话来源、会话一致性、正式行程保护和 262,144 Token 应用窗口保持现有要求。没有查房、交易或正式行程写入。

新增正反例位于 tests/travel_agent/repair/test_r13_structured_messages.py。项目 Python 3.13.11，PYTHONPATH 取 tests/travel_agent/repair;tests/travel_agent;.，执行 -X utf8 -B -m unittest -q，定向运行 StructuredMessages 两个新用例和 test_v2_memory_chat、test_v2_memory_protocol、test_v2_memory_patch、test_v3_final_delivery、test_v2_context_window、test_v3_observation_runtime，53 项 PASS、退出码 0、16.389 秒。额外读取原浏览器案例保存的第 7 轮前置快照，在隔离数据库回放原两成人酒店回执与第 7 轮原话，1 项 PASS、退出码 0、0.751 秒。控制阶段及终稿的工具数分别为 7 和 0，只生成一份正文，失效报价未交付。重新读取状态得到总人数 3、天数 5、贵阳进出。

扩大回归共 76 项，其中 73 项通过、3 项失败。用撤回本项生产改动的内存基线核对，选定航班与天气组合、选定地图路线与天气组合、记忆拒绝的事件顺序三项以相同断言失败。本项范围仅修新条件被旧酒店引用连带丢弃。真实浏览器与模型验收 NOT_RUN，待用户批准。ModelArts、外部旅游供应商增量均为 0，本地账本原累计为 190 次。申请沿原真实回执的时点单轮复测，预计和硬上限均为 2 次 ModelArts 物理 HTTP，费用约 ¥0.10，旅游供应商上限为 0 次。


### B01 带原两成人回执的单轮真实验收

用户已授权真实运行，并取消 ModelArts 验收费用上限。使用私有隔离数据库复用第 7 轮前原会话、两条实际酒店候选及原回执时点。Chrome 逐字提交第 7 句一次，刷新正文一致。会话原话来源校验后提交成功，保存总人数 3、五天、起点贵阳，结构化目的地贵州，返程贵阳未单独保存。旧两人报价已撤出当前会话有效结果。页面另将旧报价解释为超出时效，实际回执在复现时点尚未过期。模型按近周一推算的 12 月 7–11 日被写入日期字段。

真实验收分项。原问题的条件持久化在这一次通过。返程点的结构化验收未通过，模型主动展开了五天草案。首个控制请求有 8 个 Schema，推理 5,696 Token 后 length，且无正文和工具调用。随后只有一次实际零 Schema 终稿并以 stop 结束。严格无修复路径未通过，实际终稿只生成一次。保持 262,144 Token。ModelArts 2 次均 HTTP 200，使用量按白天计价估算 ¥0.09827976，旅游供应商与正式行程、版本和草案写入均为 0。浏览器命令退出 0，页面约 55.2 秒。这一轮未修改业务代码。原话、实际可见回答、截图和刷新状态保存在 .phase2-local/v3-06-live-20261206-b01-round7，未重跑。

## V3 十二项修复与统一浏览器验收

起始 HEAD 为 37ae23d5bdd957eb6d57e40d9c279a943c6f566e，保留开工前已有工作区改动。在同一 v3 工作区内对照十二项计划实施；没有交易、部署、改动 V1/V2 或提交推送。首组真实浏览器按 12 句原话同一会话各提交一次，后续仅对新定位的失败或验收边界做定向验证。没有重跑整组。

| 项目 | 改动与实际验收 |
| --- | --- |
| B01 | runtime.run_agent 和 reply_composer.messages 保留独立会话条件提交及旧报价适用范围校验。以原两成人回执定向复测，刷新后存有 3 人、5 天、贵阳进出，旧报价退出活跃结果。首次整组曾因终稿 multiple_questions 未保存。后续定向的工具选择请求曾输出正文性质文本，实际用于交付的终稿只有一次，零 Schema。 |
| B02 | protocol.memory_final_instructions 约束原话来源和休息时段。真实第 8 轮保存 child_ages、pace 与同行关系，离线保留伪造来源的拒绝测试。 |
| B03 | protocol.FINAL_INSTRUCTIONS 要求逐日落实休息和返程冲突。真实草案保留连住、不搬行李、到达日和黄果树取舍，并给了周五午休的条件说明。最后一次仍把睡一小时写为可选；验收未完全通过。 |
| B04 | 重庆西站目录和铁路表单补齐，确认到达时段后只用一次票表请求得到完整候选。真实 12306 回执有 9 趟处于 14:00–17:00，页面展示 G5357 与 G9553，二等座均为 139 元。 |
| B05 | 仅对预算终止且引用了可读证据保留已经通过校验的终稿。取消和其他硬停止路径保持原约束。真实第 3 轮展示两家不同店并说明辣度和目标日晚间营业待核实。 |
| B06 | runtime.run_agent 分开定位终稿解析与引用扩展错误。用尽最后可选请求前，有已读本地证据且没有可执行目标时进入零工具终稿，保留原额度下一次有界修复。第 2 轮首次仍于第六次请求报 JSON 错误；补测出现三项自然点单建议，真实旅游供应商调用为 0。 |
| B07 | 有可用证据后，工具决策明确剩余时限，已进入决策和终稿的请求使用更轻的推理档。第 10 轮在约 63 秒内交付黄果树亲子取舍，沿用 120 秒硬期限。 |
| B08 | ModelArtsRuntime.completion_budget 与 run_agent 按实际阶段区分输出占用，256K 上下文和每次物理合计额度保持。无正文的工具决策截断后进入一次零工具终稿，既有合法格式修复保留；截断工具不执行。主线第 11 轮曾因首个空截断消耗修复机会，补测后正常交付。部分真实首请求仍在 max 决策时触发 length，首轮决策稳定性未通过。 |
| B09 | observations.ObservationStore 的路线回读标明道路里程，终稿提示按实际口径。真实第 5 轮正确区分约 12 公里道路里程和完整打车时间，未声称同一数值是直线距离。 |
| B10 | protocol 和零工具终稿提示要求查询候选、条件方案和已确认事实按范围表达。第 9 轮的餐厅距离起点已正常标注；最后一轮仍把贵阳北写成必然到站，验收未通过。 |
| B11 | 聊天天气工具复用已存在的 Open-Meteo 逐时适配，分开缓存粒度和回读范围。forecast_delivery 对照时段而非拿全天数值核对；异常交付仍可显示真实时段值。最终真实第 1 轮取得 12:00–17:00 的 18.8–24.9 ℃、最大降雨概率 0%，并给出衣伞建议。 |
| B12 | workbench 对已提交且属于同一建议和范围的完成/部分结果保留对应反馈，真实过期、取消和 403 保留。酒店表单追加可确认的每晚预算并据同口径价格筛选。真实 400 元查询显示 1 家符合、无冲突警告；部分结果和外币待核实的最终边界另做离线验证。 |

离线定向覆盖标准聊天、工作台、会话持久化、来源校验、证据回读、窗口、截断恢复、同口径参数与供应商数据投影。项目 Python 执行 -X utf8 -B -m unittest -q，后端受影响集合 138 项 PASS，退出 0，37.601 秒；Playwright 离线 Chrome 工作台 8 项 PASS，退出 0，20.955 秒。React 的 npm run typecheck、npm test（17 项）及 npm run build 均通过，git diff --check 通过。扩展选取前序已有失败用例时，旧的选中航班/地图组合、记忆事件顺序和旧天气用例断言有独立基线复现。经两轮独立审查，保留了表单确认、期限、套用范围、版本和证据保护；修复部分结果和外币报价的两处边界。

实际使用 Chrome 与真实 ModelArts。原样 12 轮一次通过浏览器操作，但关键验收仍有 FAIL，因而不作为可直接现场演示的整段候选。针对每个已修项目保留页面正文、截图和运行记录。所有批次正式行程、正式版本、新规划卡写入均为 0。完整实际回答与截图见 .phase2-local/v3-live-20261206-unified-acceptance/V3真实验收完整答复与截图.md。累计本次 74 次 ModelArts 物理 HTTP，日间估算 ¥2.55578。已记录的真实旅游供应商尝试共 20 次，包括天气 4、高德餐饮 1、OSM 2、铁路 4（含站名核验）、RollingGo 9。


## V3 周五午休、未定车站及首步截断复验

起始 HEAD 为 37ae23d5bdd957eb6d57e40d9c279a943c6f566e，沿用既有 v3 工作区差异。B03/B10 仅在 protocol.FINAL_INSTRUCTIONS 和 runtime.ANSWER_FROM_EVIDENCE 提示中明确先排足连续午休再倒推班次，未选站时按城市安排并省略站名和特定接驳。B08 对已进入工具选择的 ModelArts 确定阶段关闭思考，已存天数或节奏约束的续聊可使用现有 finish_answer，仍由模型决定继续查还是作答。保留现有终稿及一般模型请求的额度策略。没有新增关键词判断、关闭证据回读、扩充应用上下文或改变工具权限。benchmark 与真实 HTTP 观测器接受对应阶段的实际参数。

离线先复现旧提示缺少两项限制，以及较广的续聊条件影响入口更正回归，收窄为已存规划约束后复验。项目 Python 3.13 执行 -X utf8 -B -m unittest -q test_v2_memory_chat test_v2_planning_chat test_v2_memory_protocol test_v3_final_delivery test_v3_observation_runtime test_v3_runtime_disclosure test_r02_transport test_v2_context_window test_v2_turn_budget test_model_http test_v2_forecast_delivery test_v3_weather_delivery 和 test_r13_structured_messages 的两项旧酒店回执专项。106 项 PASS，退出码 0，34.499 秒。独立复核 45 项通过，确认当前修复未放宽权限或证据校验。

Chrome 用原十二句话在一个新会话连跑一次，每句只发送一次。高铁和酒店分别在实际工作台确认，合计 12 次聊天和 2 次表单提交，浏览器命令结束码 0。第十二轮 67.171 秒，刷新后正文一致且终稿只发一次，真实工具 Schema 为 0、应用窗口 262,144 Token。周五列出 12:30–14:00 完整午休，之后才取行李、接驳，较早班次需要提前排休息或用户确认取舍。草案按贵阳进出、车站待定，无具体站点或该站接驳。第二第三晚连住，第三天不搬箱子，黄果树只留核心段。第 1 天仍基于可能在路上睡的假设安排，不把整体草案的每项细节都判成通过。

截断分项。第 7–12 轮的主 Agent 首步无截断。第 6 轮初始自动请求仍用 max，5,696 个输出 Token 全为推理，当时没有正文和工具动作，随后零 Schema 终稿交付。第 10、11、12 轮在主 Agent 前还有一次历史摘要维护请求，三次都将 4,746 Token 用于推理并截断，既有主流程随后正常出稿。两个路径仍有耗时及稳定性缺项。第 1 轮天气终稿校验冲突，保底页面可见完整时段，但衣伞建议没有正常交付。

真实 ModelArts 请求 36 次，日间用量估算 ¥1.08725416。已观测旅游供应商查询 8 次，包括天气 1、高德餐饮 1、12306 2（含站点核验）、OSM 1、RollingGo 3。正式行程、正式版本、规划草案写入均为 0。没有重跑。证据在 .phase2-local/v3-live-20261206-three-fixes-once/十二轮真实回答和截图.md，含十五张已核对的截图链接。


## V3-06 应用上下文窗口调至 1M

按用户要求，基线 37ae23d5bdd957eb6d57e40d9c279a943c6f566e。华为云 MaaS 贵阳一区 DeepSeek-V4.1-Flash-1017 公告支持 1M。backend/agent/context_manager.py 的 ContextManager.__init__ 默认窗口由 262,144 调为 1,048,576 Token。显式环境覆盖、8,000 Token 历史目标、按需披露、输出预留和终稿请求规则沿用当前配置。tests/travel_agent/repair/test_r13_structured_messages.py 的现有聊天入口断言同步核对新上限。

项目 Python 入口 ../agent-v2/.venv-flight/Scripts/python.exe，PYTHONPATH 为 tests/travel_agent/repair;tests/travel_agent;.。先用 -X utf8 -B -m unittest -q test_r13_structured_messages.StructuredMessages.test_new_trip_conditions_get_one_tool_free_final_after_hotel_quote 验证旧值，按预期 FAIL、退出 1。修改后以同样参数执行 test_v2_context_window test_v3_final_delivery test_v3_observation_runtime test_v3_runtime_disclosure test_v2_turn_budget test_v2_memory_chat 及 StructuredMessages 的 test_new_trip_conditions_survive_inapplicable_hotel_reference 和 test_new_trip_conditions_get_one_tool_free_final_after_hotel_quote，共 58 项 PASS、退出 0，17.987 秒。离线合成输入估算 300,019 Token，在 1M 下可打包，显式覆盖回 256K 则超限，同时核对历史目标、输出预留和工具 Schema，退出 0。

按第 17 节自审本轮差异只涉及默认值、对应断言和进度记录。真实浏览器、真实模型 NOT_RUN，ModelArts 与旅游供应商请求各增加 0 次，新增费用 0。上一轮记录的单次输出截断仍按输出额度跟踪。


## V3 天气与酒店交付修复及聊天待核实折叠

基线 37ae23d5bdd957eb6d57e40d9c279a943c6f566e。以最近一次真实 Chrome 12 轮的第 1、6 轮定位。天气工具已回读下午 0% 和全天 31%，旧校验将带保留语气的下午降雨表述当成全天绝对断言，也把“最低约 10℃”按精确值校验，导致页面用分时数据替换终稿，衣伞建议丢失。酒店首步空截断后直接关闭了工具，没给模型机会建议确认表单。酒店建议恢复后，离线 Chrome 还复现了工作台把成功生成建议的聊天 run 当成成功查询的显示问题。

backend/agent/forecast_delivery.py 的 _measurements 和 forecast_claim_conflicts 沿用现有日期和地点校验，将降雨表述绑定对应时段，对明确近似的温度按表达精度核对，保留绝对天气承诺和错误数值的拒绝。backend/agent/runtime.py 的 run_agent 补充按所问时段回答和给建议的提示。ModelArts 聊天首步空截断时，在原预算内允许一次关闭思考的工具选择，保持原工具可见性和调用校验，由模型自主选择动作。表单建议后的作答走现有终稿切换，实际终稿 Schema 为 0。未执行截断动作，用户确认提交后才查供应商。

frontend/react-app/src/workbenches/useWorkbenchRun.ts 的自动恢复过滤仅有查询建议的 run。frontend/react-app/src/chat/MessageRow.tsx 与 chat.css 复用「参考资料」的折叠样式，待核实默认仅显示条数，点击或键盘可展开。保留原来的待核实项过滤和正文。Chrome 截图位于 .phase2-local/v3-offline-20261206-weather-hotel-disclosure。

后端用 ../agent-v2/.venv-flight/Scripts/python.exe，PYTHONPATH 为 tests/travel_agent/repair;tests/travel_agent;.。以 -X utf8 -B -m unittest -q 验证原话天气、时段与精度以及酒店工具选择，修前定向 3 项 FAIL、退出 1。最后运行 test_v2_forecast_delivery test_v3_weather_delivery test_v3_final_delivery test_v3_runtime_disclosure test_v3_observation_runtime test_v2_turn_budget test_v2_context_window test_v2_memory_chat test_v2_workbench_browser.HotelBudgetPresentation 和两个 test_r13_structured_messages.StructuredMessages.test_new_trip_conditions_* 测试，78 项 PASS，21.471 秒，退出 0。

浏览器用 ../agent-v2/.venv/Scripts/python.exe -X utf8 -B -m unittest -q test_v2_workbench_browser.WorkbenchBrowser，后端仍用 .venv-flight。最后一轮 11 项 PASS、1 项 FAIL，42.556 秒，退出 1。原酒店问法注入首步截断后，Chrome 验证工具选择恢复、先确认再查询、候选及刷新状态、取消与待核实折叠。行程工作台旧断言没有看到“确认保存新行程”，在移除本轮两处运行行为改动的内存对照里复现相同断言；对照记录行程请求没有调规划工具。本轮保留该失败证据。前端 npm run typecheck、npm test（17 项）和 npm run build 退出 0，git diff --check 通过。

自审核对第 17 节。1M 默认窗口、证据回读和适用范围、供应商确认、模型预算与正式写入保护沿用现有设置。通过本轮离线浏览器验证，真实 ModelArts 和真实旅游供应商 NOT_RUN，两项请求增量均为 0，费用 0。


## V3 用户实测反馈第 1 项：搜索 MCP

基线 37ae23d5bdd957eb6d57e40d9c279a943c6f566e。读取用户原会话 trace。美食只查本地库，餐厅查到高德餐饮候选，均无网页搜索。原 8761 实测启动器未加载任何搜索 MCP。修复 .phase2-local/v3-manual/launch.py，复用既有 travel-search 和 parallel-search 配置以及本机搜索凭据。重启 8761，沿用实测数据库。backend/agent/runtime.py 的自由聊天提示补充本地经验、具体餐厅证据缺口和 MCP 补查方式，保持 LEG、用户禁网和证据回读权限。

真实本机 React，使用独立验收账号及会话 6149b90b-4053-44fa-8e42-3a98faa48230。首轮美食原话只查本地，正常交付小吃和街区建议。餐厅原话两次均 FAIL。服务端记录两个搜索 MCP 均注册成功，未发送网页搜索。模型将城市级问题提交给需要有坐标的餐饮工具，地点解析失败，随后转地图搜索并再次尝试已不可用的餐饮工具，最终 JSON 校验失败。页面展示高德门店候选，未按问题给两家推荐。定向复测未达到验收，付费复跑停在该项。按真实 dispatch_budget 统计，三轮 ModelArts 5+6+6 共 17 次，真实外部结果查询为高德地图 2 次，网页搜索 0 次。离线执行 NOT_RUN，差异空白检查退出 0。

同一次只读排查确认，第 2 项铜仁天气没有调用模型或供应商。手动天气入口只匹配目录景点和贵阳字样。第 4 项距离耗时路线调用通过，价格追问未取得打车报价。第 6 项首个亲子续聊先遇到输出截断，再遇到终稿无效 JSON 和缺追问字段。第 7 项未执行草案生成工具。第 8 项 V3 实测启动没有传入高德网页地图相关配置，原本地配置有对应项。以上后续项尚未修改和验收。


### 2026-12-06 搜索定向验收与铜仁天气

搜索修正了 backend/tools/capabilities.py 的目录说明，分别描述附近餐饮、地图查点、城市及菜系网页补查。在 backend/agent/runtime.py 的提示中允许同批查本地及发现搜索，并在实际发出的目录 trace 中记录能力 ID，未改变 LEG、工具权限或禁网。真实 React 对话 552f55e8-78a1-459d-90b5-2a55e2c0cb26 逐字各送一次。美食轮完成，餐厅轮先读本地库并发现搜索和原文读取能力，travel-search 返回空，parallel-search 的 web_search 成功，web_fetch 成功且终稿引用其原文证据。实际推荐潘潘小厨金顶山店、醉苗侗酸汤鱼贵州菜。营业、时价仍待核实，页面为部分待核实。专项 PASS，两个终稿 Schema 都为 0。模型 12 次，产品统计外部请求 6 次，无离线用例。

铜仁天气在手动入口被城市定位条件拒绝；适配器也只接受景点和入口。backend/agent_service.py 按有坐标的城市名选点，backend/agent/transport.py 与 travel_transport.py 沿用 WGS84 和预报日期校验处理目录城市。data/travel_catalog_m18.json 补充铜仁、遵义、安顺市区参考点及 GeoNames 来源。真实 React 7db7d20e-123c-4a9d-bded-116bd437377d 使用「查天气」发送「今天铜仁的天气如何」。首轮入到适配器发现第二处限制，修后同句 PASS。真实 Open-Meteo 返回 2026-12-06 铜仁市区参考网格 17.3–30.1℃、最高降雨概率 29%。模型 0 次，供应商有效查询 1 次，无离线用例。


### 第 3–5 项真实验收

第 3 项，backend/agent/reply_composer.py 不再将餐饮证据占位符展开为整份候选正文，事实校验继续使用回执。backend/agent/protocol.py 让现有的 ModelArts 终稿直接给推荐、理由和重要待核实项。真实对话 97e2972e-6330-4620-8aea-1df15902b393 用甲秀楼附近两家餐厅原话，页面给出美岸·燕舍中餐厅（181 米）和 LeMarais 玛黑西餐厅（320 米），注明测距起点、直线口径及当晚营业和不辣做法待核实，正文无重复清单。ModelArts 4 次，外部请求 3 次。

第 4 项，当前 V3 启动器补上 TRAVEL_M08_AMAP，报价保持只读。backend/agent/runtime.py 和 backend/tools/capabilities.py 明确路线距离与必须先选点的价格查询，MessageRow.tsx 允许已正常交付正文的 taxi_quote 不显示不支持卡片的提示。真实对话 0e06b864-00cf-47b0-a779-77e905f00737 选贵阳北站北进站口网约车点，实查到浮玉桥南端步行口的高德整车估价，其中特惠 15.9–22.2 元、经济 16.7–35 元。报价 PASS。纯距离问法在启用开关后曾误开选点，其提示修正待复核。无下单。

第 5 项，backend/agent_storage.py 按查询组保存选择，状态接口只投影仍有效的同一旅行查询。backend/agent_service.py 和 reply_composer.py 保留已选项的短期记忆。QueryPages.tsx 与 queryContract.ts 添加跨工作台「已选候选」。真实 React 对话 4405b065-eda1-4a07-9db8-2b409afc51d8 使用 12306 和 RollingGo，选择 G1324 和中濠国际酒店，酒店工作台刷新后两项同时可见。随后模型只复述了原选择和日期，没有重查供应商或声称已预订。PASS。各项没有离线用例。


### 第 4 项路线回归、第 6–8 项验收

第 4 项补验：真实 React 对话 33527f8d-cfaf-4ce5-bc23-a44ab39ac08f 用“贵阳北站打车到甲秀楼入口大概多远、多久？我想先知道进市区要留多少时间。”只派路线查询，实际道路里程约 12 公里、估算 11–12 分钟。未触发选点或估价。PASS。

第 6 项，用户原始失败的负责人接口没有切换模型。首步 5,696 个输出 Token 全是推理，续步 JSON 解析失败，修复又遇到 clarification 缺少问句。backend/agent/runtime.py 将已有有效候选选择的续聊，以及本轮已成功更新会话条件的阶段，接回模型可选继续查证或进入零 Schema 作答的既有流程。真实对话 4405b065-eda1-4a07-9db8-2b409afc51d8 在保有真实车次和酒店选择的前提下，使用第三张图原话，确认并保存 3 人、5 天和贵阳进出，旧候选没有被当成本次订单。该次早期构建仍出现一次首步截断，随后已正常交付；后续真实五天案例呈现关闭推理的选择请求。未宣称消除所有空截断。

第 7 项，backend/agent/dates.py 统一解析日期单位旁空格。runtime.py 保留模型发现行程卡的方式，提示同日按旅行区域安排；reply_composer.py 对真实草案已引用的卡片证据仅保留归属，避免展开文本时误判。backend/agent_storage.py 及 App.tsx、Shell.tsx 在「我的行程」显示当前会话归属且有效、尚未保存的草案。真实 4405b065-eda1-4a07-9db8-2b409afc51d8 验证逐日图文卡、餐休安排、侧栏入口及本人确认保存后出现 12 月 14–18 日五天 r1。本轮只保存了独立实测账号的一个行程。9b679d6a-f9ef-4740-a9df-0c30b1010093 再使用含空格的日期及原生成要求，实际生成并在侧栏显示待确认的 5 天卡。PASS。

第 8 项，原 8761 启动器缺高德网页 SDK 配置。补上本机已有的网页地图密钥与安全凭据，未改安全代理。真实 React 地图页面见 4405b065-eda1-4a07-9db8-2b409afc51d8/workbench/map，已显示高德底图、比例尺与 AutoNavi 版权，加载提示消失。PASS。仅查询、选候选和保存独立测试行程，未交易、下单或改用户原会话。离线用例 NOT_RUN。React 构建与 git diff --check 退出 0。


### 第 6 项首步截断定向真实验收

基线 37ae23d5bdd957eb6d57e40d9c279a943c6f566e。原失败会话 4c18186e-73bb-4b18-a568-998637bb5f5e 的首请求未提供 finish_answer，按 max 思考运行，5,696 个输出 Token 全为推理，以 length 结束。此前同场景会话 4405b065-eda1-4a07-9db8-2b409afc51d8 的首请求也以 length 结束。backend/agent/runtime.py 用已保存的候选选择判断可否在首步进入作答阶段，不再依赖当前证据组投影。沿用模型自主选择、证据回读和适用范围校验，保留 1,048,576 Token 窗口。

通过本机真实 React 浏览器会话 517d534c-55f8-4b4b-9fa8-d75f0ed674eb 查选 G1324（12 月 7 日贵阳北至重庆西）和中濠国际酒店贵阳喷水池甲秀楼店（12 月 11 日入住 1 晚、两成人），发送前同屏核对两项候选。只发送一次「根据我们之间的聊天记录，现在我们一家三口第一次来贵州，周一到周五共五天，从贵阳进出。」对应 run r_fa9f40820a7a40bfba590e0c00426209。依次是关闭思考的条件提交、关闭思考的作答切换、低思考终稿，finish_reason 依次为 tool_calls、tool_calls、stop。终稿生成一次，实际工具 Schema 为 0，执行 22.407 秒。浏览器正常答复并追问具体哪一周，旧候选未并入新的五天行程。

刷新后旅行条件页面仍显示目的地贵州和 5 天。只读核验版本 5 已保存总人数 3、天数 5、出发地贵阳（原文「从贵阳进出」）、目的地贵州；具体日期、成人儿童拆分未填。车次和酒店的选择回执仍在聊天历史，活动报价证据已按新条件失效。专项 PASS。真实 ModelArts 3 次，43,463 输入 Token（其中 6,656 命中缓存）、1,434 输出 Token，按 V3 日间账本估算 ¥0.08535224。原话轮旅游供应商 0 次，准备数据的两次工作台查询按产品记录合计外部请求 5 次。正式行程写入 0、无下单。离线及其他场景 NOT_RUN。


### 最新 V3 原话十二轮 Chrome 演示验收

基线 37ae23d5bdd957eb6d57e40d9c279a943c6f566e，使用 v3 当前工作区及本机 8761 的 1,048,576 Token 应用窗口，未修改业务代码。执行 ../agent-v2/.venv/Scripts/python.exe -X utf8 -B .phase2-local/v3-live-20261206-final-demo-once/run-chrome.py，退出 0。Chrome 158.0.8127.108，新验收会话 50dc8589-ca07-4717-bf0f-d8133e40c71f。逐字比对原 12 句和会话提交，全部各一次。第 4、6 轮的真实工作台参数一致，分别选中 G5357（12:26 重庆西至 14:32 贵阳北，二等座参考价 139 元）和中濠国际酒店贵阳喷水池甲秀楼店（12 月 7 日一晚、两成人、参考价 289 元）。两个选择同屏显示，正式行程和版本增量均为 0，未预订。

整段演示 FAIL。第 7 轮首步未截断，但会话条件更新以 invalid_memory_patch 拒绝；最终只从历史原话恢复了部分条件，持久状态仍缺总人数、天数，origin 仍为第 4 轮高铁查询写入的重庆。第 12 轮五天正文与刷新后相同，保留第一天入住及就近吃饭、第二天黄果树可舍、第二三晚同店不搬箱、周五下午从贵阳出发和车站待确认。周二 12:30 前后吃饭与 12:30 开始午休冲突，周五 12:00–13:30 午休有标明，但未单排午饭，不能确认饭后完整 90 分钟。天气 76.641 秒并发生一次内部终稿修复，第四轮高铁表单 100.234 秒，末轮 66.265 秒。第 11、12 轮历史摘要请求各消耗 4,746 个推理 Token，均未生成摘要。第 12 轮主 Agent 终稿生成一次，实际工具 Schema 0。

真实 ModelArts 物理请求 39 次，记录 501,887 输入 Token（其中 87,552 命中缓存）、40,652 输出 Token，按账本估算 ¥1.15738808。产品记录外部供应商请求 10 次。用户消息均未重跑。离线测试 NOT_RUN。浏览器实际正文、17 张截图及分析见私有目录 .phase2-local/v3-live-20261206-final-demo-once/12轮实际回答和截图.md。


### V3 开发收尾

2026-12-06，按用户确认，将当前 v3 工作区作为 V3 功能开发完成版本。搜索与知识库、天气、餐厅、铁路、酒店、地图路线、候选选择记忆及逐日行程卡均已有真实浏览器专项记录。保留当前版本作为演示版本。

十二轮连续场景的实测记录按原结论保留。第 7 轮旅行条件保存被拒、周二和周五的饭后午休时间安排、长对话历史摘要的耗时列为已知问题。须回看整段，沿用上一节的原始回答、截图及工具记录。

本次收尾只更新进度文档。基线 HEAD 37ae23d5bdd957eb6d57e40d9c279a943c6f566e。新增模型与供应商请求均为 0，离线及真实复测 NOT_RUN。


### V3 GitHub 开发快照

按用户要求将当前 v3 开发版本提交至 GitHub 的 v3 分支。快照沿用 V3 开发收尾结论及十二轮连续实测原判。公开报告保留脱敏的判定与摘要，实测原文及本机数据存于私有证据目录。

推送前使用项目现有 Python 执行 -X utf8 -B -m unittest -q test_v2_context_window test_v2_memory_chat test_v2_memory_protocol test_v2_final_delivery test_v2_forecast_delivery test_v3_final_delivery test_v3_observation_runtime test_v3_weather_delivery test_r02_transport，84 项 PASS，退出码 0。React 执行 npm run typecheck 和 npm test，退出码均为 0，前端测试 17 项 PASS。新增真实模型和供应商调用均为 0。
