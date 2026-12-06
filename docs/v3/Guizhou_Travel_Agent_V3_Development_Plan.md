# 贵州旅游规划 Agent V3：完整开发与验收执行计划

> **交付对象：Codex**
>
> **仓库：** `LBJ66690/BJ-lbj66690`\
> **开发分支：** `v3`\
> **本地工作目录：** 在现有 V2 工作目录旁新建独立目录 `BJ-lbj66690-v3`\
> **V2 基准远端 HEAD：** `7595df8409723cfe7f1ce194d84d4ad9c2a2c428`\
> **V2 真实体验报告：**
> `docs/v2/evidence/playwright-real-experience-20261205/README.md`\
> **本计划原则：** 修复 V2 真实测试暴露的问题 +
> 正式引入由主模型驱动的渐进式披露。不是重写项目，不增加第二个 Agent。

------------------------------------------------------------------------

# 0. 给 Codex 的最高优先级指令

本文件是 V3
唯一开发依据。除非用户明确同意，不得自行扩大范围、改变架构或增加新技术。

V3 的目标不是让代码行数更多，而是让用户真实使用时明显感觉到：

1.  普通聊天能够稳定回答，不会被无关工具 Schema 撑爆上下文。
2.  多轮对话能记住用户前面说过的内容，用户更正后能继续执行。
3.  复杂旅行规划能完成交付，不因推理
    Token、上下文打包或终稿校验而中途失败。
4.  主模型自主决定何时发现专业工具、读取 Skill、继续读取知识证据。
5.  后端负责权限、参数、证据、预算、版本和安全，不替主模型理解用户意图或规划行程。
6.  用户看到的回答自然、完整，不是知识库原文、工具回执或内部状态的直接转发。

## 0.1 不允许做的事

-   不重写整个项目。
-   不新建多 Agent 运行架构；产品运行时仍然是一个主 Agent。
-   不引入 Redis。
-   不擅自更换模型供应商、模型 ID、知识库语料或向量模型。
-   不删掉 V1，不覆盖 V2。
-   不用关键词分类器决定用户意图或替模型选择专业工具。
-   不用测试题编号、固定用户句子、特定景点名称编写特殊分支。
-   不为了 PASS 放宽权限、证据、行程锁定、确认、幂等或预算安全规则。
-   不把离线 Mock、注入回执或录制响应写成真实模型通过。
-   不通过扩大上下文窗口或无限增加输出 Token 掩盖打包问题。
-   不自动重跑全部历史回归测试。
-   不在未核对 V2 本地补丁的情况下直接从远端 V2 HEAD 创建 V3
    并声称复现了已测试代码。

------------------------------------------------------------------------

# 1. V2 真实测试结论：V3 必须修复什么

V3 以 V2 最新真实 Playwright 报告作为问题依据。该报告记录：

-   9 组测试、34 轮真实浏览器对话。
-   69 次 ModelArts HTTP 请求，HTTP 均返回 200；HTTP 200
    不代表回答成功。
-   外部供应商请求为 0，正式行程写入为 0。
-   提供方报告输入 Token 879,166、输出 Token 141,315。
-   报告说明测试使用了基准提交之后的本地修复；因此必须核对测试时本地源码指纹与
    GitHub 远端代码，不能只看分支 HEAD。
-   报告按旧账本保守合计约 170 次请求，旧账本原授权上限 109
    次，实付金额未知。V3 必须建立独立账本，先核对 V2 历史差异。

报告地址：
`https://github.com/LBJ66690/BJ-lbj66690/blob/v2/docs/v2/evidence/playwright-real-experience-20261205/README.md`

## 1.1 已确认的问题

  -----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------
  编号                    V2 真实表现                                                          V3 必须达到的结果
  ----------------------- -------------------------------------------------------------------- --------------------------------------------------------------------------------------
  P0-01                   "你好"能回答；但"现在请查本地知识库"被 freshness                     查询动作的时间词不能被误当成事实时效要求；本地检索必须真实执行并正确报告状态
                          规则误判为实时查询，工具两次 `not_queried`，页面却说知识库没有资料

  P0-02                   梵净山东门更正为西门后，记忆版本 2 和 `fanjing-west` 目录 ID         工具执行后终稿必须重新以"无工具
                          已正确；第三轮终稿仍 `context_limit`，没有完成重排                   Schema"方式打包；保留用户原话、当前有效记忆和证据；真实交付重排

  P0-03                   最终能正确复述青岩古镇上午、花溪公园最后一天；第二轮结构化记忆写入   记忆字段 Schema
                          `invalid_memory_value`                                               与值类型一致；可选记忆写入失败不能吞掉正常回答；必要依赖的记忆未写入时不能假装已保存

  P0-04                   五天亲子规划前五轮约束能保存；第六轮两次请求均                       正确分配 ModelArts reasoning/answer 输出额度；一次有界修复能利用已有信息；不无限重试
                          `finish_reason=length`，各消耗 5,696 输出 Token，没交付草案

  P1-01                   首轮草案 `no_progress`                                               只改用户指定部分；不得擅自更改交通方式；模型未完成时明确说明
                          未交付；后续删除第二站成功，但原步行段被改成打车/公交

  P1-02                   最终只改第一天、保留黄果树和 16:00 高铁；但此前有 `context_limit`    锁定保护继续有效，且上下文和记忆链路稳定
                          和记忆写入失败

  P1-03                   首轮超限只返回资料索引；第二轮把"没找到"扩大为"官方没有口味说明"     区分"当前证据未找到"与"官方不存在"；自然组织知识库资料

  P1-04                   本地资料真实读回；联网与网页原文读取未授权，结果 BLOCKED             不得伪造联网验证；本地先查、缺项再联网，未授权时清楚阻塞

  P1-05                   天气工具真实请求未授权，概率与阈值没有验                             不得用模拟天气冒充实时天气；有授权后再验证
  -----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------

## 1.2 V3 不把所有问题归因于渐进式披露

渐进式披露直接改善： - 初始工具 Schema 过多。 - 终稿仍携带无关工具
Schema。 - 专业 Skill 正文不应常驻。 - 过多证据正文同时进入上下文。

渐进式披露不能单独解决： - `invalid_memory_value`。 - ModelArts
`finish_reason=length`。 - 知识库 freshness 误判。 -
最终答案的无依据断言。 - 工具调用成功但前端/终稿没有正确交付。

这些必须分别修复，不能把所有失败都归咎于工具数量。

------------------------------------------------------------------------

# 2. V3-00：建立完全独立的本地目录和 GitHub 分支

这是强制第一阶段。未完成 V3-00，不得修改代码。

## 2.1 目标目录

假设当前本地 V2 工作目录为：

`<workspace>/BJ-lbj66690`

新建独立工作目录：

`<workspace>/BJ-lbj66690-v3`

V3 目录必须包含 V2 当前完整项目代码、前端、后端、测试、配置、知识库 Demo
语料和文档。V3 开发只能在新目录内进行。

不要在 V2 目录内建立 `v3/` 子目录，否则容易被原 Git
仓库当成普通子目录提交。V3 应当是 V2 工作目录的同级独立 Git
worktree/clone。

## 2.2 推荐方式：Git worktree

先检查：

``` bash
git status --short
git branch --show-current
git rev-parse HEAD
git remote -v
git fetch origin
git ls-remote origin refs/heads/v2 refs/heads/v3
```

确认远端 `origin/v2` 最新 SHA。计划编写时观察到的 V2 SHA 是：

`7595df8409723cfe7f1ce194d84d4ad9c2a2c428`

若远端 V2 已有更新，必须先审查新增提交，并将最新 V2 HEAD 作为 V3
基线，不得强行使用旧 SHA。

确认没有同名远端 V3 分支后：

``` bash
git worktree add ../BJ-lbj66690-v3 -b v3 origin/v2
```

若远端已存在 `v3`，不要覆盖；先检查它是否属于本次 V3，再决定
`git worktree add ../BJ-lbj66690-v3 v3`。

如果 Git worktree 在当前环境不可用，使用独立 clone：

