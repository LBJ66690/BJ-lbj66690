# R13-01 架构审计

冻结源：LBJ66690/BJ-lbj66690，本地 codex/guizhou-travel-r12-review-20261201，提交 aafff4de2fa57ad1358ec804a191b615636a8308，树 dc9cc4fa0f2fb6d37b6a2dfc4f487192eb20cb89。目标分支 codex/guizhou-travel-r13-natural-conversation。前一份阶段摘要提交 2f945a8 仅增加文档。

核对了根目录 AGENTS.md、README.md、正式提示词及指定五个后端模块。冻结提交缺 DEV_PROGRESS.md；桌面工程存在同名文件，属于其他检出，不能据其推断冻结版本的验收进度。历史事实以本提交 docs/review/r12-logs 为准。

## 一条消息的完整生命周期

1. frontend/chat/chat.js:809 发出消息。backend/app.py:685 post_message 收到消息，706 调用 chat.launch；backend/agent_service.py:274 launch 调度 _run，340 execute 根据手动入口、待处理候选、草案和用户意图分流。重新生成由 app.py:785 使用原快照重新启动。
2. execute 可直接澄清、返回候选、确认陈述或处理天气表单；行程由 TripPlanner.draft → planning.plan_reply 或 revisions.run_revision → 内部 answer 返回。查询与纯文本问答进入 agent_service.py:534 query_tools，721 调用 runtime.run_agent。概念问答与行程陈述的分流见 context.py:34 text_only_intent 和 agent_service.py:495–510。
3. runtime.py:540 调用 context.py:49 context，将 prompts/agent_system_v2.txt、最终 JSON 协议、北京时间、结构化记忆、授权偏好和历史消息组合。历史最多 12 条、每条取末 4000 字符；候选引用失效时可清空历史。这里裁剪的是模型输入。
4. runtime.py:935–960 通过 runtime.turn 发模型请求并取 choices 中的 message。ModelArtsRuntime 继承 radeon_runtime.py:166 的 turn；modelarts_runtime.py:15 _body 配置 thinking，并在启用时为输出预算追加 4096。该数是预留额度。工具回合读取结构化观测；runtime.py:1251–1270 对进入摘要的航班、票价与车次数量设上限。
5. runtime.py:1379–1401 检查结束原因并调用 protocol.py:58 decode_final。解 JSON，核对字段、正文长度、引用、问句数量。缺问句时可追加澄清；正文超长会拒收，修复请求中才截断先前模型输出（runtime.py:1395）。成功路径可沿用 final.text；1579 可补检索来源，再由 protocol.reply 封装。
6. 模型后的两层交付决策分别在 runtime.py:1418–1614、agent_service.py:736–826。前者检查证据、报价、范围、天气和公告；后者按任务状态、候选、酒店、铁路、地图和复合缺口决定是否重组。详细条件及直接返回点见 R13_01_REPLY_PATHS.md。
7. agent_service.py:96 public_run_data 对公开数据脱敏，885 经 agent_storage.py:321 finish 落库并记录可见消息。frontend/chat/chat.js:750、765 接收终态；616–635 恢复历史。124 按空行分段并略空段，148 assistantNode 的普通分支展示正文；候选分支用结构化字段绘卡，会跳过普通正文。765 在正文为空时使用状态提示。没有发现普通正文在此再次由模型改写。

## 历史对照

A01 行程陈述可和服务层固定确认文本直接比对；A09 交通比较触发门到门检查；A13 酒店出现多次总价待核实。原件分别在 docs/review/r12-logs/expansion/batch-01/A01-1.json、batch-06/A09-1.json、batch-06/A13-1.json。均为历史验收场景日志，不能当作游客访谈。A09 缺完整模型原稿，无法判定当次检查是否误报。README 的历史统计为扩展批次 53 次 max，不宜推断简单闲聊必然发起模型请求。
