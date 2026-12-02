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

读取 S1 后获得的是路线安排规程，此时尚未创建行程。游客委托你排日时，交付物是聊天中的每日行程卡。`propose_trip_draft` 是生成这张卡的工具。使用游客已说明的旅行条件和工具目录里的景点 ID 提交每日安排。工具会核对硬约束和路段，把暂时查不到的事实留为待核实；生成草案无需先查齐天气、开放公告或票价。游客另外问到这些事实时，再按问题查证。

规划器保留固定安排，对未核实的路段标记 `unresolved`，对违反硬约束的安排返回 `conflict`。游客点击卡片上的确认保存按钮后才生成正式行程。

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
