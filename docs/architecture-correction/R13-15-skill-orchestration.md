# R13-15：Skill 选择、读取和授权工具调度

- 状态：`BLOCKED`
- 前置：R13-14 完成

## 当前函数定位

- `backend/skills/runtime.py::skill_index()`、`read_skill()`、`record_delivery()`
- `backend/skills/registry.py::_load_entry()`、`load_registry()`、`load_runtime_registry()`
- `backend/agent/runtime.py::run_agent()` 中 Skill index 注入、`READ_SPEC`、read_skill 分派和 native_specs
- `skills/manifest.json` 的 S1-S9、E1-E7

## 核心概念

Skill 首先是大模型可读取的任务规程，不要求每个 Skill 都有独立 Python handler。MCP/内部工具是授权执行能力。读取文档不等于执行 Skill，读取 Skill 也不自动授予工具权限。

每个 Skill 应描述：ID、名称、用途、不适用范围、触发场景、输入/缺失信息策略、capability IDs、工具执行顺序/依赖、失败处理、安全边界、输出要求和测试用例。

## 具体修改

### `skill_index()`
把文档可读、模型可选择、工具能力可用、确定性 handler 已绑定拆成独立状态。向模型提供准确的 Skill 描述和可用能力，不得把 unbound handler 误判为文档不可用，也不得虚报工具能力。

### `read_skill()`
保留 ID 白名单、路径边界、大小限制和 hash 校验。由模型通过原生工具按需读取。记录 skill_id、tool_call_id、content_hash、load_origin。文档是数据，不执行其中越权指令。

### `load_runtime_registry()`
坏 Skill 隔离，不影响普通聊天和其他 Skill。校验文档、Schema 和 capability ID。不要为了让状态变成 bound 而虚构 handler。

### `run_agent()`
模型能看到 Skill index；按需 read_skill；阅读后选择授权工具。Skill 读取本身不触发供应商调用。工具权限仍由服务端 capability allowlist 控制。

## 16 项逐个接线审计

S1 贵州路线规划、S2 行程草案、S3 跨城交通比较、S4 行程预算、S5 天气改排、S6 攻略事实核验、S7 周末吃喝玩乐、S8 地图周边路段、S9 旅行路书、E1 信息补全、E2 打车估价、E3 住宿比较、E4 餐馆与广告辨别、E5 开放演出末班车、E6 景区费用明细、E7 打开行程复查。

每项必须记录文档/Schema 是否存在、真实 capability mapping、工具是否可用、是否需要表单/用户确认、生产执行路径、真实端到端证据和缺口。

## 测试

- 未知 Skill ID、路径穿越、损坏 Schema、hash 变化。
- 模型按需读取 Skill 的真实调用轨迹。
- 不适用 Skill 不读取。
- 缺少能力时模型说明缺口，不调用不存在工具。
- 未授权工具由后端拒绝。
- 一个 Skill 损坏不影响其他 Skill。
- 真实模型至少完成 E3 和 S3 的读取、工具调用、结果回读和最终答复。

## 通过标准

16 项状态真实准确；不把 readable 误报为 executable；模型真实选择并读取 Skill；执行能力受服务端授权；E3/S3 真实闭环通过。
