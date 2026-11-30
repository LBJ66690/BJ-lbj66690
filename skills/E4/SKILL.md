---
id: E4
name: 餐馆与广告辨别
version: 1.0.0
entrypoint: null
status: pending
binding_status: unbound
due_module: M19
allowed_capabilities: [map.nearby, search.travel_sources, source.fetch, evidence.verify, candidate.context]
output_kinds: [restaurant_recommendation]
---

# E4 餐馆与广告辨别

## 用途与触发

围绕位置、预算、口味和到店时间比较餐馆，识别推广说法与独立到店体验，给出首选、备选及理由。

## 不适用

不只凭地图候选或推广内容断言口味，不把旧评价当近期体验，不编造排队、营业、招牌菜或作者到访日期。

## 输入

输入必须符合 `skills/schemas/E4.input.json`。必须有已消歧锚点和到店时间；预算、偏好和候选 ID 可选。候选必须来自当前可信上下文，独立资料需能回查作者、实际到访日、时段和推广标记。

## 执行契约

先用 S7/S8 能力发现就近候选，再检索并读取独立到店材料。分别记录可核事实、独立评价、推广声明和不确定性；同源转载只算一个出处，较旧体验保留原日期并降低当前结论强度。

当前状态为 `pending/unbound`，没有生产 `handler`。`travel_candidates_live.py` 与证据组件可复用；独立评论质量、广告识别和真实模型消费仍待 M19 验收。

## 输出

输出必须符合 `skills/schemas/E4.output.json`，包括首选、备选、到店时间、核实事实、独立评价、推广声明、不确定性和证据。证据不足时首选可为 `null`，但仍保留候选与待查说明。

## 缺项与失败

缺位置时先问锚点；口味和预算不是强制追问项。原文不可读或只有推广材料时明确证据不足，不把“未查到差评”当成口味好。

## 证据与测试映射

| 测试 ID | 目标 | 状态 |
| --- | --- | --- |
| 15-01 | 候选、独立评价、广告与证据职责登记 | NOT_RUN |
| E4-M19-positive-1/2/3 | 三种自然表达完成找店、核验和推荐消费 | NOT_RUN |
| E4-M19-boundary | 只有推广、旧评价、无独立材料和营业未知 | NOT_RUN |

当前未发生本 Skill 的真实独立资料核验或最终推荐交付。
