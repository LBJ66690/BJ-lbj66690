# 已保存行程局改预览回读验收

2026-12-03（Asia/Shanghai）。正式分支为 `codex/guizhou-travel-r13-natural-conversation`，本地和远端 HEAD 均为 `3d4a13f137f4bfe5f6ed70c3178111f0d3a74b25`。本轮范围是架构体检第一项中的**已保存行程局改预览**。既有业务改动留在原工作树。所有版本写入验证使用隔离测试数据。

## HEAD 基线与修改前对照

在原目录并行运行两次相同的 61 项离线测试。HEAD 进程用 Python 导入加载器对已修改模块执行 `git show HEAD:<path>` 取得的字节，禁止导入未跟踪模块，未切换分支或创建开发副本。工作树进程按常规导入。两次均退出 1。HEAD 耗时 188.595 秒，工作树耗时 192.817 秒。两次的 17 个 failure 和 6 个 error（含子用例）按测试标识和输出明细逐条一致，均为既有问题。本轮保留原断言。

PowerShell 将加载器和 unittest 套件脚本通过 stdin 传给 `./.venv-flight/Scripts/python.exe -B -X utf8 -`，`PYTHONPATH=tests/travel_agent/repair`。套件如下。

```text
test_r02_loop test_r03_registry test_r03_stdio test_r13_routing
test_r13_reply_composer test_r13_structured_messages test_r13_task_handoff
test_r14_02b_map_selection
```

修后用同一套件再运行 61 项，耗时 143.796 秒，退出 1。逐条比对仍是相同的 17 个 failure 和 6 个 error，新增失败和错误均为 0。该套件总体保持 `FAIL`，局改专项结果见下。

## 修改和证据

`run_agent` 的预览工具沿用草案的原生回读路径。回执包含实际差异、规则状态、待核实事项、时间和费用影响、是否待确认以及 `saved=false`。原 `tool_call_id` 用于关联下一次模型请求，工具循环继续执行同批独立动作。预览卡、会话确认状态与正式版本事务继续使用原实现。终稿协议无法完成时，已生成的预览仍可查看。 [Runtime](../../backend/agent/runtime.py#L1207)

| 检查 | 结果与断言 |
| --- | --- |
| 新增 HTTP 离线回归 | `test_saved_trip_preview_returns_to_model_before_explicit_commit` 修前退出 1，预览后仅一次模型请求。修后与 `test_r02_loop` 合跑 5 项 `PASS`，1.848 秒，退出 0。第二次模型请求收到 `preview-1` 和 `form-1`，同批表单成功，终稿来自模型，预览版本仍为 r1。确认得到 r2，使用同一个幂等键重放仍为 r2。另一日和住宿字段保持一致。 [新断言](../../tests/travel_agent/repair/test_r11_plan.py#L175) |
| 原有版本事务 | `test_m09.Module09` 的零写入、单版本、并发、响应丢失、跨属主及过期相关五项 `PASS`，5.131 秒，退出 0。 |
| 无效终稿保全 | 注入模型在看到预览后连续返回无效 JSON，修复分支仍交付原预览卡，版本保持 r1。Python stdin 探针退出 0，进程约 2.86 秒。 |
| 真实 ModelArts 定向验收 | **PASS**。正式消息与确认接口，隔离测试 SQLite。模型 `deepseek-v4.1-flash-1017`，思考档 max。单一 run `r_7f17bc2f352e4887995e5d005b9d63d4`，两次真实请求 HTTP 200，第二次包含原调用 ID，终稿来源 `agent`。预览只改变一站，版本在确认前为 r1，确认后为 r2，命令退出 0。14.705 秒，19,313 tokens，业务供应商 0 次，模型账单金额未返回。同批后续工具使用独立离线夹具验证。 |

新增回归命令为 `./.venv-flight/Scripts/python.exe -B -X utf8 -m unittest -v tests.travel_agent.repair.test_r11_plan.PlannedTrips.test_saved_trip_preview_returns_to_model_before_explicit_commit tests.travel_agent.repair.test_r02_loop`。版本事务验证使用 `PYTHONPATH=tests/travel_agent;tests/travel_agent/m09;tests/travel_agent/repair`，同一 Python 以 `-B -X utf8 -m unittest -v` 执行 `test_m09.Module09` 下编号 01、02、05、06、07 的事务测试。真实探针以同一 Python 的 `-B -X utf8 -` 从 PowerShell stdin 启动，复用 `PlannedTrips` 创建测试行程并换入真实 ModelArts 客户端。上限两次模型请求，每次最多一次上游尝试。部署与浏览器实测为 `NOT_RUN`。

原始依据来自 Word 合集 00B 单智能体编排与运行时、00C 后端接口数据与并发契约、M16 单 Agent 循环与系统提示词、M21 局部修改确认与重新复查，及数据集的正式行程零写入契约。历史局改单例见 [开发记录](../../DEV_PROGRESS.md#L5)，与本轮真实回读证据分开。 [架构发现](AGENT_ARCHITECTURE_AUDIT.md#1-已保存行程的预览工具执行后提前退出当前本地改动)
