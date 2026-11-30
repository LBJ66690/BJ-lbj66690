---
id: E3
name: 住宿比较
version: 1.0.0
entrypoint: null
status: pending
binding_status: unbound
due_module: M19
allowed_capabilities: [hotel.search, hotel.detail, route.leg, candidate.context, fare.normalize]
output_kinds: [hotel_comparison]
---

# E3 住宿比较

## 用途与触发

按地点、入住日期、人数和房晚搜索酒店，再读取真实房型、退改和次日路段进行比较，适用于住宿候选与“住哪里方便”的问题。

## 不适用

不自动预订，不使用搜索外的 hotelId，不在缺少 totalPrice 时编造入住总价，不把每晚参考价直接称为含税费总价。

## 输入

输入必须符合 `skills/schemas/E3.input.json`。地点、入住日期、晚数、人数和房间数明确；`hotel_id` 只能来自同次搜索候选，次日第一站需已消歧才能查询路段。

## 执行契约

严格按搜索、详情、可选路段的依赖顺序执行。核对入住与退房日期、人数、房间数、币种、每晚价、入住总价和取消政策；`totalPrice` 缺失时保持未知，任何推算必须另标估算且不能承诺包含税费。

当前状态为 `pending/unbound`，无组合生产入口。`travel_candidates_live.py`、`travel_candidate_context.py`、`travel_timeline_route.py` 可复用；真实模型组合选择、缺失总价处理与结果消费待 M19 验收。

## 输出

输出必须符合 `skills/schemas/E3.output.json`，包括酒店候选、房型与费用、退改、次日路段、缺价项、查询时间和证据。每晚参考价与入住总价分字段保存。

## 缺项与失败

缺地点或入住日期时只先问关键一项。详情失败不影响保留搜索候选，但不得据此宣称已完成住宿比较；无总价时明确待确认。

## 证据与测试映射

| 测试 ID | 目标 | 状态 |
| --- | --- | --- |
| 15-01 | 搜索、详情、总价与次日路段职责登记 | NOT_RUN |
| E3-M19-positive-1/2/3 | 三种自然表达完成组合查询、读回和比较 | NOT_RUN |
| E3-M19-boundary | 缺 totalPrice、错误 hotelId、详情失败和零预订 | NOT_RUN |

当前没有本组合 Skill 的真实端到端证据。
