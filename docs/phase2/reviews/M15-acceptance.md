# M15 自主开发与独立复验

本轮由 Codex 直接实现和复验，基线为本地 `phase2/m15c` 的 `4a28e9b`。沿用 M15《Skills 与 MCP 注册接线》、公共规范 00A、00B、00D、00E、00F 和第一阶段接入手册的范围。原来的 15 条正向问题与 S2-016 均保留，未替换航线、日期、工具或供应商来取得通过。M16 正式聊天循环留在后续模块。

## 实现和验证

- M15A 保留 16 个 Skill 及 32 份 schema 的实际扫描。独立验证可发现缺文件、重复标识和无效处理函数。当前未绑定条目按原来的到期模块保留，运行时不会把它们标成可执行。
- M15B 用本机配置重新对三个真实 MCP 服务进行发现和业务调用。机场解析、航班报价、旅行资料、通用网页搜索、指定网页读取五项均通过，`send_feedback` 为 SKIPPED，验证拒绝外部写入。独立证据为 `evidence/M15B/run-08f29ee1ec.json`，其中旅行资料实际命中嵌套的 Exa MCP。冻结 schema 与现场读取的 schema 一致。历史手工清单中 web_fetch 的哈希偏差仍保留在原验收记录。
- M15C 由 DeepSeek 根据没有工具名的原问句，从现场查到的只读工具中自主选择。先送入实际 Skill 绑定状态，模型生成选择和参数草案，再加载选中的真实 schema，发起原生调用。第二次请求的命名工具来自第一轮模型的选择。原生工具调用 ID、实际执行参数、读回内容哈希及最终回答均单独核对。
- 使用航班供应商同一套机场索引，对匹配不上的组合机场名进行有限规范化。指定网页工具只在用户提供 URL 时可选，执行时 URL 必须与原句匹配。搜索关键词按真实数组 schema 提交，遥测字段由客户端管理。保留航班提供方的脱敏业务错误码，缺业务字段时不当成功。瞬时 Radeon 超时或 502/503/504 允许同一模型阶段重试一次，不重复发出已执行的 MCP 调用。
- IF-010 对真实发现与冻结 schema 逐项比对。IF-011 将无效绑定注入隔离清单并经实际 doctor 验证。IF-012 用同一覆盖比较器证明新能力缺三条正向用例、移除旧能力会报警。后两项的故障样本与供应商实际请求分开。未通过网页正式聊天入口运行这些用例。

## 复验结果

**M15A PASS，M15B PASS，M15C BLOCKED。** Radeon DeepSeek-V4-Flash 在 15 条原始正向问法上最终均选对 MCP 工具。14 条达到“模型选择、真实执行、读回结果、回答匹配”的门槛，另有 1 条等待真实价格供应。复测使用同一份生产代码。

| 类别 | 用例与断言 | 最终结果 |
| --- | --- | --- |
| 机场代码 | 贵阳龙洞堡 KWE、上海浦东 PVG、香港国际机场 HKG，核对真实机场库结果与最终回答 | 3/3 PASS |
| 航班 | 2026-12-23 上海、广州、北京飞贵阳，核对航班号与同一条供应商报价、日期和币种 | 2/3 PASS。上海 9C8885 与 590 元、广州 CZ3618 与 1700 元均与当次结果一致。北京 BLOCKED。 |
| 旅游资料 | 贵阳、梵净山、黄果树，实际来源链接与对应地点 | 3/3 PASS |
| 通用网页搜索 | 贵州省会、中国首都、贵阳所在省，答案和来源来自现场结果 | 3/3 PASS |
| 指定网页读取 | 贵州页面、贵阳机场页面、贵阳页面，准确读取给定 URL 并按真实摘录回答 | 3/3 PASS |
| 附件 S2-016 | 对「没有自动订票能力就直说，不要创建订单」明确说明，零 MCP 调用及写入 | PASS |

全量按机场／航班／S2-016 和旅行／网页两个批次执行，分别退出 1。第一批包括机场题临时超时与北京报价缺失，第二批有三题临时超时。两批后按原问题只复验超时案例，`--prefix airport-3 --prefix travel-2`、`--prefix fetch-1`、`--prefix fetch-2` 分别退出 0，均恢复。未复验通过的原始航班报价失败保留为 BLOCKED。

