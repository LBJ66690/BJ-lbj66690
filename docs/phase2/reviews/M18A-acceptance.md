# M18A 验收 · 实体目录与真实语料

2026-11-29。本地 Windows，基线 `e12b32d`。按 [M18A 需求对照](../tasks/M18A.md) 开发和独立验收。沿用现有单 Agent、Radeon、认证和会话服务。M18B 负责联网原文、跨段 Claim、有效期与完整组合。M18C 负责 T11 来源金标。当前批次未执行这两关。M18A 的 PASS 对应目录与原始语料断言。

## 交付范围

- `data/travel_catalog_m18.json` 以 `m18a.1` 扩展第一阶段目录。贵阳、安顺、黔东南、黔南、铜仁和毕节各 4 个独立景点，共 24 个。出入口、停车场和车站分别计数。旧实体 ID、已验证的 WGS84 点和原有权威链接保持兼容。没有定位依据的入口坐标保持空。梵净山东西门的县级归属取自[管理局资料](https://www.fanjingshan.cn/)。铜仁两站为不同实体，依据[铜仁市公开资料](https://www.tongren.gov.cn/2026/0302/345331.shtml)。小七孔两门依据[景区公告公开原文](https://www.gzstv.com/a/cbc69cc80ebb4790933401cd70189909)登记。
- `data/guizhou_corpus_documents.jsonl` 索引队友提交 `2265b09602bc68bc15cc8b79f8df4fabda1653c8` 的 115 份实际文本资料，逐份校验原字节 SHA-256，启动时按原文 ID 和段落 ID 对齐已上线的 350 个检索片段。记录原始文件路径、入库日期、来源 URL 和版本。原采集时间未知时保留空值。队友整理的游客资料用于历史经验，第三方网站当日是否可打开、政策是否适用仍需 M18B 单独核验。
- 新增本地只读工具 `resolve_guizhou_place`，实际运行时暴露结构化参数。地点与语料共用已有工具执行与回读链。同名未确认时由真实返回的候选生成一个追问。运行记录保留来源、实体类别、ID 和原始文档哈希。

目录 SHA-256 为 `8d938e10c833953ad03816230970313f42cca980ddb59fc9eadc7bf34d564c18`，原始文档索引 SHA-256 为 `e07a6f34396cbf50951520951c7e94824244c6ac763671b959888624d3253c37`，排序使用的快照沿用 `06e825c92b2a9a7471207e7d5143cea40c07a36b82de34686e7a9c8c3ad35822`。

## 验收与复查

最终正式聊天 **4/4 PASS**，退出码 0。见 [最终批次](../evidence/M18/live-b2b9986cd3ea.jsonl) 与 [首轮](../evidence/M18/live-eab65a3584bf.jsonl)。中间各轮的原始记录保存在同目录。最终批次有 10 个 Radeon 请求，HTTP 状态分布为 {200: 9, None: 1}，传输重试 1 次。供应商报告 41,582 token 和费用数值 0.00249384，币种和账单未核实。六个地区由一次目录核算覆盖。四次聊天累计耗时 115.0 秒，最长 79.7 秒。真实端到端输出与当前关卡功能断言分别记录。旧知识库聊天回归保存在 [3 条原问法](../evidence/teammate-rag/live-ccf9b22af6af.jsonl)。

| 实际问法 | 预期断言 |
| --- | --- |
| 查文昌阁，未给市州 | 返还贵阳、铜仁两个 ID，终态 needs_input，只问一句 |
| 铜仁站和铜仁南站是同一个火车站吗 | 两次真实目录调用分别命中不同的车站 ID，说明两站不同 |
| 梵净山东门和西门分别在哪个县 | 同一景区下两个独立入口，明确东门在江口县、西门在印江县 |
| 等来放晴后为何爬完红云金顶就返程 | 真实向量检索命中对应游记，携带原文本哈希和来源，以工具结果回答并附原帖 |

独立审计保留了首轮失误。模型首次收到了同名候选，最终答复协议不合法。另一次读取成功但把追问标作已完成。东西门首次在目录命中后做了无关的在线查询。已补入口区县字段和目录范围约束，同名结果保留真实候选作为歧义依据，最终统一为单个追问。有一轮正确写成“梵净山东门和西门”但被全称断言误判，后续断言仍要求两个入口 ID、归属和区县分别正确，并接受上下文中无歧义的简称。

从项目根目录实测。

```powershell
$env:PYTHONPATH = (Get-Location).Path
.\.venv-flight\Scripts\python.exe -X utf8 docs/phase2/evidence/M18/verify-catalog.py
.\.venv-flight\Scripts\python.exe -X utf8 docs/phase2/evidence/M18/verify-live.py
.\.venv-flight\Scripts\python.exe -X utf8 docs/phase2/evidence/teammate-rag/verify-upstream.py $cases --output .phase2-local/M18A-hybrid-regression.json --require-hybrid
.\.venv-flight\Scripts\python.exe -X utf8 docs/phase2/evidence/teammate-rag/verify-live.py --require-hybrid bus_original natural realtime
.\.venv-flight\Scripts\python.exe -X utf8 docs/phase2/evidence/M16/verify-controls.py
$env:PYTHONPATH += ';' + (Resolve-Path tests/travel_agent).Path
.\.venv-flight\Scripts\python.exe -X utf8 -m unittest discover -s tests/travel_agent/m05 -p 'test_*.py' -q
.\.venv-flight\Scripts\python.exe -X utf8 -m unittest discover -s tests/travel_agent/m06 -p 'test_*.py' -q
```

`$cases` 使用队友固定提交的原始 120 题。正式目录和语料断言退出 0。上游检索 120/120，旧知识库真实聊天回归 3/3，M16 注入检查 8/8，M05 本地回归 13/13，M06 本地回归 10/10。旧 M05 第一次因漏配测试目录未导入，通过补齐 PYTHONPATH 后退出 0。真实运行数据库隔离，trips 和 trip_versions 写入均为 0。首轮额外的公开搜索调用保留在 trace，第三方账单未核实。

最终回答存在额外推断。两站的 ID 与坐标准确，但答复把铜仁站概括成普速站，公开资料显示铜仁站也办理高铁车次，具体班次应以车票或铁路查询为准。游记确实记录了回程排队和放弃老金顶，回答提到的雷雨或体力因素来自其他游客或缺少该篇直接支撑。未把这些延伸描述计为已核实事实。游记问题也高于 45 秒的单次目标，保留 79.7 秒原始记录，未计算全量 P95。

可以用正常本地聊天入口输入表内问法，确认没有擅自替你选同名地点，并核对回答的原帖。回滚使用本关本地提交的 git revert，再重启服务。本次无需数据库迁移。
