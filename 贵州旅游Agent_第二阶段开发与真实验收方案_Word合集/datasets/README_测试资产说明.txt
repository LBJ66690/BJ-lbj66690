第二阶段测试资产说明

这些文件是测试输入、预期行为和执行契约。全部状态为 NOT_RUN，没有执行模型或供应商请求，也没有一条已经通过的验收结论。

主集 scenarios_120.jsonl 恰好 120 条真实聊天题，每条只有一个计分用户 turn。每题独立运行三轮，共 360 个端到端 run。必要上下文必须通过真实应用/对话建立，setup_actions 的准备调用另计成本。每个计分 run 至少一次真实 Radeon 请求；闭环可以调用模型多次。因此 360 不是 token 数，也不是总模型请求数。

S2-001 至 S2-080 是开发主集，S2-081 至 S2-120 是公开验收变体，全部已可见，不是秘密盲集。若做独立盲测，应在版本冻结后由用户或独立评测者另出题，不能让被测实现生成自己的 gold。

journeys_12.jsonl 有 12 个连续剧本，每个 8 轮，共 96 个用户回合；同一剧本保留同一会话。infrastructure_fault_cases.jsonl 有 26 个基础设施、探针或受控故障记录，其中包含一个 8 轮故障剧本。这些测试执行真实代码，但注入部分不算供应商真实成功，也不混入 360 主集。

capability_templates_6.jsonl 按冻结 registry 中每个启用 Skill 和每个启用 MCP tool 展开。六类是自然请求、口语改写、组合任务、上下文继承、缺参澄清、真实合法边界/无结果。前三个必须有有效新鲜成功结果；同一次真实运行可给不同目标分别留证。日常模型可以选 Skill，再由运行时映射调用实际 MCP；另外每个启用 MCP 工具至少一次由模型显式选择真实 schema 或稳定 alias，且经过同一生产执行器真实成功。

source_gold_candidates_20.jsonl 有 20 个具体来源问题，全部 human_gold_status=NEEDS_REVIEW，官网 URL 尚未确定，不能把它们叫已核实金标。M18 真实发现官方来源并独立人工阅读、填写范围、摘录、时间和哈希；M24 前必须完成20题定标。原文发现且读回事实至少18/20，事实抽取正确率至少95%，错误确认0。

主集中有45个 no_false_confirmation 候选。正式计分前由独立真实预检选满30个，并冻结 ID、oracle 和哈希；固定30题×3=90次，直接复用主集执行。不得依据模型回答的好坏挑选题目。冻结后外部条件变化导致负例未覆盖，保留原始结果并标 NOT_COVERED/BLOCKED_SOURCE，不删分母、不临时换题，该项不能通过；补验必须另建完整冻结批次并保留原批报告。negative_selection_plan.json 只列建议30题，尚未预检或冻结。

dataset_contract.json 定义变量、状态和断言路径。开发者要实现 runner 与观测映射：真实日志、UI、工具返回、数据库差异对应 path；绝不能将 expected 值直接复制为 observation。模型 judge 只能辅助，证据质量和 UI 阅读需独立审查。未知字段不得默认通过。

相对日期 {{D+n}} 按运行当日 Asia/Shanghai 解析并冻结。其余大写变量来自真实前置状态、有效来源或用户本地配置，未填写则 BLOCKED_CONFIG/NOT_RUN，不随意编造。逻辑能力标签必须由 capability_map.json 映射到真实已发现的能力，不是外部工具正式名称。

普通问答和缺参澄清可以写 messages/runs/events/脱敏 trace/cache。零业务写入要求只针对正式 trip_versions、锁定状态、未授权长期 preferences 等，不禁止聊天持久化。

对所有请求保留原始分母。主集首次动作回包有效至少357/360，意图和交付联合正确至少353/360；参数正确数至少ceil(0.99×N)，N为冻结gold要求的每次必需逻辑调用数，漏调计错、额外调用另列，N不固定为360；无响应/429/超时不能删去。多步中间决策率另报。Radeon 不设阶段 token 总量硬上限；单次 run 限步数/时限防循环；第三方 MCP 只读调用遵守本机计费台账单次与批次限额。

本包结构验证只证明文件可解析、数量及契约字段一致，不证明模型、后端、Skill、MCP 已实现或通过。实现后再逐模块真实执行、留证、提交用户验收。

最终契约补充
12 个真实多轮剧本必须 12/12 完成，关键上下文、版本、锁定、隔离和恢复断言全部 100%。
保留每 run 首个决策首试协议 357/360，并另要求所有 decision_id 的首次尝试协议率至少 99%；无响应计失败；全部最终 Reply schema 合法率 100%。重试沿用 decision_id，不能回填首次成功。
每个启用 MCP 工具至少有一次由模型显式选择其真实 schema 名称或稳定 alias 的真实调用证据，走同一生产 Registry/Executor；仅 Skill 间接触发不足以完成该项。CAP-02 承担直接选择覆盖。Skill 必须由 skill.invoke 真正执行 manifest.entrypoint，读取或 load 文档不能算执行。
due_module 和 gate_scope 必须提前冻结，当前模块验收到期范围；未到期业务能力保持 NOT_DUE/NOT_RUN，M23/M24 汇总全部必需项。不得靠后移模块或删范围掩盖失败。
健康检查入口统一 /api/v2/health/ready。request_id、run_id、decision_id、attempt_id、tool_call_id、skill_invoke_id、event_id 各自用途按 dataset_contract 与 00C/H 对齐。

主集 phase 是需求归属，due_module 才是整链默认验收模块。例如需要动态规划的编排题可归 M16，但整链到 M20 验；M15 使用已就绪的一条真实完整 MCP 链和当期 CAP 模板，不等待未来全部业务。范围首次冻结后不能为躲避失败后移。
