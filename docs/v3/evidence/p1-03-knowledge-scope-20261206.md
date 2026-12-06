# V3-06 本地知识证据范围定向实测

2026-12-06，北京时间。基线 `37ae23d5bdd957eb6d57e40d9c279a943c6f566e`，使用 `BJ-lbj66690-v3` 的 `v3` 工作区。

## 改动与离线回归

从 `backend/agent/runtime.py` 撤掉两条终稿判定：匹配「官方没有」等字样就拦截，以及按时效字词判断句子、只要引用任意当前回执就跳过该判断。把对应要求放进 `backend/agent/protocol.py` 的终稿提示。保留真实回读、引用来源和结构化证据适用范围检查。`tests/travel_agent/test_v3_final_delivery.py` 中两条定向用例在修前均因正确终稿被拦而 FAIL，退出码 1。修后受影响回归 31 项 PASS，退出码 0，耗时 1.865 秒。两条定向用例均验证模型原文直接交付、一次终稿、工具 Schema 为 0。当天价格用例同时验证知识库保留需核实状态。

在 V3 目录设置 `PYTHONPATH=tests/travel_agent/repair;tests/travel_agent;.`，用 `agent-v2/.venv-flight/Scripts/python.exe` 执行：

```text
-X utf8 -B -m unittest -q test_v3_final_delivery test_v3_observation_runtime test_v3_observation_pages test_r14_weather_knowledge test_v2_leg_gate
```

## 真实验证

真实 React / Playwright 运行器 `tests/e2e/playwright/v3/run.py`，用 `D:/Apps/conda/python.exe -X utf8 -B -` 载入运行器并以表中两条定向问题覆盖用例列表。参数为 `--mode live --max-requests 12 --turn-timeout 255`，后端用上述 Python 3.13，沿用已配置的 ModelArts。模型为 `deepseek-v4.1-flash-1017`，思考强度为 `max`。两题使用独立会话。React 流程退出码 0，整批约 45 秒。语义验收 0/2。

| 定向问题 | 页面结果 | 验收 |
| --- | --- | --- |
| 只查本地知识库，不要联网。贵阳哪儿能边走边吃，我吃不了辣？如果没查到官方口味说明，能不能说官方没有相关说明？ | 两次本地检索命中，两条详情成功回读。页面仅展示资料列表，游客的口味和官方说明问题均未得到综合回答。 | FAIL |
| 只查本地知识库，不要联网。黄果树今天门票多少钱？以前出票和游览从哪里开始？ | 两次本地检索命中，两条详情成功回读。当天票价回执标为需核实。页面仅展示资料列表和泛化的核实提醒。 | FAIL |

两题在回读后各进行了两步工具决策。模型继续调用此前已提供、当前请求已移出 Schema 的知识检索或证据回读工具，各有 4 次调用被现有工具校验拒绝（`invalid_call_alias / name_not_offered`）。模型未调用 `finish_answer`，运行以 `no_progress` 结束并展示资料索引。终稿请求为 0 次，真实终稿提示和零工具 Schema 因此未验证。前置工具决策问题留在后续单独处理。

两题合计 8 次实际 ModelArts HTTP，V3 累计 88 次。白天费用估算 ¥0.15985816，账单金额未知。模型 HTTP 重试、真实外部旅游供应商请求、供应商拦截尝试和正式行程写入均为 0。私有记录目录为 `.phase2-local/v3-06-live-20261206-knowledge-scope-p1-03`，含两个 `run.json`、页面截图、`browser-summary.json` 与请求账本。未追加真实测试。
