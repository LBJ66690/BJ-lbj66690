# M22B 与 M22C 独立审计

2026-11-30，北京时间。核对 `phase2/teammate-rag`（HEAD `c284f68`）及本地未提交实现。仓库只有这一个工作树。审计不修改产品代码，不变更原验收状态。使用现有隔离本机服务 `127.0.0.1:8805`，核对其实际提供的 `/static/chat.js` 与当前工作区一致。

## 结论

| 模块 | 结论 | 证据 |
| --- | --- | --- |
| M22B 旅行卡片 | **BLOCKED** | 本轮真实 Chrome 验证已保存行程、局改预览、取消确认、定向复查卡片与导出卡片。S2-067 真实天气已取数，正式聊天只显示自然语言，没有天气卡片。其余缺类型化数据的卡片未逐项新跑。 |
| M22C 路书 | **固定版本、下载、可读性及账号隔离复验通过** | 实际从网页下载 r2，PDF 正文与预期景点一致，4 页逐页检查无裁切。另一测试账号无法读行程、导出或下载。按天住宿、用餐和接驳字段仍有导出缺项。 |

## 问题

1. **真实天气结果没有形成卡片。** 用原题 S2-067 查询 2026-12-02 贵阳天气，Open-Meteo 工具成功，返回并展示预报与建议。v2 最终结果是 `answer`，Chrome 的天气卡片数量为 0。聊天消息渲染入口目前只处理行程、局改预览和复查；共享组件已有天气卡片。交通、核验、花费、候选、上下车点、ack、bundle 的正式网页交付也缺最新逐项成功证据。不能以组件存在、工具启动或纯文字答复作为卡片通过。位置 `frontend/chat/chat.js:153`、`backend/agent/runtime.py:875`。
2. **r2 路书漏掉按天住宿和餐饮，并把仍在当前行程用到的候选来源标成“历史资料”。** 本轮保存的快照里，前两晚均含中濠国际酒店，前两天各含餐厅。PDF 按天正文只有景点和到离时间，酒店名称缺失，餐厅名称只出现在来源摘录。HTML/PDF 共用的生成函数只遍历每天的 `stops`；判断证据是否仍有效的引用集合也未收集 `lodging`、`meal`、`travel_between_days`、`local_transfers`。对含这些字段的多城行程，按天路书同样缺相关安排。位置 `travel_guidebook.py:77`、`travel_guidebook.py:82`、`travel_guidebook.py:124`。

## 最新复验

- 正式 Chrome 闭环 13/13。保存 r1、重新打开、取消后未改、确认只新增 r2、重试同请求未新增、其他日期和第 2 天上午及住宿餐饮未改。定向复查只触达第 2 天，未写入行程。新 PDF 4 页，正文印有 r2，包含贵州省博物馆，旧下午景点黔灵山公园不在正文。页面中文可读、文字边界未越页，5 个来源链接。Poppler 有中文目录下的字符映射文件警告，程序退出 0，栅格及文本检查通过。
- 最新新建测试账号实测：未登录下载 401，B 账号下载 A 的文件、读 A 的行程、替 A 导出均 404。重启后下载和打印失败回退沿用另一 Agent 提供的既往实测证据，本轮未重跑这两项。
- M11 6/6、M22 后端 4/4、前端 JS 语法检查通过。固定测试单列。
- 浏览器闭环 98.234 秒，真实 Radeon `max` 的 3 条应用层记录回传 4,217 token，费用字段 0.0015585472 pts。天气题 32.921 秒，3 条模型记录回传 18,065 token 和 0.00355796 pts。第三方账单未核对。

## 本地证据和命令

- `.phase2-local/m21-m22/m22b-weather-audit.json` 与同名 PNG。
- `.phase2-local/m21-m22/web-f2424918/report.json`、`itinerary-r2.pdf`、`pdf-check.json`、`owner-boundary.json`、`pdf-pages/pdf-report.json` 与各页栅格。

```powershell
.\.venv\Scripts\python.exe -B -X utf8 .phase2-local/m21-m22/verify-web.py
.\.venv\Scripts\python.exe -B -X utf8 .phase2-local/m21-m22/audit-weather-card.py
$env:PYTHONPATH=(Resolve-Path 'tests/travel_agent').Path
.\.venv-flight\Scripts\python.exe -B -m unittest discover -s tests/travel_agent/m11 -q
.\.venv-flight\Scripts\python.exe -B -m unittest discover -s tests/travel_agent/m22 -q
node --check frontend/chat/chat.js
$py='C:\Users\谭友俊\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe'
$pop='C:\Users\谭友俊\.cache\codex-runtimes\codex-primary-runtime\dependencies\native\poppler\Library\bin\pdftoppm.exe'
& $py -B -X utf8 .phase2-local/m21-m22/verify-pdf-version.py .phase2-local/m21-m22/web-f2424918
& $py -B -X utf8 docs/phase2/evidence/M22/verify_pdf.py .phase2-local/m21-m22/web-f2424918/itinerary-r2.pdf --output .phase2-local/m21-m22/web-f2424918/pdf-pages --poppler $pop
```