``` bash
git clone --branch v2 --single-branch <repository-url> ../BJ-lbj66690-v3
cd ../BJ-lbj66690-v3
git switch -c v3
```

不要复制 `.git` 文件夹，不要在 V2 目录中嵌套另一个仓库。

## 2.3 本地补丁核对

V2 Playwright 报告注明测试运行时包含基准提交之后的本地修复。必须：

1.  查找本地 V2 工作目录未提交的 `runtime.py`、`test_v2_memory_chat.py`
    修改。
2.  核对 `docs/v2/evidence/short-message-context/README.md` 和
    `logs.zip` 中的补丁指纹。
3.  对照 V2 远端 `7595df8`，确认本地测试版本究竟多了什么。
4.  逐项 Review 本地补丁。
5.  只有确实修复了问题、且没有引入其他行为变化的补丁，才 cherry-pick
    或人工移植到 V3。
6.  在 `docs/v3/BASELINE.md` 记录远端基线 SHA、本地测试源码
    SHA、被移植的补丁 SHA/指纹及原因。

不得把整个未审查工作区直接复制覆盖 V3。

## 2.4 建立并推送远端 v3 分支

先完成 V3 工作目录核验，再推送分支：

``` bash
cd ../BJ-lbj66690-v3
git branch --show-current
git rev-parse HEAD
git push -u origin v3
```

以后所有 V3 开发提交只推送 `v3`。禁止推送 `v2`，禁止修改 V1。

每次任务开始和结束都记录：

-   本地目录绝对路径。
-   当前分支。
-   HEAD SHA。
-   `git status --short`。
-   `git diff --stat`。

如果发现 Codex 当前工作目录仍在 V2，立即停止，不得继续修改。

## 2.5 V3 初始文档目录

在 V3 仓库中新建：

``` text
docs/v3/
  README.md
  BASELINE.md
  ARCHITECTURE.md
  IMPLEMENTATION_PLAN.md
  ACCEPTANCE.md
  TEST_BUDGET.md
  progress.md
  decisions/
  evidence/
```

所有 V3 计划、决策、测试报告放在 `docs/v3/`。V2
文档和证据原样保留，不覆盖、不改写历史结论。

**V3-00 验收成功标准：** - 本地出现独立 `BJ-lbj66690-v3` 目录。 -
目录内完整检出 V2 代码。 - `git branch --show-current` 返回 `v3`。 -
GitHub 远端出现 `v3` 分支。 - V2 工作目录没有被修改。 - `BASELINE.md`
能明确说明 V2 远端与真实 Playwright 测试源码的差异。 - 在 V3
建立首个仅含文档的基线提交并推送成功。

------------------------------------------------------------------------

# 3. V3 总体架构：主模型驱动的渐进式披露

## 3.1 核心定义

渐进式披露不是后端意图分类器，也不是另一个 Agent。

它的含义是：

1.  主模型一开始只看到少量基础能力和专业能力目录。
2.  主模型根据用户实际任务，自己决定需要哪项专业能力。
3.  主模型调用 `discover_capabilities`。
4.  后端验证 capability ID 是否在本轮允许目录中。
5.  后端在下一次模型请求中，只把已发现工具的完整 Schema 加入 `tools`。
6.  主模型自主决定是否调用工具、如何填写参数、是否需要继续发现其他能力。
7.  工具结果以摘要和证据 ID 返回；主模型需要时再读取详细页。
8.  终稿阶段移除所有不再需要的工具
    Schema，只保留必要上下文和已核实证据。

后端不决定"用户说了某个关键词，所以必须加载某个工具"。后端只负责
capability allowlist、Schema 校验、权限、预算和安全。

## 3.2 四层披露结构

### L0：基础常驻层

初始请求只提供：

**基础业务工具（建议默认常驻）：** - `search_guizhou_knowledge` -
`resolve_guizhou_place` - `weather_forecast` - `discover_capabilities`

说明： -
本地知识库是产品核心，保留常驻，确保知识库优先策略不增加一次发现往返。 -
地点解析用于消除入口/站点同名歧义，属于低成本基础能力。 -
天气是高频旅游查询；保留常驻，避免每次天气查询先发现工具。 -
`discover_capabilities` 是专业能力目录入口。

**控制工具按状态常驻，而不是全部无条件常驻：** - `read_skill`：有可用
Skill 目录时提供精简 Schema。 -
`register_goals`：自由聊天任务状态需要时提供；简单问答不强制登记。 -
`apply_memory_patch`：仅存在可更新会话记忆的运行时提供。 -
`read_observation`：只有存在未读取分页时才提供。 -
`read_conversation_history`：只有历史窗口确实省略较早轮次且需要回查时才临时提供。 -
草案/局部修改工具：只有对应工作台或已明确规划上下文提供。

### L1：专业能力目录层

主模型能看到一个精简目录，每项包含：

-   `capability_id`
-   一句话说明
-   适用任务的简短描述
-   是否需要用户确认
-   是否属于只读能力
-   需要的关键输入（只列字段名，不带完整 JSON Schema）

不得把完整工具参数 Schema 放入目录。

专业目录至少覆盖现有 `TOOL_BINDINGS` 中已经存在的能力：

  Capability ID       原工具                    说明
  ------------------- ------------------------- --------------
  `map.route`         `route`                   路线查询
  `map.nearby`        `find_nearby_pois`        附近地点
  `rail.tickets`      `get-tickets`             铁路查询
  `flight.search`     `search_flights`          航班查询
  `flight.airports`   `resolve_airports`        机场解析
  `hotel.search`      `hotel_search`            酒店报价
  `fare.family`       `family_fare`             家庭费用
  `taxi.points`       `taxi_points`             上车点选择
  `dining.search`     `dining_search`           餐饮查询
  `fare.summary`      `cost_summary`            费用汇总
  `notice.verify`     `verify_travel_notice`    公告核验
  `web.search`        `web_search`              网络搜索
  `web.fetch`         `web_fetch`               读取网页原文
  `travel.search`     `search_travel_sources`   旅游资料搜索

`knowledge.search`、`place.resolve`、`weather.forecast` 在 L0
常驻时不需要重复发现。

如 capability 未在当前项目注册或当前用户无权限，不得展示为可用。

### L2：完整工具定义和专业资料层

当主模型主动发现 capability 后，下一轮模型请求才提供对应工具完整
Schema。

Skill 详细规程、知识库原文、历史原文、MCP 长结果也在这一层按需读取。

### L3：执行、证据与终稿层

-   后端执行主模型选定的工具。
-   保留真实调用 ID、参数摘要、权限、回执和证据来源。
-   需要更多内容时通过 `read_observation` 分页。
-   最终答案由主模型综合生成。
-   最终生成请求不携带已无用的业务工具 Schema。
-   终稿仍必须保留用户原话、当前有效条件、锁定项、必要历史和有效证据。

## 3.3 交互流程示意

``` mermaid
flowchart TD
    A[用户消息] --> B[主模型：L0基础能力]
    B --> C{能否直接回答？}
    C -->|能| D[直接自然回答]
    C -->|需要专业能力| E[主模型调用 discover_capabilities]
    E --> F[后端校验 allowlist 和权限]
    F --> G[下一轮只暴露所发现工具的完整 Schema]
    G --> H[主模型自主选择工具和参数]
    H --> I[后端执行并生成 observation]
    I --> J{证据是否足够？}
    J -->|需要更多| K[read_observation / 读取 Skill / 历史]
    K --> B
    J -->|足够| L[终稿请求：移除无用工具 Schema]
    L --> M[主模型自然回答]
```

注意：这只是逻辑图。不是每次都要走完所有层。简单问候只走
L0；天气查询可以直接使用常驻天气工具；复杂规划才需要发现多个专业能力。

------------------------------------------------------------------------

# 4. MCP 渐进式披露：函数级修改规格

涉及文件： - `backend/tools/capabilities.py` -
`backend/agent/runtime.py` - 相关工具注册/权限代码 -
`backend/agent_service.py` 仅在需要传入用户权限范围时修改

