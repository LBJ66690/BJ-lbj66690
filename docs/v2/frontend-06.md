# V2-06 React 前端与五个工作台

V2-06E–G 已完成五个 React 工作台及默认入口切换。`Open-Project.cmd` 打开的 `/` 进入同源 React 聊天，沿用当前本地服务和账号。`/chat` 和 `/chat/legacy` 可用于旧版回退。五页生产构建通过本机 Chrome 和临时 SQLite 验收后切换入口，真实模型和供应商请求均为 0。

冻结 V1 的源码 SHA 见 [baseline.json](baseline.json)。本轮用冻结 V1 和临时数据库采集了桌面和移动截图。V2 用本机 Chrome 对桌面、平板和手机做生产构建验收。详见 [进度记录](progress.md)。

## API 与业务归属

下列 API 路径省略共同前缀 `/api/v2`。

| 前端入口 | 核对的现行接口和模块 | 权威状态与操作 |
| --- | --- | --- |
| 登录、注册、导航 | `/auth/register`、`/auth/login`、`/auth/me`、`/auth/logout`，`frontend/chat/chat.js` | Starlette 校验同源会话 Cookie 和写请求 `X-CSRF-Token`。React 在用户切换或登录失效时清理对应会话、输入草稿和订阅。 |
| 会话侧栏与对话 | `/conversations` 及会话的 `/messages`、`/runs`、`/state`。`/preferences` | 服务端提供历史、分页、条件版本、记忆与旅行范围。消息提交复用 `client_request_id`，`entry_point` 按用户动作使用 `chat`、`frontend_form` 或 `controlled_action`。不确定响应先查已有 run，再按同一 ID 重试。 |
| 当前 run | `GET /runs/{run_id}`、`GET /runs/{run_id}/events`、`POST /runs/{run_id}/cancel`、`POST /runs/{run_id}/regenerate` | 后端负责执行、取消、权限、终态与重答限制。订阅层只回放、恢复和关闭连接。 |
| 铁路、航班、酒店 | `frontend/chat/tasks/{rail-search,flight-search,hotel-search,fields,catalog-fields,task-suggestion}.js`。`/chat/task-options`、`/chat/task-stations`、会话 `/messages` | 表单以真实目录和候选 ID 提交原 `task_request`。使用原 `If-Match`、`X-Task-Form`、`X-Task-Suggestion` 合同。确认、候选有效期和回执由后端校验。 |
| 地图与路线 | `frontend/chat/tasks/map/{workbench,frame-client,frame,map-provider,map-route,map-panel}.js`。`/chat/map-frame`、`PATCH /conversations/{id}/state/map-selection` 和会话 `/messages` | 复用地图 iframe、坐标、真实候选、路线和选点版本。React wrapper 按页面卸载监听器，保留原消息 origin、发送窗口与会话检查。 |
| 行程与局改 | `frontend/chat/tasks/itinerary-form.js`、`frontend/travel_result.js`。`/drafts`、`/drafts/{id}/edit`、`/trips`、`/trips/{id}/patch/{preview,commit,discard}`、`/trips/{id}/exports`、`/exports/{artifact_id}` | 草案和保存行程使用后端校验的版本与块 ID。确认使用实际 token 或 proposal ID、base revision 和 idempotency key。提交结果不确定时，复用 `/trips/{id}/patch/operations/{idempotency_key}` 对账。只有真实成功回执显示已保存，刷新与导出读取同一 revision。 |
| 结果卡与来源 | `frontend/chat/chat.js::assistantNode`、`frontend/travel_result.js`、`/ui/reply-schema`、GET run 的 `result` | 聊天使用后端 `result.kind` 呈现已验证候选、草案、复查、差异和导出。公开来源元数据来自可归属的 observation/evidence_ids。后端继续负责 LEG、证据资格和正式行程状态。 |

## 流式接口

- 现有 SSE 事件外层为 `seq, run_id, type, payload, created_at`。重连用 `after_seq`，服务端也接受 `Last-Event-ID`。旧的 `tool.started` 使用 `call_id`，`tool.finished` 使用 `id`，两者提供 `tool` 或 `name`。显示层按调用 ID 跟踪，只保留展示所需字段。第 07A 项会先给实际返回的并行读取发 `returned`，同一调用随后归并成权威的 `PASS` 或 `FAIL`。第 07B 项通过 `cache_reuse` 提供复用来源和可用的获取时间，React 页面接线时读取这些已有字段。
- `runReducer.ts` 定义需显式订阅的事件白名单、按登录用户/会话/run 隔离的状态、最新已应用游标、候选 `answer_id`、真实工具进度及权威终态。合法 seq 可以跳号。旧会话、旧 run、重复 seq、终态后迟到事件直接丢弃。终态清除候选。有类型化回执时保留数据结构。
- `answer.started/delta/reset` 已由现有 SSE 提供，原聊天页与 React reducer 都有候选处理。候选只显示真实收到并获准公开的正文，标记待核对。终态用权威正文和卡片替换原气泡。工具进度按 `call_id` 对账，兼容原完成事件的 `id`。终态 `tool_activity` 可用于刷新时恢复工具摘要。
- 页面连接层在已鉴权会话中获取 run，给回调附上当前 scope 和连接身份。断开先关闭旧连接并 GET run。running 使用最后应用的本地 seq，刷新无本地记录时从 0 回放。终态用 GET 的正文和卡片完成对账。旧连接即使指向同一 run 也须停止分发。重连不提交聊天消息，不触发重新生成。
- Vite 开发代理复用同一后端。生产构建从 `/static/react-chat/assets/` 载入，`/chat/react/c/{id}/workbench/{kind}` 仅支持五种实际工作台。GET run 加入可选旅行范围和会话归属字段，以现有服务端快照校验工作台恢复。

## 验证

| 验证 | 状态 | 结果 |
| --- | --- | --- |
| `node --test frontend/react-app/tests/runReducer.test.mjs` | PASS | Node 24.13.0，退出 0，7/7。覆盖跳号和重复、会话与 run 隔离、候选撤销重试、同名工具区分、临时工具状态对账、终态覆盖及断线恢复游标。先建测试时模块缺失，命令退出 1。 |
| `python -B -m unittest discover -s tests/travel_agent/repair -p test_r11_stream.py` | FAIL | V1 与 V2 均使用 V2 的 `.venv-flight` 解释器，工作目录分别为对应项目。均退出 1、2/3 通过。酒店提示 fixture 两边均得到 `answer`，期望 `task_suggestion`。取消回放和失败/部分成功终态通过。 |
| TypeScript strict 检查、安装锁与 Vite 构建 | PASS | 从锁文件复装、类型检查、构建，退出 0。 |
| 现有页面 SSE、缩减断线时间和恢复终态 | PASS（离线） | localhost 注入实际分片，工具后的候选早于模型结束，断线续读和权威卡片通过。Chrome 现有正文与候选操作回归 2/2。 |
| React 五页浏览器闭环和默认入口切换 | PASS（离线） | `test_v2_workbench_browser.py` 7/7。五页桌面和手机共 10 张截图。详见 [V2-06E–G 进度](progress.md#v2-06eg-五个-react-工作台和默认入口2026-12-05)。 |
| 真实云端流式兼容 | NOT_RUN | 保留原九病例和共享复测预算。 |
| 真实模型、真实供应商、正式行程写入 | NOT_RUN | 均为 0。沿用九病例与累计预算，本步骤不追加付费复测。 |
