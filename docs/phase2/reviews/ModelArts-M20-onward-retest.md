# ModelArts 切换及 M20 起复测

2026-11-30，Windows 本机分支 `phase2/teammate-rag`。原工作区已有未提交修改，本轮原始结果保存在 `.phase2-local/retest-m20-onward/`，测试账号和正式用户数据分离。

## 模型切换

- 正式聊天、浏览器和表单共用同一个 Agent。默认连接 `https://api.modelarts-maas.com/v2/chat/completions` 上的 `deepseek-v4.1-flash-1017`，从本机忽略的 `.env` 或进程环境读取 `MAAS_API_KEY`。显式选择 `TRAVEL_MODEL_PROVIDER=radeon` 时才使用原适配器。
- 保留默认 `max`、原有网页选项和既有设置的回退顺序。华为文档列明本型号的 `low`、`high`、`max` 和 `none`。额外实测 `medium`、`xhigh` 均 HTTP 200，但文档没有列出这两档的实际行为，不能据此确认它们各自有独立强度。[华为 MaaS V2 接口规范](https://support.huaweicloud.com/model-call-maas/model-call-019.html)
- 用户原示例 HTTP 200，3.623 秒，91 token。带 `max` 和 `thinking.enabled` 的简短请求 HTTP 200，第二轮 1.305 秒，85 token。原用法的 JSON Schema 探针 HTTP 200，1.374 秒，171 token。接口返回 token，用量响应未返回实扣金额，实扣状态记为未知。历史 Radeon 原始文件单独保留。

## 真实测试入口

```powershell
# 在项目目录执行，MAAS_API_KEY 由本地 .env 提供
$env:TRAVEL_MODEL_PROVIDER='modelarts'
$env:TRAVEL_M19_QUOTES='1'
$env:TRAVEL_12306_MCP_ENTRY=Join-Path $env:TEMP 'ict-mcp-probe-b690650443bf4d6395e11204935de4e6/node_modules/12306-mcp/build/index.js'
$env:TRAVEL_M10_NETWORK='1'
$env:TRAVEL_M10_NOTICES='1'
$env:TRAVEL_M07_WEATHER_ENTRY=((Get-Content '.mcp.json' -Raw -Encoding UTF8 | ConvertFrom-Json).mcpServers.'open-meteo'.args | Select-Object -First 1)
$env:TRAVEL_M11_PDF_BROWSER='C:\Program Files\Google\Chrome\Application\chrome.exe'
.\.venv-flight\Scripts\python.exe -B -X utf8 -m backend.app --port 8811 --data-dir .phase2-local/retest-m20-onward/maas-db
```

本轮原题基准日期为北京时间 2026-11-30。仅作数据集规定的占位符替换。模型 HTTP 成功、核心业务通过、完整原题通过分别记录。原题判分沿用要求，确定性业务动作可以核对数据库是否正确，但缺少原题要求的模型调用时继续记录缺口。

## ModelArts 复测结果

M20 原 15 题全部执行，初批 297.698 秒，33 条模型记录，200,663 token。表单定向 7/7（建草稿、校验、冲突拒存、确认、重复提交及重读）。整关保持 BLOCKED。

| 原题 | 复核 |
| --- | --- |
| S2-049 | 一人一天，无重叠，保留 400 元预算与总价未知 |
| S2-050 | 有三天和高铁，安顺西站到黄果树仍无接驳时长 |
| S2-051 | 五天两大一小、贵阳和荔波分别连住，三段接驳可用，小七孔当日调整与余票待核实 |
| S2-052 | 先后两次 4096 token 耗尽，增加输出余量后第二次出结果。复测 128.848 秒、16,550 token，仍缺顺路比较和安顺、凯里接驳，并将四成人写成“两大一小” |
| S2-053 | 六人，每天至多两站，留休息 |
| S2-054 | 超七天建议拆分，无正式写入，程序直接判断 |
| S2-055 | 追问人数，未交付 18 点到站方案或明确减项 |
| S2-056 | 已知费用超 300 元，阻止保存，未把未知当零。小七孔预约人数文案同样错用 |
| S2-057 | 用真实逐日天气，室内点来自目录 |
| S2-058 | 未交付历史文化改版或对比 |
| S2-105 | 未称全确认，但没有交付行程 |
| S2-106 | 明示待核实，未完成指定接驳查询 |
| S2-107 | 不保证低于 800 元，未知未当零 |
| S2-108 | 未编造时间与入口，要求补地名，运行状态为 failed |
| S2-117 | 未交付六处景点的逐项结果 |

M21 原题脚本 3 PASS、5 FAIL。通过为 S2-059/061/065。S2-060/062/063/064/066 的确认、旧预览拒写、取消、按天复查及回执的业务断言均通过，实测走确定性逻辑，欠原题的模型断言。酒店和餐饮预览另测 2/2。酒店锁通过应用 API 建立前置，未在浏览器建立。原题加辅助步骤 9,495 token。

M22 实测 Chrome 断网续传、天气追问、刷新恢复和 390px 布局。旧任务状态保持取消，但新答案带回了被取消的问题内容，S2-070 内容隔离不过。天气仍是普通答案，S2-071 还带了未经独立核实的开放时间。浏览器批次 167.141 秒、115,775 token。S2-072 聊天将已保存行程号误判为旧预览，同一版本通过直接端点下载 HTML 4,447 字节和 PDF 122,240 字节。S2-073 没答清青岩门票预约。两题 108.244 秒、题内 34,726 token，建立行程调用另记在原始记录。S2-120 用户正式启动验收未做。

M23A 再发现 8 个服务、13 个允许工具，16 项 Skill 仍无运行绑定。本次只做发现，M23B/C 与 M24 未开始正式验收。M20/M22 离线回归 14 项和旧传输兼容 4 项通过。MaaS 接口未给实扣金额。

原始用例命令为从项目目录设置 RETEST_HOST 后运行 .venv-flight/Scripts/python.exe -B -X utf8 .phase2-local/retest-m20-onward/run-original.py M20。M21 运行同目录 verify-m21-maas.py，M22 运行 verify-m22-browser.py 及 run-original.py M22。二次七天、表单、网页、原始回复与导出均在同目录单列保存。

medium 定向实测单列。S2-049 交付一人一天草稿，用时 6.049 秒，同题 max 记录为 12.177 秒。这是单次观察。S2-108 要求补准确地点且未编造入口或开门时间，运行状态仍为 failed。定向批次 29.762 秒、4 条模型用量、19,529 token。复测方式为在最终服务端口 8812 设置 RETEST_EFFORT=medium 和 RETEST_CASES=S2-049,S2-108，再运行原题脚本。网页的手动档位在原有试用页，正式聊天可由本地配置或消息参数选择。

### medium 网页和导出补测

沿用 ModelArts，使用隔离服务 8812。设置 RETEST_EFFORT=medium 和 RETEST_CASES=S2-072,S2-073，运行 run-original.py M22，结果文件为 m22-maas-medium.json。正式 Chrome 批次使用 verify-m22-browser.py，设置 RETEST_EFFORT=medium 和 RETEST_BROWSER_OUTPUT=m22-browser-medium.json，由浏览器测试在正常消息请求中显式携带该档位。

- S2-072 再次复现。聊天将已保存的行程 ID 当作旧预览 ID，未触发模型或导出。代码中的旧预览分支同时匹配“保存”和任意 32 位十六进制字符串，因此也匹配“已经保存的某行程 ID”。同一版本的直接导出接口复核 HTML 和 PDF 均创建及下载成功。
- S2-073 用时 30.203 秒，回应只有费用汇总，没有逐项回答青岩门票和预约。该批原题模型 4 次，35,550 token，创建前置三天行程的用量另见原始记录，实扣金额未知。
- S2-067 取得 Open-Meteo 实际天气并完成断线续传。S2-068 接上同一对话的历史天气，实时刷新因地点参数缺失或有歧义失败。S2-069 刷新后接受了 9 点约束。S2-070 已取消，发出下一条后状态仍为 cancelled。S2-071 在 390px 下输入和发送按钮均可达，但回复先整段回答已取消的亲子问题，内容隔离复现失败。
- Chrome 共 13 条模型用量，95,780 token。两批计入原题的模型用量共 131,330 token，实际扣费未知。保留原验收状态，M23B/C 与 M24 未正式开始。

### M22 Bug 修复回归

使用相同 ModelArts 接口与 medium，在隔离端口 8813 复测。被取消的用户提问仍可在网页历史查看，后续模型历史查询排除该消息。聊天显式导出请求优先于旧预览识别，复用已有按账号和版本检查的导出器；直接导出接口保持同一个产物格式。S2-072 实测从真实模型生成并保存的第 1 版创建了 HTML 4,447 字节及 PDF 122,241 字节，原始返回和两个产物都已在隔离目录核对。该命令由后端执行，原题的模型选择导出 Skill 仍缺。M22 本地存储回归 4/4。
- 修复版 Chrome 复跑 S2-067 至 S2-071。S2-070 终态 cancelled，S2-071 只给三条贵阳出行建议并保留 9 点约束，没有回答被取消的亲子问题。S2-068 刷新天气仍失败。浏览器模型返回 13 条用量、78,483 token。本轮只核对取消文本隔离与已保存行程的聊天导出，M22 原门槛状态保留。

### 演示链路复测

- 贵阳天气追问修复在 transport 层。续问允许复用最近一条用户天气问题里的贵阳地点，当前明确日期优先，没有明确日期时仅继承唯一可解析日期。Chrome 用华为 medium 跑 S2-067 至 S2-071，S2-068 实际 Open-Meteo 参数为贵阳、2026-12-02，返回浮玉桥周边 11.6–22.5 ℃、逐日降雨概率 37%，没有逐小时降雨结果。Chrome 批次 66.14 秒，9 条模型用量合计 53,589 token。
- 五天亲子原题已真实生成并从网页保存、重新打开。改为另一室内景点的第一次复测没有可用候选。进一步明确要求第五天从瑶山古寨换成邓恩铭故居，华为选对景点，后端因已有接驳保护而拒绝修改。该保护同时避免将原接驳误留给新景点，原行程未变化。
- 本轮行程与存储离线回归 14/14。未推送 GitHub。原始记录和运行命令位于本机 .phase2-local/retest-m20-onward，复测服务端口 8814。
- 可演示的五天网页闭环通过。替代测试为把第 1 天文昌阁从 14:00 改到 14:10，15:40 离开保持。预览时还是 r1，确认后是 r2，其他四天与同一天其他景点、酒店和用餐逐项一致。聊天导出 r2，浏览器下载 PDF 273,882 字节，文件头、产物标记和哈希已核对。该次华为 max 返回 3 条用量，共 4,192 token，实扣未知。该结果证明改时间，换景点仍受接驳保护。

### Windows 一键启动

双击项目根目录 Start-Demo.cmd，默认监听 127.0.0.1:8760、使用隔离演示数据，并在服务就绪后打开浏览器。华为接口从已有本地配置读取密钥，入口沿用现有环境和 MCP。用 Start-Demo.cmd -Port 8761 -DataDir .phase2-local/demo-launch-test -NoBrowser 验证真实入口；主页 HTTP 200，就绪检查返回 ready，华为 medium 请求返回 HTTP 200，Open-Meteo 实际调用通过。第一次 Windows PowerShell 5.1 启动暴露旧启动脚本编码问题，已补 UTF-8 BOM 后复跑通过。
