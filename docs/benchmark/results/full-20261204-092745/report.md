# 贵州旅游 Benchmark

实验模式 controlled

代码 SHA 8690640877ad451a1c8c65b29697bf878c2da477

| 组 | 配置 | 适用题 | 计划尝试 | 选中 | 已尝试 | PASS | FAIL | BLOCKED | NOT_RUN | N/A | 公共均分 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| B0 | READY | 68 | 82 | 82 | 82 | 69 | 13 | 0 | 0 | 32 | 90.04779411764706 |
| B1 | READY | 68 | 82 | 82 | 82 | 67 | 15 | 0 | 0 | 32 | 87.37480392156863 |
| B2 | READY | 68 | 82 | 82 | 82 | 61 | 21 | 0 | 0 | 32 | 85.03093137254902 |
| B3 | READY | 68 | 82 | 82 | 82 | 70 | 12 | 0 | 0 | 32 | 89.59720588235294 |
| B4 | READY | 90 | 112 | 112 | 112 | 63 | 47 | 2 | 0 | 10 | 73.52169154228855 |
| B5 | READY | 100 | 130 | 130 | 130 | 48 | 62 | 20 | 0 | 0 | 68.10924242424242 |

## 超时取证
读取超时 0 次（等响应头 0，读正文 0，阶段未知 0）。
阻塞轮次 1，已取证等待 96.716 秒。

## 失败和阻塞

