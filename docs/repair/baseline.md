# R 系列修复基线

- 实际分支 `phase2/teammate-rag`，HEAD `c284f68`。开始时有 48 个改动项和 284 个未跟踪项，全部保留。该工作树无 Git remote 设置。
- 手册目标仓库为 [LBJ66690/BJ-lbj66690](https://github.com/LBJ66690/BJ-lbj66690)，远端 main 经 ls-remote 核对为 `4c5b1dc5ce312154c82d70c59671751fc100e805`。发布快照与本地 HEAD 是不同历史。本次就地维护现用工作树。
- Python 3.13.11，Node 24.13.0，MCP 2.2.0，httpx2 2.16.2，Starlette 1.10.0，Uvicorn 0.54.0，jsonschema 4.26.0。沿用现有解释器和依赖。
- 本地存在 AGENTS.md、DEV_PROGRESS.md、手册引用的原始 Word 合集及三份依赖锁定文件。R 系列单独记账。
- 聊天入口是 `/chat` 和 `POST /api/v2/conversations/{conversation_id}/messages`，经 ChatService 和 run_agent。规划由 TripPlanner 和 drafts/trips API 处理，已有提案确认及导出路径。
- 保留单 Agent 和现用模型配置。未执行模型或供应商查询。凭证只登记是否存在，MCP 配置存在不代表发现成功。

[R00.1 基线、配置存在状态和工作区指纹](evidence/R00/R00.1-after/baseline.json) · [修改前复现](evidence/R00/R00.1-before/unittest.log) · [修改后断言](evidence/R00/R00.1-after/unittest.log)