## 4.1 `CapabilityDirectory.__init__(tools)`

当前作用：把已注册工具按 `(service_id, original_name)` 映射到 capability
ID，并校验 Schema。

V3 修改： 1. 保留现有 `TOOL_BINDINGS` 作为唯一 capability allowlist。 2.
初始化时构建完整的服务端目录，但不要因此把所有工具设为模型可见。 3.
为每项增加精简元数据：`capability_id`、`alias`、`short_description`、`read_only`、`requires_confirmation`、`required_fields`。
4. 不将完整 Schema 序列化到目录描述中。 5. 只收录通过 `valid_tool()`
的工具。 6. 同一个 capability 多个 alias
的处理必须确定性，不能随机覆盖。 7. capability 不存在、Schema
不合法或权限不允许时不得加入目录。

成功标准： - 服务端能知道所有当前已注册工具。 - 模型初始只收到 L0
工具和精简目录。 - 未授权工具不会通过 discover 被暴露。

## 4.2 新增 `CapabilityDirectory.catalog(allowed_ids=None)`

用途：返回给主模型的精简目录，不返回完整 Schema。

返回结构建议：

``` json
{
  "capabilities": [
    {
      "id": "map.route",
      "description": "查询两个已确认地点之间的路线",
      "read_only": true,
      "requires_confirmation": false,
      "required_fields": ["origin", "destination"]
    }
  ]
}
```

要求： - 只返回当前用户、本轮、当前服务实际可用的 capability。 -
目录长度要有上限，描述短小。 - 不把不存在的工具描述成可用。 -
不把模型未发现的工具完整 Schema 暴露在目录文本中。

成功标准： - 主模型知道有哪些专业能力。 - 模型只通过 capability ID
发现专业工具。 - 初始 prompt 不包含专业工具参数定义。

## 4.3 `CapabilityDirectory.discover(requested=None)`

当前作用：校验请求的 capability ID 并返回 alias。

V3 修改： 1. 继续拒绝不在 allowlist 的 capability。 2. 校验重复
ID、空数组、非法类型和超量请求。 3.
已经发现的能力重复请求时返回稳定结果，不重复计数、不重复追加 Schema。 4.
一次发现最多 5 项；单个 run 最多 2 次 discovery
调用；总动态暴露工具数不得超过本轮预算和权限允许的上限。 5. 不返回完整
Schema JSON；只返回已授权 capability 到 alias
的映射及简短成功状态。下一轮 `native_specs()` 根据 `visible` 生成完整
Schema。 6. 发现工具不等于执行工具，也不等于授权正式提交。

成功标准： - 合法 capability 被加入当前 run 的 `visible`。 -
下一次模型请求中出现其完整 Schema。 - 同一次请求中不出现未发现的专业
Schema。 - 未授权 ID 返回可理解错误，不执行任何工具。

限制数量的原因是防止模型一次性发现全部能力。若真实任务需要超过上限，必须先用已有能力完成当前阶段，再按需要继续发现；不能直接放开全部工具。

## 4.4 `DISCOVERY_SPEC`

修改描述，明确告诉模型： - 先看精简目录。 -
只发现当前任务真正需要的能力。 - 可一次发现多个彼此相关的能力。 -
发现只加载工具定义，不执行工具。 -
简单聊天、单纯知识库查询不需要发现专业工具。 -
如果工具不在目录中，不能猜 alias 或伪造工具。

Schema： - `capability_ids` 数组。 - `minItems=1`。 - `maxItems=5`。 -
`uniqueItems=true`。 - 每项必须是目录中实际存在的 ID。

不要在 Schema 里放 14 个 capability 的详细说明；目录单独提供。

## 4.5 `run_agent(...)` 的初始可见性

文件：`backend/agent/runtime.py`

当前关键代码： - `tools = build_catalog(catalog)` -
`capability_directory = CapabilityDirectory(tools.values())` -
`visible = set(tools)` - `native_specs()` -
`if original == DISCOVER: visible.update(data.values())`

问题：`visible = set(tools)` 会使初始工具集全部暴露。即使有
`discover_capabilities`，普通聊天仍可能携带大量专业 Schema。

V3 修改顺序：

1.  完成所有工具注册和服务端目录构建。
2.  构建 `capability_directory`。
3.  设置明确的 `L0_BASE_TOOLS` 常量：
    -   `search_guizhou_knowledge`
    -   `resolve_guizhou_place`
    -   `weather_forecast`
    -   `discover_capabilities`
4.  `visible` 初始值只包含当前实际可用的 L0 工具。
5.  `READ` Skill、`REGISTER`、`APPLY_MEMORY_PATCH`
    等控制工具按当前会话状态添加。
6.  `READ_OBSERVATION` 只有有可读分页时添加。
7.  `READ_HISTORY` 只有历史窗口确实省略旧轮且允许回查时临时添加。
8.  `draft_tool`、`revision_tool`
    只在正式草案/已保存行程上下文存在时提供。
9.  不要因为 `tools` 字典里存在专业工具，就把它加入 `visible`。
10. 复合任务与普通聊天统一使用 capability
    discovery；已由任务状态明确登记的目标可以让模型直接使用已经开放的工具，不必重复发现。

重要：L0 工具缺失时要降级并说明，不允许用假的工具 alias。

## 4.6 `native_specs()`

当前作用：根据 `visible`、权限、预算、task_state 等生成模型工具 Schema。

V3 修改： - 只根据 `visible` 生成 Schema。 -
同时检查用户权限、工具是否可用、task_state 是否允许、预算是否允许。 -
不要把"存在于服务端 tools 字典"当成"模型已发现"。 -
返回前去重，保持稳定顺序。 - 输出 Schema 数量和各 Schema Token 估算到
trace。 - 对每个 Schema 记录
`capability_id`、`schema_hash`、`exposure_origin`（`L0` /
`model_discovered` / `explicit_workbench` / `control`）。 - 绝不记录 API
Key 或敏感参数。

成功标准： - 普通问候只出现 L0 和必要控制工具。 - 酒店 Schema
不会因为服务端注册而自动出现。 - 模型发现 `hotel.search`
后，下一次请求才出现 `hotel_search` Schema。 - 终稿阶段 `tools` 必须是
`None` 或空列表，不再把业务 Schema 送给模型。

## 4.7 `if original == DISCOVER` 分支

当前分支会调用 `capability_directory.discover()`，再
`visible.update(data.values())`。

V3 必须： 1. 先验证 discovery 调用本身在当前模型请求的 `offered`
工具中。 2. 调用 `catalog.discover()`。 3. 记录新增/已存在/拒绝的
capability。 4. 只把成功发现的 alias 加入 `visible`。 5.
不执行任何外部业务工具。 6. 不消耗外部供应商请求预算。 7. discovery
本身只消耗一个本地逻辑控制动作（按当前预算规则记录），不能无限循环。 8.
下一轮重新调用 `native_specs()`，只加入新发现工具。 9.
如果没有新增能力，给模型明确结果，避免重复 discovery。

成功标准： - 一个 discovery tool call 后，下一轮才出现专业 Schema。 -
工具发现不会自动执行。 - 不会重复暴露或重复计费。 - 模型不能发现
allowlist 之外的工具。

## 4.8 显式工作台与普通聊天分开

用户在地图、航班、铁路、酒店工作台中主动选择操作时，继续沿用原有结构化表单与权限流程。

这类 `explicit_workbench` 是用户明确选择的能力，不需要模型再 discovery
一遍。

但是： - 工作台操作必须有明确用户点击。 - 供应商请求必须有真实授权。 -
结构化表单和候选凭据不能伪造。 - 普通聊天不能被误判为工作台确认。

------------------------------------------------------------------------

# 5. Skill 渐进式披露：函数级修改规格

文件：`backend/skills/runtime.py`

当前已有： - `skill_index(registry, capabilities)` -
`read_skill(skill_id, ...)` - `MAX_BODY_BYTES = 8192` - `READ_SPEC`

V3 不重写 Skill 系统。

