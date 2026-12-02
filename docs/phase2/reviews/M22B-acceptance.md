# M22B 旅行卡片和编辑验收

日期：2026-11-30（Asia/Shanghai）
关卡：M22B 旅行卡片和编辑
结论：**BLOCKED**（已交付的行程/澄清/导出卡片通过；M21 与 M19/M16 类型化卡片未交付，不能记整关完成）
证据批次：`docs/phase2/evidence/M22/m22bc-live-e89ccbf2c8.json`
安全批次：`docs/phase2/evidence/M22/m22bc-security-e3ab1d87df.json`
代码：`frontend/chat/chat.js`、`frontend/travel_result.js`、`frontend/chat/chat.css`、`backend/app.py`

## 1 范围

本关把 M20 的真实动态行程接入正式聊天页：自然文字 + 类型化行程卡片、来源、未知状态、时间轴、坐标/地图链接、站点改时、确认保存、保存后的待核实标记，以及 400px、200% 缩放和读屏可感知的异步状态。

M21（patch_preview、recheck_report）仍未交付；M19/M16 的 weather、verification、transfer、cost_breakdown、candidates、pickup_choices、ack、bundle 在 v2 结果中没有类型化载荷。它们保持 BLOCKED，未用固定样例、旧演示页或前端自拼数据冒充真实触发。

## 2 需求到文件到测试

