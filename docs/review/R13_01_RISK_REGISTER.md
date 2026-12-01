# R13-01 风险登记

路径以冻结仓库根为起点。下表为源码可达风险；实测依据单独注明。

|文件、函数和行号|实际调用及可见影响|后续修改建议|回归风险及验收点|
|---|---|---|---|
|backend/agent_service.py:498 execute|post_message → execute → 固定确认；A01 将“我下周去遵义”原句放进引号|让短陈述的回复承接语境，记录每轮调用成本|简单确认不得引发订票、追问或规划|
|backend/agent/runtime.py:1479 run_agent；backend/agent_service.py:778 query_tools|模型成文 → quote_answer_guard → 观测保底 → 酒店成功分支再渲染并追加 gap；A13 多次提示总价未知|按具体主张维护未知状态，合并同一缺口提示|每晚、房晚合计和实付分开；不能丢失退改约束、人数和证据|
|backend/agent/runtime.py:1446 run_agent|交通比较 → 检出无依据的门到门合计 → 重新列举观测；A09 最终缺选择理由|标记具体疑似合计，保留可验证的定性比较|不能把驾车估时扩成含安检候车的全程|
|backend/agent_service.py:396–419 execute|选点回复 → QuoteCalls.taxi_quote → 校验观测 → 直接组装报价；提示词对成功文本不起作用|让交付函数接收已绑定点位和报价，保留快捷流程|必须保留当前会话、候选有效期、整车单位及无叫车副作用|
|backend/agent_service.py:813–825 query_tools|复合目标 → 任一缺项或渲染结果 → 重组完整回复；即使目标完成也可能丢取舍|对照模型正文逐项目验证，保留已支持的判断|部分失败不能被说成全部完成；仍需覆盖每个目标|
|backend/agent/runtime.py:1514 run_agent；backend/agent_service.py:453 execute、794 query_tools|天气表单直接出文，天气查询和成功的铁路／地图分支按观测重新写正文|保留天气建议或交通解释，只校对日期、数值和方向|预报窗口、二等座、估时和方向均须回归|
|backend/agent_service.py:773 query_tools；backend/agent/runtime.py:1528 run_agent|机酒或交通组合缺项 → 拼接成功事实与失败原因；航班单项有证据且未触发检查时仍可走模型出口|先交付可用一项，明确另一项缺口|区分超时、未授权、空结果；不能暗示无航班|
|backend/agent_service.py:744 query_tools；frontend/chat/chat.js:148 assistantNode|复合查询先拼进其他结果 → candidate_choices 卡片跳过正文；用户可能只见候选|在卡片附近展示额外事实并核对新消息和历史回放|避免普通选点重复、过期候选可点或泄露内部标识|
|backend/agent/context.py:49 context；backend/agent/protocol.py:58 decode_final|历史裁剪／引用失效清历史，或模型 JSON 因长度问句校验失败 → 修复；用户可能失去前文或等待更久|分别观察输入缺失与输出修复，复用结构化事实|不可重新启用过期候选，不得放宽证据白名单|
|backend/agent/runtime.py:1541–1548 run_agent|公告经核验后记录模型正文哈希，再用 notice_delivery_text 交付；自然措辞可能完全被替换|绑定原文范围与证据后保留相容表述|不得把单入口公告扩大至全景区，不能把搜索摘要当原文|
|backend/agent/planning.py:1016 plan_reply；backend/agent/revisions.py:331 answer|execute → 草案或修改处理器 → 拼天气、返程条件或固定提案回复|使叙述与结构化草案同步审查|需要保留锁定项、提案状态和确认语义|
