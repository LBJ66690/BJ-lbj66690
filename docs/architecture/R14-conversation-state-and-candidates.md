# 会话状态与候选持久化验收

2026-12-03。本轮对应架构审计第三项。原始依据为 Word 合集 00B《单智能体编排与运行时》、00C《后端接口数据与并发契约》、M17《会话记忆与上下文》及 `datasets/dataset_contract.json` 的条件来源、所有者隔离和幂等约定。接续 [候选追问与表单交付](R14-selected-candidate-form-delivery.md) 和 [架构审计](AGENT_ARCHITECTURE_AUDIT.md)。

## 根因与修复

- 预算提取原先会从否定、转述或并列备选中匹配金额，并替换已确认槽位与来源。本轮收紧预算写入依据。未决定的报价与同行人数保留为聊天文本，明确金额、范围与改口继续记录，结构化表单仍校验提交版本。
- 旧重答原先通过原消息截断历史，却读取当前会话槽位。新请求在原事务内保存私有输入快照，历史重答只使用原轮条件与历史。旧格式记录按原消息和原版本回放可验证的条件。跨日重答将原话的相对日期按原提交时间换算，候选时效与工具窗口继续按重答当时校验。
- 原历史检索只要发现同一用户消息曾有取消运行就排除原话。恢复成功后，同一条用户消息按原位置进入后续上下文，历史重答的助理文案仍可在聊天中查看。落后于当前会话的重答结果不能写回现行槽位、候选或待回答字段。同一账号、会话、源运行和请求 ID 的重试返回原回执。
- 聊天候选卡原先从编号文案拆出按钮，发送名称或序号供服务端再猜。本轮用结构化选项渲染，通过来源运行 ID、候选 ID 与会话版本校验精确点选。同名候选可辨识。讨论不会提前消耗候选，数字人数补充也不会选中等待中的卡片。显式点选落库一次，已消费的操作无重放入口。

## 修改文件

- 服务端条件、存储、消息 API 和选择协议。[memory.py](../../backend/agent/memory.py) [journey.py](../../backend/agent/journey.py) [agent_storage.py](../../backend/agent_storage.py) [agent_service.py](../../backend/agent_service.py) [app.py](../../backend/app.py) [structured_tasks.py](../../backend/structured_tasks.py)
- 聊天候选卡和运行结束交互。[chat.js](../../frontend/chat/chat.js)
- 回归与验收记录。[test_m22a.py](../../tests/travel_agent/m22/test_m22a.py) [test_r14_choice_action.py](../../tests/travel_agent/repair/test_r14_choice_action.py) [test_r14_confirmed_memory.py](../../tests/travel_agent/repair/test_r14_confirmed_memory.py) [test_r13_reply_browser.py](../../tests/travel_agent/repair/test_r13_reply_browser.py) [DEV_PROGRESS.md](../../DEV_PROGRESS.md)

## 验收证据

以下命令使用 `.venv-flight/Scripts/python.exe -B -X utf8`。联测使用 `PYTHONPATH=.;tests/travel_agent/repair;tests/travel_agent/m19b`，掩蔽当前进程高德配置并关闭餐饮，模型响应使用注入夹具。真实模型与外部供应商均为 `NOT_RUN`，真实请求 0 次，外部调用费用 0。

定向回归为 `PASS`，64 项全部通过，耗时 57.882 秒，退出 0。命令使用 `-m unittest -v` 和下列参数。

```text
tests.travel_agent.m22.test_m22a
test_r14_choice_action
test_r14_confirmed_memory
test_r13_reply_browser
test_r13_structured_messages
test_r14_02b_map_selection
test_r11_stream.ChatLifecycle.test_t11_14_cancelled_run_events_cannot_replace_new_pending_answer
tests.travel_agent.m19b.test_m19b
```

修前 `-m unittest -v tests.travel_agent.m22.test_m22a` 复现两个条件快照失败及两个重答请求冲突，7 项，7.629 秒，退出 1。单测另外复现跨日条件和数字补充误选，修前各退出 1。

正式聊天 Chrome → 本地 HTTP → 隔离 SQLite 为 `PASS`。两次注入回复生成同名候选，先讨论，再刷新并点击西区入口。实际 POST 携带精确 ID 和 If-Match，服务端返回 202，最终存储西区候选、原运行 ID 和消费运行 ID，再刷新后不可重复点击。链路共 3 个运行，实际模型和供应商请求均为 0。PowerShell 将本地验收夹具经 stdin 交给同一 Python，浏览器驱动使用现有 `.venv` 上的 Playwright，退出 0，耗时 4.036 秒。原运行 `r_3102b2e7e15a4b299833a7a3315a9e9c`，消费运行 `r_310a3b76bcb14455a1608c111a72cb25`。

广回归使用 `-m unittest test_r02_loop test_r03_registry test_r03_stdio test_r13_routing test_r13_reply_composer test_r13_structured_messages test_r13_task_handoff test_r14_02b_map_selection`。67 项，88.748 秒，退出 1，整体 `FAIL`。17 个失败和 5 个错误按用例标识逐项匹配第二项记录，新增失败和错误均为 0。此前未通过的 Chrome DOM 验证随候选结构化测试一起执行，两项浏览器回归均通过。

`git diff --check`、`node --check frontend/chat/chat.js`、修改过的 Python 文件 AST 检查及本文链接检查均为 `PASS`。保留原工作树已有改动，本轮未暂存、提交或推送。
