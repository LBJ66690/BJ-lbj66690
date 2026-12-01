# R13-02 测试报告

## 结果

最终选定套件 103 项 PASS，FAIL 0、BLOCKED 0、SKIPPED 0。包括新增的 11 项消息 API 测试、1 项浏览器 DOM 测试，以及 91 项既有回归。业务测试使用隔离数据库和注入的模型／供应商。浏览器测试执行真实 Chromium 排版与脚本，输入为固定的 Reply v2 包。它没有连接真实模型、供应商或预订服务。

|测试文件|用例|退出码|unittest 耗时（秒）|
|---|---:|---:|---:|
|test_r13_reply_composer.py|11|0|8.006|
|test_r13_reply_browser.py|1|0|0.304|
|test_r11_protocol.py|5|0|3.841|
|test_r12_boundary.py|16|0|14.866|
|test_r12_plan.py|11|0|0.060|
|test_r12_positive_cases.py|23|0|16.883|
|test_r12_transport_findings.py|4|0|2.170|
|test_r12_live_findings.py|2|0|1.453|
|test_r04_conditions.py|17|0|14.899|
|test_r07_delivery.py|5|0|5.233|
|test_r12_ui_gate.py|8|0|0.126|

## 可复跑命令

从本分支根目录在 PowerShell 执行。各行结果以表中独立进程为单位。浏览器测试需要已安装的 Chromium 和启动子进程的权限。

~~~powershell
$p = 'C:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/.venv-flight/Scripts/python.exe'
foreach ($s in 'r13_reply_composer','r12_positive_cases','r07_delivery','r12_boundary','r12_transport_findings','r12_live_findings','r04_conditions','r11_protocol','r12_plan','r12_ui_gate') {
    & $p -X utf8 -m unittest discover -v -s tests/travel_agent/repair -p "test_$s.py"
    if ($LASTEXITCODE) { throw "Suite failed $s" }
}
$env:TRAVEL_TEST_CHROMIUM = 'C:/Users/谭友俊/AppData/Local/ms-playwright/chromium_headless_shell-1208/chrome-headless-shell-win64/chrome-headless-shell.exe'
& $p -X utf8 -m unittest discover -v -s tests/travel_agent/repair -p test_r13_reply_browser.py
node --check frontend/chat/chat.js
git diff --check
~~~

## 七类路径和前端的观察

|路径|验证点|
|---|---|
|聊天、简单问答|真实消息入口返回 composer 的策略和来源；问候、概念解释分别标为 chat、simple，恰好一次模型请求，零供应商发现。|
|单工具查询|天气模型建议保留；资料在指定位置展开，70% 只出现一次。直接用自然措辞表达同一预报也能保留。将问答中的 70% 换成 17% 会退回有证据的结果。|
|多工具综合|酒店先查、天气后查；模型选择先呈现天气再呈现酒店，断言可见顺序及两项证据。|
|比较|一般出行方式比较保留模型给出的条件建议；既有交通比较套件另核查候选、实际车站／机场和接驳。|
|规划|正式消息生成 itinerary，草案 timeline 和 planning 交付策略都可读取。|
|部分失败|酒店超时，天气已得。分别注入空泛回复和带下一步的模型回复；前者交付已有预报与住宿缺口，后者保留模型措辞，超时仅出现一次。|
|澄清和候选|缺儿童年龄时返回一个问题及 child_ages；打车选点后，沿用相同会话的候选身份，得到西广场整车预估。|
|前端|Chromium 加载真实 index.html/chat.js 的渲染函数，用固定数据替换启动联网。即时终态和历史回放的正文 DOM textContent 与 API 字符串逐字一致，包括换行；过期状态可见，候选标签只出现一次，内部诊断不显示。|

## 初测与修正

- 初次多工具测试把“酒店和天气均已返回，入住总价仍未知”预期为 partial。已有任务状态为 completed，单项未知保留在报价正文。修正了新增测试的预期，并另测真实的单项工具超时。
- 核对测试样本时，夹具的可选日志路径缺少 session_state 绑定，记录过程报错；补上与原夹具相同的读取方法，随后重跑。
- 尝试把多个酒店的总价未知合并到末条，导致既有 A05 套件三项失败，原因是每个房型都必须有自己的总价口径。恢复逐房型说明，只消除额外重复的全局提示；原评分器未改，23 项正向套件通过。
- 常规 Chromium 在沙箱中子进程启动失败，沙箱外的常规浏览器导出也超时。最终使用已安装的 Headless Shell 完成 DOM 断言。
- NOT_RUN：真实 ModelArts 与真实供应商联合查询、真实游客主观评分、全仓测试和 R13-07 发布验收。此次没有测量实际费用、自然度提升幅度或线上延迟。
