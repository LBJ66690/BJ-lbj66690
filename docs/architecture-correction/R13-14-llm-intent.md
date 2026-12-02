# R13-14：主大模型负责意图理解与前端入口决策

- 状态：`BLOCKED`
- 前置：R13-13 全部通过

## 当前函数定位

- `backend/agent/context.py::text_only_intent()`、`advisor_focus()`
- `backend/agent/chat_conditions.py::structured_intent()`、`task_requests()`、`structured_parts()`
- `backend/agent_service.py::ChatService._run()` 中所有基于这些函数的路由
- `prompts/agent_system_v2.txt`
- `backend/agent/runtime.py::run_agent()`

## 改造要求

1. 不再用单独的“模型分类器”每轮分类后再调用主模型；同一个主 Agent 读取历史、记忆、工具和 Skill 索引后做意图决策。
2. 主模型决定：闲聊/建议/解释、只读查询、一个或多个 Skill、是否打开前端表单、是否澄清、是否调用工具。
3. 复合任务由模型理解和规划，不由 `re.split`、标点和关键词分配。
4. 模型可输出受约束的前端动作（如 `open_task` / `task_suggestion`）；前端只接受白名单 task_type 和合法参数，服务端仍二次校验。
5. 用户已进入表单时，表单参数是明确输入，不需要模型猜字段；但执行和最终回答仍由模型主链负责。
6. 日期、人数、金额、地点 ID 等确定性解析可继续使用 parser；不得将 parser 结果当作完整语义判断。
7. 迁移必须先替换调用点，再逐步删除旧 regex intent path，避免中间版本断流。

## 提示词要求

在 `prompts/agent_system_v2.txt` 中明确：
- 结合当前消息和历史理解省略、指代、否定、假设、偏好补充、真正请求。
- “提到酒店/航班”不等于查询。
- 用户只补充偏好时不自动打开表单或查询。
- 只有复杂参数确实需要确认时才建议专用入口。
- 复合请求保留所有子目标和条件关系。
- 工具失败保留成功结果。
- 自然回答直接解决问题，不固定开场、列表或反问。

## 测试

建立至少 100 条中文真实表达集，涵盖闲聊、概念、偏好、假设、否定、暂不查询、复合任务、口语、错别字、省略指代、改变主意和跨轮追问。记录模型决策、是否打开表单、工具调用和误触发。

## 通过标准

- 生产主链不再由 `text_only_intent`/`structured_intent`/`task_requests` 决定语义。
- 100 条用例均有真实模型决策记录。
- 否定/假设/偏好补充不误触发供应商。
- 复合任务目标不丢失。
- 需要表单时只生成合法前端入口动作。
- 字段解析和安全 Schema 回归通过。
- 所有自然语言回答由真实模型生成。
