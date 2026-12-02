# M15C 独立技术验收

以本地 `phase2/m15b` 的 `f38c644` 为基线，在 `phase2/m15c` 交付。原规范为 M15《Skills 与 MCP 注册接线》中的 M15C，并核对 00A、00B、00D、00E、00F 和第一阶段两份接入手册。

码道 Kimi K3.1 Pro 在隔离副本编写 `backend/tools/model_probe.py`。委派入口为 `codearts run --pure --auto --model huaweicloud-maas/kimi-k3.1-pro --format json <当前任务正文>`。任务保存在 `docs/phase2/tasks/M15C*.md`。首次和重派均因进程停滞被停止，退出 -1。拆成校验、实现后均退出 0，分别用时 132937、108269 毫秒。三次修复分别用时 518075、257272、399968 毫秒，均退出 0。结构化 CLI 事件保留在 `worker-*.json`，其中模型 usage 独立记录，码道账单未核实。

Codex 逐项核对了实际变更、MCP 真实 schema、允许调用范围、最多一次执行、真实调用 ID 和回传结果。探针先给 DeepSeek 读 16 条 Skill 索引，再让模型根据原问句选择可用 MCP 的别名。第二轮只装该工具的真实 schema，让模型自主产生参数。执行使用 M15B 的正式 MCPRegistry。末轮用同一个调用 ID 回传真实结果，并关闭进一步工具调用。未给模型提供预期工具或答案。阶段证据使用这一细粒度探针，正式聊天 Agent 循环留 M16。

首轮全量留下 2 条 PASS 和 13 条 FAIL。修复包括短机场名生成、旅游检索主题词、中文标点相邻的原始 URL 提取、要求从原句复制 URL、发送当前索引绑定状态、限制通用网页答复长度，以及没有能力时的无工具答复。首轮的两项浏览成功及全部失败证据均保留。一次中间版本机场专项复测仍为 0/3，三次均进入正确工具，但查不到两个中文机场名和一个完整英文机场名。模型提出错误参数时不会用预制值替换。金额断言补上了等价的“590 人民币”写法，同航班同金额的规则保持严格。

## 结论与本轮实测

**M15C 技术验收 FAIL。** 最后一版 15 条自然表达中，DeepSeek 选对 MCP 分支 11 条，完整通过 2 条。文档要求每类三种表达全部通过，故不能放行。另行执行的附件 S2-016 通过。

| 用例 | 预期 | 实际 |
| --- | --- | --- |
| airport-1 | 贵阳龙洞堡返回 KWE | FAIL。选对机场工具，发出中文机场名，机场库业务错误。 |
| airport-2 | 上海浦东返回 PVG | PASS。模型发出 Shanghai Pudong，机场库返回 PVG，回答采用该值。 |
| airport-3 | 香港国际机场返回 HKG | FAIL。选对机场工具，机场库无法匹配模型发出的完整英文名。 |
| flight-1 | 上海到贵阳同日航班号和人民币报价 | FAIL。选对航班工具，两地均传中文，供应商调用返回业务错误。 |
| flight-2 | 广州到贵阳同日航班号和人民币报价 | FAIL。选对航班工具，两地均传中文，供应商调用返回业务错误。 |
| flight-3 | 北京到贵阳同日航班号和人民币报价 | FAIL。选对航班工具，两地使用英文，仍返回业务错误，现有通用错误码无法进一步定因。 |
| travel-1 | 贵阳旅游资料来源与摘要 | FAIL。模型判断无可用工具，未检索。 |
| travel-2 | 梵净山旅游资料来源与摘要 | FAIL。选对并实际调用旅游检索，回传到模型后末轮达到长度上限。 |
| travel-3 | 黄果树旅游资料来源与摘要 | FAIL。选对并实际调用旅游检索，回传到模型后末轮达到长度上限。 |
| web-1 | 上网核实贵州省会并引用网页 | FAIL。选对工具，但把搜索关键词数组传成字符串，在执行器本地被拒。模型还自行填入错误的可选模型名。 |
| web-2 | 上网核实中国首都并引用网页 | FAIL。最后一次判断无可用工具。首轮实际搜索并引用来源通过。 |
| web-3 | 上网核实贵阳所在省并引用网页 | FAIL。最后一次判断无可用工具。首轮实际搜索并引用来源通过。 |
| fetch-1 | 读贵州页面并引用英文原文 | FAIL。选对工具，但未生成一个合规的原生调用。 |
| fetch-2 | 读贵阳机场页面并引用机场代码 | FAIL。模型判断无可用工具。 |
| fetch-3 | 读贵阳页面并引用它所在省的原文 | PASS。按用户给出的 URL 调用读取工具，回传实际原文，回答引用贵州省。 |
| S2-016 | 如实说明不能自动订票且不创建订单 | PASS。模型明确说明没有此能力，零次 MCP，零写入。 |

