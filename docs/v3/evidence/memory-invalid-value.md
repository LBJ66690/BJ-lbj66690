# V2 `invalid_memory_value` 本机证据

| 真实用例 | 轮次 | 记忆字段 | 校验结果 |
| --- | --- | --- | --- |
| P0-03 | 2 | `must_visit` | `invalid_memory_value` |
| P1-02 | 2 | `must_visit` | `invalid_memory_value` |
| P1-02 | 4 | `excluded_places` | `invalid_memory_value` |

证据来自本机 `artifacts/v2-playwright/<case>/run.json` 的 `row.result_json.trace.memory_patch`，并与各用例 `trace.zip` 的浏览器接口回执交叉核对。三条拒绝记录均来自终稿通道。回执保留校验码和字段。被拒绝的提案值、类型、对应的原话片段、`source_message_id` 和 `semantic_status` 均未保留，确切提案形态未恢复。

V2 代码先校验提案绑定本轮用户消息、引文为本轮连续原话，再检查 `set` 是否带值、`retract` 是否无值及字段值是否有效。两字段的存储表示均为非空字符串，最多 120 字符。通用模型工具 Schema 当时允许字符串、整数或数组。失败可由值形态或操作和值的组合引起，现存记录无法区分三次实际触发路径。

离线合成回归中，两个字段的单元素数组提案均触发同一错误码，字符串提案均可保存。回归另验证混合补丁中任何一项无效时整批无写入。V3 的工具 Schema 与终稿指令均要求两个地点字段使用字符串，多地点以顿号连接。字段校验拒绝时回传预期约束，不回传被拒绝的值或用户原话。
