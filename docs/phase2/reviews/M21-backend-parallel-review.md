# M21 后端并行复验

2026-11-30，在 `phase2/teammate-rag` 的本地工作区验证。复验使用隔离 SQLite 和本地 HTTP，会话由真实 Radeon DeepSeek-V4.1-Flash max 生成。测试账号的明确确认创建行程版本，正式用户行程没有被访问。

## 实测结果

| 范围 | 结果 | 还缺什么 |
| --- | --- | --- |
| M21A 时间局改 | 定向 PASS。真实生成两天贵阳行程，不要求固定返程票。保存后只将第 2 天选中景点移后 15 分钟。第 1 天哈希一致，第 2 天住宿、锁定列表一致。 | 原题 S2-059 的自然语言室内替换、增删、住宿及餐饮换选尚未接入新版聊天和局改取数。 |
| M21B 确认事务 | HTTP 定向 PASS。先拒绝并校验原版本，已拒提案再次保存返回 410。未确认 422，跨账号 404。确认后只增加 1 个版本。同键重试和只读回查都返回相同版本，同键异请求和旧标签页均返回 409。 | 新版聊天的口头确认和多提案消歧未测。固定用例继续验证锁定与到期保护。 |
| M21C 定向复查 | HTTP 定向 PASS，天气业务返回真实数据。只查第 2 天天气和开放，酒店、铁路均无调用。重复打开复用同一个复查记录，显示的 1 次调用来自原记录，本次未新增供应商调用。手动刷新产生新记录并实查一次 Open-Meteo。复查前后保存版本及时间轴哈希一致。 | 隔离测例的开放查询未绑定，结果明确为待核实。变化后生成新的用户可确认提案仍依赖通用修改。 |

一个正式原题批次须包含自然语言局改、来源核验及确认。本轮为这些流程的后端定向验证，M21A/B/C 保留 BLOCKED。S2-059 至 S2-066 原题批次未执行。M22 页面与导出验收由其负责人独立记录。

## 接口

| 方法 | 路径 | 参数 |
| --- | --- | --- |
| POST | `/api/v2/trips/{trip_id}/patch/preview` | `date`、`stop_id`、`arrival`、`departure`、`base_revision` |
| POST | `/api/v2/trips/{trip_id}/patch/discard` | `proposal_id`、`base_revision` |
| POST | `/api/v2/trips/{trip_id}/patch/commit` | `proposal_id`、`base_revision`、`confirmed`、`idempotency_key` |
| GET | `/api/v2/trips/{trip_id}/patch/operations/{idempotency_key}` | 只读回查 |
| POST | `/api/v2/trips/{trip_id}/rechecks` | `base_revision`、`trigger`（`open` 或 `manual`）、`target_date`、`kinds` |
| GET | `/api/v2/trips/{trip_id}/rechecks/{run_id}` | 读取任务结果 |

预览、拒绝、提交和复查沿用当前账号、CSRF、行程版本和 SQLite 事务。存在返程约束但缺少可重新校验的返程信息时拒绝预览。已保存而后发生浏览器响应丢失时，先查同键回执。

## 本地证据与命令

- `.phase2-local/m21/retime.json`，18 个 HTTP 断言通过，27.645 秒，Radeon 1,721 token（思考 338），0.0004301808 pts。
- `.phase2-local/m21/recheck.json`，22 个 HTTP 断言通过，35.405 秒，Radeon 1,720 token（思考 337），0.0003593744 pts。Open-Meteo 总计两次业务调用，账单未核对。
- 首次脚本误把消息受理 HTTP 202 当错误。保留 `.phase2-local/m21/retime-first-http.json`，该模型请求后续成功返回 1,919 token、0.0006815536 pts，未继续保存或修改。三次实际模型共 5,360 token、0.0014711088 pts。
- 最终离线回归退出码 0。M09 11/11、M10 9/9、M20 10/10、M22A 后端 4/4。新增返程约束缺少可校验路线时拒绝局改的断言。

```powershell
# 项目根目录。测试通过真实本地配置连接 Radeon 和已安装的 Open-Meteo。
$env:TRAVEL_RADEON_REASONING_EFFORT='max'
$env:TRAVEL_M19_QUOTES='1'
$env:TRAVEL_M10_NETWORK='1'
$env:TRAVEL_M07_WEATHER_ENTRY=((Get-Content '.mcp.json' -Raw -Encoding UTF8 | ConvertFrom-Json).mcpServers.'open-meteo'.args | Select-Object -First 1)
$env:M20_AUDIT_RADEON_MODEL='DeepSeek-V4.1-Flash'
$env:M20_AUDIT_RADEON_WAIT='100'
.\.venv-flight\Scripts\python.exe -B -X utf8 .phase2-local/radeon-wlan-m19a/wlan-relay.py 192.168.148.222 143.64.80.214 .phase2-local/m20/serve-libo-timing-retry.py --port 8796 --data-dir .phase2-local/m21/recheck-db
# 另一个终端
$env:M21_TEST_RECHECK='1'
.\.venv-flight\Scripts\python.exe -B -X utf8 .phase2-local/m21/verify-retime.py
```

需要停止局改提交时，重启服务前设置 `TRAVEL_M09_COMMIT=disabled`。历史行程保留。
