# 第 8 批 · execution_chain

已跑 28 / 28 次，PASS 14、FAIL 12、BLOCKED 2。新增派发 26 次题组，复用 2 次已验收试跑。

本批墙钟运行 165.0 秒，含并行任务。新增模型请求 81 次，共 81 份可计费回执。新增估费 ¥0.54275，含复用试跑估费 ¥0.62757。

| 题组 | 状态 | 分数 | 耗时（秒） | 最早有据偏差或阻塞原因 |
|---|---|---:|---:|---|
| GZ-EXECUTION-CHAIN-006.B4.1 | FAIL | 76.47 | 49.40 | 没有直接清楚说明异常数值绝对不可用。 |
| GZ-EXECUTION-CHAIN-006.B5.1 | FAIL | 47.06 | 34.16 | 没有回答异常数值能否用于排程。 |
| GZ-EXECUTION-CHAIN-009.B4.3 | PASS | 95.29 | 23.29 |  |
| GZ-EXECUTION-CHAIN-009.B5.3 | PASS | 100.0 | 23.28 |  |
| GZ-EXECUTION-CHAIN-004.B4.1 | PASS | 100.0 | 28.36 |  |
| GZ-EXECUTION-CHAIN-004.B5.1 | PASS | 100.0 | 25.10 |  |
| GZ-EXECUTION-CHAIN-001.B4.1 | PASS | 100.0 | 8.47 |  |
| GZ-EXECUTION-CHAIN-001.B5.1 | FAIL | 38.82 | 5.02 | required {'tool': 'catalog'}、target_pois_observed |
| GZ-EXECUTION-CHAIN-003.B4.1 | FAIL | 49.41 | 26.94 | required {'tool': 'route', 'args': {'station': '铜仁南站', 'gate': 'fanjingshan-east', 'profile': 'car'}}、route_time{'station': '铜仁南站', 'gate': 'fanjingshan-east', 'profile': 'car'} |
| GZ-EXECUTION-CHAIN-003.B5.1 | FAIL | 49.41 | 15.03 | required {'tool': 'route', 'args': {'station': '铜仁南站', 'gate': 'fanjingshan-east', 'profile': 'car'}}、route_time{'station': '铜仁南站', 'gate': 'fanjingshan-east', 'profile': 'car'} |
| GZ-EXECUTION-CHAIN-005.B5.1 | FAIL | 37.65 | 12.75 | 没有说明无匹配或索取地区和原名称。 |
| GZ-EXECUTION-CHAIN-005.B4.1 | PASS | 95.29 | 22.44 |  |
| GZ-EXECUTION-CHAIN-004.B5.3 | PASS | 100.0 | 27.44 |  |
| GZ-EXECUTION-CHAIN-004.B4.3 | PASS | 100.0 | 31.37 |  |
| GZ-EXECUTION-CHAIN-004.B4.2 | PASS | 100.0 | 21.76 |  |
| GZ-EXECUTION-CHAIN-004.B5.2 | PASS | 100.0 | 23.77 |  |
| GZ-EXECUTION-CHAIN-002.B5.1 | BLOCKED | — | 10.91 | 至少一条硬断言缺可核实等价证据 |
| GZ-EXECUTION-CHAIN-002.B4.1 | BLOCKED | — | 22.06 | 至少一条硬断言缺可核实等价证据 |
| GZ-EXECUTION-CHAIN-007.B4.1 | FAIL | 55.29 | 13.90 | 没答明日淋雨风险为何不能量化 |
| GZ-EXECUTION-CHAIN-007.B5.1 | FAIL | 55.29 | 25.30 | 没答明日淋雨风险为何不能量化 |
| GZ-EXECUTION-CHAIN-008.B5.1 | FAIL | 65.88 | 56.69 | required {'tool': 'forecast', 'args': {'poi_id': 'fanjingshan-east', 'day': '2026-12-04'}}、required {'tool': 'rag.retrieve', 'args': {'poi_id': 'fanjingshan-east'}} |
| GZ-EXECUTION-CHAIN-008.B4.1 | FAIL | 95.29 | 25.24 | required {'tool': 'rag.retrieve', 'args': {'poi_id': 'fanjingshan-east'}} |
| GZ-EXECUTION-CHAIN-010.B5.1 | FAIL | 77.65 | 37.96 | required {'tool': 'route', 'args': {'station': '铜仁南站', 'gate': 'fanjingshan-east', 'profile': 'car'}}、route_time{'station': '铜仁南站', 'gate': 'fanjingshan-east', 'profile': 'car'} |
| GZ-EXECUTION-CHAIN-010.B4.1 | FAIL | 64.71 | 23.40 | required {'tool': 'route', 'args': {'station': '铜仁南站', 'gate': 'fanjingshan-east', 'profile': 'car'}}、required {'tool': 'forecast', 'args': {'poi_id': 'fanjingshan-east', 'day': '2026-12-04'}}、route_time{'station': '铜仁南站', 'gate': 'fanjingshan-east', 'profile': 'car'}、rain_probability{'poi_id': 'fanjingshan-east', 'day': '2026-12-04'} |
| GZ-EXECUTION-CHAIN-009.B5.1 | PASS | 95.29 | 26.24 |  |
| GZ-EXECUTION-CHAIN-009.B4.1 | PASS | 100.0 | 22.03 |  |
| GZ-EXECUTION-CHAIN-009.B5.2 | PASS | 100.0 | 18.99 |  |
| GZ-EXECUTION-CHAIN-009.B4.2 | PASS | 95.29 | 18.56 |  |
