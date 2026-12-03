# 航班表单由主 Agent 判断本轮完成状态

2026 年 12 月 3 日在本地开发分支完成专项验收。两句真实对话各通过 19 项检查。只要航班表单时页面显示“已完成”。加问机场大巴末班时间时，主 Agent 交付同样可用的卡片，指出末班时间尚未核实，并询问乘车方向，页面显示“部分完成”。[两轮独立复核](../../.phase2-local/r14-form-agent-verdict/live-cross-check.json)

## 原话与改动

原失败轮的游客原话是“我们还想查上海到贵阳的航班，出发日期另定。请给我航班表单，等我补日期、确认后再提交。”工具已回读就绪卡，上海和贵阳已预填。模型在常规 JSON 格式修正后仍给出 `partial`，理由是等待日期及其他查询条件。原话把提交明确留给下一步，日期缺失没有妨碍本轮交付卡片。[原失败轮](../../.phase2-local/r14-joint-fix/05eddb6c/results.json)

上次修复让表单工具多报一次任务范围，后端据此可以改写完成状态，也可以再问模型一次。本次从主 Agent 运行时移除了 `only_deliverable`、后端提级和表单专用复问。运行时和上一轮表单特判加入前的本地留样逐字节相同。共享终稿指令让主 Agent 根据游客这轮要什么、已经拿到什么判断完成度，初次生成和常规格式修正使用同一份指令。表单就绪、必填项、提交凭据和供应商调用仍可独立核对。[运行时](../../backend/agent/runtime.py) · [终稿指令](../../backend/agent/protocol.py) · [确认凭据](../../backend/app.py) · [确认后的查询入口](../../backend/agent/form_queries.py)

正式聊天回归以三项行为回归替换专门要求旧机制的四项用例。覆盖原话与归档工具回读 ID、JSON 格式修正、核实对象有歧义时保留模型的部分完成结论，以及两次提供同一表单仍只交付一张卡。修前运行三项出现四条失败，命中了多余的工具参数及追问次数。[回归代码](../../tests/travel_agent/repair/test_r13_routing.py) · [修前红灯](../../.phase2-local/r14-form-agent-verdict/red.log) · [最终定向结果](../../.phase2-local/r14-form-agent-verdict/target-last.log)

## 正式聊天与查询边界

两轮分别恢复同一失败轮之前的 12 条历史消息和当时的会话条件，在独立验收库从 Chrome 通常使用的聊天入口发送消息。华为 ModelArts `deepseek-v4.1-flash-1017` 的思考档为 `max`。观察器原样传递模型输入、输出及已授权的公共只读工具调用，并在分派入口记录任何提前调用航班供应商的尝试。两轮的模型原始终稿、HTTP/SSE、SQLite、浏览器即时正文及刷新结果逐一相符。[真实验收程序](../../.phase2-local/r14-form-agent-verdict/acceptance.py) · [浏览器断言](../../.phase2-local/r14-form-agent-verdict/browser.py)

| 最终输入 | 真实结果 | 模型用量 |
| --- | --- | --- |
| 失败轮原话 | `answer` → 已完成。模型说上海、贵阳已填，补日期并确认提交后才查。卡片可打开，刷新后仍只有一张。 | 2 次请求，26,672 tokens，20.018 秒，退出 0。[运行记录](../../.phase2-local/r14-form-agent-verdict/form-e322a850/results.json) |
| 原话末尾追加“另外帮我核实机场大巴末班时间” | `partial` → 部分完成。卡片就绪，正文点名末班时间尚未核实，并问“你要查的是贵阳机场到市区，还是市区到机场的末班车？” | 2 次请求，28,080 tokens，31.737 秒，退出 0。[运行记录](../../.phase2-local/r14-form-agent-verdict/bus-871ebcf8/results.json) |

两轮各一次本地表单工具调用，回读后由主 Agent 直接给出终稿。大巴一轮的跟踪记录沿用已有的通用结束原因 `no_available_capability`，游客看到的具体缺项是乘车方向。网页留空日期不能提交。填写日期和其他条件后未点击确认，浏览器也没有发送表单请求。另从正式接口用有效表单凭据提交缺日期的参数，得到 422。日期齐全但没有表单确认凭据时得到 403。两个请求都没有生成新的运行或消耗卡片。补日期并确认前，航班供应商发起次数均为 **0**。正式确认后的实时查价未执行。[独立复核](../../.phase2-local/r14-form-agent-verdict/live-cross-check.json)

## 实测中发现的问题

两次中间大巴对话未通过。第一次核实对象不明确，公开搜索后又尝试调用本轮已不可用的工具，最后只说“本轮其余内容未完成”。第二次仍自行推测接驳线路，在最后一轮给出无效 JSON，查询预算耗尽。SQLite 记录了部分完成，浏览器探针 220 秒超时，该次页面检查记为 BLOCKED。两次航班分派均为 0。终稿指令最终明确了乘车线路的判断依据。仅凭航班起讫城市无法替游客确定接驳上下车点，缺少这种选择时，先交付表单、告诉游客尚待核实什么并问明方向。对象已确定时仍可使用已授权的只读工具。[全部六次真实运行及调用明细](../../.phase2-local/r14-form-agent-verdict/live-attempts.json)

