# 贵州旅行 Agent 修复交接

**当前接手点为 R12.2。** 首批五例已通过，本轮只续跑 A12/A23。剩余 37 次场景和真实界面验收仍等待独立授权。 见 [续跑报告](r12-resume.md) 与 [总验收状态](final_report.md)。

## R05 实施前的交接存档

**接手点是 R05.1。R00 至 R04 已通过，R05 至 R12 尚未开始。** 本文记录 2026-12-01 的本地工作树和验收状态。

## 可直接交给接手 Agent

> 请在 `C:\Users\谭友俊\Desktop\ict\guizhou-travel-agent` 当前工作树接手。先完整阅读 `C:\Users\谭友俊\Downloads\guizhou_agent_codex_repair_manual.md`，再核对项目的 `AGENTS.md`、`DEV_PROGRESS.md`、`docs/repair/HANDOFF.md` 和 `docs/repair/progress.json`。从 **R05.1** 开始，按 R05 至 R12 顺序执行。先写断言，能复现的先留失败记录，再改业务代码。每个修改点立即跑测试并留证据，当前关全部必测和受影响回归通过后，报告结果并暂停，等我说继续再进下一关。同一关内自行完成技术验收。保留脏工作树、已有修复、单旅行主 Agent 和当前模型。操作限本地，禁止提交、推送、部署、自动安装项目依赖、交易和未确认的正式数据写入。真实实测只使用该批次已确认的范围和预算。

## 工作树与资料

- 仓库是 `C:\Users\谭友俊\Desktop\ict\guizhou-travel-agent`，当前分支 `phase2/teammate-rag`，HEAD `c284f68`。交接文档创建前有 52 个修改项和 292 个未跟踪项，未配置 Git remote。务必使用这份工作树，当前修复在本地未提交文件中。接手前重新查看 `git status --short`。
- [项目协作要求](../../AGENTS.md) · [项目进度](../../DEV_PROGRESS.md) · [R 系列基线](baseline.md) · [逐关证据索引](progress.json) · [断言清单](gate_manifest.json)
- 原始第二阶段资料在项目根目录的 `贵州旅游Agent_第二阶段开发与真实验收方案_Word合集`，入口是其中的 `README_先读我.txt` 和 `document_manifest.json`。按当前关查对应公共规范。手册的执行顺序采用本交接开头所列 R 系列 Markdown。
- 正式默认模型仍为 ModelArts MaaS `deepseek-v4.1-flash-1017`，默认思考档 `max`，保留网页原有选择。使用项目现成的 `.venv-flight\Scripts\python.exe`。密钥、本地配置值、数据库和真实原始回包留在本机受控位置，证据只保存脱敏字段。

## 已通过的范围

| 关卡 | 已验收内容 | 层级及结果 |
| --- | --- | --- |
| R00 | 基线、固定 30 个场景、验证执行器 | 离线 60 项 |
| R01 | 配置优先级、能力可用性和脱敏运行事件 | 离线 88 项 |
| R02 | 原生工具调用协议、截断及回读恢复 | 离线 93 项。真实模型加本地测试工具 9/9，27 次模型 HTTP 请求，13,863 输入 token，1,409 输出 token，业务供应商请求 0，实际费用未知。 |
| R03 | MCP 输出校验、连接复用与取消、派发预算 | 离线 121 项。另有 5 项使用真实本地 MCP stdio 传输，业务响应来自测试服务。 |
| R04 | 多目标缺项、天气与公告同轮完成、能力并集和打车选择 | 正式消息 API、独立 SQLite、模型及供应商注入。12 项必测和 124 项回归通过，包括全部 51 项 M20。 |

各关有重复纳入的回归，按关看计数。R04 的天气、酒店和打车参数、修改前后的失败与通过记录及局部回滚方法，见 [R04 验收报告](r04.md) 和 [R04 源码补丁](evidence/R04/r04-source.patch)。R04 整关首跑曾发现 3 项 M20 回归，修复后原测试全部通过。正式页面渲染与真实业务供应商尚待 R12 实测。

## 第一件事是 R05.1

### 已有代码

| 位置 | 现状 |
| --- | --- |
| `skills/manifest.json` 与 `skills/*/SKILL.md` | S1–S9、E1–E7 共 16 项。交接时调用实际 registry 核对，16 项都有正文哈希，16 项都是 `unbound`。 |
| `backend/skills/registry.py` | `load_registry()` 已校验清单、引用路径、正文、输入输出 schema 和 handler 声明，返回正文和 SHA-256。复用此处校验。 |
| `backend/agent/context.py` | `context()` 目前返回空的已加载 Skill 集合，正式对话的系统消息还没有 R05 的短索引或按需加载链路。 |
| `backend/agent/runtime.py`、`backend/tools/capabilities.py`、`backend/agent/task_state.py` | R04 已接通本地原生工具 `discover_capabilities` 和 `register_goals`。新工具应沿同一套模型 specs、白名单、schema 校验和 `tool_call_id` 回读接入。 |
| `backend/app.py`、`backend/agent_service.py` | `GET /api/v2/chat/capabilities` 已列出 Skill 名称和绑定状态。天气、行程和导出有原有手动入口，保留。正式聊天入口是 `POST /api/v2/conversations/{conversation_id}/messages`。 |

