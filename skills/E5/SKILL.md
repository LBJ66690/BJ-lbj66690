---
id: E5
name: 开放演出与末班车
version: 1.0.0
entrypoint: null
status: pending
binding_status: unbound
due_module: M18
allowed_capabilities: [search.travel_sources, source.fetch, evidence.verify, knowledge.retrieve]
output_kinds: [schedule_fact_check]
---

# E5 开放演出与末班车

## 用途与触发

核查指定地点和日期的开放、演出，或指定线路、方向和时段的末班车，服务于专程前往、夜间安排和赶车决策。

## 不适用

不把发布日期当活动日，不把常规时刻当节假日例外，不用驾车估时替代班车时刻，也不因未查到就断言关闭、取消或停运。

## 输入

输入必须符合 `skills/schemas/E5.input.json`。对象、核查类型和实际目标日期必填；末班车还需线路方向与时段。已有公告 URL 可作为待读资料，不能预先赋予官方确认状态。

## 执行契约

按对象、日期、方向、站点和有效时段检索并读取原公告或运营方时刻。区分发布时间、生效期、活动日和采集时间；现场反馈与公告冲突时并列保留。没有已验证的专用末班车工具，必须通过真实来源履行业务职责。

当前状态为 `pending/unbound`，无生产入口。可复用 `travel_search_mcp.py`、`travel_evidence.py`、`travel_recheck_facts.py`；真实公告、方向、节假日例外和完整交付待 M18 完成。

## 输出

输出必须符合 `skills/schemas/E5.output.json`，包括说法、目标日、事实状态、常规时段、证据、核查时间、备选和未决项。`confirmed` 只用于当前对象与时段均被真实原文支持的情况。

## 缺项与失败

开放查询只问地点或日期中的关键缺项；末班车方向缺失时必须先问方向。无匹配返回 `unconfirmed`，上游失败返回 `unavailable`，均不伪装确定事实。

## 证据与测试映射

| 测试 ID | 目标 | 状态 |
| --- | --- | --- |
| 15-01 | 开放、演出、末班车与来源边界登记 | NOT_RUN |
| E5-M18-positive-1/2/3 | 三种自然表达完成真实原公告核验和消费 | NOT_RUN |
| E5-M18-boundary | 发布日期误用、方向缺失、过期场次和无匹配 | NOT_RUN |

当前没有任何专用末班车工具已绑定或真实正向结果记录。
