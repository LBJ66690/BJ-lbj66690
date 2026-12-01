# R13-01 基线测试

工作目录为目标分支根目录。使用已有 Python 3.13.11。下列每行的真实命令均为 & $p -m unittest discover -v -s tests/travel_agent/repair -p <文件名>，其中 $p 为 C:/Users/谭友俊/Desktop/ict/guizhou-travel-agent/.venv-flight/Scripts/python.exe。耗时为 unittest 自报秒数。

|文件名|PASS|FAIL|BLOCKED|SKIPPED|退出码|耗时|
|---|---:|---:|---:|---:|---:|---:|
|test_r11_protocol.py|5|0|0|0|0|3.718|
|test_r12_boundary.py|16|0|0|0|0|14.744|
|test_r12_plan.py|11|0|0|0|0|0.068|
|test_r12_positive_cases.py|23|0|0|0|0|16.249|
|test_r12_transport_findings.py|4|0|0|0|0|2.176|
|test_r12_live_findings.py|2|0|0|0|0|1.404|

选定套件合计 61 PASS、0 FAIL、0 BLOCKED、0 SKIPPED、0 NOT_RUN。覆盖模型协议、消息边界、计划授权、正向案例、交通发现和天气住宿复合意图。live_findings 使用测试夹具；此次结果不能证明真实模型或供应商当前表现。早先使用默认或旧解释器的导入／版本错误已记录在 R13-01.md，成功复跑使用上述解释器。无业务修复，无新增付费模型请求。

另计 NOT_RUN：新设计自然对话场景 32 项，全部未执行。真实模型、真实供应商、真实浏览器三种验收模式均未启动。repair 目录另有 48 个未选择的测试文件，不将文件数量并入用例总数。未对整个仓库声称通过。

历史来源为 r12-logs；历史通过数不累计到本轮。自然度目前只有样本描述及待测判据，尚无可复现的全体评分。
