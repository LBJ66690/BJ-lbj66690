---
id: S2
name: 行程草案
version: 1.0.0
entrypoint: null
status: pending
binding_status: unbound
due_module: M20
allowed_capabilities: [catalog.resolve, budget.calculate, trip.draft]
output_kinds: [trip_draft]
---

# S2 行程草案

## 用途与触发

将口述或表单信息整理为可讨论的日期、目的地和大致预算草案。用户说“先帮我列个草案”“看看这些地方怎么安排”时触发。

## 不适用

草案不是已核实行程，不处理正式版本保存，不替代 S1 的跨市、多站和真实路段校验，也不自动订票或订房。

## 输入

输入必须符合 `skills/schemas/S2.input.json`。使用明确的起终点、日期、同行人和候选地点；可附预算、节奏与原始自由文本。自由文本只作为用户请求，不覆盖服务端已确认约束。

## 执行契约

复用目录和确定性预算组件，保留日期范围、地点归属和预算单位。跨市或一天多站可以记录为草案，但必须标为待 S1 校验，不能套用受限旧入口后直接定稿。

当前没有生产 `handler`，状态为 `pending/unbound`。`travel_state.py`、`travel_rules.py`、`travel_fares.py` 提供可复用组件；自由文本入口、统一草案契约及确认边界待 M20 接线。

## 输出

输出必须符合 `skills/schemas/S2.output.json`，包括标题、每日草案、地点 ID、预算、待办和来源。未核实内容进入 `pending`，预算未知项进入 `missing_costs`，不写成零元。

## 缺项与失败

信息不足时仍可返回有用途的部分草案，但只问一个决定日期或区域的问题。目录无法解析或约束互相冲突时保留冲突，不生成虚假可行结论。

## 证据与测试映射

| 测试 ID | 目标 | 状态 |
| --- | --- | --- |
| 15-01 | 草案职责、当前组件与缺口登记 | NOT_RUN |
| S2-M20-positive-1/2/3 | 口述与表单三种自然表达生成并消费草案 | NOT_RUN |
| S2-M20-boundary | 跨市、一天多站和未知预算不被误定稿 | NOT_RUN |

当前只有注册与文档发现材料，没有真实模型选择、执行、结果消费或人工验收记录。
