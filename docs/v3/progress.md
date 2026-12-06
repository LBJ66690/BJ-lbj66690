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