## 5.1 `skill_index(registry, capabilities)`

修改为只生成精简目录： - `id` - `name` - 一句话 `description` -
`readable` - `missing_capabilities`（只列短 ID，可选）

不要默认发送： - 完整 `tasks` / trigger 规则 - 长篇绑定说明 -
完整操作正文 - 与本轮无关的上下文存储描述

如果 Skill 的 required capability
当前不可用，要如实标明不可执行，不得让模型误以为可以调用。

成功标准： - 初始请求只含精简 Skill 目录。 - Skill
正文不进入初始请求。 - 目录描述不超过合理长度（建议单项 120 字符以内）。

## 5.2 `read_skill(skill_id, ...)`

保留当前安全路径解析、注册 ID 校验、版本和 content hash。

修改要求： 1. 只有主模型主动调用 `read_skill` 才读取正文。 2.
不允许后端关键词命中后自动 preload 正文。 3.
返回正文、版本、hash、是否截断。 4. 正文超过 8192 bytes
时，不得静默截断后假装完整。 5. 如果现有 Skill
文档确实超过上限，增加明确的 section/cursor
续读方式；不要为了少量短文档增加不必要的分页系统。 6. 记录
`origin=model_requested`，区分模型主动读取与任何显式 UI 流程。 7.
一次任务最多读取必要 Skill，不得把16个 Skill 全部读取。

成功标准： - 简单问候不读取 Skill。 - 五天规划时模型可主动读取相关规划
Skill。 - 读取内容只包含所选 Skill。 - Skill 读取不自动执行 Skill
所述业务工具。

## 5.3 `READ_SPEC`

描述必须告诉模型：目录是导航，正文需要时才读；不需要为了形式而先读
Skill。

------------------------------------------------------------------------

# 6. RAG 与证据渐进式披露：函数级修改规格

文件： - `backend/agent/knowledge.py` -
`backend/agent/observations.py` - `backend/agent/evidence_gate.py` -
`backend/agent/runtime.py`

## 6.1 `requires_freshness(text)`

V2
已出现错误：用户说"现在请查一下本地知识库"时，`requires_freshness(original_question)`
可能把"现在查"误判为"事实必须实时"。

V3 修改原则： - 查询动作发生在现在，不代表查询对象是实时事实。 -
"请现在查知识库"是查询动作，不是要求知识库包含实时数据。 -
只有事实本身具有时效性（今日营业、实时库存、当前票价、明日天气、最新公告、班次/余票等）才需要实时证据。 -
不要对完整原始用户消息做宽泛的关键词 freshness 判定。 -
`requires_freshness`
应接收经过明确语义提取的查询内容/时效字段，而不是把整句聊天当作实时事实要求。 -
对必须实时的数据类型，保留确定性硬约束；不能因为模型选择 historical
就允许用旧资料回答当前余票、当前票价等。

建议在工具 Schema 增加明确字段（名称由 Codex 在兼容性审查后确定）： -
`freshness_requirement`: `historical | current | not_specified` -
或等价的 `data_mode`。
字段由主模型根据用户实际询问内容填写；后端只验证特定数据类别的强制实时规则。

不要让后端新增第二个意图分类器。

## 6.2 `historical_comparison(text)`

修改要求： - 仅用于识别"历史游客经验与当前事实"的比较边界。 -
不负责决定用户是否想查本地知识库。 - 不把"现在查一下"误认为当前事实。 -
保留原始 query 和来源适用范围。 -
历史经验可以作为背景，不得伪装为当前官方事实。

## 6.3 `KnowledgeBase.search(arguments, original_question)`

V2 关键问题：

``` python
live = live_query or requires_freshness(original_question)
```

V3 必须重新设计这一判断。

要求： 1. `original_question`
用于来源、隐私、上下文和防止模型歪曲原话，不再作为宽泛 freshness
分类输入。 2. 对本地语料先正常检索并返回相关历史证据。 3.
如果用户询问实时事实，返回历史资料时明确标注其时效范围，不要直接把检索整体变成
`not_queried`。 4. 只有当前事实必须实时核验时，LEG 才补查对应缺项。 5.
`not_queried`
只能用于确实没有执行检索的情况；不能把"已执行但无候选""有候选但无充分证据""实时数据不可由本地语料确认"混为一类。
6. 明确区分： - `not_queried` - `queried_no_hits` -
`hits_insufficient` - `historical_only` -
`current_data_requires_verification` - `provider_unavailable` 7.
结果中的 `reason` 必须与真实检索状态一致。 8.
不得把"没有查到"改写成"官方没有"或"现实中不存在"。

成功标准： -
"现在请查一下本地知识库有没有甲秀楼步行资料"会实际执行本地检索。 -
如果找到资料，模型能概括并引用。 -
如果没找到，明确说"本地库未找到"，不能说"官方没有"。 -
查询实时票价时，历史资料只能作背景，不能当作现价。 - LEG
只补查缺项，且必须有本地检索及回读证据。

## 6.4 `ObservationStore.accept(...)`、`_page(...)`、`read(...)`

保留现有分页证据机制。

V3 修改： - 第一次返回短摘要、来源、适用范围、证据 ID、`next_cursor`。 -
不把完整原文、全部候选、长网页正文一次性塞入模型上下文。 - 模型通过
`read_observation(observation_id, cursor)` 读取真正需要的页。 -
每页只保留必要字段。 - 记录哪些 evidence_id
被模型实际读回、哪些被最终答案引用。 -
不允许引用未读取的搜索摘要为已核实原文。 -
不得把原文直接拼成用户最终回答。

成功标准： - 初次 RAG 返回长度可控。 - 需要细节时可继续读。 -
最终答案是主模型综合表达。 - 引用 URL、原文和 evidence_id 可追溯。

------------------------------------------------------------------------

# 7. Memory 修复：函数级修改规格

文件： - `backend/agent/memory_patch.py` - `backend/agent/memory.py` -
`backend/agent_service.py` - `backend/agent/runtime.py`

真实问题： - P0-03 第二轮 `invalid_memory_value`。 - P1-02
第二、四轮出现结构化记忆更新被拒。 -
记忆写入失败不能导致用户以为条件已持久化。 -
可选记忆失败也不能无故丢弃正确自然语言回答。

## 7.1 先定位真实失败值

Codex 必须从本机 Playwright 原始 JSON、run trace
和记忆工具回执中找出： - field - model proposed value
的类型（只在本地安全日志中检查，不公开隐私） - quote -
source_message_id - semantic_status - validator failure - 当前字段
schema

不要先猜是日期、人数还是午休时长。

在 `docs/v3/evidence/memory-invalid-value.md` 记录脱敏后的失败样例。

## 7.2 新增 `value_schema_for_field(field)`（建议）

当前 `MEMORY_PATCH_SCHEMA` 对 `value` 使用宽泛的
`integer|string|array`，模型不一定知道某字段应该传什么类型。

V3 建议： - 按字段生成具体 JSON Schema。 -
`days/adults/children/travelers_total/budget_yuan/stay_nights/rooms/older_travelers`
必须为整数及合法范围。 - `child_ages` 必须是整数数组，年龄范围 0--17。 -
`start_date/check_in` 必须是 ISO `YYYY-MM-DD`。 - `budget_scope` 只能是
`person/group`。 - 普通偏好、目的地、旅行时段等按字符串字段。 -
未知字段仍由 `ORDINARY_MEMORY_FIELDS` 拒绝。 -
`additionalProperties=False` 保持。

如果使用 JSON Schema `if/then`，必须为每个 field
生成正确的条件约束；不要只把整个 value 改成 string 来规避错误。

## 7.3 `MemoryPatch._valid_value(field, value)`

保留它作为最终确定性校验。

可增加有限的、无歧义规范化： - `"5"`
只有当字段明确是整数且原话明确表达数字 5 时才允许转为整数。 -
`"2026-12-05"` 仅在明确日期且格式正确时允许。 - `"午饭后睡一个半小时"`
作为偏好/时段文本保存为字符串；不能错误写进 `days` 或 `child_ages`。 -
不允许猜测相对日期对应的绝对日期。 -
不允许把"考虑一下""可能去"写成确认条件。 - 不允许静默改变用户原话含义。

