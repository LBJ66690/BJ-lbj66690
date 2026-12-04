# 贵州旅游主 Agent 六组 Benchmark

实验输入来自 Astra 2026-12-03 的四份附件及题库原提交。八个 JSONL 和 Schema 保留原字节。独立的 CSV 和 JSON 矩阵记录 100 题、214 轮、462 个适用组合和 570 次计划尝试。A 68 题适用六组，B 22 题适用 B4/B5，C 10 题适用 B5。

| 组 | 测量方式 |
|---|---|
| B0 | 正式 ModelArts 传输，公共指令、本组本题已发生的对话、当前原话 |
| B1 | B0 加确定性本地知识包 |
| B2 | B0 加只读正式 Skill 文本包 |
| B3 | 两份独立容量的 B1/B2 材料，固定顺序 |
| B4 | 同一正式 run_agent、B3 材料包、逐题独立的当前对话。允许地点、知识、已配置的受控路线/天气及本轮观察回读；SQLite 在决策期间持有独占写入槽。当前会话可调用 read_saved_trip 只读本账户版本；需要地点全名时由模型继续按返回的 ID 查目录。 |
| B5 | 正式认证聊天、原有产品分支和新建 SQLite。C 可走正式页面、确认动作和独立数据库取证 |

具体字段映射、旧额度限制和未冻结指标见 [assertion-map.md](assertion-map.md)。

## PowerShell

项目根目录下运行。默认使用已有 `.venv-flight`，可由 `BENCH_PYTHON` 指定现有解释器。浏览器单独复用 `.venv` 中的 Playwright，支持 `BENCH_BROWSER_PYTHON` 和 `BENCH_BROWSER_PATH`。脚本无参数只显示帮助。

```powershell
.\benchmark\bench.ps1 validate
.\benchmark\bench.ps1 inventory
.\benchmark\bench.ps1 plan --id GZ-UNDERSTANDING-005
.\benchmark\bench.ps1 plan --category execution_chain
.\benchmark\bench.ps1 plan --layer A
.\benchmark\bench.ps1 plan --layer B
.\benchmark\bench.ps1 plan --layer C
.\benchmark\bench.ps1 plan --all
.\benchmark\bench.ps1 report '<运行目录>\report.json'
.\benchmark\bench.ps1 review '<运行目录>\report.json' --export
.\benchmark\bench.ps1 review '<运行目录>\report.json' --apply '<独立评审目录>\review.json'
.\benchmark\bench.ps1 compare '<旧报告>\report.json' '<新报告>\report.json'
```

上面的操作仅使用本地输入。Astra 审查和用户确认实际预算后，重新用 `plan ... --max-model-requests <确认的上限>` 冻结选题、重复、顺序、产品 SHA、材料、环境和上限。届时通过 `run --plan '<计划目录>\plan.json' --authorize-live` 派发 ModelArts；业务浏览器验收加 `--browser`。这个受控入口限制外部工具到本地验证及 B 层路线、天气的明确模拟，独立真实供应商观测尚未接通。旧报告或中断运行可 `--resume '<父运行目录>'`，保留当时的证据并先查已有 run，候选请求不重发。运行有 BLOCKED、未判定或 FAIL 返回 1，命令、输入或授权错误返回 2。

本地目录为 `.phase2-local/benchmark/runs/<UTC+随机ID>`。目录内保留计划、逐轮脱敏轨迹、独立数据库证据、必要截图、失败明细和分层报告。比较先核对协议、数据、材料、模型、评审和条件，再按题聚合每个预注册重复，保留所有排除原因。正式评分由独立评审导入，原判与复核记录同时保留。综合分与通过率按相同分母比较，模拟模型和供应商结果单列。

B0～B3 的非流式文本请求在每轮共享截止时间内等待响应头，收到响应头后使用 75 秒正文读取空闲时限。建计划时可用 `--text-turn-seconds 180 --text-output-tokens 16384` 复现长回答配置；实发输出上限包含推理预留，重试共享本轮剩余时间。

## 离线验证

```powershell
.\.venv-flight\Scripts\python.exe -B -X utf8 -m unittest discover -s benchmark -p 'test_*.py' -v
```

测试使用显式注入的本地 HTTP 模型响应，覆盖正式消息入口、会话隔离、真实本地 SQLite、原题校验、材料容量、评分、检查点目录和配对。费用栏缺正式账单时保持空值。
