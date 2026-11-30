---
id: S7
name: 周末吃喝玩乐
version: 1.0.0
entrypoint: null
status: pending
binding_status: unbound
due_module: M19
allowed_capabilities: [catalog.resolve, map.nearby, search.travel_sources, source.fetch, evidence.verify]
output_kinds: [weekend_candidates]
---

# S7 周末吃喝玩乐

## 用途与触发

按锚点、日期、类别和半径发现餐饮、饮品、游玩地点与活动候选，适用于“这周末附近有什么吃喝玩乐”“给半天找几个选择”。

## 不适用

地图收录和快照标签不等于当前营业；没有独立材料不断言口味、排队或广告属性。餐馆深度辨别交给 E4，指定日开放与演出核查交给 E5。

## 输入

输入必须符合 `skills/schemas/S7.input.json`。需要已消歧锚点和实际日期范围，类别可为餐饮、饮品、游玩或活动；候选 ID 和坐标保留来源，相对日期由服务端解析。

## 执行契约

先发现候选并记录采集时间，再按用户关心的事项检索公告或独立原文。已驳回 URL 可在后续检索中排除。结果区分位置候选、营业事实、活动事实和待核实项，不把候选数量当业务成功。

当前状态为 `pending/unbound`，无生产 `handler`。`travel_candidates.py`、`travel_candidates_live.py`、`travel_candidate_context.py` 可复用；完整活动入口、当前营业核验和原文研究待接。

## 输出

输出必须符合 `skills/schemas/S7.output.json`，包括分组候选、活动、采集时间、证据和未决项。每个地点保留来源、距离与适用性；未确认事项不得升级成确定推荐。

## 缺项与失败

缺锚点时只先问位置；不得擅自把“周末”固定为某个日期。发现成功但核验失败时保留候选并标待查，上游失败不返回旧候选冒充新鲜结果。

## 证据与测试映射

| 测试 ID | 目标 | 状态 |
| --- | --- | --- |
| 15-01 | 周边候选、活动和核验缺口登记 | NOT_RUN |
| S7-M19-positive-1/2/3 | 三种自然表达发现、核查并消费候选 | NOT_RUN |
| S7-M19-boundary | 相对日期、无候选、营业未知与活动未确认 | NOT_RUN |

当前未登记任何真实业务执行或人工验收结论。
