# M14C 取消、限流与生产模式验收

M14C 独立验收通过。码道 Kimi-K3.1-Pro 实现 backend/providers/radeon_runtime.py。首次读完后未落盘，Codex 结束该进程并缩小任务。第二次生成代码后，审计发现错误构造签名、流式请求参数、输出限额和关闭边界不符合约定，返回码道单独修正。三次 CLI 均使用 codearts run --pure --auto --model huaweicloud-maas/kimi-k3.1-pro --format json。耗时、退出码、Token 和工具记录见 evidence/M14C 的脱敏 worker 日志。

| 断言 | 实测结果 |
| --- | --- |
| 14-06 / IF-009 真生成取消 | Chrome 打开受控回环验证页，等待实际 Radeon 正文后点击停止。浏览器 AbortController 断开请求，服务关闭上游流，仅送一次正文触发信号，未发后续请求。另通过 Python 实际取消运行任务。 |
| IF-008 429／期限／断线 | 独立注入 429 连续失败及一次失败后成功，最多两次请求。注入连接超时、断线及总期限到期均得到预期错误。并发上限 2，超限输出在本地拒绝，慢消费者下一次读取报告期限并释放上游。故障注入不代表 Radeon 线上故障。 |
| 生产模式复核 | runtime-3f2b0fc529 验证真实选工具与结果消费、严格 JSON、非法 schema 拒绝与真实流式。生产 profile 冻结为 native_tools。主 Agent 的接线在后续关卡。 |
| 用量保真 | two live cancellation probes 未观测到最终 usage，值为 null。模型可能已生成更多内容，未核实账单。成功回传用量保留在真实工具复测证据。 |

独立证据在 evidence/M14C，回归在 evidence/M14B/runtime-3f2b0fc529.json。错误故障由 httpx2 的测试 transport 注入。没有调用实际地图、天气或 MCP，也没有启动正式旅行 UI。浏览器按钮属于专用验收页。代码未改变一期入口。无凭据入 Git，无远程推送。

从项目根目录复验。

    $env:PYTHONPATH = (Get-Location).Path
    & .\.venv-flight\Scripts\python.exe -B .\docs\phase2\evidence\M14C\verify-runtime.py
    & .\.venv-flight\Scripts\python.exe -B .\docs\phase2\evidence\M14C\verify-chrome-cancel.py
    & .\.venv-flight\Scripts\python.exe -B .\docs\phase2\evidence\M14B\verify-protocol.py --runtime

回滚可切回 phase2/m14b，数据库不涉及迁移。