| 需求 | 实现 | 验证 |
| --- | --- | --- |
| 自然文字 + 类型化卡片 | [chat.js](file:///c:/Users/%E8%B0%AD%E5%8F%8B%E4%BF%8A/Desktop/ict/guizhou-travel-agent/frontend/chat/chat.js#L144-L246)：文本在上，行程卡片在下；`renderResult` 只接受通过 reply schema 校验的 packet | B-00、B-01 |
| 13 类卡片复用 | 共享第一阶段 [travel_result.js](file:///c:/Users/%E8%B0%AD%E5%8F%8B%E4%BF%8A/Desktop/ict/guizhou-travel-agent/frontend/travel_result.js)，由 `/static/shared/travel_result.js` 提供；schema 由 `/api/v2/ui/reply-schema` 提供 | B-01、B-09；B-11/B-12 BLOCKED |
| 时间轴 | 卡片按天列出到离时间、站点、入口、路段、费用、下一站 | B-01、B-06 |
| 来源链接 | 证据详情使用 `safeLink`：仅 https、拒绝 IP/localhost/.local/密码/敏感查询；导出 HTML 由 `safe_source` 过滤 | B-03；安全批次 |
| 未知状态 | `null` 费用显示“费用待查/合计待查”，`null` 路段显示“待查”，不显示 0 | B-02；C-01/C-02 |
| 地图/列表 | 站点坐标列表 + OpenStreetMap 外部链接 | B-01 |
| 候选选择与确认按钮 | 行程卡片的“确认并保存行程”仅在校验无冲突时可用；改时后重新校验 | B-04、B-06 |
| 保存后保留待核实 | 保存后显示“r1 / 部分事项待核实”并保留 4 项待核实 | B-07 |
| 澄清卡片 | M20 `PlanInput` 返回 `clarification`，聊天显示“待你补充” | B-09 |
| 400px、200%、读屏 | 侧栏抽屉、卡片无横向溢出；`#log` role=log、`#trip-view` aria-live、状态文字不只靠颜色 | M22A 22-09/22-10 + B-08；安全批次 AX 树（真实 NVDA NOT_RUN） |
| 恶意 HTML/危险链接 | 所有字段 textContent；导出 HTML 转义并过滤链接 | 安全批次 |

## 3 真实批次结果

环境：本地 Chrome（Playwright `channel=chrome`，headless）、隔离 SQLite、真实 Radeon（`DeepSeek-V4-Flash`，max 档）。问题为“12月4日到6日贵阳三天亲子行程，两个大人一个8岁孩子，预算2000元，想去甲秀楼和青岩古镇”。

| 用例 | 结果 | 关键观察 |
| --- | --- | --- |
| B-00 真实行程答复 | PASS | 16.02 秒，`partial`，3 天，4 项待核实，2 条证据，真实 `itinerary` |
| B-01 行程卡片 | PASS | 3 个 `.day`、1 个证据详情、1 个坐标列表，无 raw JSON 标记 |
| B-02 null 价格 | PASS | 预算 ¥2,000，费用合计“费用待查”，无 ¥0.00 |
| B-03 待核实与来源 | PASS | 卡片含“待核实”和“查看证据” |
| B-04 改时重校验 | PASS | 甲秀楼 11:15→11:25，草稿 ID 从 `8057…` 变为 `cf74…`，状态“草稿已重新校验” |
| B-05 无效确认 | PASS | 伪造 token 403；未接受 unknowns 400 |
| B-06 确认保存 | PASS | 生成 `已保存行程 r1`，3 天，行程列表 1 条 |
| B-07 待核实保留 | PASS | “部分事项待核实”与 4 项待核实仍在 |
| B-08 400px/200% | PASS | `scrollWidth=400/1380`，卡片与导出按钮可见 |
| B-09 澄清卡片 | PASS | `needs_input` + `clarification`：“这趟打算哪天开始玩？” |
| B-10 无泄露 | PASS | 无 raw JSON/Key 标记 |
| B-11 M21 卡片 | BLOCKED | 无 patch_preview / recheck_report 服务 |
| B-12 其余卡片 | BLOCKED | v2 未返回 ack/weather/verification/transfer/cost_breakdown/candidates/pickup_choices/bundle |

截图：`m22b-e89ccbf2c8-saved-trip.png`、`m22b-e89ccbf2c8-narrow-400.png`。

## 4 安全批次

`probe-m22bc-security.py` 向真实 SQLite 写入恶意标签、待核实文本和四类来源 URL，加载正式页面并导出 HTML：

- `window.__m22xss` 未置位；页面与卡片没有注入的 `img/script`。
- 恶意 `<script>` 以文本显示，导出 HTML 中为 `&lt;script&gt;`，无 `<script`/`<img` 原始标签。
- `javascript:`、`http://127.0.0.1`、`https://evil.local` 不生成链接；只有安全的 `https://example.com/source` 和 OSM 链接。
- 导出页无内联脚本、无 `http:`/`javascript:` href。
- Chrome 无障碍树：`log` 1 个、`status` 2 个、`heading` 9 个、`button` 7 个；4 个 live=polite 区域（聊天记录、已保存行程、两个状态行）；“导出 HTML/PDF”“按天行程”均有可读名称。真实 NVDA/JAWS 读屏未执行，记为 **NOT_RUN**；此处只证明语义树和 live region 正确。

## 5 硬规则

| 硬规则 | 结果 |
| --- | --- |
| 不泄露 raw JSON/密钥 | PASS（B-01、B-10、安全批次） |
| null 价格不显示 0 | PASS（B-02；导出“已知至少 待查/全团合计 待查”） |
| 已确认与待核实标记不被文案覆盖 | PASS（B-07） |
| 只有有效 proposal/草稿能确认 | PASS（B-05 伪造 403、B-06 有效保存；M21 proposal 未交付） |

## 6 阻塞项

- **M21**：patch_preview、recheck_report、proposal 确认/拒绝、复查转提案均未在 v2 后端交付；不能用第一阶段 demo 或固定 payload 冒充真实触发。工作区已出现 M21 的 patch/recheck 并行改动，待其接入 v2 后必须复跑 B-11，再判断 M22B 能否解除阻塞。
- **M19/M16**：weather、verification、transfer、cost_breakdown、candidates、pickup_choices、ack、bundle 在 v2 chat 结果中只有文字或 trace，没有类型化 result。要完成这些卡片，需要后端在 `run.result.result` 中返回对应 schema packet。
- 因此 M22B 整关保持 **BLOCKED**；已交付的 itinerary、clarification、export_result 卡片和硬规则通过。

## 7 实际命令与回归

| 命令 | 退出码 | 结果 |
| --- | --- | --- |
| `python docs\phase2\evidence\M22\probe-m22bc.py` | 0 | 19 PASS / 0 FAIL / 2 BLOCKED |
| `python docs\phase2\evidence\M22\probe-m22bc-security.py` | 0 | `pass=true`，无脚本执行、无危险链接 |
| `$env:PYTHONPATH='tests/travel_agent'; .venv-flight\Scripts\python.exe -B -m unittest discover -s tests/travel_agent/m11 -v` | 0 | 6/6 OK |
| `.venv-flight\Scripts\python.exe -B -m unittest discover -s tests/travel_agent/m22 -v` | 0 | 4/4 OK |
| `node --check frontend/chat/chat.js`、`node --check frontend/travel_result.js` | 0 | 语法通过 |

## 8 修复史

1. 行程卡片内的改时表单默认折叠，测试首次无法输入：先展开 `<details>`；产品端保留折叠以节省空间。
2. 保存后聊天卡片与行程页重复显示同一份行程：聊天内改为“已保存 rN”提示，行程页作为唯一详情/导出入口。
3. 卡片与路书显示内部入口 ID `unverified-*`：统一显示“入口待核实”。
4. 路书头部把 `known_lower_fen=0` 显示为“已知至少 ¥0.00”：在总价未知时改为“待查”，避免读成已确认 0 元。
5. 首次真实批次 Radeon 规划超时返回 `answer`，验收脚本崩溃：改为最多 3 次真实重试，失败时记 BLOCKED 并写证据，不伪造行程。

## 9 回滚

- 前端：删除 `frontend/chat` 的卡片/行程页逻辑，恢复纯聊天页；`frontend/travel_result.js` 的入口显示改动可单独回退。
- 接口：移除 `/api/v2/ui/reply-schema`、`/static/shared/*`、`/api/v2/trips` 列表与导出路由；保留已保存行程数据。
- 数据：本关无 schema 迁移；已保存的行程版本、草稿和导出文件可保留只读。
