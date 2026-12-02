---
id: E2
name: 打车估价
version: 1.1.0
entrypoint: null
status: pending
binding_status: unbound
due_module: M19
allowed_capabilities: [taxi.points, taxi.quote]
output_kinds: [taxi_clarification, taxi_points, taxi_quote]
---

# E2 打车估价

用户询问网约车价格、车型比较或上下车点时，读取本规程。查询范围为选点与整车行前估价。

## 发起查询

1. 从本轮消息和已确认的对话条件提取 origin、destination，保留方向。支持贵州目录的规范 ID、正式名称和别名。缺哪一端就问哪一端。景区可作为目的地参考，具体上下车位置以高德返回的候选为准。
2. 用当前北京时间及对话日期解释“明天”“晚上八点”等表达。用户明确指定时间时传带时区的 departure_at；确实缺少具体时刻时询问用户。未指定出发时间则省略，由工具使用当前北京时间。车型偏好放入 vehicle_class（如经济、商务）。高德将快车归入经济、一口价归入特惠。用户未指定车型时省略该字段。
3. 调用 taxi.points 对应的模型工具 taxi_points。若 kind 为 taxi_clarification，根据 matches 的名称、城市向用户确认，再用确定的地点查询。

## 用户选择与续接

kind 为 taxi_points 表示还没有报价。按 options 的原顺序和原名列出当前可选地点，role 的 pickup 表示上车，dropoff 表示下车。请用户点选候选卡、回复序号或名称。返回的 context_id、选项 id 和 expires_at 属于本次会话。

用户确认后服务端调用 taxi.quote 对应的 taxi_quote，沿用已选地点、出发时间与车型。candidate.context 由服务端保管，模型无需拼装供应商私有参数。若高德继续返回候选，再让用户确认下一处。选点过期或用户更改行程条件后重新发起 taxi_points。

## 回答报价

kind 为 taxi_quote 时，结合前一轮需求，使用 from_label、to_label、departure_at、checked_at 和 source 说明行程与查询依据。逐项报告 options 中 vehicle_class 的 min_fen 至 max_fen，按 100 分兑 1 元转换，金额按整车计算。车型比较沿用同一次报价，只比较实际返回的车型。缺少距离、耗时或某车型价格时说明对应数据缺失。继续询价应结合已确认条件；修改地点则重新查询候选。
