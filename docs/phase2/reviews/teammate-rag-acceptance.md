# 同事分支知识库接入与验收

## 实际接入

本轮仅接知识库。上游是 [codex/guizhou-rag-integration 的固定提交 2265b09](https://github.com/LBJ66690/osint-multi-agent/tree/2265b09602bc68bc15cc8b79f8df4fabda1653c8)，基线是本机项目的 M17。没有合并上游的网页、周末研究、行程规划器或其他业务。

通过上游 `knowledge.corpus.load_corpus` 校验并从正式目录 `knowledge/corpora/guizhou-v1` 生成 `data/guizhou_kb_snapshot.json`。保留 115 篇、350 段和 60 个地点，包含原始文档、片段编号、来源、地点范围、证据性质和适用日期。未使用旧归档及模拟资料。原始快照 SHA-256 为 `06e825c92b2a9a7471207e7d5143cea40c07a36b82de34686e7a9c8c3ad35822`。参考上游检索的排序、地点过滤和有效期判断，在现有 Python 环境中提供本地关键词检索，不增加依赖、进程或网络服务。当前未配置 MaaS 向量密钥和原向量索引，BGE-M3 混合检索未运行。

正式聊天启动后加载已有知识快照。单个现有 DeepSeek Agent 可通过只读工具 `search_guizhou_knowledge` 查询，执行后以同一个 tool_call_id 回传命中片段和实际来源。查询结果 trace 标识版本、模式、实得片段和 URL。游客经验不用于确认当日票价、开放、库存、演出与其他实时事实。缺少适用资料时回传 no_evidence，不发证据编号。用户明确只查团队资料时，本轮不开放外部网页工具。

## 验收

| 场景 | 结果 |
| --- | --- |
| 只查花溪公园到十字街单人吃粉经验 | PASS。真实 Radeon 命中 gz-trip-050-02，复述取粉后问了三个座位且均被预留，给出原帖。 |
| 只查梵净山东门索道与返程 | PASS。真实 Radeon 调用本地工具并读回 gz-trip-026-01，正确给出改签及 16:10 离开和原帖。首轮末答协议未过，修复后复测通过。 |
| 仅用团队资料查明天票价 | PASS。库内返回零命中，模型没有报价格或引用游客片段作为当日证据。 |
| 不提「知识库」的花溪普通问法 | PASS。Radeon 自己选择团队资料工具，读回目标片段后给出实际原帖。 |
| 同事分支原有 120 条检索题 | 118/120 命中预期。可回答 79/80，边界 19/20，证据不足 20/20。未通过的是一条梵净山红云金顶目标片段未进前四，以及一条黄果树游客旧班次被实时过滤，没有返回旧片段。 |
| M16 运行时本地控制回归 | 8 项 PASS。 |

`live-ed3bf2cbff5e.jsonl` 和 `live-99fca6b727ed.jsonl` 保存最终 4 条真实对话，`live-96a348b0000a.jsonl` 保存首次失败。各工具观察、模型使用量和用时均在 trace 内，Radeon 账单未核实。知识库调用为本地，无 MaaS 调用。120 道评分只衡量检索，真实回答用上述对话独立验证。

复验时从项目根目录执行。第二条需要本机已有 Radeon 配置，第三条需要上游固定提交的原评测文件。

```powershell
$env:PYTHONPATH = (Get-Location).Path
$env:PYTHONUTF8 = '1'
& .\.venv-flight\Scripts\python.exe -B .\docs\phase2\evidence\M16\verify-controls.py
& .\.venv-flight\Scripts\python.exe -B .\docs\phase2\evidence\teammate-rag\verify-live.py
& .\.venv-flight\Scripts\python.exe -B .\docs\phase2\evidence\teammate-rag\verify-upstream.py <上游评测文件>
```

本轮没有迁移业务数据库，没有推送 GitHub。回退可切回本地 `phase2/m17`。本次结果不作为 M18 整体验收。
