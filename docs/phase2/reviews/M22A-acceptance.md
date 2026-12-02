# M22A 网页聊天基础体验验收

日期：2026-11-30（Asia/Shanghai）
关卡：M22A 聊天基础体验
结论：**PASS**
证据批次：`docs/phase2/evidence/M22/m22a-live-05ad100e32.json`（M22B/C 接入后的定版回归；首批 18/18 为 `m22a-live-694837fa5c.json`）
安全批次：`docs/phase2/evidence/M22/m22a-security-6afec31e62.json`
代码：`backend/app.py`、`backend/agent_storage.py`、`backend/repository.py`、`frontend/chat/`、`tests/travel_agent/m22/`

## 1 范围与前置

本关只做 M22A：正式本地网页的会话侧栏、新建/重命名/删除、历史、输入、发送/停止、复制、重新生成、SSE 按 seq 消费、错误重试、刷新恢复、键盘与中文 IME。

M20、M21 当前仍为 NOT_RUN，M22B/M22C 不在本关通过范围；本报告不把类型化卡片、路书导出记为通过。M22A 的并行开发经用户明确授权，未改动 M20/M21 的规划、补丁、复查逻辑。

## 2 需求到文件到测试

| 需求 | 实现 | 验证 |
| --- | --- | --- |
| 正式本地网页、同一真实后端 | [app.py](file:///c:/Users/%E8%B0%AD%E5%8F%8B%E4%BF%8A/Desktop/ict/guizhou-travel-agent/backend/app.py#L459-L472) 在 `/` 与 `/chat` 提供 `frontend/chat/index.html`，`/static/*` 只服务 `frontend/chat`，带 CSP、nosniff、no-referrer | 22-00；`probe-m22a.py` |
| 会话侧栏、历史、新建 | [chat.js](file:///c:/Users/%E8%B0%AD%E5%8F%8B%E4%BF%8A/Desktop/ict/guizhou-travel-agent/frontend/chat/chat.js#L252-L306)、`GET /api/v2/conversations`、`GET /messages` | 22-01c、22-06、22-07 |
| 重命名 | [repository.rename_conversation](file:///c:/Users/%E8%B0%AD%E5%8F%8B%E4%BF%8A/Desktop/ict/guizhou-travel-agent/backend/repository.py#L115-L136)、[PATCH 路由](file:///c:/Users/%E8%B0%AD%E5%8F%8B%E4%BF%8A/Desktop/ict/guizhou-travel-agent/backend/app.py#L611-L629) | 22-01c（含刷新后持久化） |
| 删除 | 既有 `DELETE /api/v2/conversations/{id}`，界面二次确认 | 离线归属测试；运行中删除会取消 run（既有逻辑） |
| 发送即显示用户消息 | `submit()` 先追加用户气泡再 POST；请求失败保留气泡并给重试 | 22-01a、22-04 |
| 停止 | `POST /runs/{id}/cancel`，SSE `run.cancelled` 渲染“已停止” | 22-02a、22-13 |
| 停止后继续发问 | 取消后新 run 可创建 | 22-02b |
| 复制 | `navigator.clipboard`，失败回退 `execCommand` | 页面按钮与 22-06 中的按钮存在性 |
| 重新生成 | [agent_storage.regenerate](file:///c:/Users/%E8%B0%AD%E5%8F%8B%E4%BF%8A/Desktop/ict/guizhou-travel-agent/backend/agent_storage.py#L167-L209)、[POST 路由](file:///c:/Users/%E8%B0%AD%E5%8F%8B%E4%BF%8A/Desktop/ict/guizhou-travel-agent/backend/app.py#L727-L749)：新 run、复用原问题、不新增用户消息、不重复套用 form_patch、不重复写记忆 | 22-03、22-12、离线 `test_m22a.py` |
| SSE 按 seq 消费、断线续传 | [connect/onEvent](file:///c:/Users/%E8%B0%AD%E5%8F%8B%E4%BF%8A/Desktop/ict/guizhou-travel-agent/frontend/chat/chat.js#L308-L377)：EventSource 携带 `after_seq` 与 Last-Event-ID，忽略 `seq <= lastSeq`；`online` 时用 `after_seq=lastSeq` 重连 | 22-05；事件请求 `after_seq=0/1/0`；22-12 每 run 仅 1 个 `run.started` |
| 错误可重试、不重复业务提交 | 失败后同一 `client_request_id` 重发；服务端 `start()` 幂等返回原 run | 22-04；22-13 无重复 client_request_id |
| 刷新恢复 | `GET /messages` + `GET /runs`，按终态 run 配对；补齐两次并发请求之间完成的 run | 22-06、22-07 |
| 查询中/已完成/待核实/待确认可区分 | 文本徽标 `查询中/已完成/部分待核实/待你补充/查询失败/已停止/已中断`，不只靠颜色；`aria-live` 状态行 | 22-01a、22-02a、22-06 |
| 键盘与中文 IME | Enter 发送、Shift+Enter 换行；`compositionstart/end` 与 `isComposing/keyCode 229` 防误发；焦点可见 | 22-08 |
| 窄屏与 200% 缩放 | 820px 以下侧栏抽屉；400px 无横向溢出；根字号 200% 无横向溢出 | 22-09、22-10 |
| 恶意 HTML 不执行 | 全部文本节点渲染；只有 `/static/chat.js` 一个脚本；危险链接不成链 | 安全批次 |
| 不泄露 raw JSON/密钥 | 只渲染文本/状态；报告中无 Key | 22-11 |

## 3 代码变更

- `backend/app.py`
  - `/` 由状态页改为正式聊天页，新增 `/chat`、`/static/{asset}`（目录固定为 `frontend/chat`，拒绝越界）。
  - `PATCH /api/v2/conversations/{id}` 重命名（CSRF、长度、归属校验）。
  - `GET /api/v2/conversations/{id}/runs` 运行列表（刷新恢复、配对终态）。
  - `POST /api/v2/runs/{id}/regenerate` 重新生成（CSRF、单并发、终态校验）。
  - `/auth/me` 与登录响应补充 `username`（只读展示，不改变会话/权限模型）。
- `backend/agent_storage.py`：新增 `regenerate()` 与 `runs()`；重新生成不写 `messages`、不调用 `memory.update`、`memory_version` 取当前值。
- `backend/repository.py`：新增 `rename_conversation()`、`account()`；重命名按 owner 与 `deleted_at` 隔离。
- `frontend/chat/index.html|chat.css|chat.js`：新增正式聊天页；无内联脚本，CSP 为 `default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'`。
- `tests/travel_agent/m22/test_m22a.py`：4 个离线测试。
- `docs/phase2/evidence/M22/probe-m22a.py`、`probe-m22a-security.py`：真实浏览器验收与安全验收。

未新增第二套账户、会话、工具授权、预算或行程版本系统；复用现有 `conversations/messages/runs/run_events`。

## 4 实际命令与结果

| 命令 | 退出码 | 结果 |
| --- | --- | --- |
| `.venv-flight\Scripts\python.exe -B -m unittest discover -s tests/travel_agent/m22 -v` | 0 | 4/4 OK（重命名归属、重新生成无重复消息/patch、运行中/跨账号/重复键拒绝、事件 seq 顺序与 after 增量） |
| `python docs\phase2\evidence\M22\probe-m22a.py` | 0 | 两批均 18/18 PASS；最近一批 18 次模型请求（15 次 HTTP 200、3 次超时/中断未回包），85,561 token，394.03 秒 |
| `python docs\phase2\evidence\M22\probe-m22a-security.py` | 0 | `pass=true`，`window.__m22xss` 未置位，页面仅有 `/static/chat.js` |
| `$env:PYTHONPATH='.'; .venv-flight\Scripts\python.exe -B docs\phase2\evidence\M13B\verify-m13b.py --legacy` | 0 | M13B 全部断言 PASS，含旧 schema 增量迁移 |
| `.venv-flight\Scripts\python.exe -B -m unittest discover -s tests/travel_agent/m19` | 0 | 17/17 OK |
| `.venv-flight\Scripts\python.exe -B -m unittest discover -s tests/travel_agent/m19b` | 0 | 17/17 OK |
| `.venv-flight\Scripts\python.exe -B -m unittest discover -s tests/travel_agent/m19c` | 0 | 5/5 OK |

## 5 真实浏览器批次

环境：Windows + 本地 Chrome（Playwright `channel=chrome`，headless），服务 `backend.app` 运行在 `.venv-flight`（Python 3.13），数据目录隔离，真实 Radeon（`DeepSeek-V4-Flash`，max 档），未注入、未回放、未用固定样例替代。

| 用例 | 结果 | 关键观察 |
| --- | --- | --- |
| 22-00 登录与正式页 | PASS | `/` 返回聊天页，账号 `m22a416aa395`，`#auth` 隐藏 |
| 22-01a 即时显示 | PASS | 发送后用户气泡、查询中徽标、停止按钮立即出现，发送按钮禁用 |
| 22-01 长问题终态 | PASS | 122.55 秒，`partial`，真实答复文本，状态“已完成，部分信息待核实” |
| 22-01b 分段可读 | PASS | 答复按段落渲染 |
| 22-01c 重命名 | PASS | 侧栏与标题更新，刷新后仍为“M22A主会话” |
| 22-02a 停止 | PASS | `run.cancelled`，状态“已停止”，停止按钮隐藏 |
| 22-02b 停止后继续 | PASS | 新 run 完成，答复“收到。” |
| 22-03 重新生成 | PASS | 新 run `r_1e17…`，用户消息 3→3，答复完成 |
| 22-04 断网重试 | PASS | 首次 `Failed to fetch`，重试同键成功，用户消息只 +1 |
| 22-05 SSE 断线 + 运行中刷新 | PASS | 离线后 `after_seq=1` 重连；刷新后 `after_seq=0` 回补；同一 run 最终 `partial` |
| 22-06 刷新恢复 | PASS | 5 张答复卡全部恢复，含“重新生成”按钮 |
| 22-07 切换会话 | PASS | 新建会话后切回，历史与标题恢复 |
| 22-08 IME 与键盘 | PASS | 组合输入 Enter 不发送且保留文本；普通 Enter 发送并完成 |
| 22-09 400px | PASS | `scrollWidth=400`，侧栏抽屉可开，输入区与发送按钮可见 |
| 22-10 200% | PASS | `scrollWidth=1280`，发送按钮可见 |
| 22-11 无泄露 | PASS | 无 `assistant_text/prompt_tokens/run_id/result_json/Bearer`，无 Key |
| 22-12 事件完整性 | PASS | 8 个 run 的 seq 均从 1 连续且唯一；每个 run 恰好 1 个 `run.started`、1 个终态事件 |
| 22-13 无重复提交 | PASS | 无重复 `client_request_id`；1 个真实 `cancelled` run |

截图：`m22a-05ad100e32-desktop-empty.png`、`desktop-answer.png`、`narrow-400.png`、`zoom-200.png`、`m22a-6afec31e62-html-safety.png`。

## 6 模型、供应商与费用

来源：`run_events` 中真实模型回包写入的 `trace.model[].usage` 与 `trace.tools[]`。

- 模型请求：18 次，HTTP 200 15 次；3 次 `http_status=null` 为超时/中断尝试（随后由后续请求完成），未产生重复 run。
- token：85,561；上报费用：0.0075374768 pts。
- 工具调用：4 次，全部 PASS：`verify_travel_notice`、`family_fare`、`resolve_guizhou_place`、`osm.route`（1.766 秒）。
- 供应商异常：天气工具（open-meteo）在部分轮次返回 FAIL/“触发工具预算限制”，长问题以 `partial` 或 `failed` 终态返回但仍给出可用文本；该现象属 M15/M16/M19 供应商范围，不记为 M22A 前端失败。
- 真实供应商正向成功未用注入、回放或旧报告替代。

## 7 修复史

1. 新建会话首条消息发送后“重命名/删除”仍隐藏：`appendNode` 在存在会话时恢复顶部操作按钮。
2. 重试按钮被底部输入区覆盖（`.retry-slot` 作为 flex 项被压缩）：`.topbar/.status/.retry-slot/.composer/.empty { flex: 0 0 auto }`。
3. 刷新时 `messages` 与 `runs` 并发请求可能跨过 run 完成点，导致终态 run 无对应消息、页面不再接 SSE：补齐未配对的 answered run，再决定是否连接运行中的 run。
4. 首版长问题在天气供应商失败时以 `failed` 终态返回，验收脚本曾把 `failed` 一律判失败；定版把“即时显示”与“终态有实质答复”拆开，终态记录真实状态，不掩盖失败。
5. 测试脚本自身问题：重载后取消卡不持久化导致 SSE 基准计数漂移，已改为按 run_id 等待终态；`started_at` 曾误用 monotonic，已改为墙钟。

## 8 遗留与阻塞

- **M22B 阻塞（BLOCKED）**：类型化卡片 ack/clarification/weather/verification/transfer/cost_breakdown/candidates/pickup_choices/itinerary/patch_preview/recheck_report/export_result/bundle 依赖 M20/M21 的 typed result 与结构化 evidence。当前 v2 运行只产出 `answer/clarification`（文本），未交付前不能用固定样例冒充真实触发。
- **M22C 阻塞（BLOCKED）**：固定已保存 revision 的 HTML/PDF 需要 M20C/M21B 的真实保存版本。当前 v2 没有经 HTTP 生成并保存时间轴的入口，不能用第一阶段 fixture 行程代替真实验收。
- 取消 run 在刷新后不保留“已停止”提示（无可持久化 assistant 消息）；用户消息仍在，避免伪造答复。
- 真实 NVDA/JAWS 读屏未执行，记 NOT_RUN；Chrome 无障碍树检查在 M22B 安全批次完成（log/status/heading/button 与 4 个 live=polite 区域）。
- `/auth/me` 新增 `username` 字段是向后兼容的只读补充。
- 天气工具预算/定位失败仍会出现，非 M22A 可修复项。

## 9 回滚

1. 前端：停止提供 `/`、`/chat`、`/static/*`，恢复状态页；`frontend/chat/` 整体可删除。
2. 接口：移除 `PATCH /api/v2/conversations/{id}`、`GET /api/v2/conversations/{id}/runs`、`POST /api/v2/runs/{id}/regenerate`；保留既有 conversations/messages/runs 数据。
3. 数据：本关无 schema 迁移；`runs/messages/run_events` 既有表结构与数据不变。
4. 不删除已保存行程、账户或历史会话；回滚后只读接口仍可用。
