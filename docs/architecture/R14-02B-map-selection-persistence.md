# R14-02B 地图选点持久化与恢复

日期 2026-12-02（Asia/Shanghai）。源码基线 `64b7a825808f174c286457b1b941ff9acb12ae7e`，分支 `codex/guizhou-travel-r13-natural-conversation`。开始时工作区干净，`git pull --ff-only origin codex/guizhou-travel-r13-natural-conversation` 退出 0，跟踪分支与本地 SHA 一致。

基线依据为 [R14-01 总报告](R14-01-project-audit.md)、[数据库审计](audit/database-audit.md)、[高德审计](audit/amap-audit.md) 和 [R14-02A](R14-02A-task-submission.md)。

## 调用链与分工

原工作台从 `/chat/task-options` 加载目录，`buildMapPanel` 在 DOM 中维护起终点。旧表单草稿保存目录 ID，缺少服务端确认点、来源坐标及并发恢复协议。现有路线提交沿用消息 API。

现调用链为打开工作台 → `GET /state` 读取保存状态和会话版本 → 在目录中选点、交换或清空 → 点击「保存地点」→ 带 `If-Match` 的 PATCH → SQLite 写事务 → 保存回执 → 关闭或刷新后恢复。筛选、地图位置变化和预览地点只影响本页。

| 分工 | 只读审查发现 |
| --- | --- |
| 数据库与并发 | 会话 JSON 足够保存选点。正在运行任务依赖会话版本提交结果，地图写入需检查这个竞争。切换旅行重建记忆时要保留地图状态，首条消息不能因提前选点被识别为后续旅行。 |
| 地图前端 | 原面板只认识目录 ID。本地草稿和服务端选点应由用户显式选择。成功保存后的会话版本变化会使原路线凭据过期。 |
| API 与安全 | 沿用登录、同源与 CSRF。严格校验两个端点和 `If-Match`。用目录原始坐标或真实交叉核对坐标拒绝伪造。运行快照必须剔除地图字段。 |

使用 3 个子代理并行只读，主代理交叉核对后统一实施。

## 修改文件与函数

| 文件 | 函数 | 修改 |
| --- | --- | --- |
| [backend/structured_tasks.py](../../backend/structured_tasks.py) | `validate_map_selection` | JSON Schema、有限数值、坐标范围、可信目录字段、CRS、重复端点及活动点验证。 |
| [backend/agent_storage.py](../../backend/agent_storage.py) | `_map_selection`、`save_map_selection`、`conversation_snapshot`、`start`、`regenerate` | 旧状态补默认值，事务内只写地图字段，保留旅行切换时的地图状态，排除向运行时传递地图条件。 |
| [backend/app.py](../../backend/app.py) | `patch_map_selection` | 加入现有会话状态路径下的 PATCH，沿用属主、CSRF、同源和版本机制。 |
| [frontend/chat/chat.js](../../frontend/chat/chat.js)、[task-home.js](../../frontend/chat/tasks/task-home.js) | `saveMapSelection`、`mountTask` | 提交时指定会话与版本，先读服务端记录，本页草稿按账户和会话隔离。保存后按回执版本重新申请现有路线表单凭据。 |
| [map-panel.js](../../frontend/chat/tasks/map/map-panel.js)、[map-provider.js](../../frontend/chat/tasks/map/map-provider.js) | `buildMapPanel`、`saveSelection`、`reloadSelection`、`mapView` | 恢复点位、地址、坐标、来源和活动点。显式保存、冲突保留、草稿选择及已移除目录点提示。WGS84 转换一次，已标为 GCJ02 的坐标直接使用。 |

## 数据和 API

`PATCH /api/v2/conversations/{conversation_id}/state/map-selection` 需要登录会话、同源请求、`X-CSRF-Token` 和严格带引号的 `If-Match: "0"`（实际填 GET 的会话版本）。`origin` 与 `destination` 必须同时传入，`null` 表示明确清空。可选 `active_point_id` 必须为已选端点，省略时从已选端点推导。

以下起点来自项目实际目录。

```json
{"origin":{"point_id":"guiyang-north","label":"贵阳北站","address":"贵州省贵阳市观山湖区西二环","longitude":106.6725,"latitude":26.6225,"coordinate_system":"WGS84","source":"catalog"},"destination":null,"active_point_id":"guiyang-north"}
```

成功 HTTP 200 返回 `{"version":1,"map_selection":{...}}`。内层地图记录保存 `version, origin, destination, active_point_id, updated_at`，各非空端点增加服务端 UTC `confirmed_at`。同一份记录也由现有 `GET /state` 返回。历史行缺少地图字段时读取结果为 `{"version":0,"origin":null,"destination":null,"active_point_id":null,"updated_at":null}`，读取本身无数据库写入。