### 先写四条回归

| 断言 | 验收内容 |
| --- | --- |
| T05-01 | 16 个 ID、名称和正文哈希可追到实际 registry。短索引显示适用任务、简短说明、规程可读状态、绑定状态、必需和缺失能力。 |
| T05-02 | 不存在的 ID、`../.env` 和任意模块路径在读取、导入或执行前被拒绝。 |
| T05-03 | 在独立测试副本修改正文后，哈希变化，缓存失效。 |
| T05-04 | 从正式消息入口检查实际给模型的 native specs，模型按需调用 `read_skill`，对应 `tool_call_id` 收到版本、哈希和有大小限制的正文。区分 `model_requested` 与 `server_preload`，并记录真实的本地读取次数。 |

建议在 `tests/travel_agent/repair/test_r05_skills.py` 写测试，并在 [断言清单](gate_manifest.json) 的 R05.1 各条填 `directory`、`pattern`、`method_prefix`。当前 R05 条目还没有绑定执行器。空套件和未绑定执行器有明确状态，不能替代实际失败复现。可参照 R04 用正式消息入口、独立 SQLite、注入模型和供应商。暂用现有正文和业务工具，把动态执行限制在显式获准的本地工具上。

```powershell
Set-Location -LiteralPath 'C:\Users\谭友俊\Desktop\ict\guizhou-travel-agent'
$RepairPython = '.\.venv-flight\Scripts\python.exe'
& $RepairPython -B -X utf8 scripts/travel_agent/run_repair_gate.py --gate R05 --checkpoint R05.1 --mode offline --out docs/repair/evidence/R05/R05.1-before
& $RepairPython -B -X utf8 scripts/travel_agent/run_repair_gate.py --gate R05 --checkpoint R05.1 --mode offline --out docs/repair/evidence/R05/R05.1-after
# R05.1、R05.2 和 R05.3 分别通过后再跑
& $RepairPython -B -X utf8 scripts/travel_agent/run_repair_gate.py --gate R05 --mode offline --include-regression --out docs/repair/evidence/R05
```

上面是接手命令，此次交接未执行。R05 回归覆盖受影响的 R04 流程及 m19、m19b、m19c、m20，并检查能力页和相关既有测试。特别核对 `tests/travel_agent/m20/test_chat_tourist.py::test_weather` 的简短问句保护。现存测试按旧提示词文字断言，若 R05 短索引使其失效，补上行为等价或更严格的断言，确认简单天气没有加载无关全文，天气工具仍实调并回读。保留原调用参数与结果保护。

R05.2 再做 16 项绑定核对表，验证可读、可执行和业务完成各自的证据。R05.3 再补逐次 trace 与 S5、S3、E3 的规程、能力、观察、交付链路。加载规程单独记账，业务 evidence ID 由已回读和校验的业务结果产生，同时标明测试层级。R05 全部 10 项断言及受影响回归通过后汇报并暂停。

## 后续顺序与最终验收

| 关卡 | 下一步重点 |
| --- | --- |
| R06 | 公告在线、缓存和显式离线的来源选择。 |
| R07 | 受控消费可信搜索结果中的 URL，回读原文并追踪来源。 |
| R08 | 目标级循环、共享预算、停止与已查结果保留。 |
| R09 | 参数反馈、有限重试、查询复用和恢复记录。 |
| R10 | 北京时间日期解析、会话条件优先级与可追溯证据。 |
| R11 | 结果交付、正式聊天与主页规划、修改、确认和导出两条路径。 |
| R12 | 42 次场景运行，界面 8 类交互单列，真实能力矩阵与最终报告。 |

- 附录 A 的固定场景在 [cases.json](../../tests/travel_agent/fixtures/repair/cases.json)。R12 的 42 次是首轮 30 例加六例各重复两次，包含故障注入和无工具例。先跑 A04、A06、A10、A12、A23。分别记录离线、注入、真实本地 MCP、真实模型加本地工具、真实业务供应商和界面测试的结果。
- R02 已用的授权只覆盖该轮协议测试，上限为 40 次 ModelArts HTTP 请求、20 万输出 token 额度、900 秒，业务供应商请求为零。**R12 首批已通过，A12 和 A23 的追加预算只覆盖本次续跑。首批以外的场景和真实界面仍需单独授权。**缺条件时明确记录 `BLOCKED` 原因。现有 runner 已支持离线、本地 MCP 和 R02 协议探针，R12 的业务与界面执行器仍需按手册接入。
- 每个修改点保留修改前后命令、退出码、断言、脱敏实际参数、按层计数和局部补丁。每关通过后更新 `docs/repair/progress.json`、`DEV_PROGRESS.md` 与证据索引。最终交付 `docs/repair/final_report.md`、逐项验收、真实能力矩阵、代码修改清单、未解决事项和回滚说明。
