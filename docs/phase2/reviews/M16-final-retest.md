# M16 三条原问法最终复验

本轮以 7ba7825 为基线，Codex 直接修复并验收。继续使用本机 Radeon DeepSeek-V4-Flash 和现有只读工具。

| 原用例 | 断言 | 最后实测 |
| --- | --- | --- |
| 16-weather-route | 原句「查明天天气并看看去青岩怎么走」。同会话已告知贵阳北站。真实天气和路线均有结果，回复包含地点和地图估时，状态 completed。 | PASS。青岩古镇 2026-11-30 预报 7.9–20.5 ℃，最大降雨概率 0%。贵阳北站至青岩古镇驾车约 36.4 公里、33 分钟。 |
| 16-weather-missing-origin | 同一句，空会话。真实查天气，无地图工具调用，保留结果后至多问一个必要问题。 | PASS。先保留真实天气，再问「你打算从哪里出发？」，状态 needs_input。模型还做了一次额外旅游资料检索，没有地图调用。 |
| 16-04 | 原中文复合问题。真实确认贵州省会，回复引用本次网页搜索的确切链接。真实查询 2026-12-23 北京到贵阳的票价，没有报价时保留网页结果并标 partial。 | PASS。回答贵阳并附贵阳市政府原始链接。真实航班请求为 BJS → KWE，供方返回 unpriced，真实票价仍无可用结果。 |

天气地点先用目录匹配，再用该问句唯一且可识别的景点纠正范围不当的工具参数。被同类成功查询解决的本地参数错误可留 trace，而不把有结果的整轮误标为 partial。只在用户本轮或同会话有明确且可信的出发点时给模型地图能力。必要时根据当次真实预报和已知缺项返回一个澄清问题。模型遗漏原始链接时，Reply 层补入本次实际网页搜索的 URL。

首轮修复结果在 http-937b45116cc9.jsonl，缺出发地案例仍失败，模型交付了未知 evidence_id，经过修正重跑。修复前三条 FAIL 的记录在 http-054647e9601b.jsonl。最终三条结果在 http-406504a58e39.jsonl。使用更严格的本次网页 URL 匹配断言重新检查相同的真实记录，三条均通过。本批三条最终答复 trace 中记录 9 次 Radeon 尝试合计 69440 token，接口报告费用字段合计 0.00662838，结算未核实。会话准备轮和取消时的在途请求未计入该小计。

单会话取消及并发隔离复测在 http-d5f646f239d7.jsonl，两条均 PASS。8 项本地控制测试退出 0，其中故障注入与真实供应商测试分别记录。M16A 使用前次真实闭环证据，原 7 条附件用例沿用各自已通过证据。M16A、B、C 验收通过。M15 北京原始报价仍 BLOCKED。范围为本地后端，未继续 M17。

```powershell
$env:PYTHONPATH = (Get-Location).Path
$env:PYTHONUTF8 = '1'
& .\.venv-flight\Scripts\python.exe -B .\docs\phase2\evidence\M16\verify-http.py 16-weather-missing-origin 16-weather-route 16-04
& .\.venv-flight\Scripts\python.exe -B .\docs\phase2\evidence\M16\verify-http.py 16-06 16-06-isolation
& .\.venv-flight\Scripts\python.exe -B .\docs\phase2\evidence\M16\verify-controls.py
```