- 版本以 GET 的外层 `conversation_state.version` 为并发条件，内层版本仅统计地图保存。一次成功各增 1。旧版本和正在运行的同会话返回 409，后者使用 `MAP_SELECTION_BUSY` 指引结束后重试。
- 事务利用已有 `BEGIN IMMEDIATE`。先查归属，再读和比较版本，只写同一行的 `map_selection`，再用原 CAS 持久化。跨账户有效请求为 404，缺 CSRF 为 403，非法参数或缺失/错误版本头为 422。
- WGS84 对照目录主坐标，GCJ02 对照真实目录交叉核对点。青岩古镇北门保存过的 GCJ02 实测值为经度 `106.688341`、纬度 `26.33391`。存储原样保留坐标标签和值，拒绝换标签或改值。当前 `source=catalog`。Schema 预留 `amap_poi` 和 `amap_click` 及无目录 ID 的结构，当前验证拒绝这些调用方自报来源，待 R14-03 接入可验证来源。
- **SQLite 保持 v4。** `conversation_state.state_json` 已和会话关联并具备版本。保存及恢复只读取当前会话，无需独立索引或字段。既有计划、记忆、运行、出租车上下文、行程表和迁移保持现有结构。

## 浏览器与数据库验收

使用 `scripts/start-local.ps1` 在随机回环端口启动正式服务，数据目录为独立临时 SQLite。Chrome 使用正式网页登录。选择贵阳北站和甲秀楼浮玉桥南端步行口，保存、关闭重开、交换和刷新、清空和刷新。并行打开两个标签分别改点，逐条比较 200 与 409 回执，检查失败保留字段和明确的草稿处理。测试断网保存、目录变更时保留历史记录、账号切换、跨会话和跨账号隔离。测试完成用 `scripts/stop-local.ps1` 停止实例。

| 命令或分组 | 状态 | 实际结果 |
| --- | --- | --- |
| `$env:PYTHONPATH='tests/travel_agent/repair'` 后 `.\.venv-flight\Scripts\python.exe -B -X utf8 -m unittest test_r14_02b_map_selection test_r13_map_bootstrap test_r13_structured_messages test_r13_task_handoff test_r14_02a_storage` | PASS | 退出 0，28/28，31.193 秒。含同版本两个 SQLite 连接仅一个获准、旧 v4 行保留其他字段、运行中 409 和运行快照隔离。 |
| `.\.venv\Scripts\python.exe -B -X utf8 tests/travel_agent/repair/r14_02b_acceptance.py` | PASS | 退出 0，28/28，16.375 秒。真实 Chrome 158.0.8127.37，正式 HTTP 和 SQLite。启动、停止脚本均退出 0。 |
| `.\.venv\Scripts\python.exe -B -X utf8 tests/travel_agent/repair/r14_02a_acceptance.py` | PASS | 退出 0，30/30，11.297 秒。覆盖上关普通聊天、表单授权和持久化回归。 |
| `.\.venv\Scripts\python.exe -B -X utf8 tests/travel_agent/repair/r13_map_browser.py "<Chrome.exe>"` | PASS | 退出 0，2.509 秒。真实 Chrome 和离线 SDK 替身，覆盖无配置、加载失败和替身初始化 3 种场景。 |
| `r13_workbench_browser.py <loopback> <Chrome.exe> <out>`、`r13_11_suggestion_browser.py <loopback> <Chrome.exe> <out>` | PASS | 注入服务下真实 Chrome，两项各退出 0，10.419 秒与 20.409 秒。旧建议测试脚本增加「保留草稿」明确选择，保留后续路线、HTTP 409 及候选回归断言。 |
| 分别 `node --check` 检查 `frontend/chat/chat.js`、`frontend/chat/tasks/task-home.js`、`frontend/chat/tasks/map/map-panel.js`、`frontend/chat/tasks/map/map-provider.js` | PASS | 4/4，均退出 0。 |

真实 HTTP 接受了正常、交换、清空及真实 GCJ02 目录点，拒绝无 CSRF、缺失或错误版本、陈旧版本、非法坐标、伪造来源/时间、同一点和跨账户操作。Chrome 双标签第一笔为 200，陈旧请求为 409，原成功记录保留。库内实读贵阳北站 `WGS84 [106.6725,26.6225]` 和青岩北门 `GCJ02 [106.688341,26.33391]`，`PRAGMA user_version=4`、`integrity_check=ok`。最终库中的两条会话地图记录逐项与 HTTP 回执一致。浏览器实际保存批次的 `runs`、`run_events`、`messages`、`trips`、`trip_versions`、`taxi_choice_contexts` 均为 0 行。真实模型、MCP、高德、其他供应商请求均为 0。

首轮通过核心验收后补做并发连接及同标签账号切换。既有建议卡回归第一次在未显式选择草稿时等待路线提交超时。测试改为按新交互先选择草稿后复跑通过。

## 已知边界和下一关

当前工作台接受已核实目录点，离线无高德凭据时仍能使用目录选点和保存。已保存资料从目录移除时，工作台仍展示原记录并提示重新确认。高德真实 POI 搜索、地图任意点选及来源验证属于 R14-03。R14-03 可以沿用本阶段的 PATCH、存储结构、冲突恢复和坐标系契约，先验证真实 SDK 来源再开放新来源写入。
