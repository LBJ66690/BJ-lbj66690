# 航班表单已就绪却显示部分完成

2026-12-03。**本项 PASS**。用户已确认上一轮两处修复及前三项联合验收。本次仅修改主 Agent 对已交付表单的终态判定。 [上轮联合验收](R14-joint-budget-noon-repair.md)

## 原话、复现与根因

> 我们还想查上海到贵阳的航班，出发日期另定。请给我航班表单，等我补日期、确认后再提交。

失败运行 `r_11c7be543b8042aa99d49dda68f3c87e` 的航班卡为 `ready`，已预填上海、贵阳，缺出发日期等四项。主 Agent 两次回读了同一个成功的表单工具调用。第一次终稿格式为 `invalid_json`，修正后的话术正确说明了补填和确认步骤。没有未完成的登记目标、工具错误或供应商调用。运行却保存为 `partial / no_available_capability`，Chrome 随运行状态显示部分完成。上轮成功样本同样经历了一次 JSON 格式修正。 [失败轮摘要](../../.phase2-local/r14-joint-fix/05eddb6c/results.json) · [成功轮对照](../../.phase2-local/r14-joint-fix/fd35ece2/results.json)

修前用隔离 SQLite 副本从正式历史重答接口恢复原话和原轮的 12 条历史消息。按归档还原了原生调用 ID、回读顺序、格式错误、最终话术、缺项及卡片。原卡内容的 SHA-256 与归档工具摘要相符。日志只保存了错误类型和摘要，未保存被拒的模型原始正文和工具参数原文。回放用同类非法 JSON 触发相同的修正步骤。修前稳定得到 `partial`、就绪卡和零供应商调用，验收命令退出 1。 [修前回放](../../.phase2-local/r14-flight-form-state/replay-before.json)

