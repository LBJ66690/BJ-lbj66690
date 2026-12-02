# R12 接续开发与验收状态

R12 总体仍为 **BLOCKED**。继续开发和本轮断网验收的真实模型请求与外部派发均为 0。上一批真实用量保持 32 次模型请求、80 次可观测外部派发。
A12 已取得铁路、航班、两段接驳和天气。上一轮公告正文未取到。A23 尚未在线运行。

## 本地证据

- 526 项受影响离线回归通过。[执行记录](evidence/R12/continuation/final/91942bc4b1094984b1684a926e861ec5/summary.json)
- 三个分支并行验证。正向 16 项定向通过，边界 13 项定向通过，正式 Chrome 注入 8 项通过。[正向](evidence/R12/positive-cases/after-final.json) · [边界](evidence/R12/boundary-review/final.json) · [界面](evidence/R12/continuation/chrome/f7da1db977724903883d99984a4322e2/summary.json)
- A14 现有目录只有青岩古镇北门的名称和来源记录，缺少该入口已核实的坐标。保留天气和澄清，路线按阻塞记录。
- 前序 R02 真实模型加本地工具的 9 项与 R03 本地 MCP stdio 的 5 项单列，未计入 R12 真实业务成绩。[R02](evidence/R02/3db578d690b74d52a0f43b5c93e399d1/summary.json) · [R03](evidence/R03/53165290a4304948b4d8fe3c24d292ba/summary.json)
- 缺授权时，真实业务全量 42 次、真实首批五例及真实界面八类都在启动应用前停止，三种预检均为零请求。

## 代码范围

- 接通正向、边界和两种界面执行路径。保留原输入、前置条件、失败及复测证据，按 42 次及 108 个目标汇总。
- 真实授权账本跨次扣减请求、预留输出和时间。旧首批 80 次外部派发已全部登记。真实界面需独立授权。
- 修复日期和人数修正时的住宿识别、夹写儿童年龄、铁路座席和目的地解析、餐饮并查、同名入口确认及超天气窗口前的外部发现。
- 公告读取遇外部额度耗尽时保留失败原因，零额度无法发出网页请求。上一轮 A12 的历史证据保持原样。
- A30 先记录冻结的局改单句。原句缺改动细节时，执行器使用预先设定的清晰补充后继续验证提案和导出，并分别保存两轮。

[源码指纹及回滚入口](evidence/R12/continuation/source-index.json) · [总验收状态](final_report.md)

## 再次执行

仓库根目录使用现有解释器。真实续跑从 A12 开始，实际范围由新授权文件和续跑证据共同限定。

```powershell
.\.venv-flight\Scripts\python.exe -B -X utf8 scripts/travel_agent/run_repair_gate.py --gate R12 --checkpoint R12.4 --mode offline --include-regression --out docs/repair/evidence/R12/continuation/offline
.\.venv-flight\Scripts\python.exe -B -X utf8 scripts/travel_agent/run_repair_gate.py --gate R12 --checkpoint R12.3 --mode ui --case-set ui-smoke --ui-mode fixture --out docs/repair/evidence/R12/continuation/chrome
```

局部回滚前，分别用 `git apply --reverse --check --ignore-space-change` 核对索引中的补丁。各补丁只覆盖对应生产改动。评测脚本和测试入口在源码索引列明。