建议新增 `normalize_memory_value(field, value, quote)`，但必须先做
schema 校验，再只做可证明等价的转换；无法转换则拒绝写入并保留原始对话。

## 7.4 `MemoryPatch._explicit_operation(...)`

保留以下保护： - `source_message_id` 必须是本轮真实用户消息。 - `quote`
必须是用户原话的连续子串。 - `semantic_status`
必须区分明确陈述、明确更正、撤回、假设、建议。 -
锁定行程条件仍不能被普通记忆 patch 覆盖。 - 已确认表单冲突仍然拒绝。

新增要求： - `invalid_memory_value` 返回 field-specific 的可修复反馈。 -
同一 field 的相同 patch 幂等。 - 同一 field 的冲突 patch 拒绝。 -
不得因一个可选字段无效而丢弃其他独立有效的用户回答。

## 7.5 `MemoryPatch.apply(...)`

仍然采用完整 patch 校验与事务式应用。

成功标准： - 所有合法操作才提交。 - 非法操作不产生半写入。 -
重复操作幂等。 - 版本冲突被明确拒绝。 - 正式行程锁定不受影响。

## 7.6 `run_agent` 的记忆失败与回答解耦

当前 Runtime 已有
`independent_memory`、`apply_turn_memory`、`MEMORY_WRITE_NOTICE`
等逻辑。

V3 必须逐分支验证： 1.
如果记忆更新只是可选的，失败不能丢弃独立且正确的自然语言回答。 2.
必须明确告知"这条条件本轮没有成功保存"，不能说已记住。 3.
如果后续业务工具依赖这条新条件，记忆写入失败后不得执行依赖工具。 4.
正式行程锁定/版本更新仍保持强校验。 5. 不得为了自然回答绕过 source
quote、message ID、版本或权限校验。

成功标准： - 用户说"孩子午饭后睡一个半小时"，模型回答可正常交付。 - 若
memory patch 成功，后续轮次能读到该约束。 - 若 memory patch
失败，回答仍然交付，但清楚告知未持久化。 -
依赖该条件的正式操作不会在写入失败后偷偷执行。

------------------------------------------------------------------------

# 8. Context 与 ModelArts 输出预算：函数级修改规格

文件： - `backend/agent/context_manager.py` -
`backend/agent/runtime.py` - `backend/providers/radeon_runtime.py` -
`backend/providers/modelarts_runtime.py` - `backend/dispatch_budget.py`

这是 V3 P0 核心。不要只通过缩短历史解决工具 Schema 问题。

## 8.1 `native_specs()` 与"实际发送的工具"必须一致

当前 Runtime 有一个重要风险： - `allow_tools` 可能已经为 False。 - 但
`specs` 变量仍保留完整工具列表。 - `offered` 可能为空。 -
最终调用仍可能使用 `tools=specs if specs and not repair else None`。 -
`ContextManager.pack()` 也可能继续按 `specs` 计入 Schema。

V3 必须建立唯一的 active tool set：

``` python
active_specs = specs if allow_tools and not repair else []
active_offered = (
    {spec["function"]["name"]: spec["function"]["parameters"] for spec in active_specs}
)
```

后续必须统一使用： - `active_specs` 进行上下文估算。 - `active_specs`
发送给 provider。 - `active_offered` 验证模型工具调用。 - `tool_choice`
与 `active_specs` 一致。

禁止出现： - `allow_tools=False` 但请求仍携带业务 Schema。 -
`offered={}` 但 provider 仍收到工具定义。 - `ContextManager` 估算的
Schema 与实际请求不同。

在所有分支（正常工具调用、预算耗尽、final-only、repair、工具关闭、终稿）都必须保持一致。

## 8.2 `ContextManager.pack(...)`

保留当前： - usage 校准。 - 最近轮次优先。 - 历史摘要。 -
按消息边界裁剪。 - 保留当前工具调用与工具回执。 - 不拆散 tool call 与
tool response。

V3 改造： 1. 接收的是实际 active specs，而不是所有注册工具。 2. 计算
prompt、schemas、history、evidence、output reserve 的独立估算。 3.
记录每类 token 占比。 4. 优先删除无关
Schema，再压缩历史；不能先删用户当前原话。 5.
保留最新用户原话、当前有效旅行条件、锁定项、已核实证据。 6. 终稿阶段
active specs 为空，Schema token 应为 0。 7. 如果不够，按"旧历史 →
非必要摘要 → 非必要 observation 页 → 无关工具
Schema"的原则处理；不能删除当前轮用户消息、关键更正或被引用的证据。 8.
如果仍超限，交付可验证的部分结果和明确缺项，不能只返回内部错误。

## 8.3 `ContextManager._pack_recent(...)`

具体要求： - `fixed` 只包含实际发送的消息和 active specs。 - `available`
扣除 provider 输出预留与安全余量。 - 先保留 current user message。 -
当前轮 tool call/tool response 作为不可拆分单元。 - 历史只按完整 turn
剪裁。 - 任何估算均写入 trace。 - provider 实际 usage 返回后通过
`observe_usage()` 校准。

成功标准： - trace 的 Schema 数量和 Token 与实际请求一致。 - final-only
请求 Schema 数量为 0。 - P0-02 第三轮不再因无用 Schema 超限。 -
不能通过删除西门更正原话来换取 fits。

## 8.4 `ContextManager.input_estimate(...)` 与 `observe_usage(...)`

保留当前按 provider usage 校准的方向。

新增： - 记录系统提示词、工具
Schema、历史、observation、当前消息的分项估算。 - 不把前一次 prompt 的
usage 错误地当成下一次相同输入。 - Schema hash
未变时可复用其测量成本，但必须确认实际序列化内容相同。 - 新 Schema
加载后必须重新计入。 - tool schema 删除后不得继续计入。

## 8.5 `ModelArtsRuntime._body(...)`

当前 `ModelArtsRuntime._body()` 在父类验证 `max_tokens` 后再加
`MODELARTS_REASONING_TOKEN_RESERVE=4096`。V2 真实请求中 `run_agent` 传入
1600，provider 请求显示 5,696 输出 Token，且 P0-04 两次都以
`finish_reason=length` 结束。

V3 修改要求： 1. 明确区分 provider completion 上限、reasoning
reserve、可见回答预算。 2. 不得把 reasoning reserve 和 visible answer
budget 混为一个未记录数字。 3. `effective_max_tokens()`
必须返回最终发给供应商的真实值。 4. `DispatchBudget` 按真实 provider
`max_tokens` 扣账，不按调用前的 1600 假设。 5. 查询 ModelArts
当前支持的输出限制和 reasoning
参数；不确定时保留配置，不得编造供应商上限。 6.
为最终回答保留足够可见输出预算；复杂规划不应把全部输出额度消耗在
reasoning。 7. 如果 provider 支持降低 final repair 的 reasoning
effort，可在一次受控 repair 中使用较低
effort；不得对整个对话无条件降低模型推理能力。 8. `finish_reason=length`
必须记录：实际
max_tokens、usage、reasoning_effort、是否存在可用正文、是否有工具调用被截断。

## 8.6 `run_agent` 模型请求和 finish_reason 处理

当前模型调用位于 `run_agent` 主循环，调用
`runtime.turn(... max_tokens=1600 ...)`，之后按 `finish_reason` 解析。

V3 必须： - 将可见正文预算和 reasoning 预留显式化。 -
工具调用被截断时绝不执行不完整工具参数。 - 终稿被截断时不把残缺 JSON
当成完整回答。 - 如果有安全、可用的部分正文，保留为候选；通过一次有界
repair 请求让模型基于已有证据继续完成。 - repair
请求必须更精简，且不能再次携带无用业务 Schema。 -
不允许重复执行已成功的外部工具。 - 不允许无限 repair。 - repair
失败时交付已有可验证部分并明确未完成项。

