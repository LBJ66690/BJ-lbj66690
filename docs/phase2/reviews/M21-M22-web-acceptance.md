# M21 到 M22 网页闭环实测

2026-11-30 北京时间。正式网页 `/`、本机 Chrome、隔离账号与 SQLite。用真实 Radeon DeepSeek-V4.1-Flash `max` 生成三天贵阳行程并选择室内替代点。确认、取消和定向复查由后端按已打开行程、预览及版本执行。未写入正式用户数据。

| 实测操作 | 结果 |
| --- | --- |
| 从聊天生成并保存，再刷新网页从列表打开 | 打开同一条 r1。网页发消息携带已打开行程的 ID 和版本。 |
| 第 2 天下午从黔灵山公园换成贵州省博物馆 | 网页真实渲染差异、确认与取消按钮。预览时数据库仍为 r1。 |
| 在聊天里取消，然后重新预览、确认 | 取消后 r1 的时间轴哈希一致。确认新增 r2；重发同一个请求返回同一个 run，SQLite 只有 r1、r2。 |
| 逐项核对范围 | 第 1 天、第 3 天、第 2 天上午、住宿及用餐的哈希一致。此测试行程没有预先锁定的项目。 |
| 只复查第 2 天的天气和开放 | 只产生 2026-12-04 的天气与开放结果。Open-Meteo 实查成功，甲秀楼附近预报 14.7–23.9℃、降雨概率 24%。两处开放仍缺能用的资料。网页显示复查卡片，r2 时间轴未变。 |
| 从网页导出并下载 PDF | 请求、回包和 PDF 正文均为同一条行程 r2。PDF 4 页，正文包含贵州省博物馆，原下午景点黔灵山公园已不在正文。下载文件 SHA-256 与独立核验一致。 |

13 个浏览器、HTTP 和数据断言通过，并另行通过 PDF 版本与内容核验。M09、M10、M11、M20、M22 后端固定回归共 40 项通过。浏览器批次耗时 134.891 秒。6 条应用层模型尝试记录中，3 条成功回传合计 4,541 token、0.0019647936 pts。另 3 条返回 429，用量和费用未知。重新预览时一次遇到限流，原行程未被改写，重试后继续完成。复查记录 5 次供应商调用，费用账单未核对。

本次为指定闭环的定向 PASS。新场馆路段的耗时和目标日开放预约仍待核实。M21 与 M22B 的整关状态沿用原验收门槛，M23A 由另一项任务处理。

## 证据

- `.phase2-local/m21-m22/web-c133dce0/report.json`，实际浏览器请求、Radeon 回包、取消与确认收据、复查、版本哈希和导出回包。
- 同目录 `01-open-r1.png`、`02-preview.png`、`03-recheck-r2.png`、`04-export-r2.png`。
- 同目录 `itinerary-r2.pdf` 和 `pdf-check.json`。

## 本地复验

```powershell
$env:TRAVEL_RADEON_REASONING_EFFORT='max'
$env:TRAVEL_M19_QUOTES='1'
$env:TRAVEL_M10_NETWORK='1'
$env:TRAVEL_M10_NOTICES='1'
$env:ANYSEARCH_AUTH_MODE='anonymous'
$env:TRAVEL_M07_WEATHER_ENTRY=((Get-Content '.mcp.json' -Raw -Encoding UTF8 | ConvertFrom-Json).mcpServers.'open-meteo'.args | Select-Object -First 1)
$env:M20_AUDIT_RADEON_MODEL='DeepSeek-V4.1-Flash'
$env:M20_AUDIT_RADEON_WAIT='90'
$env:TRAVEL_M11_PDF_BROWSER='C:\Program Files\Google\Chrome\Application\chrome.exe'
.\.venv-flight\Scripts\python.exe -B -X utf8 .phase2-local/radeon-wlan-m19a/wlan-relay.py 192.168.148.222 143.64.80.214 .phase2-local/m20/serve-libo-timing-retry.py --port 8805 --data-dir .phase2-local/m21-m22/db
# 另一个终端，从项目根目录运行
.\.venv\Scripts\python.exe -B -X utf8 .phase2-local/m21-m22/verify-web.py
$py='C:\Users\谭友俊\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe'
& $py -B -X utf8 .phase2-local/m21-m22/verify-pdf-version.py .phase2-local/m21-m22/web-c133dce0
```
