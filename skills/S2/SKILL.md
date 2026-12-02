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

游客委托安排一日或多日游、按预算排日、把给定景点分配到每天时，交付可讨论的每日行程卡。只问附近玩法或比较目的地时可直接给建议。

## 不适用

草案不是已核实行程，不处理正式版本保存，不替代 S1 的跨市、多站和真实路段校验，也不自动订票或订房。

## 输入

`skills/schemas/S2.input.json` 描述草案业务资料。调用时以本轮 `propose_trip_draft.parameters` 为准，填写已知日期、天数、人数和预算。金额用分，`plans` 的每个子数组是一天，里面填 `candidates` 中的景点 ID。

## 执行契约

读取本规程只获得说明。需要交付行程卡时，可直接调用 `propose_trip_draft`。候选目录足以确定地点时直接选用，存在歧义时再查目录或追问。天气、票价和开放情况可待核实。读回草案后向游客介绍每日安排和待核实项，游客可在卡上确认保存。若工具返回缺项，就询问那项条件。

## 输出

`skills/schemas/S2.output.json` 描述草案的业务内容，包括每日景点、预算、待办和来源。卡片由工具结果生成。聊天答复按当前会话协议介绍实际安排，金额未知时保留为待核实。

## 缺项与失败

信息不足时仍可返回有用途的部分草案，但只问一个决定日期或区域的问题。目录无法解析或约束互相冲突时保留冲突，不生成虚假可行结论。

## 证据与测试映射

| 测试 ID | 目标 | 状态 |
| --- | --- | --- |
| 15-01 | 草案职责、当前组件与缺口登记 | NOT_RUN |
| S2-M20-positive-1/2/3 | 口述与表单三种自然表达生成并消费草案 | NOT_RUN |
| S2-M20-boundary | 跨市、一天多站和未知预算不被误定稿 | NOT_RUN |

聊天草案的真实验收状态见项目 DEV_PROGRESS.md。