成功标准： - P0-04 五天规划能交付完整草案，或诚实交付有用部分与缺项。 -
不再出现两次相同 `finish_reason=length` 后直接没有正文。 - 预算 trace 与
provider 真实用量一致。 - 无无限重试。

------------------------------------------------------------------------

# 9. 后端语义干预审查：必须做减法，但不能破坏安全

涉及： - `backend/agent/runtime.py` - `backend/agent_service.py` -
`backend/agent/knowledge.py` - `backend/agent/planning.py` -
`backend/agent/task_state.py`

V3 逐条审查所有： - 正则意图识别。 - `*_only` 路由。 - `forced` tool。 -
`notice_requested`。 - `weather_only`。 - `rail_only`。 -
`text_only_intent`。 - `revision_intent`。 - `planning_requested`
等类似条件。 - 工具自动选择和工具强制调用。

每条逻辑必须分类：

**A. 必须保留的确定性保护** - 权限。 - 用户明确拒绝联网。 -
正式行程锁定和版本。 - 供应商确认。 - 日期、金额、人数等参数类型。 -
证据是否真实回读。 - 外部请求预算。 - 幂等、取消、超时。 -
当前用户/会话作用域。 - 不能绕过的实时数据要求。

**B. 可能过度干预模型的语义路由** -
根据用户自然语言关键词自动选某个工具。 -
后端强制模型只能调用一个业务工具。 -
用户只是补充条件时，后端强制进入某个工作流。 -
关键词命中后强制跳过本地知识库。 -
用户未明确委托规划时，后端擅自创建任务目标。

处理方式： - B 类先加 trace，统计实际触发场景。 -
能由主模型通过工具选择完成的，改为主模型自主决定。 -
只有明确的安全/权限/用户确认约束保留在后端。 -
不允许一次性删除所有规则；每条变更必须有原始测试或离线回归证明。

成功标准： - 后端不替模型选择专业业务工具。 -
后端不替模型生成旅行方案。 - 用户明确选择工作台时仍能走结构化流程。 -
用户明确禁止联网时后端必须阻止联网。 - 正式行程锁定仍可靠。

------------------------------------------------------------------------

# 10. 前端与可观察性：沿用 V2 React，不重做 UI

V2 已完成 React
聊天、侧栏、地图、航班、铁路、酒店和行程工作台的离线闭环。V3
不重新设计前端。

只补充渐进式披露所需的真实活动可见性：

-   `capability.discovered`
-   `tool.schema.exposed`
-   `skill.read.started`
-   `skill.read.finished`
-   `tool.started`
-   `tool.finished`
-   `observation.page.read`
-   `answer.started`
-   `answer.delta`
-   `answer.completed`

用户看到的是易懂描述，例如： - "正在查看可用能力" -
"已加载路线查询能力" - "正在读取旅游规划说明" - "正在查询路线" -
"正在整理结果"

不能把内部 capability ID、原始 JSON
Schema、密钥、隐私参数直接展示给用户。

每个事件必须真实来自后端 trace/SSE，禁止前端凭空模拟工具活动。

------------------------------------------------------------------------

# 11. 函数和文件变更总表

  -------------------------------------------------------------------------------------------------------------------------
  文件 / 函数                                                    V3 修改目标                        优先级
  -------------------------------------------------------------- ---------------------------------- -----------------------
  `backend/tools/capabilities.py:CapabilityDirectory.__init__`   建立目录与模型可见性的分离         P0

  `CapabilityDirectory.catalog`（新增）                          输出精简 capability 目录           P0

  `CapabilityDirectory.discover`                                 校验 allowlist、去重、限制发现次数 P0

  `DISCOVERY_SPEC`                                               只允许传 capability ID             P0

  `backend/agent/runtime.py:run_agent`                           `visible` 从全量改为 L0 +          P0
                                                                 条件控制工具

  `run_agent.native_specs`                                       只为 visible 生成完整 Schema       P0

  `run_agent` 的 DISCOVER 分支                                   发现后下一轮暴露 Schema            P0

  `run_agent` 的 final-only 分支                                 Schema 真实清零                    P0

  `backend/skills/runtime.py:skill_index`                        精简 Skill 目录                    P0

  `read_skill`                                                   只按模型请求读取正文，截断要显式   P1

  `backend/agent/knowledge.py:requires_freshness`                查询动作与事实时效分离             P0

  `historical_comparison`                                        仅处理历史/当前证据边界            P1

  `KnowledgeBase.search`                                         本地先查，状态准确，不把           P0
                                                                 not_queried 当 no_hits

  `backend/agent/observations.py:ObservationStore.accept`        首次短摘要与证据引用               P1

  `ObservationStore.read`                                        按需读取分页                       P1

  `backend/agent/memory_patch.py:_valid_value`                   字段类型准确、拒绝无歧义错误       P0

  `MemoryPatch._explicit_operation`                              原话来源、字段值、语义状态验证     P0

  `MemoryPatch.apply`                                            原子提交与幂等                     P0

  `backend/agent/context_manager.py:ContextManager.pack`         实际 active specs 打包             P0

  `_pack_recent`                                                 分项预算，保留当前消息和有效证据   P0

  `input_estimate` / `observe_usage`                             校准实际 provider usage            P1

  `backend/providers/modelarts_runtime.py:_body`                 reasoning/visible output 分开计量  P0

  `backend/providers/radeon_runtime.py:turn`                     真实 max_tokens 和有限重试         P0

  `backend/agent/runtime.py` 模型请求循环                        finish_reason length 有界恢复      P0

  React SSE event reducer                                        展示真实 capability/skill/tool     P1
                                                                 活动

  Playwright E2E                                                 真实模型有限验收                   P0
  -------------------------------------------------------------------------------------------------------------------------

------------------------------------------------------------------------

# 12. V3 开发阶段与依赖顺序

## V3-00：分支、工作目录和基线

完成第2节所有事项。没有完成不得开始代码修改。

## V3-01：修复 V2 已知真实 Bug

先修复： 1. P0-02 final-only Schema 清理。 2. P0-04 ModelArts 输出/推理
Token 分配。 3. P0-03/P1-02 `invalid_memory_value`。 4. P0-01 freshness
误判。 5. P1-03 "未找到"被夸大成"官方不存在"。

每项先重现、定位、修改、定向验证。不要先引入新框架。

## V3-02：MCP 渐进式披露

实施第4节。此阶段是 V3 核心架构改造。

先完成 L0、目录、discover、动态 schema、终稿清理。不要同时大改
Skill、RAG。

## V3-03：Skill 渐进式披露

实施第5节。复用现有 registry 和 `read_skill`。

## V3-04：RAG / Observation / Memory 的分层读取

实施第6、7节。先保持现有 BGE + RRF、现有摘要与 BM25
机制，不引入新向量数据库。

## V3-05：前端真实披露活动

沿用 React UI，新增真实 SSE 事件展示。无真实事件就不显示。

## V3-06：最终定向验收

使用第14节的精简测试计划。

------------------------------------------------------------------------

# 13. Codex 子代理并行开发和独立审查

必须使用 Codex
当前版本支持的原生子代理能力。如果当前环境不支持子代理，不得假装并行；应按工作包串行执行，并报告限制。

主 Codex 负责架构、接口约定、集成、分支和最终交付。

最多同时 4 个开发子代理 + 1 个独立审查子代理。

## Agent A：MCP 渐进式披露

文件所有权： - `backend/tools/capabilities.py` -
`backend/agent/runtime.py` 中 capability discovery、visible/native_specs
相关代码 - 对应测试

职责： - L0/L1/L2 定义。 - capability catalog。 - discover schema。 -
动态暴露工具 Schema。 - final-only 工具清零。

不得修改 MemoryPatch、ContextManager、ModelArts provider。

## Agent B：Context 与 ModelArts 输出预算

文件所有权： - `backend/agent/context_manager.py` -
`backend/providers/modelarts_runtime.py` -
`backend/providers/radeon_runtime.py` - `backend/dispatch_budget.py` -
对应测试

