# 贵州旅游 Agent

面向贵州游客的旅行助手。正式聊天由一个主 Agent 处理，支持旅行信息查询、行程草稿、局部修改、复查和导出。

## 本地启动

构建前端后，双击项目根目录的 [Open-Project.cmd](Open-Project.cmd)。本地服务就绪后会从 `http://127.0.0.1:8761/` 打开 React 聊天。启动入口复用 [start-demo.ps1](scripts/start-demo.ps1)，依赖本机已有 Python 环境及 MCP 配置。配置模板见 [.env.example](.env.example) 和 [.mcp.example.json](.mcp.example.json)。V2 本地数据默认写入 `.phase2-local/v2/`。

如果端口被占用，可在 PowerShell 中运行 `./Open-Project.cmd -Port 8762`。只启动服务可运行 `./Open-Project.cmd -NoBrowser`。关闭窗口或按 `Ctrl+C` 会停止当前服务。

正式聊天默认使用 ModelArts MaaS `deepseek-v4.1-flash-1017`，默认思考档为 `max`。本地页面提交问题时可能调用真实模型和供应商。

### 构建 React 前端

首次构建或更新前端依赖时，在 PowerShell 执行以下命令。React 和旧版聊天使用同一个本地服务、账号、会话和数据目录。

```powershell
npm --prefix frontend/react-app ci
npm --prefix frontend/react-app run typecheck
npm --prefix frontend/react-app run build
```

从聊天底部的「旅行工具」打开铁路、航班、酒店、地图和行程工作台。旧版可访问 [旧版聊天](http://127.0.0.1:8761/chat/legacy)，带有会话或工作台参数的旧书签仍指向旧入口。阶段范围和离线验收见 [V2 进度](docs/v2/progress.md) 和 [React 接口记录](docs/v2/frontend-06.md)。

## 进度与验收

| 要找什么 | 从哪里开始 |
| --- | --- |
| 当前关卡和第二阶段状态 | [DEV_PROGRESS.md](DEV_PROGRESS.md) |
| 协作规则、测试口径和授权 | [AGENTS.md](AGENTS.md) |
| 第二阶段原始规范、模块 Word 和测试数据 | [原始资料索引](贵州旅游Agent_第二阶段开发与真实验收方案_Word合集/README_先读我.txt) · [文件清单](贵州旅游Agent_第二阶段开发与真实验收方案_Word合集/document_manifest.json) |
| 第二阶段验收报告与执行证据 | [验收报告](docs/phase2/reviews/)，原始证据位于本机 `docs/phase2/evidence/` |
| R00–R12 修复记录 | [关卡记录](docs/repair/progress.json)，原始证据位于本机 `docs/repair/evidence/` |
| R12 审阅快照及脱敏实测 | [代码审阅](docs/review/R12_CODE_REVIEW.md) · [审阅日志](docs/review/r12-logs/README.md) |
| R13 回复链路 | [R13-12 验收](docs/review/R13-12.md) · [后续架构计划](docs/architecture-correction/README.md) |
| 早期模块、接口与用量资料 | [模块记录](docs/travel_agent/) · [早期开发文档](开发文档/) · [开发手册](开发手册/)，原始接口实测和用量记录保存在本机 |
| 分支整合 | [整合交接](docs/handoff/git-consolidation-20261202.md) |

## 源码入口

| 路径 | 职责 |
| --- | --- |
| [backend/app.py](backend/app.py)、[backend/agent_service.py](backend/agent_service.py) | 聊天 API、会话与业务编排 |
| [backend/agent/](backend/agent/)、[backend/providers/](backend/providers/) | 工具循环、证据检查及供应商适配 |
| [frontend/chat/](frontend/chat/) | 正式聊天界面 |
| [prompts/agent_system_v2.txt](prompts/agent_system_v2.txt)、[skills/](skills/) | 正式系统提示词及 Skill 声明 |
| [travel_agent.py](travel_agent.py) 和根目录 `travel_*.py` | 现有领域实现及调用入口 |
| [contracts/travel_agent/v1/](contracts/travel_agent/v1/)、[data/](data/) | 数据契约及项目数据 |
| [scripts/travel_agent/](scripts/travel_agent/)、[tests/travel_agent/](tests/travel_agent/) | 验收命令、测试与夹具 |

日常整理优先把新增验收资料放进对应关卡的报告和证据目录，保留原始规范及已引用证据的路径。本机配置、运行数据库、虚拟环境和 Python 缓存由 Git 忽略规则管理。
