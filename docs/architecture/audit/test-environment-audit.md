# R14-01 测试和运行环境审计

审计日期 2026-12-02（Asia/Shanghai）。源码提交 `72d271de89dfddb2180f673876ac7a215e0fa8e2`，分支 `codex/guizhou-travel-r13-natural-conversation`。命令从仓库根目录执行。实际运行、旧证据及下一阶段命令分别列出。

## Windows 环境和入口

| 项目 | 实际确认 |
| --- | --- |
| 后端与测试解释器 | `.venv-flight/Scripts/python.exe` 为 Python 3.13.11，实际安装 MCP 2.2.0、httpx2 2.16.2、Pydantic 2.13.5、Starlette 1.10.0、Uvicorn 0.54.0、jsonschema 4.26.0、tzdata 2026.6，均与 Windows 目标锁匹配。`requirements-search.txt` 固定 MCP、httpx2 和 Pydantic，`requirements-flight.txt` 固定历史航班包装的 Git 提交。 [运行锁](../../../requirements-lock-windows-py313.json#L1) · [搜索依赖](../../../requirements-search.txt#L1) · [航班依赖](../../../requirements-flight.txt#L1) |
| 浏览器、Node 与边界 | 本地 Chrome 可执行文件存在，文件版本 `158.0.8127.37`。Node `v24.13.0`。驱动 `.venv/Scripts/python.exe` 有 Playwright 1.58.0，Python 3.10.19，MCP 1.30.0。旧环境的 MCP 接口无法导入正式后端。`.venv-flight` 未安装 Playwright。R12 fixture 已把服务 Python 与浏览器 Python 分开。 [fixture 驱动](../../../scripts/travel_agent/run_repair_ui_fixture.py#L23) |
| 构建与 CI | 当前 Git 树无 `package.json`、npm lockfile、pytest / pyproject 配置、GitHub Actions 工作流。前端浏览器脚本与测试调用 Node 或本地 Chrome。项目入口使用 unittest/PowerShell。MCP 子进程所需 Node 入口由配置确定。 [本机启动](../../../scripts/start-local.ps1#L12) · [Node 回放见测试](../../../tests/travel_agent/repair/test_r11_stream.py#L46) |
| 启停 | `.\scripts\start-local.ps1 -DataDir <隔离数据目录> -Port <端口>` 先检查回环端口，再由现有解释器运行 `-m backend.app`。`.\scripts\stop-local.ps1 -DataDir <同一目录> -Port <同一端口>` 用进程身份及实例停止文件收尾。`.\Start-Demo.cmd -Port 8760 -NoBrowser` 经 `start-demo.ps1`，默认数据目录 `.phase2-local/demo`，会启动服务和访问本地数据。R14-01 未用这些入口启动。 [启动](../../../scripts/start-local.ps1#L12) · [停止](../../../scripts/stop-local.ps1#L49) · [Demo](../../../scripts/start-demo.ps1#L2) |
| 静态诊断 | `.\scripts\doctor.ps1 -Config <配置路径>` 或 `.venv-flight/Scripts/python.exe -B -X utf8 -m scripts.phase2.doctor`。检查配置、依赖、工具入口及相关源码。健康检查路径为 `GET /api/v2/health/live` 和 `GET /api/v2/health/ready`，需单独启动隔离服务后验证。 [PowerShell 入口](../../../scripts/doctor.ps1#L7) · [诊断范围](../../../scripts/phase2/doctor.py#L646) · [健康 API](../../../backend/app.py#L494) |

配置按进程环境和项目 `.env` 解析。测试与记录只引用变量名和是否已配置。

| 用途 | 环境变量或身份 |
| --- | --- |
| 正式模型 | `TRAVEL_MODEL_PROVIDER` 省略时取 `modelarts`，对应 `MAAS_API_KEY`，`TRAVEL_MODEL_REASONING_EFFORT` 缺省由配置链取 `max`。外部 Model ID `deepseek-v4.1-flash-1017`。备选 `radeon` 用 `RADEON_API_KEY`。启动健康与 provider 标识均无法验证模型实际经过工具回读。 [配置](../../../backend/config.py#L80) · [ModelArts 运行时](../../../backend/providers/modelarts_runtime.py#L13) |
| 数据和地图前端 | `TRAVEL_DATA_DIR` 或启动参数 `-DataDir` 设置本机状态目录。高德浏览器 SDK 用 `AMAP_JSAPI_KEY`、`AMAP_JSAPI_SECRET`。两项在本次进程与项目配置中未配置，真实 SDK 浏览器用例 BLOCKED。`AMAP_KEY` 属于后端供应商调用。 [环境模板](../../../.env.example#L1) · [地图配置](../../../backend/map_sdk.py#L24) |
| MCP/供应商 | 入口别名见 `backend/config.py` 的 `ENTRIES` 和 `SERVICE_FLAGS`，包括天气、铁路、OSM、飞常准、RollingGo、AnySearch。代表字段 `TRAVEL_M07_WEATHER_ENTRY`、`TRAVEL_12306_MCP_ENTRY`、`TRAVEL_M07_OSM_ENTRY`、`VARIFLIGHT_API_KEY`、`ROLLINGGO_HOTEL_API_KEY`、`ANYSEARCH_API_KEY`。数据来源或 HTTP/JWT 形式以 MCP 审计记录为准。 [运行设置](../../../backend/config.py#L42) · [MCP 目录](mcp-tool-catalog.md) |
| 浏览器和产物 | `TRAVEL_TEST_CHROMIUM` 指定 unittest 浏览器可执行文件，`TRAVEL_M11_PDF_BROWSER` 用于 PDF 导出浏览器。Playwright worker 可通过 fixture 参数 `--browser-python` 指定。 [回复浏览器](../../../tests/travel_agent/repair/test_r13_reply_browser.py#L52) · [fixture 参数](../../../scripts/travel_agent/run_repair_ui_fixture.py#L219) |

## 现有测试命令和分类

现有 91 个跟踪的 `test_*.py` 模块。`repair` 有 65 个。M01 有 5 个，M12 有 2 个，M20 有 5 个，M02–M11、M19、M19B、M19C、M22 各 1 个。测试数据位于 `tests/travel_agent/fixtures` 和第二阶段原始数据集。下列是可覆盖这批源码的 unittest 入口。只选要验收的目录和文件，留存每组真实退出码。

```powershell
$testPython = '.venv-flight/Scripts/python.exe'
$moduleTestDirs = @(Get-ChildItem tests/travel_agent -Directory | Where-Object { $_.Name -match '^(m\d+[a-z]?|repair)$' } | ForEach-Object FullName)
$env:PYTHONPATH = (@('.', 'tests/travel_agent') + $moduleTestDirs) -join ';'
# 测试目录内的任一模块，可分别替换目录和文件模式
& $testPython -B -X utf8 -m unittest discover -v -s tests/travel_agent/repair -p 'test_r13_structured_messages.py'
# 每组、每门的范围见后表，R13 最后完整分组见 R13-12 原始记录
& $testPython -B -X utf8 -m unittest test_r03_registry test_r03_stdio test_r13_mcp_config test_r13_map_bootstrap test_r13_structured_messages test_r13_task_handoff
node --check frontend/chat/chat.js
```

| 测试层 | 命令或模块入口 | 证据范围与网络 |
| --- | --- | --- |
| 纯函数、静态契约、JSON Schema | `unittest test_r01_settings test_r05_skills.SkillContracts test_r10_dates test_r13_reply_composer`。`node --check <js>` 检查脚本。 | 词句或参数转换、Skill 注册、组装、JS 语法。可在无模型、无业务网络运行。 [Skill 合同测试](../../../tests/travel_agent/repair/test_r05_skills.py#L14) |
| MCP Registry/SDK 和注入业务 | `unittest test_r03_registry test_r03_stdio test_r13_mcp_config test_r02_transport test_r08_goals test_r09_errors`。 | Registry 的发现、别名、缓冲协议、错误、隔离及关闭。`test_r03_stdio` 启动临时本机 MCP fixture 服务，验证真实本机进程传输。供应商能力来自 fixture/注入。 [stdio 测试](../../../tests/travel_agent/repair/test_r03_stdio.py#L15) |
| 正式 API 使用 TestClient | `unittest test_r13_structured_messages test_r13_task_handoff test_r13_hotel_draft test_r11_plan test_r11_stream test_m22a`。路由、登录、SSE、数据隔离和回复恢复经 `create_service`。 | 使用模型/工具夹具或替换件、隔离数据。`test_r11_stream` 还用 Node VM 复放 SSE 前端状态。`test_r11_plan` 名含 real itineraries 的测试也注入模型与 providers。 [结构化 API](../../../tests/travel_agent/repair/test_r13_structured_messages.py#L15) · [流式测试](../../../tests/travel_agent/repair/test_r11_stream.py#L14) · [规划注入](../../../tests/travel_agent/repair/test_r11_plan.py#L28) |
| 离线关卡 | `-m scripts.travel_agent.run_module M12 --mode offline --report <report.json>`，模块可替换 M01–M12。`-m scripts.travel_agent.run_repair_gate --gate R12 --mode offline --case-set smoke --out <evidence>`，旧运行器选择范围 R00–R12。 | 读取冻结用例、注入样本，离线 repair worker 拒绝网络。报告路径会写本地证据。旧命令不能直接接收 R14 关卡。 [模块 CLI](../../../scripts/travel_agent/run_module.py#L320) · [修复 CLI](../../../scripts/travel_agent/run_repair_gate.py#L241) · [离线网络约束](../../../scripts/travel_agent/run_repair_gate.py#L109) |
| 浏览器静态渲染与受控 HTTP | `$env:TRAVEL_TEST_CHROMIUM='<Chrome.exe>'` 后跑 `unittest test_r13_reply_browser`。`-m scripts.travel_agent.run_repair_ui_fixture --browser <Chrome.exe> --browser-python .venv/Scripts/python.exe --out <evidence>`。 | 前者用临时静态页与回复 JS，后者真 Chrome、真实本地 HTTP 服务、隔离合成 DB 和固定模型/供应商，默认拒绝外网。 [回复渲染](../../../tests/travel_agent/repair/test_r13_reply_browser.py#L52) · [浏览器 HTTP fixture](../../../scripts/travel_agent/run_repair_ui_fixture.py#L167) |
| R13 工作台真实浏览器与替身地图 | `.venv/Scripts/python.exe -B tests/travel_agent/repair/r13_workbench_browser.py <loopback-fixture-url> <Chrome.exe> <output>`。引导专项将脚本换成 `r13_11_suggestion_browser.py`。`r13_map_browser.py <Chrome.exe>` 使用脚本内固定 `127.0.0.1:8769`。 | 真 Chrome，供应商由隔离 fixture 支持。地图用例拦截高德网络并注入脚本，验收加载降级、点击、路线及截图。 [workbench CLI](../../../tests/travel_agent/repair/r13_workbench_browser.py#L145) · [引导 CLI](../../../tests/travel_agent/repair/r13_11_suggestion_browser.py#L249) · [地图脚本](../../../tests/travel_agent/repair/r13_map_browser.py#L13) |
| 真实模型协议与受限工具 | `-m scripts.travel_agent.probe_repair_protocol --out <evidence> --budget-file <budget.json> --authorization-record <authorization.json>`。旧版 `-m scripts.travel_agent.evaluate_release_model --mode fixture --report <json>` 可离线，`--mode model` 是旧 M12 真实模型加 fixture 工具。 | R02 主模型探针仅检协议与有限本地工具，使用阶段专属授权和预算。M12 评估保留历史 provider 选项，复用评分思路需单独接到当前正式模型。 [协议探针 CLI](../../../scripts/travel_agent/probe_repair_protocol.py#L165) · [M12 CLI](../../../scripts/travel_agent/evaluate_release_model.py#L364) |
| 真实模型及供应商 HTTP 试例 | `-m scripts.travel_agent.run_repair_gate --gate R12 --mode business_live --case-set smoke --budget-file <budget> --authorization-record <auth> --out <evidence>`。历史 M19 `& $testPython -B -X utf8 docs/phase2/evidence/M19/probe-scenarios.py <case-id>`，报价和食物分别用同目录 `probe-quotes.py`、`probe-food.py`。 | 历史真实测试经正式 HTTP，可能有外部费用，创建隔离数据及证据文件。启动前核对默认模型、当前订阅和调用限额，禁止将旧授权当 R14 的授权。 [修复 CLI](../../../scripts/travel_agent/run_repair_gate.py#L241) · [M19 用例及范围](../../../docs/phase2/evidence/M19/probe-scenarios.py#L210) · [报价数据保存](../../../docs/phase2/evidence/M19/probe-quotes.py#L172) |
| 真实供应商/模型的浏览器验收 | `-m scripts.travel_agent.run_repair_gate --gate R12 --mode ui --ui-mode live --budget-file <budget> --authorization-record <auth> --out <evidence>`。历史 M22 有 `probe-m22a.py`、`probe-m22bc.py` 与安全脚本。 | 旧脚本含账号、交互和本地写入，需指定隔离与授权。浏览器、供应商、模型分别取证，版本、结果 TTL、会话及取消都要断言。 [授权检查](../../../scripts/travel_agent/repair_ui_gate.py#L239) · [M22 浏览器脚本](../../../docs/phase2/evidence/M22/probe-m22a.py#L194) |

## 本次实测和旧阻塞

| 核对项 | 状态 | 记录 |
| --- | --- | --- |
| Windows doctor | PASS | `.venv-flight/Scripts/python.exe -B -X utf8 -m scripts.phase2.doctor`。退出 0，1.603 秒，`ready=true`，静态 scope，0 blockers，`acceptance=NOT_RUN`，网络、模型、供应商和 MCP 握手各 0。 |
| R14-01 六个模块回归 | PASS | `PYTHONPATH=tests/travel_agent/repair`，使用本页六模块命令。35 项，退出 0，34.648 秒。包含 SQLite 隔离 API、本机 stdio fixture 和 Mock。F 另跑 Agent/Skill 注入回归，统计见主报告。 |
| 前端语法 | PASS | `rg --files frontend/chat -g '*.js'` 枚举，逐文件执行 `node --check`。13/13，退出 0，0.900 秒。 |
| SQLite 迁移 | PASS | 正式迁移函数内存重放，数据库结构与版本详见 [数据库审计](database-audit.md)。 |
| MCP 初始化/目录 | 见 MCP 审计 | 初批 8 个有效服务在本地 Registry 初始化及发现已通过。目录可包含项目 MCP 适配器静态暴露的工具。云端目录、实际业务只读调用、费用和缺失凭据由 MCP 审计分别记录。 [MCP 审计](mcp-tool-catalog.md) |
| 本次模型/浏览器回归 | NOT_RUN / BLOCKED | 本分工未运行真实模型、浏览器或收费商务测试。真实 SDK 浏览器依赖两项高德 JS 配置，本地未配置。 |
| 旧报告口径 | 旧证据 | R13-12 五组共 192 项及两组固定供应商浏览器回归历史通过。旧 `test_r10_memory` 同一批 3/6，通过 3、断言失败 2、详情缺失错误 1。旧断言要求自然语言直查酒店，与当前表单产品要求存在冲突。第二阶段 `M15C/M18C/M20/M21/M22B/M23A` 仍有阻塞，`M23B/C/M24` 未运行。 [R13-12 验收](../../review/R13-12.md#L54) · [当前进度](../../../DEV_PROGRESS.md#L13) |

## R14 各阶段的验收入口

以下命令中的 `U` 表示项目解释器执行 `-B -X utf8 -m unittest`，不引入新的运行器约束。浏览器和真实供应商后续需要记录实际执行命令、返回码、请求计数、耗时、计费及清理证据。

| 阶段 | 本地最低回归 | 实测和通过证据 |
| --- | --- | --- |
| R14-02 数据与 API | `U test_r13_structured_messages test_r13_task_handoff test_r11_stream test_r10_memory`，数据库重放见数据库审计。 | 追踪旧版本迁移、所有权、无效参数拒绝、幂等和中断恢复。旧失败若仍存在须逐条记录、关联当前产品要求。 |
| R14-03 确认地图工作台 | `U test_r13_map_bootstrap test_r13_structured_messages test_r11_plan`，真 Chrome 的 `r13_map_browser.py` fixture 路径。 | 启用真实地图浏览器凭据，从登录开始检查 SDK、POI、地图点击、双端点、标记和刷新恢复，记录真实网络请求优先。 |
| R14-04 地图与打车 | `U test_r05_taxi_review test_r13_structured_messages test_m07 test_m08 test_m19b`。真实旧报价试例经 `probe-quotes.py`，当前浏览器通过正式工作台。 | 按实际供应商计费约束批准后做明确只读路线和报价请求。核对坐标系、路线指标、车型金额、采集时间、可信来源、取消和幂等，无下单及预订记录。 |
| R14-05 航班表单 | `U test_r13_routing test_r13_structured_messages test_r13_task_handoff`，浏览器 `r13_workbench_browser.py` 与建议测试。 | 覆盖同城多机场、同名消歧、单程/来回、乘员、双标签页及刷新、无用户确认时工具调用计数 0。 |
| R14-06 航班查询与答复 | `U test_r13_transport_delivery test_r13_structured_messages test_r03_registry test_m07`。后续授权批次用正式 messages/SSE 并对应 M19 probe 的逐断言方式。 | 从真实目录验证 Schema；记录真实航空回包、证据 ID，校验模型读取回包、正常和异常结果。 |
| R14-07 铁路和酒店工作台 | `U test_r13_structured_messages test_r13_hotel_draft test_r13_task_handoff test_m07 test_m08 test_m19b`，浏览器工作台入口。 | 核对真实铁路站码与在售窗、酒店任务条件、报价适用性/房型详情、退改缺失处理、保留部分成功。 |
| R14-08 简单 Skill 自然语言 | `U test_r05_skills test_r06_delivery test_r07_delivery test_r13_routing test_compound_delivery`。 | 以当前 ModelArts 实际会话抽样天气、景点、门票与餐饮，确认按需读 Skill，复杂关键词不触发未确认工具。 |
| R14-09 Agent 循环和记忆 | `U test_r02_loop test_r08_goals test_r09_cache test_r10_memory test_r10_evidence test_r11_stream test_r13_conversation`。 | 记录模型→工具→可用观察→模型最终回复的时序，验证追问恢复、取消、跨用户隔离、证据到期、已保存行程保护。 |
| R14-10 端到端 | R13-12 回归分组与新增 R14 用例，正式浏览器套件，旧 R12 live runner 作为证据结构参考。 | freeze 用例、商用授权、唯一基线、真实模型 ID 与费用记录。按用例逐次检查用户端界面、DB/执行记录、真实供应商及证据闭环。 |
