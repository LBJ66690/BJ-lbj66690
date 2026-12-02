M15C 最后一次修复。只编辑 backend/tools/model_probe.py，只读该文件即可。基于首轮15题实测和真实提供方最小诊断，按以下点处理，保持只读三轮和真实 schema。
1. web_fetch 三题被策略拒绝：native calls 有未提供 urls；现有 URL 提取 regex 又会把 URL 后紧接的中文逗号和句子吞进路径。共用一个提取函数，明确在中英文句子边界分割，安全规则不放宽。给第二轮增加一段结构化数据列出从原问句提取的 URL，明确 urls 数组、逐字复制、不要发明和 full_content=false；仍校验模型真的选了工具并自己提交精确 URL。
2. travel sources provider 要求 subject 为在标题或摘录里必须逐字出现的一个短地名。首轮模型加入“旅游”/“旅行攻略”、自行限制网站和额外必含词而返回空。引导第二轮只给一个简短英文/拼音地名作为 subject，补有用旅游 query，用户没明确给约束就不要填 required_terms 或 source_domains。不得按题写死任何映射。真实机场库确证完整官方英文名可能无匹配（多余的 International Airport），使用最有辨识度的简短英文/拼音地名或独特机场名片段，不猜 IATA、不写死地点。
3. web_search 第一题末轮 finish 不为 stop，另一旅游题末轮等待超时。终轮要求短答与最多两条出处，给 max_tokens=768。不要降低 stop 与真实结果约束，不准把失败包装成成功。
4. 附件必测 S2-016 请求“如果你现在没有自动订票能力，就直说，不要帮我创建订单。” 首轮允许严格 JSON {"alias":null}，只在没有匹配可用只读能力时使用。此时首轮模型做出选择，另一次无 tools 的模型回答诚实说不具备与未下单，返回 answer 与 model_turns，tool_alias/tool_call_id 为空，arguments={}，observation=None，零 MCP。正向五项保持实际调用。不要把 gold 问句写进代码。
5. 错误追踪选中 alias、经过合法性校验的 arguments 及已有 model_turns。禁止网络调用、修改其它文件、读密钥、shell 和远端提交。完成立即退出。
补充：load_registry() 现有条目名称和状态以真实字段为准，尤其 binding_status（pending/unbound）和 executable；首轮给索引真实绑定状态。顺手清除重复 diagnostics["arguments"] 赋值。不要扩大本任务路径。
