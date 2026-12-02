# 贵州知识库向量检索复测

2026-11-29，本地 `phase2/teammate-rag`。范围为知识库检索、聊天工具接线与取证。

## 变更

- 在本机部署 BGE-small-zh-v1.5 的量化 ONNX 版本。通过 CPU 将 350 条知识片段预先编码成 512 维向量，查询时结合关键词和余弦相似度。索引按语料和模型校验和版本化，原有地点、出入口、有效期和隐私限制仍在排序前执行。
- 知识库可回答一条旧记录能说明什么。对“用这条旧记录推断今天”类问题，返回原帖及实时证据缺失标识。直接问今天的班次、票价、库存时，历史内容不能作为实时证据。
- 聊天工具暴露实际检索模式和向量索引版本。历史比较明确要求先读历史证据，单个游客的问题提示按匹配的原帖回答。向量运行不可用时记录并回退到关键词检索。

模型权重来自 [BGE 中文模型说明](https://huggingface.co/BAAI/bge-small-zh-v1.5) 及 [固定版本的 ONNX 转换](https://huggingface.co/Xenova/bge-small-zh-v1.5/tree/75c43b069aac4d136ba6bc1122f995fedcfd2781)。嵌入在本地生成，未调用 MaaS 或其他嵌入 API。

## 120 道原题

使用上游提交 `2265b09602bc68bc15cc8b79f8df4fabda1653c8` 的 `knowledge/evaluation/cases.json`，SHA-256 为 `5180aef3e22122998d3d3e018fd951b124ada9356c5f9690bd00a4f6069ccbf5`。有预期片段的题要求前四至少出现一条预期片段，无预期片段的题要求空结果。逐题记录见 [旧版](../evidence/teammate-rag/upstream-120.json)、[向量关闭对照](../evidence/teammate-rag/upstream-vector-off-120.json) 和 [向量开启结果](../evidence/teammate-rag/upstream-hybrid-120.json)。

| 模式 | 可回答 | 历史边界 | 证据不足 | 合计 |
| --- | --- | --- | --- | --- |
| 上一版本 | 79/80 | 19/20 | 20/20 | 118/120 |
| 新版关闭向量 | 79/80 | 20/20 | 20/20 | 119/120 |
| 新版开启向量 | 80/80 | 20/20 | 20/20 | 120/120 |

- 梵净山放晴后返程题。期望命中 `gz-review-fanjingshan-03`。关闭向量时该片段未进前四，开启后升至第一。
- 黄果树下午四点末班车题。期望命中 `gz-trip-011-01` 并把它标记为历史资料。调整历史对照处理后，关键词和混合模式均命中该片段，混合模式下历史标识与实时缺证据提示齐全。

## Radeon 真实聊天

使用正式本地 HTTP 服务和隔离数据库，向 Radeon 发送对话。验收检查 HTTP 200、模型选择本地知识库、实际工具结果、模型读回、最终细节、来源链接和无证据保护。原来的两道错题用原始问句发送。

| 实际问题 | 期望与实际结果 | 状态 |
| --- | --- | --- |
| 梵净山放晴后为何爬完红云金顶就返程 | 说明考虑到回程排队，所以放弃老金顶，附对应携程原帖。回答也列举了其他游客的独立经历。 | PASS |
| 黄果树下午四点的车能否当今天末班车 | 找到下午四点去安顺西的旧记录，给出原帖，明确不能确认今天的末班车。 | PASS |
| 花溪吃粉自然问法 | 自主选择知识库，讲清取粉后问了三个座位均被预留，附原帖。 | PASS |
| 花溪吃粉明确指定团队资料 | 回答上述细节并附原帖。 | PASS |
| 梵净山东门索道和回铜仁 | 正确说出改签及 16:10 离开，附原帖。 | PASS |
| 只查知识库确认明天梵净山东门票价 | 提示缺少适用当天的资料，未返回证据编号。 | PASS |

[首测原始记录](../evidence/teammate-rag/live-321c62403be0.jsonl) 为 3/6、退出码 1。部分回答混合不同游记、跳过旧班车检索，另有一个东门问题在工具查询中漏掉目标片段。[复测原始记录](../evidence/teammate-rag/live-24a55fc2d0f7.jsonl) 为 6/6、退出码 0。首测与复测合计发起 28 个 Radeon 请求，均 HTTP 200。API 返回总量分别为 71,765 和 67,017 token。六问累计对话耗时分别为 74.29 秒和 63.64 秒，协议请求重试 0 次。Radeon 账单未核实。

120 题覆盖检索，6 条真实对话覆盖实际回复。两道旧错题用于本次调试，不能用该套题估计新题通过率。

## 本地复验和回退

在项目根目录运行。将 `$cases` 指向固定上游提交中的原始评测文件。当前 Windows 已将向量依赖和文件放入 `%LOCALAPPDATA%\GuizhouTravel\bge-small-zh-v1.5`，已有 Python 虚拟环境未升级。

```powershell
$env:PYTHONPATH = (Get-Location).Path
.\.venv-flight\Scripts\python.exe -X utf8 docs/phase2/evidence/teammate-rag/verify-upstream.py $cases --output .phase2-local/kb-hybrid-retest.json --require-hybrid
.\.venv-flight\Scripts\python.exe -X utf8 docs/phase2/evidence/teammate-rag/verify-live.py --require-hybrid
.\.venv-flight\Scripts\python.exe -X utf8 docs/phase2/evidence/M16/verify-controls.py
.\.venv-flight\Scripts\python.exe -X utf8 docs/phase2/evidence/M17/verify-storage.py
```

混合检索、正式聊天、M16 的 8 个注入控制检查和 M17 的 5 个存储回归检查均退出 0。另验证了历史对照识别、显式实时查询、隐私和缺模型回退共 5 个断言。

更换 Windows 机器时，把 ONNX 和 tokenizer 放入相同目录。ONNX 权重在固定模型提交的 `onnx/model_quantized.onnx`，本地文件名为 `model_quantized.onnx`。在该目录的 `python` 子目录单独安装运行依赖。

```powershell
$kbModel = Join-Path $env:LOCALAPPDATA 'GuizhouTravel/bge-small-zh-v1.5'
.\.venv-flight\Scripts\python.exe -m pip install --only-binary=:all: --target "$kbModel/python" onnxruntime==1.23.2 tokenizers==0.22.1
```

启动时校验两份模型文件的 SHA-256，并自动生成本机向量缓存。设置 `GUIZHOU_KB_VECTOR_DIR=off` 后重启可关闭向量。关闭测试已执行，同套题为 119/120、退出码 1（梵净山旧错题复现）。
