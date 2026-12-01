# R13-02 变更记录

|位置|变更及动机|
|---|---|
|backend/agent/reply_composer.py|新增运行级 Composer，统一接收模型草稿、会话条件、观察、未完成目标与工作流候选包。将酒店、地图、铁路、复合任务和候选卡的交付策略从服务层迁入 query_delivery。|
|backend/agent_service.py|正式消息成功、澄清、部分和异常出口接入 compose；保留工具注册、作用域、预算、取消、正式写入与存储职责。|
|backend/agent/context.py|为独立问候、简短聊天提供无业务工具路由。行程陈述沿用已有识别器并交给主 Agent。|
|backend/agent/protocol.py|引导当前模型轮次交付建议与事实，引入可选的资料序号，对正文中的内部标识和状态增加验证。继续拒绝不存在的证据 ID。|
|backend/agent/runtime.py|在解码、事实校验与交付之间传递已核对的模型草稿；合并已给出的同一价格缺口。每个房型各自保留可核对的每晚价与总价口径。|
|frontend/chat/chat.js|保持服务器正文和换行，在候选正文上添加列表语义；更新可选状态时不替换正文。保留历史附注，过滤重复和机器码。|
|tests/travel_agent/repair/test_r13_reply_composer.py|正式鉴权消息和独立数据库夹具，覆盖聊天、解释、查询、比较、规划、澄清、候选选择、部分失败、错误证据和显示字段。|
|tests/travel_agent/repair/test_r13_reply_browser.py|使用实际聊天页 HTML 和 JS 的无头 Chromium 测试，对照即时终态、历史和过期候选的 DOM 正文。|

此提交范围为 R13-02。本地核验后等待独立审计。
