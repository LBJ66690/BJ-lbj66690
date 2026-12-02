# M16 天气、路线与复合请求后续验收

本轮由 Codex 直接接手。后续协作规则改为 Codex 自行开发、审计和验收。既有 M16A 通过证据保留，M16B、M16C 整关继续 BLOCKED。

## 已实现

- 后端在实际发现后将原有 Open-Meteo 和 OSM 作为可选只读工具提供给同一个 Agent。复用一期天气解析、目录和地图坐标转换入口，并在工具向供应商发请求前校验地点、日期、交通方式和必要参数。
- 地图起点要求来自用户本轮或同一会话的既有消息。缺失、歧义、不在目录或没有坐标时，不向地图服务请求。用贵阳北站的站点参考坐标做估时，青岩沿用原有景点参考点。两者只用于估算，不能冒充上车点或检票入口。贵阳北站坐标来源为 [Wikidata Q18121548](https://www.wikidata.org/wiki/Q18121548)。
- 航班参数通过一期地点目录和 flights-mcp 已安装机场索引规范化，同时限制机场解析所占的次数，给报价调用留出一步。新 trace 区分已提交的查询参数、真实业务结果和未执行。
- 若上游返回后模型再断线，后端可在 partial 中呈现已得到的天气、路段估时或公开网页线索。资料只来自本轮工具结果。

## 实际结果

| 证据 | 结果 |
| --- | --- |
| Open-Meteo 真实发现加直接执行 | PASS。返回青岩古镇 2026-11-30 周边预报，7.9–20.5 ℃，最大降雨概率 0%。 |
| OSM 真实发现加直接执行 | PASS。贵阳北站到青岩古镇驾车路段返回 36411 米和 1962 秒，约 33 分钟。 |
| 北京航班直接执行 | BLOCKED。中文起终点解析为 BJS → KWE，真实请求保持 2026-12-23，返回 unpriced。M15 原有结论不变。 |
| M16 新场景真实聊天 | BLOCKED。天气加路线、缺出发地、原中文航班复合问法均复测，未取得完整 Radeon 可用结果。既有回归批次曾取得真实搜索和网页读取，末轮发生传输错误；其余多题在模型第一轮连续重试失败。 |
| 模型连通交叉检查 | 连续两次最小推理请求在 HTTP 状态之前报 transport_error。本机 curl 探测报告 TLS 握手失败，与业务流程无关。 |
| 本地控制和一期兼容回归 | PASS。8 项本地检查独立记录，其中包括未提供起点的拦截、北京与贵阳代码解析、部分结果保留、循环上限。真实 M13B 本地 HTTP 和 M13C 启动、数据库备份恢复均通过。 |

工具直测见 `transport-live.json`、`flight-live.json`。Radeon 最小探针见 `radeon-connectivity.json`。完整聊天的失败和重试保留在同目录 `http-*.jsonl`，包括 `http-d9bb332283b9.jsonl`、`http-3618026e3782.jsonl`、`http-7d37515a02d2.jsonl`。这些失败未视作供应商业务通过。Radeon 未完成调用的费用未知。MCP 用量没有账单回执。项目未改 Windows 代理配置或 TLS 校验。

## 本地配置和复验

在忽略的本机 .mcp.json 中保留原有配置，并新增 open-meteo 和 osm，命令为现有 node，分别指向一期已安装的 open-meteo-mcp-server 2.5.6 和 osm-mcp 0.3.2 的 dist/index.js。路径由本机决定，未写入 Git。已有安装源来自本机临时区，系统清理后需要重新指向仍存在的同版本安装。缺服务绑定时仅展示实际发现的工具。

从项目根目录设置 PYTHONPATH 为当前目录，然后执行以下命令。聊天验收需要可连接的 Radeon 和本地 MCP 配置。

```powershell
& .\.venv-flight\Scripts\python.exe -B .\docs\phase2\evidence\M16\verify-controls.py
& .\.venv-flight\Scripts\python.exe -B .\docs\phase2\evidence\M16\verify-http.py 16-weather-route 16-weather-missing-origin 16-04
& .\.venv-flight\Scripts\python.exe -B .\docs\phase2\evidence\M16\verify-http.py 16-01 16-02 S2-002 S2-005 S2-020 S2-022 S2-023 S2-037 S2-114 16-06 16-06-isolation
```

本轮无数据库迁移。可退回本地 5d485ee 并撤回这两个本地配置项。原有账户、行程和测试记录保留。未上传 GitHub。