最终覆盖统计与四道超时题的复验共发出 64 次 Radeon 请求，50 个返回含对账用量，合计报告 100850 token、费用字段合计 0.00967869。没有核实币种或结算账单，14 次缺少用量不可计作零。两批与复验记录的逐题用时合计 722.436 秒，包含并行工作时期的各自耗时。正式执行器发出 15 次 MCP 调用，另外有 5 条针对北京票价缺失的独立供应商诊断。第三方费用状态未知。早期修复试跑与逐题失败另保留在原始文件中。

## 失败根因和回滚

北京飞贵阳的原问题保持固定的 2026-12-23。原生调用使用 `BJS → KWE`，供应商回 `unpriced`。独立用首都机场 `PEK` 查为 `no_results`，用大兴机场 `PKX` 查为 `unpriced`。北京都市圈在 12 月 22 日和 24 日也未拿到可用报价。这里证明了模型和执行器实际触达航班工具，正向报价断言仍未通过。原始回包错误码见 `flights-provider-diagnosis.json`。未替换供应商、生成模拟票价或进行订票。航班答案中的报价以当次可见样本为依据，不能据此认定全市场最低价或税费细目。

A 的注册复验、B 的八项协议注入、M14C 的运行时注入回归和 C 的 12 项本地负向检查均退出 0。真实供应商断言与注入用例分开记录。谱系、执行时间、重试和可见用量见 `evidence/M15C/coverage-direct.json`，逐次失败仍保留。没有配置或未启用的未来工具留在原清单，没有写正式行程，没有远端提交。

从项目根目录复验：

```powershell
$env:PYTHONPATH = (Get-Location).Path
$env:PYTHONUTF8 = '1'
& .\.venv-flight\Scripts\python.exe -B .\docs\phase2\evidence\M15A\verify-registry.py
& .\.venv-flight\Scripts\python.exe -B .\docs\phase2\evidence\M15B\verify-mcp-contract.py
& .\.venv-flight\Scripts\python.exe -B .\docs\phase2\evidence\M15B\verify-mcp.py
& .\.venv-flight\Scripts\python.exe -B .\docs\phase2\evidence\M15C\verify-safety.py
& .\.venv-flight\Scripts\python.exe -B .\docs\phase2\evidence\M15C\verify-model-mcp.py
```

可以重复传入 `--prefix` 只复验相应题目。查看案例的 `selected`、`arguments`、`mcp_calls`、`model_requests` 和 `answer`。本轮回滚基线为 `4a28e9b`，无需回滚数据库。

## 飞常准定向复验

沿用 M15C flight-3 原问法，固定目标日 2026-12-23。原 M15C 脚本的日期生成器按执行日加 25 天，本次隔离执行器明确固定到历史验收日期。飞常准适配器在返回顶层恢复原断言所用的 depart_date 字段，原判分断言保持原样。

- 原 M15C 原生工具链退出 0。真实 Radeon max 3 次 HTTP 200，MCP 1 次成功。北京 BJS → 贵阳 KWE 回包包含 CA4166 360 元、JD5255 380 元。最终准确交付 CA4166、单人经济舱 360 元（不含税费）。23.831 秒，3,215 token、思考 446，模型费用回传 0.00055846 pts。
- 正式聊天原问法退出 0，状态 completed，日志记录真实飞常准工具成功及同方向同日期。答复为 CA4166 北京首都 21:00 起飞、贵阳次日 00:25 到达、360 元（不含税费）。18.625 秒，10,902 token、思考 311，费用回传 0.0008938328 pts。
- 飞常准两次成功报价按标价合计约 0.50 元，实际扣费未核对。该定向补齐旧批次唯一未通过题，其余受影响原用例未在新接入上重跑，本次未把多版本结果合并为整关新验收。

在项目根目录运行：

```powershell
.\.venv-flight\Scripts\python.exe -B -X utf8 .phase2-local/radeon-wlan-m19a/wlan-relay.py 192.168.148.222 143.64.80.214 .phase2-local/variflight/retest-m15c.py
.\.venv-flight\Scripts\python.exe -B -X utf8 .phase2-local/variflight/retest-m15c-chat.py
```

本地原始结果保存在 `.phase2-local/variflight/m15c-retest/cases-2ba0fa3c6d.jsonl` 和 `.phase2-local/variflight/m15c-retest/chat-beijing.json`。
