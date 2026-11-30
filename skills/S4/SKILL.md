---
id: S4
name: 行程预算
version: 1.0.0
entrypoint: null
status: pending
binding_status: unbound
due_module: M19
allowed_capabilities: [fare.calculate, fare.normalize, evidence.read]
output_kinds: [budget]
---

# S4 行程预算

## 用途与触发

按人、房晚、整车或整团口径核算行程费用，回答“两人一共多少”“这个预算够不够”“还有哪些费用没查到”。

## 不适用

不凭空报价，不把未知当免费，不替代 E6 核验儿童优惠，不在多币种之间猜汇率，也不执行任何购买。

## 输入

输入必须符合 `skills/schemas/S4.input.json`。费用行必须带计价单位、数量、必选状态和依据；价格区间用分表示，未知上下限为 `null`。人数、房间数、晚数及预算范围应来自可信上下文。

## 执行契约

由确定性计算组件完成乘法和合计，逐行保留来源及单位。已知下限可求和；任一必选费用上限未知时，总上限为 `null`。只读计算本身不需要联网，但报价事实必须能追溯到对应真实结果。

当前没有完整生产 `handler`，状态为 `pending/unbound`。`travel_fares.py` 可复用；真实报价汇聚、多币种校验、成人儿童混合费用和模型消费待 M19 接线。

## 输出

输出必须符合 `skills/schemas/S4.output.json`，包括逐行小计、已知下限、可选上限、预算判断和缺价项。`budget_status=unknown` 时不得给出“在预算内”的确定结论。

## 缺项与失败

缺数量或计价单位时只问当前最关键的一项；单纯缺价不阻塞其他行的计算。输入单位不一致、币种未确认或证据过期时保留缺口，不擅自换算。

## 证据与测试映射

| 测试 ID | 目标 | 状态 |
| --- | --- | --- |
| 15-01 | 确定性计算复用与报价缺口登记 | NOT_RUN |
| S4-M19-positive-1/2/3 | 人均、房晚、整车等三种自然表达预算 | NOT_RUN |
| S4-M19-boundary | 未知上限、多币种和混合单位不误差 | NOT_RUN |

登记不代表已执行真实预算场景；选择、执行、消费与验收状态均为 NOT_RUN。
