---
id: S5
name: 天气与受影响行程改排
version: 1.0.0
entrypoint: null
status: pending
binding_status: unbound
due_module: M19
allowed_capabilities: [catalog.resolve, weather.forecast, evidence.verify, trip.patch_preview]
output_kinds: [weather, patch_preview]
---

# S5 天气与受影响行程改排

## 用途与触发

查询指定地点和日期的天气；用户明确要求时，进一步定位受影响站点并生成替代或局改提案。直接问天气不强制生成整程攻略。

## 不适用

用户只陈述安排时不自动查天气。降雨不等于景区关闭，超出预报窗口不生成预测，未经确认不修改正式行程。

## 输入

输入必须符合 `skills/schemas/S5.input.json`。`place_id` 与 `place_query` 至少一项，目标日期和时区明确；改排另需行程引用与范围。县级预报只说明其覆盖地域。

## 执行契约

先复用已消歧地点，再读取真实预报并核对目标日、逐时字段、单位和采集时间。涉及运营变化时另查公告；需要改排时保留未涉及站点和锁定项，只生成待确认提案及前后影响。

当前状态为 `pending/unbound`，没有生产入口。可复用 `travel_transport_live.py`、`travel_patch.py`、`travel_patch_indoor.py`；受影响站定位、模型读回和确认流程待 M19/M21 协同完成。

## 输出

输出必须符合 `skills/schemas/S5.output.json`，包括天气日、单位、采集时间、影响、可选局改提案、证据与未决项。没有行程时 `impacts` 和 `patch_preview` 可为空或空值，不影响单问天气。

## 缺项与失败

只缺地点或日期时问一项；缺行程不阻塞天气直查。上游失败、日期不覆盖或单位缺失时返回待核实，不使用演示预报或固定天气。

## 证据与测试映射

| 测试 ID | 目标 | 状态 |
| --- | --- | --- |
| 15-01 | 天气直查与改排职责分离登记 | NOT_RUN |
| S5-M19-positive-1/2/3 | 三种自然表达查询、读回并形成正确交付 | NOT_RUN |
| S5-M19-boundary | 超窗口、缺地点、无行程和零业务写 | NOT_RUN |

当前未产生本 Skill 的真实调用、模型消费或验收证据。