根因在主 Agent 处理有效终稿的步骤。运行时直接把模型的 `partial` 映射成整轮状态，后续才组装已生成的表单卡。终止原因和前端徽标都沿用这个状态。缺日期影响之后的航班查询，当轮交付表单的目标已经达成。 [主 Agent](../../backend/agent/runtime.py#L1829) · [卡片组装](../../backend/agent_service.py#L1084) · [终止原因](../../backend/agent/run_completion.py#L48) · [前端徽标](../../frontend/chat/chat.js#L336)

## 修复和回归

- 主 Agent 在原有 `offer_travel_form` 工具中可标明这张表单是否是本轮唯一交付。后端用工具实际返回的就绪状态、游客原话、其他工具和未完目标来核对。就绪表单完成本轮任务时保留已经校验过的话术及待填项，运行记为已完成。 [表单工具](../../backend/agent/runtime.py#L731)
- 旧调用缺少范围信息，而且终稿报为部分完成时，主 Agent 可在剩余预算内作一次禁用工具的复核。另有独立请求未交付时保留 `partial`。复核终稿格式无效时保留原来有效的部分回复及卡片。重复准备同一张表单也可复核。 [范围判定](../../backend/agent/runtime.py#L1831)
- 测试覆盖原话及 JSON 修正、缩短或完整的工具引文、另有机场大巴末班时间未核实、复核出错、同一张卡被重复准备。已有的终稿完全失败、无依据的航班库存话术、多能力交付及供应商确认用例也参加了定向回归。 [新增回归](../../tests/travel_agent/repair/test_r13_routing.py#L120) · [原话红测](../../.phase2-local/r14-flight-form-state/red.log) · [独立请求红测](../../.phase2-local/r14-flight-form-state/whole-quote-red.log) · [重复调用红测](../../.phase2-local/r14-flight-form-state/duplicate-red.log)

## 正式聊天实测

最终使用 Chrome 发送原话，经本地正式 HTTP/SSE 服务和华为 ModelArts `deepseek-v4.1-flash-1017`、思考档 max 完成。该次运行 `r_955250d7781f4f669f6d2708cc201b2c` 用时 22.78 秒，2 次真实模型请求，22,570 tokens，探针退出 0，7 项检查通过。业务数据写在独立的验收数据库。 [逐轮调用、卡片和浏览器结果](../../.phase2-local/r14-flight-form-state/live-df0dfbbe/results.json)

| 核验位置 | 实际结果 |
| --- | --- |
| 界面、SSE 和落库 | Chrome 当场及刷新后均显示“已完成”。终端事件为 `run.completed`，运行及 SQLite 状态均为 `completed`，终止原因为 `goals_satisfied`。 |
| 话术和卡片 | 回复要求补出发日期并确认后提交。上海、贵阳预填正确。卡片可打开，真实日期控件为空。刷新后同一张卡和话术均保留。 |
| 补日期前的查询边界 | 空日期点击“开始查询”被浏览器拦下。向后端携带有效表单凭证和版本提交仅缺日期的参数，返回 HTTP 422，卡片仍就绪，会话版本未变，数据库仅有这一次聊天运行。航班供应商在配置中可用，自然聊天对它的能力发现、业务分派和真实查询均为 0。 |

单独对归档失败轮进行混合实测。前三步取自归档回放，新增的范围复核由真实 ModelArts 完成，`tool_choice=none`，回复 `answer`。原话术保留，正式终态变为已完成。此次复核花费 7,333 tokens、8.035 秒，退出 0。 [归档回放和真实复核](../../.phase2-local/r14-flight-form-state/replay-live-review.json)

另外两次 Chrome 实测保留了全部结果。首次成功。一轮中模型两次调用本地表单工具，初版探针要求只调用一次，退出 1。两次工具回读的卡片摘要相同。重启服务后重新打开原运行，核对两个工具调用 ID、唯一的就绪卡、HTTP 422 和零供应商分派，9 项检查通过，退出 0，该复核新增模型请求为 0。三次完整 Chrome 对话与一次归档范围复核共 8 次真实模型请求、87,170 tokens。模型服务未返回货币账单，航班供应商查询与交易均为 0。 [首次实测](../../.phase2-local/r14-flight-form-state/live-c19e11a3/results.json) · [中间探针记录](../../.phase2-local/r14-flight-form-state/live-cf606330/results.json) · [同一运行独立复核](../../.phase2-local/r14-flight-form-state/verified-e2365bf1/results.json)

## 回归清单

| 测试 | 状态及耗时 |
| --- | --- |
| 新增缺陷用例 | **PASS**，4 项，8.388 秒，退出 0。 [日志](../../.phase2-local/r14-flight-form-state/verified-green.log) |
| 本项及前三项定向集 | **PASS**，89 项，113.91 秒，退出 0。 [日志](../../.phase2-local/r14-flight-form-state/focus-verified.log) |
| 广回归 | **FAIL**，修前 67 项、104.521 秒，修后 71 项、117.348 秒，均退出 1。17 个失败、5 个错误逐个一致。 [修前](../../.phase2-local/r14-flight-form-state/broad-before.log) · [修后](../../.phase2-local/r14-flight-form-state/broad-verified.log) |
| repair 目录全量离线测试 | **FAIL**，修前 454 项、305.428 秒，修后 458 项、378.255 秒，均退出 1。132 个失败、21 个错误的用例或子用例、异常类型和失败测试函数均与修前相同，无新增失败、移除或跳过。不同测试集合有重叠。 [修前明细](../../.phase2-local/r14-flight-form-state/full-before.json) · [修后明细](../../.phase2-local/r14-flight-form-state/full-verified.json) · [逐项对照](../../.phase2-local/r14-flight-form-state/comparison.json) |

### 复跑

在正式仓库根目录运行以下 PowerShell。全量的 `before` 模式只载入本次开工时留存的两个源码及测试文件的原始字节，修前和修后使用同一离线网络限制。定向回归中的模型、供应商均使用夹具。两条真实模型命令分别计费。

```powershell
$py = './.venv-flight/Scripts/python.exe'
$d = '.phase2-local/r14-flight-form-state'
$env:PYTHONPATH = '.;tests/travel_agent/repair;tests/travel_agent/m19b;tests/travel_agent/m09;tests/travel_agent'
$env:TRAVEL_TEST_CHROMIUM = 'C:/Program Files/Google/Chrome/Application/chrome.exe'
$env:AMAP_KEY = ' '
$env:TRAVEL_M08_FOOD = '0'
$env:TRAVEL_M19_FOOD = '0'
$added = (Get-Content -Raw "$d/new-cases.txt").Trim().Split(' ')
$focus = (Get-Content -Raw '.phase2-local/r14-joint-fix/focus-args.txt').Trim().Split(' ')
$broad = (Get-Content -Raw '.phase2-local/r14-joint-fix/broad-args.txt').Trim().Split(' ')
& $py -B -X utf8 -m unittest -v @added
& $py -B -X utf8 -m unittest -v @focus @added
& $py -B -X utf8 "$d/full_suite.py" before '.phase2-local/r14-joint-fix/broad-args.txt'
& $py -B -X utf8 -m unittest -v @broad
& $py -B -X utf8 "$d/full_suite.py" before
& $py -B -X utf8 "$d/full_suite.py" verified
& $py -B -X utf8 "$d/compare.py"
& $py -B -X utf8 "$d/replay.py" baseline
& $py -B -X utf8 "$d/replay.py" final
& $py -B -X utf8 "$d/replay.py" live-review
```

完整 Chrome 实测使用正式项目配置，在单独 PowerShell 中运行 `./.venv-flight/Scripts/python.exe -B -X utf8 .phase2-local/r14-flight-form-state/live.py`。给该命令追加已有运行目录名可在隔离副本上查验已保存的结果，复核不发送模型请求。

修改文件为 [runtime.py](../../backend/agent/runtime.py)、[test_r13_routing.py](../../tests/travel_agent/repair/test_r13_routing.py)、[DEV_PROGRESS.md](../../DEV_PROGRESS.md) 和本文。核对了开工时已有本地改动的 53 个文件。除本轮编辑的三个已有文件外，其余 50 个文件的 SHA-256 一致。起始分支与当前分支均为 `codex/guizhou-travel-r13-natural-conversation`，HEAD 为 `3d4a13f`，暂存区为空。未提交、未推送，待用户确认。依据为原始公共规范 00B、00C、交通模块 M19、数据集契约及上一轮证据。 [原始规范索引](../../贵州旅游Agent_第二阶段开发与真实验收方案_Word合集/document_manifest.json) · [数据集契约](../../贵州旅游Agent_第二阶段开发与真实验收方案_Word合集/datasets/dataset_contract.json)
