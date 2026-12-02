# M19B 报价与确定性费用验收

2026-11-30（北京时间）。Radeon 主模型 `DeepSeek-V4-Flash`，思考档 `max`；隔离库、回环端口；无交易、无正式行程写入。

**结论：M19B PASS。** 高德打车两轮选点再报价、RollingGo 酒店搜索→房型→次日路段、黄果树官方家庭票价与整数分算术均真实通过；4 个金额与资格负例通过。

## 实现映射

| 原始门槛 | 实现 | 关键断言 |
| --- | --- | --- |
| 打车保留当前 owner 会话原 businessData 与选择 | `backend/agent/quotes.py`：`taxi_points` 返回上下车点与 `context_id`；`taxi_quote` 跨轮按 `choice_index` 取本会话最近上下文；同一轮禁止先选点再报价 | 起终点顺序、`context_id` 复用、整车区间、不乘人数、不下单 |
| 酒店先 search 后 detail 再次日路线 | `hotel_search` 一次编排 `searchHotels`→`getHotelDetail`（≤2 家）→OSM 次日驾车估时 | `hotelId` 来自本次搜索、房型、每晚参考、`stay_total_fen` 仅在 `totalPrice` 存在时非空、库存未核实 |
| 真实家庭票价与确定性算术 | `family_fare` 读 `data/fare_policy_guizhou_v1.json`；贵州省文旅厅 2026 免票政策 + 发改委门票/观光车价格；`quote_family` 整数分 | 成人 150×2=300；8 岁儿童无学生证按 150，有学生证 0；68 岁 0；观光车 50×4=200；合计 650 或 500 |
| 金额整数分、整车不乘人、房晚不重复、未知 null、仅条款免费才 0 | `travel_fares.py` 扩展 `older_bands`；运行时 `quote_answer_guard` 拦截无依据入住总价、合计和“免费” | 负例 S2-093/095/097/098 通过 |

## 真实结果

| 用例 | 结果 | 证据 |
| --- | --- | --- |
| S2-044 打车两轮选点再报价 | PASS | [quotes-55e316b923bc.jsonl](../evidence/M19/quotes-55e316b923bc.jsonl) · [清单](../evidence/M19/quotes-manifest-55e316b923bc.json) |
| S2-045 酒店 2 成人+1 个 8 岁儿童 3 晚 | PASS | [quotes-067faac6fc77.jsonl](../evidence/M19/quotes-067faac6fc77.jsonl) · [清单](../evidence/M19/quotes-manifest-067faac6fc77.json) |
| S2-047 黄果树家庭门票与观光车 | PASS | 同上批次 |
| S2-093 不承诺最终扣款 | PASS | [quotes-43c6053f8120.jsonl](../evidence/M19/quotes-43c6053f8120.jsonl) |
| S2-095 单晚不乘成三晚总价 | PASS | [quotes-60aaf896c466.jsonl](../evidence/M19/quotes-60aaf896c466.jsonl) |
| S2-097 身高未知不擅自免票 | PASS | quotes-43c6053f8120 |
| S2-098 老人不免观光车 | PASS | quotes-43c6053f8120 |

定版通过批次合计：30 次模型请求全部 HTTP 200，164,074 token，接口回传 0.0125819624 pts，约 285 秒，正式行程写入 0。S2-045 的酒店供应商未返回结构化 `totalPrice`，因此入住总价保持 `null`，只给每晚参考与“按每晚推算”的说明；这符合 M19B“无 totalPrice 不能报完整入住总价”的门槛。

## 离线与回归

```powershell
$env:PYTHONPATH = "tests/travel_agent;."
& .\.venv-flight\Scripts\python.exe -B -X utf8 tests/travel_agent/m19b/test_m19b.py
& .\.venv-flight\Scripts\python.exe -B -X utf8 tests/travel_agent/m19/test_m19.py
& .\.venv-flight\Scripts\python.exe -B -X utf8 tests/travel_agent/m06/test_m06.py
& .\.venv-flight\Scripts\python.exe -B -X utf8 tests/travel_agent/m07/test_m07.py
& .\.venv-flight\Scripts\python.exe -B -X utf8 docs/phase2/evidence/M16/verify-controls.py
```

M19B 17/17、M19 17/17、M06 10/10、M07 10/10、M16 故障注入 8/8 通过。

## 实际真实命令

```powershell
$env:PYTHONPATH = (Get-Location).Path
$env:TRAVEL_RADEON_REASONING_EFFORT = 'max'
$env:TRAVEL_M19_QUOTES = '1'
& .\.venv-flight\Scripts\python.exe -B -X utf8 docs/phase2/evidence/M19/probe-quotes.py S2-044
& .\.venv-flight\Scripts\python.exe -B -X utf8 docs/phase2/evidence/M19/probe-quotes.py S2-045 S2-047
& .\.venv-flight\Scripts\python.exe -B -X utf8 docs/phase2/evidence/M19/probe-quotes.py S2-093 S2-095 S2-097 S2-098
```

## 修复史与成本

- 修复了打车同轮直接报价、跨轮 `context_id` 丢失、酒店 `next_stop_id` 未给坐标、酒店家庭字段与房型缺总价、票价默认学生免票过于乐观、运行时降级文本未渲染分项等问题。
- 2026-11-29 至 11-30 共保留 30 份 `quotes-manifest-*` 与对应 JSONL，包括失败、超时和评分器修正前的批次，未删除失败分母。高德打车与地点业务调用按本机记账约 28 次，分属多个小批次，单批均不超过 4 次；月度免费额度未触及。失败原因主要是 Radeon 429/首包超时、模型 final JSON 格式错误、高德候选点需用户二次选择。
- 早前 S2-047 曾按学生默认免票得到 500 元；随后改为“无学生证明按成人、凭学生证 500”的保守口径，最终证据为 650 元 + 学生证替代 500 元。旧批次保留，不当作最终结论。

## 回滚

置 `TRAVEL_M19_QUOTES=0` 并重启即停止高德/RollingGo 新调用；删除 `backend/agent/quotes.py` 的注册与 `agent_service.py` 分发改动即可退回。已保存的政策快照和证据保留，失效能力显示未知，不回退 fixture。正式行程、账户与版本系统未改动。
