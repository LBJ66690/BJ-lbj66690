---
id: E7
name: 打开行程复查
version: 1.0.0
entrypoint: null
status: pending
binding_status: unbound
due_module: M21
allowed_capabilities: [trip.read, recheck.facts, weather.forecast, search.travel_sources, trip.patch_preview]
output_kinds: [trip_recheck]
---

# E7 打开行程复查

## 用途与触发

重新打开已保存行程时，按原站点和证据有效期定向复查天气、报价、开放和时刻，展示前后差异并等待用户决定是否替换。

## 不适用

不未经确认覆盖原安排，不无变化时制造差异，不在复查失败时声称已更新，不全量重复查询仍有效的证据。

## 输入

输入必须符合 `skills/schemas/E7.input.json`。必须提供服务端验证的行程引用与本次打开时间；站点范围和是否强制刷新按明确请求提供。原证据、核查时间和出行日期从服务端行程读取。

## 执行契约

先识别过期或待确认事实，再按原来源类型定向调用真实能力。逐项比较原值与最新值，保留原安排、证据时间和差异；有替换建议时生成待确认提案。失败只更新待查状态，有效且未变化的事实可复用并标来源。

当前状态为 `pending/unbound`，没有生产入口。`travel_recheck.py`、`travel_recheck_facts.py`、`travel_recheck_live.py`、`travel_state.py` 可复用；持久对话触发、真实工具整合和确认流程待 M21 完成。

## 输出

输出必须符合 `skills/schemas/E7.output.json`，包括核查时间、站点差异、原值与最新值、来源、替换建议、是否需要选择、未变化站点和未决项。输出本身不表示保存成功。

## 缺项与失败

多个行程只问打开哪一个；复查范围可由过期证据确定。单项失败不抹掉其他差异，原安排和锁定项在确认前保持不变。

## 证据与测试映射

| 测试 ID | 目标 | 状态 |
| --- | --- | --- |
| 15-01 | 定向复查、差异和确认边界登记 | NOT_RUN |
| E7-M21-positive-1/2/3 | 三种自然表达完成打开、复查、读回和确认提案 | NOT_RUN |
| E7-M21-boundary | 无变化、未接受替换、上游超时与原安排保持 | NOT_RUN |

当前没有新持久对话下的真实打开复查或确认消费证据。
