---
id: E2
name: 打车估价
version: 1.0.0
entrypoint: null
status: pending
binding_status: unbound
due_module: M19
allowed_capabilities: [taxi.points, taxi.quote, route.driving, candidate.context]
output_kinds: [taxi_choices, taxi_quote]
---

# E2 打车估价

## 用途与触发

查询明确上下车点之间的车型参考价；起点或终点存在候选时，先让用户选点，再沿同次服务端上下文继续报价。

## 不适用

不自动叫车或下单，不跨车型拼接价格区间，不把网约车车型报价与普通出租车估算混为一谈，不向模型或浏览器暴露供应方私有上下文。

## 输入

输入必须符合 `skills/schemas/E2.input.json`。上下车点与城市明确，可选车型和出发时间有实际依据。选点续问使用服务端签发的 `candidate_context_ref`，不得由模型填写或复原原始 businessData。

## 执行契约

先按真实返回处理选点、报价或异常分支。选点后使用候选原名、pointId 对应的服务端引用和同次私有上下文再次调用；报价按车型分组读取 minPrice/maxPrice，并同时保留端点、距离、时长、采集时间和来源。

当前状态为 `pending/unbound`，没有生产 `handler`。`travel_transport_live.py` 与 `travel_candidate_context.py` 可复用；模型驱动的多轮选点、私有上下文保管和结果回读待 M19 接线。

## 输出

输出必须符合 `skills/schemas/E2.output.json`。选点阶段返回 `pickup_choices`，报价阶段返回 `vehicle_quotes`；两者不会伪装成同一完成状态。价格单位为分，缺失价格保持 `null`。

## 缺项与失败

缺一端地点时只问该端；供应方返回候选时只问当前歧义点。异常或上下文过期时重新查询，不复活旧报价，不用手册价格填充。

## 证据与测试映射

| 测试 ID | 目标 | 状态 |
| --- | --- | --- |
| 15-01 | 选点、报价、私有上下文和只读边界登记 | NOT_RUN |
| E2-M19-positive-1/2/3 | 三种自然表达完成直查或选点后报价 | NOT_RUN |
| E2-M19-boundary | 上下文过期、异常分支、跨车型与零交易检查 | NOT_RUN |

当前无本 Skill 的连续会话执行、模型消费或验收证据。