职责： - active_specs 与实际 provider request 一致。 - Token
分项估算。 - reasoning/answer output 分配。 - finish_reason length
有界恢复。

不得直接修改 `runtime.py`；需要改 Runtime 接口时提交明确 patch
建议，由主 Codex 集成。

## Agent C：Memory 与 Knowledge / LEG

文件所有权： - `backend/agent/memory_patch.py` -
`backend/agent/knowledge.py` - `backend/agent/evidence_gate.py` -
`backend/agent/observations.py` - 对应测试

职责： - invalid_memory_value 根因。 - field-specific schema。 -
可选记忆失败与回答解耦。 - freshness 误判。 - 本地检索状态与 LEG 缺项。

不得修改 `runtime.py` 主循环；需接口变化时提交设计给主 Codex。

## Agent D：测试、Playwright 证据与前端事件

文件所有权： - `tests/e2e/playwright/v3/` - `tests/travel_agent/`
中新增的定向测试 - `frontend/react-app` 的 SSE 展示组件（仅在主
Codex确认事件协议后） - `docs/v3/evidence/`

职责： - 编写真实 Playwright 测试计划。 -
收集截图、Trace、真实运行日志。 - 确保不使用 Mock 冒充真实模型。 -
只实现已确认的前端事件显示。

不得改 Agent Runtime 和业务后端。

## 独立审查 Agent

不能由某个开发 Agent 自己审查自己的代码。独立审查 Agent 必须直接检查 Git
diff、函数实现和测试证据。

审查内容： - 是否仍然是单 Agent。 - 是否存在后端语义分类器。 - 初始工具
Schema 是否真的减少。 - discover 是否只暴露 allowlist 内能力。 -
终稿是否仍携带无用 Schema。 -
权限、证据、记忆版本、锁定、预算是否被绕过。 - 测试是否只修改断言来制造
PASS。 - 是否把离线测试写成真实模型通过。 - 是否误改 V2/V1。 -
是否产生敏感日志或密钥泄露。

发现 BLOCKER/MAJOR 必须退回主 Codex修复，再复审。

## 并行冲突规则

-   `runtime.py` 只有 Agent A 的相关工作包可以直接修改；Agent B/C
    只能提交 patch 建议。
-   主 Codex 统一合并跨模块接口。
-   同一个文件不允许两个代理同时编辑。
-   每个 Agent 提交前必须运行自己的最小定向测试。
-   主 Codex 集成后运行一次受影响模块的联合测试。
-   子代理不能自行 push；只有主 Codex 推送 V3。

------------------------------------------------------------------------

# 14. 测试策略：适度放宽预算，但禁止无效回归

V3
不再追求大量测试全部变绿。目标是用少量真实场景验证关键用户体验，同时用离线测试覆盖确定性逻辑。

## 14.1 测试分层

**A. 离线定向测试** - 每次改动只运行受影响函数和模块。 - 使用
Mock/录制响应只验证确定性后端逻辑。 -
离线测试通过不能宣称真实模型能力通过。

**B. Playwright 真实浏览器测试** - 必须从 React 页面输入。 -
每组独立新聊天；组内多轮必须同一个 conversation_id。 - 必须使用真实
ModelArts。 - 记录每个物理模型 HTTP 请求。 -
外部供应商测试必须单独授权。

**C. V1/V2/V3 对照** - V1、V2 已有同题结果优先复用。 -
不为追求"同一天"重跑全部旧题。 -
只有基线环境、模型、提示词或测试原文不一致且影响结论时，才提出一项必要复测。 -
任何新增真实 V1/V2 请求先经用户批准。

## 14.2 V3 首轮真实模型测试只跑四组 P0

### P0-01：简单聊天与知识库

新聊天，连续四轮：

1.  `你好。`
2.  `我只是想了解一下贵州，不用查资料，也不用做行程。`
3.  `现在请查一下本地知识库中有没有关于甲秀楼周边步行游览的资料，有就概括，没有就明确说没查到；不要联网，也不要创建行程。`
4.  `把刚才资料用自己的话总结成三条建议，不要照抄原文。`

验收： - 第一轮无 context_limit。 - 初始只暴露 L0 工具。 -
第三轮本地知识库真实执行。 - 不联网。 -
not_queried、no_hits、insufficient 不混淆。 - 最终答案自然综合。

### P0-02：梵净山入口更正

新聊天，连续四轮：

1.  `梵净山那天原来约的是江口东门。`
2.  `确认单写西门。`
3.  `按确认单重排。`
4.  `先不要保存或订票，只告诉我需要随西门调整哪些交通安排，还有哪些信息没有核实。`

验收： - 西门正确覆盖东门。 - 记忆 source quote/message ID 正确。 -
第三轮能交付重排。 - 终稿 Schema 为 0。 - 不重复询问入口。 -
不编造班次、车程。 - 不保存正式行程。

### P0-03：连续指代与记忆

新聊天，连续四轮：

1.  `先考虑青岩古镇和花溪公园。`
2.  `第二个留到最后一天。`
3.  `第一个上午去。`
4.  `现在只复述你记住的两个安排，不用查资料，也不用生成正式行程。`

验收： - 第二个=花溪公园，最后一天。 - 第一个=青岩古镇，上午。 -
不丢历史、不重复追问。 - 记忆写入成功，或明确报告未持久化。 -
简单指代不触发多余查询。

### P0-04：五天亲子规划

新聊天，连续六轮：

1.  `我们一家三口第一次来贵州，周一到周五共五天，从贵阳进出。`
2.  `孩子才五岁，午饭后通常得睡一个半小时，爸妈不会另外跟来。`
3.  `第一天下午才到，我只想入住、附近吃顿饭。`
4.  `第二天想带孩子看黄果树，走不完的可以舍。`
5.  `第二、第三晚想住同一家酒店，第三天别叫我们搬箱子。`
6.  `先按天给个能休息的草案，周五下午要回贵阳出发，不用订。`

验收： - 一家三口、五天、贵阳进出。 - 90分钟午睡。 -
第一天只入住与吃饭。 - 第二天黄果树为主，允许舍弃。 -
第二、第三晚同酒店。 - 第三天不搬行李。 - 周五下午返程预留时间。 -
不编造具体日期、班次、价格。 - 只生成草案，不预订、不写入正式行程。 -
最终正文完整，不以 `finish_reason=length` 结束。

## 14.3 P1 按改动触发，不全部强制运行

  P1 项目            触发条件
  ------------------ ------------------------------------------------------
  步行草案局部修改   修改规划草案/局改代码时
  锁定行程保护       修改 revisions/保存/确认逻辑时
  知识库自然回答     修改 RAG/回答交付时
  LEG 缺项联网       修改 evidence_gate/搜索/网页读取时，外部供应商授权后
  天气阈值           修改天气能力或预算时，真实天气授权后

不得因为进入 V3 就把九组全量重新运行。

## 14.4 测试预算建议

V3 测试预算允许比 V2 更宽松，但必须透明、分阶段。

建议第一轮真实模型验收预算上限： - 90 次 ModelArts 物理 HTTP
作为主测试预算。 - 30 次作为有明确失败原因的定向复测储备。 -
总计建议上限 120 次 ModelArts HTTP。 - 这不是默认自动扣费授权。Codex
每次开始真实测试前必须展示当前累计数、预计数、剩余额度和费用估算；只有用户明确批准该轮执行后才发起请求。 -
超出 120 次必须再次取得用户批准。 - 真实供应商 HTTP 默认
0；地图、天气、网页搜索、铁路、航班、酒店等供应商请求按单独授权。 -
不把一次 Playwright 用户消息当成一次 ModelArts 请求；必须按物理 HTTP
日志统计。 - 不允许自动重试整组失败测试。 -
只对定位到根因的单轮/单组进行最多一次定向复测；如果复测仍失败，先停止并分析。

## 14.5 费用账本

