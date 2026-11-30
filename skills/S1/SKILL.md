---
id: S1
name: 贵州路线规划
version: 1.0.0
entrypoint: null
status: pending
binding_status: unbound
due_module: M20
allowed_capabilities: [catalog.resolve, route.leg, transport.compare, evidence.verify, trip.rules]
output_kinds: [route_plan]
---

# S1 贵州路线规划

## 用途与触发

用于贵州一日至七日路线排日、目的地排序、抵达返程衔接和硬约束校验。用户请求完整路线、调整每日顺序或检查跨日衔接时触发。

## 不适用

单一事实问答、不带约束的草案和正式行程写入不交给本 Skill。天气、开放、票价等事实必须来自对应真实结果；本 Skill 不自行编造。

## 输入

输入必须符合 `skills/schemas/S1.input.json`。必要信息为日期范围、起终点和同行人；必去点、硬时段、锁定项及既有版本按可信上下文补充。同名地点先消歧，坐标和入口不能猜测。

## 执行契约

先保留固定安排，再生成候选排日，逐段读取真实路线或跨城交通结果，最后执行确定性规则检查。无法核实的路段保留 `unresolved`，违反硬约束时返回 `conflict`，不静默缩短天数或解锁安排。

当前 `handler` 与 `entrypoint` 均为 `null`，状态为 `pending/unbound`。可复用 `travel_routing.py`、`travel_rules.py` 和 `travel_state.py` 的组件，但动态多日入口、真实入口与路段证据、主循环结果回读仍未完成。

## 输出

输出必须符合 `skills/schemas/S1.output.json`，包括每日站点、站间路段、规则检查、可选站、未决项和证据 ID。工具完成不等于路线可行；所有金额、时刻和开放状态保留各自事实状态。

## 缺项与失败

只追问一个会改变路线骨架的关键问题。部分真实查询失败时保留已核实结果并标 `needs_verification`，不得用直线距离或固定日程代替真实路段。

## 证据与测试映射

| 测试 ID | 目标 | 状态 |
| --- | --- | --- |
| 15-01 | 注册职责、必需性和绑定状态可见 | NOT_RUN |
| S1-M20-positive-1/2/3 | 三种自然表达完成规划、执行、回读和消费 | NOT_RUN |
| S1-M20-boundary | 硬约束冲突、模糊入口和路段失败不伪成功 | NOT_RUN |

发现证据为当前 manifest、正文 hash 与两个 Schema；选择、执行、消费和人工验收均尚无证据。
