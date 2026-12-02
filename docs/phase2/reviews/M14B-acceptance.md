# M14B 工具调用与流式输出验收

技术验收 PASS。使用同一 Radeon DeepSeek-V4-Flash。码道 Kimi-K3.1-Pro 在无凭据隔离副本新增 backend/providers/radeon_protocol.py，Codex 独立验证。码道使用 codearts run --pure --auto --model huaweicloud-maas/kimi-k3.1-pro --format json。两次退出 0，分别用时 330066 和 65973 毫秒。调用、脱敏事件和用量在 evidence/M14B/worker 文件中，账单未核对。

| 项目 | 实测 |
| --- | --- |
| 14-03 原生工具及回传 | DeepSeek 根据问题自行选择加法或中国时钟。我让适配器真实执行，再用同一个 tool_call_id 发回结果。最终回答与实际计算结果、实际时间完全匹配。 |
| 14-04 结构和修复 | 真服务返回符合严格 schema 的 JSON，非法 schema 返回 HTTP 400。独立注入未知工具，在本地被拒绝，第二次纠正被禁止。首次模型凭自动模式未重选工具。之后显式选定一次重试工具并要求使用原输入，服务返回合法工具参数。注入不算实际供应商故障。 |
| 14-05 流式 | 新适配器收到 73 个含正文的上游增量、stop 和 [DONE]。另做故障注入，缺 [DONE]、非法事件和非对象响应得到明确错误。 |
| 回归 | M14A 超时与缺字段断言 6 项通过，M12 18 项通过。 |

证据含直接探针、首次适配器失败及最后成功三批，累计 17 次 Radeon 请求，已观测 usage 3,797 token，未取得流式 usage 和实际账单。工具为本地时钟与算术，真实 MCP 和其他供应商均未调用。M14C 的取消、退避和生产模式冻结未执行。

在项目根目录复跑，命令退出 0。

    $env:PYTHONPATH = (Get-Location).Path
    & .\.venv-flight\Scripts\python.exe -B .\docs\phase2\evidence\M14B\verify-protocol.py --adapter

回滚切回 phase2/m14a。未改账户、模型配置、数据库和一期入口。
