# M21 聊天局改与复查验收

2026-11-30，使用本机隔离账号、SQLite 和正式聊天 HTTP 接口。真实 Radeon DeepSeek-V4.1-Flash 使用 `max`。前置三日行程也从真实聊天生成并显式保存。M22 页面和导出由另一项任务处理。

## 本轮接线

- 已保存行程附加到会话后，可以指明某天某站换景点、换同片区酒店、换附近餐厅或改时间。预览显示原安排、新候选、日期范围和仍待核实的费用。原行程在确认前保持原样。
- 景点替换保留稳定站点 ID 和原时段，重查受影响的路段和开放证据。缺少可靠路段或日期证据时交付待核实状态。备选场馆来自公开景点目录。 [贵州省地质博物馆馆方资料](https://zrzy.guizhou.gov.cn/wzgb/zwgk/zdlyxxgk/kczybhjd/dzzl/202408/P020240819643731569955.pdf)
- 住宿候选先用高德核对原酒店所在区，再用 RollingGo 查询原住店日期、晚数和人数，并二次校验新酒店所在区。连续住宿需要明确说明整段换。酒店是已排好的乘车点、存在锁定住宿或计划要跨城时，保留原安排并提示交通约束。
- 餐厅用真实高德附近结果，命中同一候选时跳过。平台人均为参考，目标日营业需核对。
- 聊天确认只作用于当前会话唯一且仍有效的预览。预览绑定账号、行程、版本和候选内容，取消无版本写入，确认只新增一版。同请求重放、旧预览和提交回执使用当前的幂等事务。
- 定向复查读取原版本，按用户指定日期和事实查新数据，未知字段留待核实。备选提案绑定复查 ID，并将该次复查的事实状态给 Radeon 选候选。

## 本地回归

M03 9/9、M06 10/10、M08 10/10、M09 11/11、M10 9/9、M19B 17/17、M19C 5/5、M20 10/10，共 81 项。Git 差异检查通过。回归与真实聊天统计分列。

## 原题和版本核对

| 原题 | 已观察到的成功路径 | 最近完整批次 |
| --- | --- | --- |
| S2-059 局改预览 | 选中第 2 天下午，黔灵山公园改为室内场馆，未写正式版本。相同新版运行定向重试通过。 | FAIL。首次模型超时，备用请求 HTTP 400。 |
| S2-060 口头确认 | 实际确认只写第 2 版，同请求返回原 run。比较数据库快照，第 1 / 3 天、第 2 天上午和住宿、锁定项哈希一致。 | FAIL，前一题没有生成预览。定向确认也遇到模型超时和 HTTP 400。 |
| S2-061 锁定酒店 | 真实保存的测试行程含已确认酒店锁。用原句要求改去荔波，系统拒绝并保留同一版本及全部锁定字段。用既有本机应用接口准备锁定，网页点锁环节留待 M22 联调。 | PASS |
| S2-062 旧预览 | 携旧预览编号的保存请求被拒，当前版本未变。 | PASS |
| S2-063 取消 | 先用高德找到新餐厅，再说原句取消。原版行程保持原样。 | PASS |
| S2-064 按日复查 | 用 Open-Meteo 拿到对应日期的天气，开放仍待核实，未请求酒店或铁路报价，原版本未写。 | FAIL。模型超时后收到 HTTP 429。 |
| S2-065 复查后备选 | 独立真实链路生成室内备选并显示复查 ID，原版未写。 | FAIL。上一题未完成复查，后端提示先复查。新版事实回读尚缺与原题完整通过的同批证据。 |
| S2-066 查保存回执 | 真实提交后按原文查询，回执版本与库里一致，查询无保存操作。 | BLOCKED，前置确认无回执。 |

最近完整批次 `.phase2-local/m21/chat-native.json` 为 **3/8 PASS、4/8 FAIL、1/8 BLOCKED**。此前版本的 `chat-fixed.json` 有 7 道通过，锁定酒店的正向拦截另见 `chat-lock-final.json`。这些批次分开保留。扩大候选前的窄范围查酒店有一次成功、一次返回外区被拒。初始调试的协议截断、预览写回字段缺失和供应商暂时失败保存在同目录原始 JSON。

扩大同区候选后单独验证了酒店预览与确认，两项 PASS。RollingGo 和高德均为实际只读请求。候选为雅斯特国际酒店（贵阳喷水池地铁站黔灵山公园店），每晚参考 185 元。确认后只替换原先连住的两晚酒店，景点、用餐、其他日期和锁定项逐字段一致。原始结果 `.phase2-local/m21/chat-hotel-verified.json`，76.53 秒，1,369 token、0.0003808672 pts。该批复用此前真实生成的前置草稿。

全部聊天与前置记录的 51 次模型尝试合计已回传 29,874 token、0.0109422992 pts。9 次未回传用量与费用，记未知。最近原题批次耗时 426.63 秒（含生成前置行程），5,669 token、0.0017857616 pts。第三方实际账单未核对。基准 HEAD 为 `c284f68`，各批次 JSON 附了工作区文件哈希与数据集哈希。

M21 保留 BLOCKED。最近完整批次尚未稳定通过，景点替换后的部分路段及开放预约缺有效证据，网页锁定准备未验收。前后版本哈希对照留在 `.phase2-local/m21/chat-scope-audit.json`。

## 实测命令

```powershell
$env:TRAVEL_RADEON_REASONING_EFFORT='max'
$env:TRAVEL_M19_QUOTES='1'
$env:TRAVEL_M10_NETWORK='1'
$env:TRAVEL_M10_NOTICES='1'
$env:ANYSEARCH_AUTH_MODE='anonymous'
$env:TRAVEL_M07_WEATHER_ENTRY=((Get-Content '.mcp.json' -Raw -Encoding UTF8 | ConvertFrom-Json).mcpServers.'open-meteo'.args | Select-Object -First 1)
$env:M20_AUDIT_RADEON_MODEL='DeepSeek-V4.1-Flash'
$env:M20_AUDIT_RADEON_WAIT='85'
.\.venv-flight\Scripts\python.exe -B -X utf8 .phase2-local/radeon-wlan-m19a/wlan-relay.py 192.168.148.222 143.64.80.214 .phase2-local/m20/serve-libo-timing-retry.py --port 8801 --data-dir .phase2-local/m21/chat-native-db
# 另一个终端，从项目根目录执行
$env:PYTHONPATH=(Get-Location).Path
$env:M21_PORT='8801'
$env:M21_EVIDENCE='.phase2-local/m21/chat-native.json'
$env:M21_DATABASE='.phase2-local/m21/chat-native-db/travel.sqlite3'
.\.venv-flight\Scripts\python.exe -B -X utf8 .phase2-local/m21/verify-chat.py
```

酒店定向复验用同一启动方式改至端口 8802，数据目录 `.phase2-local/m21/chat-hotel-db`。执行测试前设置 `M21_PORT=8802`、`M21_DATABASE=.phase2-local/m21/chat-hotel-db/travel.sqlite3`、`M21_EVIDENCE=.phase2-local/m21/chat-hotel-verified.json`、`M21_SEED_FROM=.phase2-local/m21/chat-native.json` 和 `M21_HOTEL_ONLY=1`。
