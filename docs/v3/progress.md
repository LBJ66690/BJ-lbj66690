# V3 开发进度

## V3-00 独立目录和基线

基准 HEAD 为 `7595df8409723cfe7f1ce194d84d4ad9c2a2c428`。在 `C:/Users/谭友俊/Desktop/ict/BJ-lbj66690-v3` 使用 `v3`。初始化内容为 `docs/v3/`，此阶段无业务函数改动。

进入 V3 前，用 `git ls-remote origin refs/heads/v2 refs/heads/v3` 核对远端，用 `git diff --no-ext-diff HEAD -- backend/agent/runtime.py tests/travel_agent/test_v2_memory_chat.py` 的字节流计算已归档补丁的 SHA-256，并用 `Get-FileHash -Algorithm SHA256` 验证本地运行时与真实浏览器报告一致。核对退出码均为 0。详见 [基线](BASELINE.md)。

离线产品测试 NOT_RUN，真实浏览器四组 NOT_RUN。ModelArts、真实供应商与正式行程写入增量均为 0。首个提交只包含 V3 文档与空模型账本。V3-01 将在独立目录应用补丁并复验。

## V3-01 终稿、记忆和知识检索修复

阶段起点为 `02a0b7e99b2b38a786f0c5b7f28d9f91d13be843`。工作目录为同一独立 V3 checkout。本阶段移植 V2 已核对的两文件补丁，随后修复以下行为。

- `backend/agent/runtime.py` 的 `run_agent` 以同一组有效 Schema 打包、发送并校验。离线复现中的终稿从工具选项为 `none` 但仍传 2 个 Schema，改为工具字段为空并保留用户原话和本地回执。无用 Schema 的预算为 0。
- `backend/agent/context_manager.py` 的打包从实际候选计算提示词、工具、证据、当前消息和历史分项。传输预算继续以实际物理出站的 `max_tokens` 计量。ModelArts 正常请求维持已有 5,696 上限，仅在截断修复使用一次有界的低推理模式，显式关闭思考仍沿用关闭设置。截断工具不执行。 [华为云 MaaS 标准 API V2](https://support.huaweicloud.com/model-call-maas/model-call-019.html)
- `memory_patch.py` 的模型 Schema、`protocol.py` 的终稿说明和确定性校验使用字段专属类型。地点集合继续保存为原有字符串格式，保留来源、版本、锁定和事务校验。失败值可确认到字段级，详见 [脱敏证据](evidence/memory-invalid-value.md)。
- `knowledge.py` 的 `KnowledgeBase.search` 保留工具传入的显式查询范围，以被查询事实判断时效。真实 V2 原句离线复现从跳过改为本地 1 项命中。检索状态与证据状态经 `ObservationStore` 单独送给模型。终稿会修复无证据的官方缺席断言或把历史资料当现况的说法。普通 LEG 补查拒绝未执行的本地检索，真实查过但无命中仍按原权限流程核验。

离线联合验证 95 PASS，退出码 0，耗时 25.599 秒。现有 Python 3.13 环境从 V3 根目录运行，`PYTHONPATH=tests/travel_agent/repair;tests/travel_agent`。仅复用原本机两项 stdio 工具的入口路径配置，离线用例的模型、天气与路线回执由测试夹具提供。

```text
python -X utf8 -B -m unittest -q test_v3_final_delivery test_v2_answer_delivery test_v2_final_delivery test_v2_memory_chat test_v2_context_window test_r02_transport test_v2_stream_transport test_v2_memory_patch test_v2_memory_protocol test_v2_leg_gate test_v2_leg_cases test_r14_weather_knowledge test_v2_memory_service
```

独立审查复查 16 PASS，退出码 0，清除了混合查询和 LEG 准入问题。旧 `test_r02_loop.LoopTests.test_t02_07_final_repair_reuses_observation` 在分支基线同样失败，断言要求显式字符串 `none`，实际请求省略无工具终稿的 `tool_choice`。未执行全量历史回归。ModelArts、真实供应商及正式行程写入增量均为 0。P0 真实验收 NOT_RUN。
