---
id: E1
name: 信息补全
version: 1.0.0
entrypoint: null
status: pending
binding_status: unbound
due_module: M17
allowed_capabilities: [context.read, trip.draft_preview, preference.read_authorized]
output_kinds: [clarification]
---

# E1 信息补全

## 用途与触发

在规划或修改行程时合并当前消息、表单、可信会话和已授权偏好，识别会影响当前决策的缺口并一次只问一个问题。

## 不适用

不重复询问已有信息，不一次抛出完整问卷，不把注册意向城市当当前位置或出发地，不未经同意保存长期偏好。

## 输入

输入必须符合 `skills/schemas/E1.input.json`。当前消息和上下文版本必填；已知字段必须带来源，行程引用、已授权偏好及待答问题按会话实际状态提供。服务端字段不能由模型伪造。

## 执行契约

先比较当前请求与已知字段，再按对当前决策的影响排列缺口。已有答案沿用并保留来源；每轮最多产生一个 `next_question`，其余缺口继续显式保留。纯陈述无需补全时不制造追问。

当前无生产入口，状态为 `pending/unbound`。`travel_state.py`、`travel_state_app.py`、`travel_contract.py` 可复用；持续会话、字段映射、强约束更新与主循环待 M17 整合。

## 输出

输出必须符合 `skills/schemas/E1.output.json`，包括已知字段、全部缺失字段、单个可选问题、候选选项和是否需要确认。问题必须关联当前上下文版本，不能覆盖正式行程或锁定项。

## 缺项与失败

无法消歧时保留冲突来源并问一个选择；上下文版本过期时重新读取而不是根据旧答案更新。信息补全可以零外部调用，不需要为证明真实而联网。

## 证据与测试映射

| 测试 ID | 目标 | 状态 |
| --- | --- | --- |
| 15-01 | 信息来源、单问题和偏好边界登记 | NOT_RUN |
| E1-M17-positive-1/2/3 | 三种自然表达正确复用并补全上下文 | NOT_RUN |
| E1-M17-boundary | 重复信息、意向地混淆、过期版本和零外部调用 | NOT_RUN |

当前只有职责注册，没有真实连续会话或模型消费证据。