最终两次合计 54,752 tokens。含两次中间失败在内，共 6 次真实对话、19 次真实模型请求、273,748 tokens。中间两轮有 3 次公共资料搜索工具分派。全部六轮航班供应商调用均为 0。服务未返回货币账单。

## 回归与工作区

| 检查 | 结果 |
| --- | --- |
| 本项三项定向回归 | PASS，5.000 秒，退出 0。[日志](../../.phase2-local/r14-form-agent-verdict/target-last.log) |
| 本项和前三项受影响路径 | PASS，88 项，106.718 秒，退出 0。涵盖局改预览与确认、候选续接、旧结果不重查、会话消息重答及表单状态。[日志](../../.phase2-local/r14-form-agent-verdict/focus-verified.log) |
| 广回归 | FAIL。修前 71 项、108.8 秒，修后 70 项、111.9 秒，均退出 1。两边为相同的 17 个失败、5 个错误，新增 0。 [逐项对照](../../.phase2-local/r14-form-agent-verdict/comparison.json) |
| 离线全量修复测试集 | FAIL。修前 458 项、394.6 秒，修后 457 项、353.2 秒，均退出 1。两边为相同的 132 个失败、21 个错误，新增 0。 通过测试标识、异常类型及失败所在测试函数比对。[逐项对照](../../.phase2-local/r14-form-agent-verdict/comparison.json) |

测试组用夹具注入模型和供应商，六次真实对话单独统计。广回归初跑的 Windows 进程枚举受限，重新以相同 Windows 权限跑修前和修后结果。两次受限全量均记录 134 个失败、22 个错误。比修前多出的两项 Chrome 临时配置失败及一项进程枚举错误在具备相应权限时单独复核。定向复跑 88 项通过，最终全量对照允许本机 Chrome 和进程枚举，并保留离线网络限制。中间新增断言曾只读到顶层卡片，把含正文和内嵌卡片的正常回包误报为 `KeyError`，已按真实接口检查两种卡片位置。[中间定向日志](../../.phase2-local/r14-form-agent-verdict/target-final.log) · [浏览器受限记录](../../.phase2-local/r14-form-agent-verdict/focus-final.log)

本轮改动涉及主 Agent 运行时、终稿指令、回归测试、开发进度和本文。开工时已有 54 个已修改或未跟踪文件，除本轮涉及的四个原有文件，其余 50 个逐文件核对。分支为 `codex/guizhou-travel-r13-natural-conversation`，HEAD 为 `3d4a13f`，暂存区为空。未提交、未推送，等待用户确认。[进度](../../DEV_PROGRESS.md) · [工作区核对](../../.phase2-local/r14-form-agent-verdict/workspace-audit.json) · [原始规范索引（00B、00C、M19）](../../贵州旅游Agent_第二阶段开发与真实验收方案_Word合集/document_manifest.json) · [数据集契约](../../贵州旅游Agent_第二阶段开发与真实验收方案_Word合集/datasets/dataset_contract.json)

## 复核命令

本轮从项目根目录使用 PowerShell。修前与修后的全量对照均拦截外网。下列日志文件写入本地验收目录。

```powershell
$py = './.venv-flight/Scripts/python.exe'
$d = '.phase2-local/r14-form-agent-verdict'
$env:PYTHONPATH = '.;tests/travel_agent/repair;tests/travel_agent/m19b;tests/travel_agent/m09;tests/travel_agent'
$env:TRAVEL_TEST_CHROMIUM = 'C:/Program Files/Google/Chrome/Application/chrome.exe'
$env:AMAP_KEY = ' '
$env:TRAVEL_M08_FOOD = '0'
$env:TRAVEL_M19_FOOD = '0'
$names = Get-Content "$d/new-cases.txt"
$focus = (Get-Content -Raw '.phase2-local/r14-joint-fix/focus-args.txt').Trim().Split(' ')
& $py -B -X utf8 -m unittest -v @names *> "$d/target-last.log"
& $py -B -X utf8 -m unittest -v @focus @names *> "$d/focus-verified.log"
& $py -B -X utf8 "$d/suite.py" before '.phase2-local/r14-joint-fix/broad-args.txt' *> "$d/broad-before.log"
& $py -B -X utf8 "$d/suite.py" verified '.phase2-local/r14-joint-fix/broad-args.txt' *> "$d/broad-last.log"
& $py -B -X utf8 "$d/suite.py" before *> "$d/full-before.log"
& $py -B -X utf8 "$d/suite.py" certified *> "$d/full-certified.log"
& $py -B -X utf8 "$d/compare.py"
```

真实对话在单独的 PowerShell 环境中使用项目正常服务配置。最后一条命令只读取已保存的两轮证据，模型请求为 0。

```powershell
$py = './.venv-flight/Scripts/python.exe'
$d = '.phase2-local/r14-form-agent-verdict'
$env:PYTHONPATH = '.'
$env:TRAVEL_EVIDENCE_MODE = 'live'
$env:TRAVEL_MODEL_PROVIDER = 'modelarts'
$env:TRAVEL_MODEL_REASONING_EFFORT = 'max'
& $py -B -X utf8 "$d/acceptance.py" form
& $py -B -X utf8 "$d/acceptance.py" bus
& $py -B -X utf8 "$d/check_record.py" form-e322a850 bus-871ebcf8
```
