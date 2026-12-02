# M16 单 Agent 本地聊天验收

基线为本地 `84c1d3c`。北京到贵阳的航线与指定日未返回票价属于不同事实，已追加到 `docs/phase2/issues/M15C.md`，M15C 的原报价用例保持 BLOCKED。根据用户授权继续 M16 的独立部分。

## 实现与核对

| 规范要求 | 实现 |
| --- | --- |
| 00B、00E 主循环和实际提示词 | `backend/agent/context.py` 从磁盘加载 00E 原文件，注入北京时间、当前会话和 16 项实际 Skill 索引。未绑定 Skill 不执行。非空许可 schema 由当前 Registry 的真实发现产生。 |
| M16A 模型决策、执行和读回 | `backend/agent/runtime.py` 使用 Radeon 的原生工具调用。通过实际 MCPRegistry 校验执行，按相同调用 ID 回送真实观察，模型继续决策或生成答复。记录实际提示词与 schema 哈希、各轮 ID、用量和读回参考。 |
| M16B 答复与澄清 | `backend/agent/protocol.py` 验证文本、证据 ID、至多一个问题和结果类型。通过 `contracts/travel_agent/v2/reply.schema.json` 检查真实 HTTP 回复。支持直接回答、澄清、部分完成和失败。 |
| 00C、M16C 任务控制 | `backend/app.py` 增加认证消息、状态、SSE 回补和取消。复用同一账户、会话和 SQLite 库。数据库增量迁移到 v2。通过 `backend/agent_storage.py` 写短事务，通过 `backend/agent_service.py` 控制全局两个、单服务一个并行、单轮总期限以及重启标记 interrupted。每轮最多五次模型决策、四次工具执行。 |

码道按 `docs/phase2/tasks/M16A.md` 通过 `codearts run --pure --auto --model huaweicloud-maas/kimi-k3.1-pro --format json <任务正文>` 在独立副本启动。304662 毫秒后因停滞停止，退出 -1，没有业务代码落盘。Codex 接手实现。CLI 脱敏事件在 `worker-initial.json`。没有安装依赖和远端提交。

## 真实结果

| 关卡 | 实际结果 |
| --- | --- |
| M16A | PASS。16-01 通过真实本地 HTTP 发起。DeepSeek 选中通用网页搜索和网页原文读取，两个真实结果返回后通过相同调用 ID 进入后续模型决策，最后用两个证据 ID 答出贵州省会是贵阳。最终一轮在一次 Radeon 首字节超时和一次 JSON 纠正后完成。 |
| M16B | BLOCKED。7 个附件对话用例均实测通过，S2-020 首轮一次问多项，修正后只问出发日期。原句“我明天去贵阳”先错误追问，后复测仅确认且零工具调用。16-04 自然复合问题仍有问题，最新试验查到省会但在机场解析和工具次数边界耗尽后未实际完成票价查询，保留 FAIL。天气、地图入口在 .mcp.json 和一期环境变量中均未配置，“查明天天气并看看去青岩怎么走”的真实业务联测保持 BLOCKED。补充用例在用户已给定 BJS/KWE 时真实触达航班供应商，报价失败后保留成功的网页出处，准确返回 partial。证据为 `http-e248d5bc9fc0.jsonl`。 |
| M16C | 取消、会话隔离和重复调用验证通过。取消时真实运行已经进入模型阶段，关闭 SSE 后任务仍运行，随后取消生效，没有新增工具调用或正式行程写入。同一服务中另一个账号的并发会话独立完成，跨账号访问与重复提交均有实际断言。C 的检查证据已保存，整关随 B 阻塞保留 BLOCKED。 |

16-01 与最终澄清、取消证据见 `http-f3ff455c0c1f.jsonl`。附件七题的原始批次及失败见 `http-42238dc77e72.jsonl`。16-02 原句复测见 `http-2d558e386174.jsonl`。16-04 的最新原问法见 `http-2c9f30001b61.jsonl`。两并发会话的取消和隔离见 `http-83a38d240a56.jsonl`。16-01、S2-020、16-06 最后一批命令退出 0。16-06-isolation 和 16-02 各自复验退出 0。先前批次的超时、格式错误和不完整结果均保留。

运行耗时、请求、可见用量和报告费用见 `summary.json`。早期应用错误与取消前已派发但未返回的模型调用只保留可观测记录，未将缺失用量当作零。第三方 MCP 和 Radeon 结算账单未核实。

重复调用、未授权工具、空业务返回、模型循环上限以及提示词版本变化检测用同一运行时代码做了 5 项注入验证，均通过。M13B 真实 HTTP 的账号、会话及行程保存回归通过。M13C 实际 Windows 启动、备份升级、恢复与锁定数据回归通过。两组回归的证据分别为 `../M13B/http-95435acd0104.json` 和 `../M13C/3ebd87e8b7.json`。

同一问题另跑了旧 typed 分类器的真实 Radeon 对照。两题分别输出 verification 和 itinerary 结构，完整会话的新运行时记录真实工具选择、实际回读、回答和澄清。对照只运行了旧分类子步骤。证据为 `old-typed-comparison.json`，供应商账单未核实。

## 可复查命令与边界

从项目根目录设置 `$env:PYTHONPATH = (Get-Location).Path` 和 `$env:PYTHONUTF8 = '1'`，再分别执行以下命令。

```powershell
& .\.venv-flight\Scripts\python.exe -B .\docs\phase2\evidence\M16\verify-http.py 16-01 16-02 S2-020 16-04 16-06 16-06-isolation
& .\.venv-flight\Scripts\python.exe -B .\docs\phase2\evidence\M16\verify-controls.py
& .\.venv-flight\Scripts\python.exe -B .\docs\phase2\evidence\M16\verify-old-typed.py
& .\.venv-flight\Scripts\python.exe -B .\docs\phase2\evidence\M13B\verify-m13b.py
& .\.venv-flight\Scripts\python.exe -B .\docs\phase2\evidence\M13C\verify-m13c.py
```

实测运行在独立的本机数据库，登录确认和锁定行程的现有行为保留。旧 M11 演示入口保留用于历史回归，M16 实际接线入口为 `/api/v2/conversations/{id}/messages`。网页工作台接入和正式行程生成仍按后续模块推进。回退需要一起回退 M16 代码及提示词，并从迁移前的数据库备份恢复到新的路径。现有数据库不能直接交给只认识 v1 的运行程序。