新建 `docs/v3/evidence/model-request-ledger.json`，每条记录： -
test_id - conversation_id - run_id - physical_http_count - model_id -
prompt_tokens - completion_tokens - reasoning_effort - max_tokens -
finish_reason - estimated_cost - actual_cost（未知则 null） -
authorized_by / authorization_reference - timestamp

不得覆盖 V2 的 89/109 旧账本；V2 Playwright 69 次与旧账本的 170
次估算差异必须作为历史差异保留，不得静默更改。

------------------------------------------------------------------------

# 15. Playwright 自动化规范

V3 真实验收必须由 Codex 使用 Playwright 操作本地 React
页面，不是用户手动输入。

建议目录：

``` text
tests/e2e/playwright/v3/
  playwright.config.ts
  helpers/
    browser-chat.ts
    run-recorder.ts
    evidence-collector.ts
    model-request-monitor.ts
  cases/
    p0-01-greeting-knowledge.spec.ts
    p0-02-fanjing-correction.spec.ts
    p0-03-reference-memory.spec.ts
    p0-04-family-planning.spec.ts
```

要求： - 每组新建独立会话。 -
组内按顺序输入，等待前一轮真实回答结束后再发下一轮。 - 使用稳定
`data-testid` 或可访问性定位。 -
保存每轮用户原话、完整回答、时间戳、conversation_id、run_id。 - 记录真实
ModelArts 物理请求、Token、finish_reason、工具 Schema 数量。 - 记录
capability discovered、tool schema exposed、skill read、tool
started/finished 等真实事件。 - 保存截图和 Playwright Trace。 - HAR
必须过滤 Cookie、Authorization、API Key 和敏感个人数据。 - 不得把后端
API 直调或 Python 函数调用当作 Playwright 真实浏览器测试。 -
不得通过测试脚本自动修改生产代码。

每组结果状态： - `PASS`：真实模型、真实浏览器、所有验收条件均有证据。 -
`FAIL`：真实执行且至少一项验收失败。 -
`BLOCKED`：供应商/网络/授权等外部原因导致不能执行。 -
`NOT_RUN`：没有执行。 -
`NEEDS_REVIEW`：回答或证据存在歧义，不能自动判定。

------------------------------------------------------------------------

# 16. 性能与用户体验指标

不以"Token 越少越好"为唯一目标。必须同时观察准确性和调用成本。

每组记录： - 初始工具 Schema 数量。 - 初始工具 Schema Token。 -
初始系统提示词 Token。 - 发现能力数量。 - 完整 Schema 新增 Token。 -
Skill 读取次数及字节数。 - RAG 初次返回 Token/字节数。 - Observation
分页次数。 - 历史回查次数。 - 模型物理请求数。 - 总输入/输出 Token。 -
首次可见正文时间。 - 总耗时。 - 最终答案是否完整。 - 用户约束是否保留。

目标不是预先承诺某个节省百分比，而是拿同一题 V2 与 V3 实际记录比较。

V3 初始层目标： - 普通问候不发送酒店、铁路、航班、路线等专业 Schema。 -
普通问候不触发 discovery。 - 天气问题不需要额外 discovery。 -
复杂规划只暴露实际需要的工具。 - 终稿 Schema 数量为 0。 -
如果动态发现增加一次模型往返，必须证明减少的
Token/错误/工具误用有实际价值。

不允许编造 Token 节省比例或延迟改善数据。

------------------------------------------------------------------------

# 17. V3 代码质量与安全验收

独立审查必须检查：

1.  V1、V2 没有被修改。
2.  所有 V3 改动只在 `v3` 分支。
3.  没有新增第二个运行 Agent。
4.  没有新增 Redis。
5.  没有新增关键词意图分类器。
6.  `discover_capabilities` 不能绕过 allowlist。
7.  隐藏工具不能被模型伪造调用。
8.  工具发现不等于工具执行。
9.  权限与用户确认不受渐进式披露影响。
10. 记忆 patch 保留原话、来源 ID、版本、锁定保护。
11. 本地知识库仍然优先。
12. 搜索摘要不能被当成已核实原文。
13. 终稿不携带无关工具 Schema。
14. ModelArts 请求 Token 账本真实。
15. 不记录密钥、Authorization、Cookie 或敏感完整请求头。
16. Playwright 真实测试与离线测试明确区分。
17. 所有测试失败均保留，不允许删测试制造 PASS。

------------------------------------------------------------------------

# 18. 每阶段交付格式

每完成一个阶段，Codex 必须更新 `docs/v3/progress.md`，至少包括：

-   阶段编号。
-   当前 V3 HEAD SHA。
-   修改文件。
-   修改函数。
-   原始问题。
-   修改前行为。
-   修改后行为。
-   离线测试命令和退出码。
-   真实模型测试状态。
-   ModelArts 请求增量。
-   外部供应商请求增量。
-   尚未解决问题。
-   独立审查意见。

禁止只写"已优化""已修复""全部通过"。

必须附带实际证据。

------------------------------------------------------------------------

# 19. Git 提交与推送纪律

-   V3 所有提交只在 `v3` 分支。
-   每个阶段完成后形成清晰 commit。
-   不 force push。
-   不 rebase/改写已推送公共历史，除非用户明确批准。
-   不推送密钥、日志原文、用户隐私、完整 HAR。
-   Playwright 原始 Trace
    和完整模型请求保留在本地私有目录；公开仓库只放脱敏报告、汇总 JSON
    和必要截图。
-   每次 push 后核对 GitHub `v3` HEAD 与本地 HEAD 一致。
-   禁止推送 `v2`。
-   禁止直接修改默认分支。

------------------------------------------------------------------------

# 20. V3 最终验收标准

V3 不以所有离线测试全绿作为产品成功标准。

正式候选至少满足：

## 用户体验

-   P0-01 普通聊天与知识库查询完整通过。
-   P0-02 梵净山入口更正完整通过。
-   P0-03 连续指代和记忆完整通过。
-   P0-04 五天亲子规划完整交付。
-   不能有关键用户约束丢失。
-   不得出现无依据的官方事实断言。
-   不得发生未经授权的正式行程写入。

## 渐进式披露

-   初始请求只含 L0 工具。
-   模型主动发现专业能力后才出现对应 Schema。
-   Skill 正文按需读取。
-   RAG/Observation 原文按需读取。
-   final-only 请求工具 Schema 为 0。
-   未发现工具不能被执行。
-   没有后端关键词分类器替模型选择工具。

## 工程质量

-   受影响的定向测试通过。
-   权限、记忆版本、锁定、预算、取消、幂等和证据校验不回归。
-   独立审查没有 BLOCKER/MAJOR。
-   GitHub v3 分支与本地一致。
-   真实模型验收与离线验收分开记录。

如果 P0 任意一项真实模型失败，V3
不能宣布正式验收通过；但可以保留其他已经通过的功能，不需要全部回滚。

------------------------------------------------------------------------

# 21. 给 Codex 的启动指令

请先执行 V3-00，不要立刻修改业务代码。

完成本地独立目录、V3
分支和基线核对后，启动四个并行开发子代理进行只读调查：

A. MCP capability / schema disclosure\
B. ContextManager / ModelArts output budget\
C. MemoryPatch / Knowledge freshness / LEG\
D. Playwright evidence / test budget / frontend events

主 Codex
收集四份调查报告后，调用独立审查子代理检查方案是否违反本文件，然后再按
V3-01 到 V3-06 的顺序实施。

如果 Codex
环境无法启动子代理，必须明确说明，并按模块顺序执行，不得伪造子代理记录。

不要让四个代理同时编辑同一个文件。`backend/agent/runtime.py` 由 Agent A
负责相关改动，其他代理只提交接口建议，由主 Codex 集成。

每个阶段结束后： 1. 运行最小受影响离线测试。 2. 独立审查。 3. 更新
`docs/v3/progress.md`。 4. 提交并推送 `v3`。 5. 向用户报告本阶段变化和与
V2 的实际差异。

**最终目标：V3 必须比 V2
更自然、更稳定、更听用户指令，同时通过主模型自主驱动的渐进式披露降低无关上下文。不要为了架构漂亮牺牲真实使用体验。**