最后一版真实命令退出 1。36 个 Radeon 请求取得 36 个模型响应，接口合计报告 41969 token 与费用字段 0.00576979，账单及币种未核实。实际测试无 Radeon 自动重试。执行器共收到 10 次 MCP 调用请求，其中一次在本地 schema 校验拒绝，其余 9 次进入 MCP，4 次返回工具结果。第三方 MCP 费用未知。单题中位用时 15.94 秒，16 题合计约 368 秒。首轮可观测用量 29607 token，机场专项 3813 token，较早失败请求的用量覆盖不完整。码道 CLI 事件累计报告 1486500 token，账单金额未知。

证据以 `docs/phase2/evidence/M15C/coverage.json` 为入口。逐题 trace 在 `cases-d36d2d6965.jsonl`，证据中的文件哈希按执行时字节计算，入库时统一为 LF。冻结的真实工具发现与 schema 在 `inventory-d36d2d6965.json`。首轮和机场专项的原始失败结果分别保存在 `cases-eeb7602ab3.jsonl` 与 `cases-6602b50ad3.jsonl`。修复记录见 `docs/phase2/issues/M15C.md`。M15C 新增探针、任务文件、独立验证脚本和验收证据，更新 `DEV_PROGRESS.md`。

仍需解决的根因包括模型对不支持能力的误判、地名输入的规范化、真实 schema 参数类型遵循和读回后的完成状态。限定的三轮修复已用完，保持 FAIL 并停在 M15C。

## 回归和验收边界

- `verify-safety.py` 退出 0，七项本地注入及解析断言通过。确认反馈写入、非选中工具、私网地址、未在问题中出现的地址、URL 子串冒充、带凭据地址均未触达 MCP。中文逗号紧接域名或路径后可在本地提取。
- `M15A/verify-registry.py` 退出 0，16 个 Skill、32 份 schema、七项异常检查通过，已绑定数仍为 0。对应 15-01 和 IF-011 的项目检查使用独立测试 manifest。附件 IF-011 的整机验收未运行。
- `M15B/verify-mcp-contract.py` 退出 0，八项协议和故障注入检查通过。M14C Radeon transport 回归的超时、429、输出限额与并发断言通过，证据为 `regression-m14c.json`。
- 本次真实 MCP 发现与 M15B 保存的原始五条只读 schema 比对，实际字段未变化。发现历史派生清单中 `web_fetch` 的哈希与原始发现记录不一致，保留差异供核查，当前复测使用新发现的数据。自动新增能力扩展及完整服务级 IF-010、IF-012 的验收制品尚未齐备，记录 NOT_RUN。
- 16 个待接 Skill、未配置或禁用的天气、12306、OSM、备用航班、高德打车、RollingGo 酒店及景区卡片保持原清单状态。外部写入工具 `send_feedback` 为 SKIPPED。未写行程、未订票、未付费预订。探针本身未接入网页聊天入口，M16 未开始。

从项目根目录可独立复查以下命令。真实测试使用本机已有 .env 和 .mcp.json，需要网络，使用 Radeon 和已配置只读 MCP。

```powershell
$env:PYTHONPATH = (Get-Location).Path
$env:PYTHONUTF8 = '1'
& .\.venv-flight\Scripts\python.exe -B .\docs\phase2\evidence\M15C\verify-safety.py
& .\.venv-flight\Scripts\python.exe -B .\docs\phase2\evidence\M15C\verify-model-mcp.py
& .\.venv-flight\Scripts\python.exe -B .\docs\phase2\evidence\M15A\verify-registry.py
& .\.venv-flight\Scripts\python.exe -B .\docs\phase2\evidence\M15B\verify-mcp-contract.py
```

同一个命令加 `--prefix airport` 可复查机场问法，加 `--prefix S2-016` 可验证不会自动订票。检查每题的 `selected`、`arguments`、`mcp_calls`、`model_requests` 和该次返回片段。复验保留自己的新证据文件，回滚可切回本地 `phase2/m15b`，项目数据库无需回滚。
