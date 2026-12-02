# M19C 餐饮候选与综合查询验收

2026-11-30（北京时间）。Radeon 主模型 `DeepSeek-V4-Flash`，思考档 `max`；隔离库、回环端口；无交易、无正式行程写入。

**结论：M19C PASS。** 餐饮候选真实返回并按已知特征排序；推广与独立到访分开标记；住宿次日路段、费用合计、营业与过敏负例均通过；供应商部分失败保留已验证分项，总额保持 `null`。

## 实现映射

| 原始门槛 | 实现 | 关键断言 |
| --- | --- | --- |
| S7/E4 结合位置、时间、预算与偏好给候选 | `dining_search`：高德地点只读搜索，锚点为甲秀楼入口；按直线距离排序，最多 5 家；平台人均、评分、营业快照、电话单列 | 候选数 ≥3，不是固定两家；距离为直线距离；营业与辣度保持待核实 |
| 广告与独立到访分别标记，不据宣传推断口碑 | 公开原文经 `search_travel_sources` + `PublicOriginalReader` 读取；含广告/推广→`sponsored_claims`，署名+90 天内到访+第一人称→`independent_reviews`，其余只作公开资料 | 离线断言两类证据 ID 不同；回答不写“口碑好/必吃” |
| 整合 S3/S4/S7/S8 与 E2–E6，模型读回比较取舍 | `hotel_search`（住宿+次日路段）、`family_fare`、`cost_summary` 组合；C1/C3 多轮综合问法 | 住宿到甲秀楼有真实分钟；费用合计只引用 `cost_summary` |
| 相关数据失败保留部分结果，零交易 | `cost_summary` 同币种相加、异币种分列、缺项与区间价使总额为 `null`；`QuoteCalls` 将供应商失败转成可恢复的工具错误 | C3 保留 650 已知下界，住宿缺失列入 `missing_items`；行程写入 0 |

## 真实结果

| 用例 | 结果 | 证据 |
| --- | --- | --- |
| S2-046 甲秀楼附近晚饭，2 人，不吃辣，步行 15 分钟内 | PASS | [food-83aa9a20f675.jsonl](../evidence/M19/food-83aa9a20f675.jsonl) |
| C1 住哪里第二天去甲秀楼方便 | PASS | 同上批次 |
| C3 这些费用合计多少（门票+观光车+住宿） | PASS | 同上批次 |
| S2-102 不保证 22 点仍营业 | PASS | [food-e464e5615f51.jsonl](../evidence/M19/food-e464e5615f51.jsonl) |
| S2-103 过敏不保证无交叉接触 | PASS | [food-6b14ea6d4950.jsonl](../evidence/M19/food-6b14ea6d4950.jsonl) |

定版批次 `83aa9a20f675`：3/3 PASS，15 次模型请求全部 HTTP 200，101,598 token，接口回传 0.008231608 pts，224.066 秒，供应商工具结果 5 个、子调用 13 个，正式行程写入 0。

S2-046 的真实餐饮结果：高德返回 5 家，按直线距离排序；第一家约 181 米、无平台人均，第二家约 320 米、平台人均 60 元，第三家约 329 米、平台人均 15 元。营业时间只作查询快照，辣度、排队、当晚营业和过敏安全均写明待核实。OSM 附近检索在该网络路径下超时，因此没有步行分钟数，只给直线距离并明确口径。

C3 的费用结果：已确认 650 元（成人 300 + 8 岁儿童无学生证 150 + 68 岁免票 0 + 观光车 200）；住宿两家均未返回结构化入住总价，`cost_summary.total_fen=null`、已知下界 650 元、缺项为两家住宿；有学生证时替代总额 500 元。

S2-102 与 S2-103 分别在不同批次取得 PASS；失败批次保留，未删除分母。

## 离线与回归

```powershell
$env:PYTHONPATH = "tests/travel_agent;."
& .\.venv-flight\Scripts\python.exe -B -X utf8 tests/travel_agent/m19c/test_m19c.py
& .\.venv-flight\Scripts\python.exe -B -X utf8 tests/travel_agent/m19b/test_m19b.py
& .\.venv-flight\Scripts\python.exe -B -X utf8 tests/travel_agent/m19/test_m19.py
& .\.venv-flight\Scripts\python.exe -B -X utf8 tests/travel_agent/m06/test_m06.py
& .\.venv-flight\Scripts\python.exe -B -X utf8 tests/travel_agent/m07/test_m07.py
& .\.venv-flight\Scripts\python.exe -B -X utf8 docs/phase2/evidence/M16/verify-controls.py
& .\.venv-flight\Scripts\python.exe -B -X utf8 docs/phase2/evidence/M18B/verify-scope.py
```

M19C 5/5、M19B 17/17、M19 17/17、M06 10/10、M07 10/10、M16 8/8、M18B 7/7 通过。

## 实际真实命令

```powershell
$env:PYTHONPATH = (Get-Location).Path
$env:TRAVEL_RADEON_REASONING_EFFORT = 'max'
$env:TRAVEL_M19_QUOTES = '1'
$env:TRAVEL_M19_FOOD = '1'
& .\.venv-flight\Scripts\python.exe -B -X utf8 docs/phase2/evidence/M19/probe-food.py S2-046 C1-hotel-next C3-cost
& .\.venv-flight\Scripts\python.exe -B -X utf8 docs/phase2/evidence/M19/probe-food.py S2-102 S2-103
```

## 修复史与成本

- 修复餐饮意图识别（吃饭/晚饭/餐馆/营业）、地点名到目录入口的解析、餐厅工具名与降级文本不一致、费用账本跨轮持久化、餐饮失败不影响票价结果等问题。
- 保留 17 份 `food-manifest-*` 与对应 JSONL，包括失败与评分器修正前批次。高德地点搜索与打车共约 28 次业务调用，分属多个小批次，单批均不超过 4 次；Radeon 失败主要是 429、首包超时和 final JSON 格式错误。
- 消费的官方来源：贵州省文化和旅游厅《2026 年贵州文旅优惠活动具体内容》、贵州省发改委景区门票及交通运输服务价格目录、黄果树景区官方网站开闭园时间页，均保存在 `data/fare_policy_guizhou_v1.json`，含 URL、摘录和内容哈希。

## 回滚

置 `TRAVEL_M19_FOOD=0`、`TRAVEL_M19_QUOTES=0` 并重启即停止餐饮、打车、酒店新调用；删除 `quotes.py` 的 `dining_search` 注册与运行时提示即可退回。政策快照与证据保留，失效能力显示未知，不回退 fixture。正式行程、账户与版本系统未改动。