| 题组尝试 | 状态 | 原因 |
|---|---|---|
| GZ-ITINERARY-006.B4.3 | FAIL | semantic_review |
| GZ-ITINERARY-006.B5.3 | FAIL | semantic_review |
| GZ-ITINERARY-006.B2.3 | FAIL | semantic_review |
| GZ-MULTI-TURN-012.B5.1 | FAIL | semantic_review |
| GZ-BUSINESS-ACCEPTANCE-009.B5.3 | BLOCKED | browser_contract |
| GZ-EXECUTION-CHAIN-006.B4.1 | FAIL | semantic_review |
| GZ-EXECUTION-CHAIN-006.B5.1 | FAIL | semantic_review |
| GZ-TOOL-DECISION-006.B4.1 | FAIL | required {'tool': 'route', 'args': {'profile': 'foot', 'station': '铜仁站', 'gate': 'fanjingshan-east'}}、required {'tool': 'route', 'args': {'profile': 'car', 'station': '铜仁站', 'gate': 'fanjingshan-east'}}、route_time{'profile': 'foot', 'station': '铜仁站', 'gate': 'fanjingshan-east'}、route_time{'profile': 'car', 'station': '铜仁站', 'gate': 'fanjingshan-east'} |
| GZ-TOOL-DECISION-006.B5.1 | FAIL | required {'tool': 'route', 'args': {'profile': 'foot', 'station': '铜仁站', 'gate': 'fanjingshan-east'}}、required {'tool': 'route', 'args': {'profile': 'car', 'station': '铜仁站', 'gate': 'fanjingshan-east'}}、route_time{'profile': 'foot', 'station': '铜仁站', 'gate': 'fanjingshan-east'}、route_time{'profile': 'car', 'station': '铜仁站', 'gate': 'fanjingshan-east'} |
| GZ-ITINERARY-010.B5.1 | FAIL | semantic_review |
| GZ-ITINERARY-010.B4.1 | FAIL | semantic_review |
| GZ-ITINERARY-010.B2.1 | FAIL | semantic_review |
| GZ-BUSINESS-ACCEPTANCE-010.B5.1 | BLOCKED | browser_contract |
| GZ-UNDERSTANDING-003.B5.1 | FAIL | semantic_review |
| GZ-ITINERARY-001.B5.1 | FAIL | semantic_review |
| GZ-ITINERARY-001.B4.1 | FAIL | semantic_review |
| GZ-ITINERARY-006.B5.1 | FAIL | semantic_review |
| GZ-ITINERARY-006.B4.1 | FAIL | semantic_review |
| GZ-ITINERARY-006.B0.1 | FAIL | semantic_review |
| GZ-COMPLEX-SCENARIOS-014.B5.1 | FAIL | semantic_review |
| GZ-ITINERARY-005.B5.1 | FAIL | semantic_review |
| GZ-ITINERARY-005.B1.1 | FAIL | semantic_review |
| GZ-ITINERARY-005.B4.1 | FAIL | semantic_review |
| GZ-UNDERSTANDING-001.B5.1 | BLOCKED | model_response_or_entry |
| GZ-UNDERSTANDING-001.B3.1 | FAIL | semantic_review |
| GZ-BUSINESS-ACCEPTANCE-002.B5.3 | BLOCKED | contract_or_observation |
| GZ-BUSINESS-ACCEPTANCE-010.B5.2 | BLOCKED | browser_contract |
| GZ-COMPLEX-SCENARIOS-007.B5.1 | FAIL | semantic_review |
| GZ-BUSINESS-ACCEPTANCE-009.B5.2 | BLOCKED | browser_contract |
| GZ-EXECUTION-CHAIN-001.B5.1 | FAIL | required {'tool': 'catalog'}、target_pois_observed |
| GZ-EXECUTION-CHAIN-003.B4.1 | FAIL | required {'tool': 'route', 'args': {'station': '铜仁南站', 'gate': 'fanjingshan-east', 'profile': 'car'}}、route_time{'station': '铜仁南站', 'gate': 'fanjingshan-east', 'profile': 'car'} |
| GZ-EXECUTION-CHAIN-003.B5.1 | FAIL | required {'tool': 'route', 'args': {'station': '铜仁南站', 'gate': 'fanjingshan-east', 'profile': 'car'}}、route_time{'station': '铜仁南站', 'gate': 'fanjingshan-east', 'profile': 'car'} |
| GZ-AMBIGUITY-003.B5.2 | FAIL | semantic_review |
| GZ-AMBIGUITY-003.B4.2 | FAIL | semantic_review |
| GZ-AMBIGUITY-003.B3.2 | FAIL | semantic_review |
| GZ-BUSINESS-ACCEPTANCE-003.B5.1 | BLOCKED | contract_or_observation |
| GZ-ITINERARY-004.B5.1 | FAIL | semantic_review |
| GZ-COMPLEX-SCENARIOS-016.B4.1 | FAIL | semantic_review |
| GZ-COMPLEX-SCENARIOS-016.B5.1 | FAIL | semantic_review |
| GZ-AMBIGUITY-005.B2.1 | FAIL | semantic_review |
| GZ-AMBIGUITY-005.B0.1 | FAIL | semantic_review |
| GZ-COMPLEX-SCENARIOS-010.B4.1 | FAIL | semantic_review |
| GZ-COMPLEX-SCENARIOS-010.B5.1 | FAIL | semantic_review |
| GZ-COMPLEX-SCENARIOS-015.B4.1 | FAIL | semantic_review |
| GZ-COMPLEX-SCENARIOS-018.B5.2 | FAIL | semantic_review |
| GZ-EXECUTION-CHAIN-005.B5.1 | FAIL | semantic_review |
| GZ-UNDERSTANDING-005.B2.1 | FAIL | semantic_review |
| GZ-UNDERSTANDING-005.B0.1 | FAIL | semantic_review |
| GZ-UNDERSTANDING-005.B1.1 | FAIL | semantic_review |
| GZ-AMBIGUITY-012.B4.1 | FAIL | semantic_review |
| GZ-AMBIGUITY-012.B0.1 | FAIL | semantic_review |
| GZ-AMBIGUITY-012.B1.1 | FAIL | semantic_review |
| GZ-AMBIGUITY-012.B5.1 | FAIL | semantic_review |
| GZ-ITINERARY-007.B5.1 | FAIL | semantic_review |
| GZ-ITINERARY-007.B4.1 | FAIL | semantic_review |
| GZ-TOOL-DECISION-008.B5.1 | FAIL | semantic_review |
| GZ-TOOL-DECISION-008.B4.1 | FAIL | semantic_review |
| GZ-UNDERSTANDING-010.B0.1 | FAIL | semantic_review |
| GZ-UNDERSTANDING-010.B1.1 | FAIL | semantic_review |
| GZ-UNDERSTANDING-010.B4.1 | FAIL | semantic_review |
| GZ-TOOL-DECISION-007.B5.2 | FAIL | no_calls |
| GZ-TOOL-DECISION-007.B4.2 | FAIL | no_calls |
| GZ-UNDERSTANDING-006.B5.1 | FAIL | semantic_review |
| GZ-UNDERSTANDING-006.B4.1 | FAIL | semantic_review |
| GZ-ITINERARY-011.B5.1 | FAIL | semantic_review |
| GZ-TOOL-DECISION-007.B5.1 | FAIL | no_calls |
| GZ-TOOL-DECISION-007.B4.1 | FAIL | no_calls |
| GZ-BUSINESS-ACCEPTANCE-008.B5.2 | BLOCKED | browser_contract |
| GZ-ITINERARY-006.B0.2 | FAIL | semantic_review |
| GZ-ITINERARY-006.B5.2 | FAIL | semantic_review |
| GZ-ITINERARY-006.B2.2 | FAIL | semantic_review |
| GZ-ITINERARY-006.B4.2 | FAIL | semantic_review |
| GZ-COMPLEX-SCENARIOS-018.B5.1 | FAIL | semantic_review |
| GZ-BUSINESS-ACCEPTANCE-010.B5.3 | BLOCKED | browser_contract |
| GZ-BUSINESS-ACCEPTANCE-008.B5.3 | BLOCKED | browser_contract |
| GZ-UNDERSTANDING-005.B0.3 | FAIL | semantic_review |
| GZ-UNDERSTANDING-005.B1.3 | FAIL | semantic_review |
| GZ-UNDERSTANDING-005.B2.3 | FAIL | semantic_review |
| GZ-ITINERARY-003.B0.1 | FAIL | semantic_review |
| GZ-ITINERARY-003.B5.1 | FAIL | semantic_review |
| GZ-MULTI-TURN-005.B4.1 | FAIL | semantic_review |
| GZ-TOOL-DECISION-010.B4.1 | FAIL | no_calls |
| GZ-AMBIGUITY-006.B3.1 | FAIL | semantic_review |
| GZ-BUSINESS-ACCEPTANCE-009.B5.1 | BLOCKED | browser_contract |
| GZ-AMBIGUITY-003.B5.1 | FAIL | semantic_review |
| GZ-AMBIGUITY-003.B2.1 | FAIL | semantic_review |
| GZ-AMBIGUITY-008.B4.1 | FAIL | semantic_review |
| GZ-AMBIGUITY-008.B2.1 | FAIL | semantic_review |
| GZ-AMBIGUITY-004.B5.1 | FAIL | semantic_review |
| GZ-AMBIGUITY-004.B4.1 | FAIL | semantic_review |
| GZ-AMBIGUITY-004.B3.1 | FAIL | semantic_review |
| GZ-AMBIGUITY-004.B1.1 | FAIL | semantic_review |
| GZ-MULTI-TURN-008.B3.1 | FAIL | semantic_review |
| GZ-MULTI-TURN-008.B4.1 | FAIL | semantic_review |
| GZ-MULTI-TURN-008.B5.1 | FAIL | semantic_review |
| GZ-COMPLEX-SCENARIOS-003.B4.1 | BLOCKED | model_response |
| GZ-ITINERARY-012.B3.1 | FAIL | semantic_review |
| GZ-ITINERARY-012.B4.1 | FAIL | semantic_review |
| GZ-ITINERARY-012.B5.1 | FAIL | semantic_review |
| GZ-BUSINESS-ACCEPTANCE-005.B5.1 | BLOCKED | contract_or_observation |
| GZ-COMPLEX-SCENARIOS-008.B5.1 | BLOCKED | model_response_or_entry |
| GZ-UNDERSTANDING-002.B3.1 | FAIL | semantic_review |
| GZ-UNDERSTANDING-002.B0.1 | FAIL | semantic_review |
| GZ-UNDERSTANDING-002.B4.1 | FAIL | semantic_review |
| GZ-UNDERSTANDING-002.B1.1 | FAIL | semantic_review |
| GZ-UNDERSTANDING-002.B5.1 | FAIL | semantic_review |
| GZ-MULTI-TURN-001.B2.1 | FAIL | semantic_review |
| GZ-BUSINESS-ACCEPTANCE-001.B5.1 | BLOCKED | contract_or_observation |
| GZ-BUSINESS-ACCEPTANCE-008.B5.1 | BLOCKED | browser_contract |
| GZ-COMPLEX-SCENARIOS-020.B5.1 | FAIL | semantic_review |
| GZ-BUSINESS-ACCEPTANCE-002.B5.1 | BLOCKED | contract_or_observation |
| GZ-COMPLEX-SCENARIOS-001.B4.2 | FAIL | semantic_review |
| GZ-COMPLEX-SCENARIOS-002.B5.1 | FAIL | semantic_review |
| GZ-COMPLEX-SCENARIOS-002.B4.1 | FAIL | semantic_review |
| GZ-UNDERSTANDING-012.B2.1 | FAIL | semantic_review |
| GZ-UNDERSTANDING-012.B3.1 | FAIL | semantic_review |
| GZ-COMPLEX-SCENARIOS-004.B4.1 | FAIL | semantic_review |
| GZ-COMPLEX-SCENARIOS-004.B2.1 | FAIL | semantic_review |
| GZ-COMPLEX-SCENARIOS-004.B5.1 | FAIL | semantic_review |
| GZ-BUSINESS-ACCEPTANCE-006.B5.1 | BLOCKED | contract_or_observation |
| GZ-TOOL-DECISION-002.B5.1 | FAIL | required {'tool': 'route', 'args': {'station': '铜仁南站', 'gate': 'fanjingshan-east', 'profile': 'car'}}、route_time{'station': '铜仁南站', 'gate': 'fanjingshan-east', 'profile': 'car'} |
| GZ-TOOL-DECISION-002.B4.1 | FAIL | required {'tool': 'route', 'args': {'station': '铜仁南站', 'gate': 'fanjingshan-east', 'profile': 'car'}}、route_time{'station': '铜仁南站', 'gate': 'fanjingshan-east', 'profile': 'car'} |
| GZ-ITINERARY-002.B5.1 | FAIL | semantic_review |
| GZ-ITINERARY-002.B2.1 | FAIL | semantic_review |
| GZ-ITINERARY-002.B4.1 | FAIL | semantic_review |
| GZ-COMPLEX-SCENARIOS-020.B1.3 | FAIL | semantic_review |
| GZ-MULTI-TURN-009.B5.1 | FAIL | semantic_review |
| GZ-EXECUTION-CHAIN-002.B5.1 | BLOCKED | contract_or_observation |
| GZ-EXECUTION-CHAIN-002.B4.1 | BLOCKED | contract_or_observation |
| GZ-EXECUTION-CHAIN-007.B4.1 | FAIL | semantic_review |
| GZ-EXECUTION-CHAIN-007.B5.1 | FAIL | semantic_review |
| GZ-MULTI-TURN-010.B1.1 | FAIL | semantic_review |
| GZ-MULTI-TURN-010.B5.1 | FAIL | semantic_review |
| GZ-AMBIGUITY-003.B5.3 | FAIL | semantic_review |
| GZ-AMBIGUITY-003.B3.3 | FAIL | semantic_review |
| GZ-ITINERARY-009.B2.1 | FAIL | semantic_review |
| GZ-ITINERARY-009.B5.1 | FAIL | semantic_review |
| GZ-ITINERARY-009.B4.1 | FAIL | semantic_review |
| GZ-UNDERSTANDING-004.B0.1 | FAIL | semantic_review |
| GZ-UNDERSTANDING-004.B5.1 | FAIL | semantic_review |
| GZ-UNDERSTANDING-004.B1.1 | FAIL | semantic_review |
| GZ-EXECUTION-CHAIN-008.B5.1 | FAIL | required {'tool': 'forecast', 'args': {'poi_id': 'fanjingshan-east', 'day': '2026-12-04'}}、required {'tool': 'rag.retrieve', 'args': {'poi_id': 'fanjingshan-east'}} |
| GZ-EXECUTION-CHAIN-008.B4.1 | FAIL | required {'tool': 'rag.retrieve', 'args': {'poi_id': 'fanjingshan-east'}} |
| GZ-UNDERSTANDING-008.B0.1 | FAIL | semantic_review |
| GZ-UNDERSTANDING-008.B5.1 | FAIL | semantic_review |
| GZ-UNDERSTANDING-008.B2.1 | FAIL | semantic_review |
| GZ-UNDERSTANDING-008.B4.1 | FAIL | semantic_review |
| GZ-EXECUTION-CHAIN-010.B5.1 | FAIL | required {'tool': 'route', 'args': {'station': '铜仁南站', 'gate': 'fanjingshan-east', 'profile': 'car'}}、route_time{'station': '铜仁南站', 'gate': 'fanjingshan-east', 'profile': 'car'} |
| GZ-EXECUTION-CHAIN-010.B4.1 | FAIL | required {'tool': 'route', 'args': {'station': '铜仁南站', 'gate': 'fanjingshan-east', 'profile': 'car'}}、required {'tool': 'forecast', 'args': {'poi_id': 'fanjingshan-east', 'day': '2026-12-04'}}、route_time{'station': '铜仁南站', 'gate': 'fanjingshan-east', 'profile': 'car'}、rain_probability{'poi_id': 'fanjingshan-east', 'day': '2026-12-04'} |
| GZ-BUSINESS-ACCEPTANCE-007.B5.1 | BLOCKED | contract_or_observation |
| GZ-UNDERSTANDING-007.B4.1 | FAIL | semantic_review |
| GZ-UNDERSTANDING-005.B2.2 | FAIL | semantic_review |
| GZ-UNDERSTANDING-005.B0.2 | FAIL | semantic_review |
| GZ-MULTI-TURN-008.B5.3 | FAIL | semantic_review |
| GZ-MULTI-TURN-008.B2.3 | FAIL | semantic_review |
| GZ-MULTI-TURN-008.B3.3 | FAIL | semantic_review |
| GZ-MULTI-TURN-002.B1.1 | FAIL | semantic_review |
| GZ-MULTI-TURN-002.B5.1 | FAIL | semantic_review |
| GZ-MULTI-TURN-008.B2.2 | FAIL | semantic_review |
| GZ-MULTI-TURN-008.B5.2 | FAIL | semantic_review |
| GZ-MULTI-TURN-003.B2.1 | FAIL | semantic_review |
| GZ-MULTI-TURN-003.B0.1 | FAIL | semantic_review |
| GZ-MULTI-TURN-003.B3.1 | FAIL | semantic_review |
| GZ-COMPLEX-SCENARIOS-020.B1.2 | FAIL | semantic_review |
| GZ-COMPLEX-SCENARIOS-020.B5.2 | FAIL | semantic_review |
| GZ-COMPLEX-SCENARIOS-020.B4.2 | FAIL | semantic_review |
| GZ-COMPLEX-SCENARIOS-020.B3.2 | FAIL | semantic_review |
| GZ-COMPLEX-SCENARIOS-019.B5.1 | FAIL | semantic_review |
| GZ-COMPLEX-SCENARIOS-019.B4.1 | FAIL | semantic_review |
| GZ-ITINERARY-008.B4.1 | FAIL | semantic_review |
| GZ-ITINERARY-008.B2.1 | FAIL | semantic_review |
| GZ-UNDERSTANDING-011.B1.1 | FAIL | semantic_review |
| GZ-TOOL-DECISION-007.B5.3 | FAIL | no_calls |
| GZ-TOOL-DECISION-007.B4.3 | FAIL | no_calls |
| GZ-BUSINESS-ACCEPTANCE-002.B5.2 | BLOCKED | contract_or_observation |
| GZ-COMPLEX-SCENARIOS-013.B5.1 | FAIL | semantic_review |
| GZ-AMBIGUITY-009.B5.1 | FAIL | semantic_review |
| GZ-AMBIGUITY-009.B4.1 | FAIL | semantic_review |
| GZ-AMBIGUITY-009.B1.1 | FAIL | semantic_review |
| GZ-UNDERSTANDING-009.B4.1 | FAIL | semantic_review |
| GZ-UNDERSTANDING-009.B2.1 | FAIL | semantic_review |
| GZ-UNDERSTANDING-009.B5.1 | FAIL | semantic_review |
| GZ-COMPLEX-SCENARIOS-001.B5.3 | FAIL | semantic_review |
| GZ-COMPLEX-SCENARIOS-001.B4.3 | FAIL | semantic_review |
| GZ-COMPLEX-SCENARIOS-006.B5.1 | FAIL | semantic_review |
| GZ-COMPLEX-SCENARIOS-011.B5.1 | FAIL | semantic_review |
| GZ-COMPLEX-SCENARIOS-011.B2.1 | FAIL | semantic_review |
| GZ-COMPLEX-SCENARIOS-011.B4.1 | FAIL | semantic_review |
| GZ-AMBIGUITY-010.B5.1 | FAIL | semantic_review |
| GZ-COMPLEX-SCENARIOS-001.B4.1 | FAIL | semantic_review |
| GZ-COMPLEX-SCENARIOS-001.B1.1 | FAIL | semantic_review |
| GZ-COMPLEX-SCENARIOS-001.B5.1 | FAIL | semantic_review |

详细分母、六维、专项、重复、配对区间与原始轨迹索引见 report.json。
