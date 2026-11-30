---
id: E6
name: 景区费用明细
version: 1.0.0
entrypoint: null
status: pending
binding_status: unbound
due_module: M19
allowed_capabilities: [search.travel_sources, source.fetch, evidence.verify, fare.calculate]
output_kinds: [scenic_fare_breakdown]
---

# E6 景区费用明细

## 用途与触发

核查指定日期景区票种、儿童条件、必选费用和观光车，计算成人、儿童及混合团体的费用明细。

## 不适用

不假定存在实时门票、库存或成交价工具，不在缺少儿童年龄或身高等必要条件时擅自判断优惠，不把可选项目静默并入必选项。

## 输入

输入必须符合 `skills/schemas/E6.input.json`。景区、到访日期、成人及儿童信息明确；儿童年龄和身高只有影响实际条款时才需要补充。观光车是否选择单独表达，不能默认免费或必选。

## 执行契约

先检索并读取官方费用条款，提取票种、适用期、资格条件、计价单位和可选性，再交给确定性计算。条款涉及身高或年龄但信息不足时只问该条件；任一必选项目缺价时总价保持 `null`，已算小计仍保留。

当前状态为 `pending/unbound`，无生产入口。可复用 `travel_fares.py`、`travel_search_mcp.py`、`travel_evidence.py`；实时门票供应商未注册，混合计价、资格条件和主聊天消费待 M19 完成。

## 输出

输出必须符合 `skills/schemas/E6.output.json`，包括费用项、资格说明、已知下限、可选总价、单个待答问题、缺价项和证据。`total_fen=null` 表示无法确定，不表示免费。

## 缺项与失败

先明确景区和日期，再按条款追问儿童条件或观光车选择。官方原文不可读、条款过期或价格缺失时保留待核实，不使用手册快照作为当前报价。

## 证据与测试映射

| 测试 ID | 目标 | 状态 |
| --- | --- | --- |
| 15-01 | 官方票种、资格条件与计算职责登记 | NOT_RUN |
| E6-M19-positive-1/2/3 | 三种自然表达完成官方费用核验与计算消费 | NOT_RUN |
| E6-M19-boundary | 身高临界、可选观光车、必选项缺价和过期条款 | NOT_RUN |

当前未登记任何实时票价、库存或本 Skill 正向验收结果。
