# V3-06 资料回读后的作答切换

2026-12-06，北京时间。工作区 `BJ-lbj66690-v3` 的 `v3`，基线 `37ae23d5bdd957eb6d57e40d9c279a943c6f566e`。

## 改动与离线验证

在 `backend/agent/runtime.py` 的现有上下文预算路径中，如果已经回读有效详情、允许结束查证、精简后只剩控制工具，则直接尝试既有的零工具请求，复用正常结束查证时的终稿 JSON 指令。证据回读、来源和适用范围校验沿用原流程。回归添加在 `tests/travel_agent/test_v3_observation_runtime.py`。修前专项 FAIL，退出码 1，第三步仍提供控制工具。修后联合 51 项 PASS，退出码 0，15.455 秒。运行于项目 Python 3.13，`PYTHONPATH=tests/travel_agent/repair;tests/travel_agent;.`。

```text
-X utf8 -B -m unittest -q test_v3_observation_runtime test_v3_runtime_disclosure test_v3_observation_pages test_v3_final_delivery test_v2_memory_chat test_v2_leg_gate test_r14_weather_knowledge
```

## 一次真实定向复测

通过现有 V3 React / Playwright 运行器，在单个新会话逐字输入上一轮黄果树原话，使用真实 ModelArts `deepseek-v4.1-flash-1017`、思考强度 `max`，硬上限 6 次。运行器为 `tests/e2e/playwright/v3/run.py`，模式 `live`，单轮超时 210 秒，运行器进程退出码 0，页面单轮耗时 27.968 秒。业务验收 FAIL，页面退回资料索引。物理请求 4 次，工具 Schema 依次为 7、9、9、0。终稿实际生成一次、校验通过、修复请求 0 次。外部旅游供应商请求、拦截尝试与正式行程写入均为 0。白天估算 ¥0.0820672，实付未知。V3 累计 92 次。

真实运行没有再次进入本轮修改的工具压缩分支。模型这次交错发起补查和分页，成功读取两页后又请求一次分页，达到了现有回读上限，记录 `budget_exhausted`。第四个物理请求没有工具，生成了引用已读资料、通过终稿校验的正文。运行时在写入 `accepted_final_text` 之后仍因该终止标记退出，走到资料索引输出。该交付分支本轮只定位。原始日志和页面截图保存在 `.phase2-local/v3-06-live-20261206-compaction-readback`。本轮只发起一次真实测试。

## 游客原话

> 只查本地知识库，不要联网。黄果树今天门票多少钱？以前出票和游览从哪里开始？

## 交付结果摘要

页面退回资料索引。模型的终稿区分了当天票价及入口待核实和游客历史游览顺序，最终没有在页面交付。完整页面回复及模型原文保留在本机实测证据中。
