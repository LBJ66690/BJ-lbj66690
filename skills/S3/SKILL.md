---
id: S3
name: 跨城交通比较
version: 1.0.0
entrypoint: null
status: pending
binding_status: unbound
due_module: M19
allowed_capabilities: [rail.station_resolve, rail.search, flights.search, route.leg, fare.normalize]
output_kinds: [transport_comparison]
---

# S3 跨城交通比较

## 用途与触发

用于指定日期的铁路、航班查询和门到门时间费用比较，包括“贵阳北到遵义有哪些车”“上海飞贵阳和高铁怎么选”。

## 不适用

不处理单纯市内步行，不自动订票，不承诺余票或价格可成交，也不把站到站结果冒充完整门到门方案。

## 输入

输入必须符合 `skills/schemas/S3.input.json`。发到地、日期、人数和比较方式需明确；站码、机场代码、酒店或入口 ID 只能来自可信上下文或本轮真实查询。

## 执行契约

铁路先解析站名再查车次，航班按真实工具 Schema 查询。统一当地时间、航段、人数、币种、席别和价格缺失状态；需要门到门比较时，再以已核实端点查询两端接驳。主用和备用航班同名但属于不同来源，不得合并为独立证据。

当前 `handler=null`，状态为 `pending/unbound`。`travel_transport_live.py`、`travel_transport.py`、`travel_transport_skills.py` 可复用；完整 connections、统一未知费用和主循环回读待 M19 完成。

## 输出

输出必须符合 `skills/schemas/S3.output.json`。每个候选分别记录站到站或门到门段、价格、库存状态、查询时间和证据；缺失价格为 `null`，合法空结果与查询失败分开表达。

## 缺项与失败

只先问最影响查询的一项。站点无法解析、上游不可用和零车次不得混为同一状态；任何失败都不能用历史班次或手册快照替代本轮结果。

## 证据与测试映射

| 测试 ID | 目标 | 状态 |
| --- | --- | --- |
| 15-01 | 铁路、航班及接驳职责完整登记 | NOT_RUN |
| S3-M19-positive-1/2/3 | 三种自然表达完成真实查询、比较和消费 | NOT_RUN |
| S3-M19-boundary | 站名歧义、空结果、缺价与门到门缺口 | NOT_RUN |

当前没有本 Skill 的真实执行或结果消费证据，旧适配器存在不等于本 Skill 已接通。
