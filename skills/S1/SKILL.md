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

用于核对路线顺序和硬约束，例如跨城换乘、已订车次、最晚到站时间。模型需要判断这些约束时可查阅本规程。

## 不适用

单一事实问答、不带约束的草案和正式行程写入不交给本 Skill。天气、开放、票价等事实必须来自对应真实结果；本 Skill 不自行编造。

## 输入

`skills/schemas/S1.input.json` 描述路线约束检查所需的专业资料。调用聊天工具时，用当轮 `propose_trip_draft.parameters` 填参。日期、起终点、同行人和锁定项取自已确认条件，同名地点按需消歧。

## 执行契约

读取规程只获得说明。游客需要行程卡且实际日期已知时，可直接调用 `propose_trip_draft`，用 day_plans 提交有接驳余量的每天建议时段和活动，或用旧 plans 提交同区域景点列表。日程保留已确认返程，出现时间或路线冲突时按工具返回的证据修正。日期未定时用相对日安排和可核实的路线说明。工具会检查路段和硬约束，尚未取得的天气、开放公告、票价可留待核实。

规划器保留固定安排，对未核实的路段标记 `unresolved`，对违反硬约束的安排返回 `conflict`。游客点击卡片上的确认保存按钮后才生成正式行程。

## 输出

`skills/schemas/S1.output.json` 描述路线检查结果，包括站点、路段、规则检查和未决项。聊天中根据工具回执解释可行性，保留金额、时刻和开放状态的证据边界。

## 缺项与失败

只追问一个会改变路线骨架的关键问题。部分真实查询失败时保留已核实结果并标 `needs_verification`，不得用直线距离或固定日程代替真实路段。

## 证据与测试映射

| 测试 ID | 目标 | 状态 |
| --- | --- | --- |
| 15-01 | 注册职责、必需性和绑定状态可见 | NOT_RUN |
| S1-M20-positive-1/2/3 | 三种自然表达完成规划、执行、回读和消费 | NOT_RUN |
| S1-M20-boundary | 硬约束冲突、模糊入口和路段失败不伪成功 | NOT_RUN |

注册、规程读取与聊天草案的实际验收记录见项目 DEV_PROGRESS.md。
