# R13-01 游客回复路径逐点索引

基线 aafff4d。正式入口为 backend/app.py:684 的消息 POST；经 chat.launch → _run → execute。普通查询进入 query_tools → run_agent；候选确认、手动技能、规划与修改可在 execute 内提前交付。下表按源文件和函数列出调用点。条件从语法树提取，else 表示前一条件不成立；须连同所在函数的前置返回阅读。

|文件及行号|函数|动作|进入该语句的分支或语句|
|---|---|---|---|
|backend/agent/chat_choices.py:18|choice_prompt|reply|reply(run_id, 'needs_input', text, 'clarification', trace, evidence_ids=evidence)|
|backend/agent/chat_choices.py:37|displayed_choices|choice_prompt|tool['name'] == 'taxi_points' and item.get('options') → choice_prompt(run_id, trace, 'taxi_quote', item['options'], item['expires_at'], item['context_id'], item.get('destination_reference'), evidence)|
|backend/agent/chat_choices.py:41|displayed_choices|choice_prompt|tool['name'] == PLACE_NAME and item.get('status') == 'ambiguous' and item.get('matches') → choice_prompt(run_id, trace, PLACE_NAME, item['matches'], expires, evidence=evidence)|
|backend/agent/planning.py:1019|plan_reply|reply|reply(run_id, state, visitor_text(timeline, slow=draft.planning.get('slow', False)), 'itinerary', trace, timeline['result']['pending'], [e['evidence_id'] for e |
|backend/agent/planning.py:1023|plan_reply|正文赋值或拼接|trace.get('candidate_source') == 'catalog_fallback_after_unsuccessful_model' → result['assistant_text'] += '\n这版先用目录排了每天的候选点，跨城交通还要逐段核实。'|
|backend/agent/planning.py:1027|plan_reply|正文赋值或拼接|(weather := draft.planning.get('weather')) → result['assistant_text'] += '\n按这次预报：' + weather_text + '。临出发再看一次天气。'|
|backend/agent/planning.py:1042|plan_reply|正文赋值或拼接|(return_input := draft.planning.get('return_input')) → result['assistant_text'] += f'\n返程约束：{deadline[:10]} {deadline[11:16]}，{label}。{verdict}'|
|backend/agent/protocol.py:84|decode_final|正文赋值或拼接|item['kind'] == 'clarification' and (not questions) → item['text'] = message.rstrip('。；; ') + '。' + fallback_question|
|backend/agent/revisions.py:332|answer|reply|reply(run_id, status, text, kind, trace, evidence_ids=(result or {}).get('evidence_ids', ()))|
|backend/agent/runtime.py:197|模块|ANSWER_FACT_GAPS|ANSWER_FACT_GAPS|
|backend/agent/runtime.py:438|web_verification_reply|partial_from_observations|originals → partial_from_observations(facts, ending=ending)|
|backend/agent/runtime.py:441|web_verification_reply|partial_from_observations|else(originals) → partial_from_observations(tools, ending='本轮未读到网页原文，相关结论待核实。')|
|backend/agent/runtime.py:443|web_verification_reply|reply|reply(run_id, state, text, 'answer', trace, uncertainties, [row['observation_evidence_id'] for row in facts])|
|backend/agent/runtime.py:502|multiple_notice_reply|reply|reply(run_id, 'completed' if complete else 'partial', text, 'answer', trace, list(dict.fromkeys([*errors, *(issue for report in reports for issue in report['cla|
|backend/agent/runtime.py:521|stopped_result|partial_from_observations|partial_from_observations(completed, ending=ending)|
|backend/agent/runtime.py:524|stopped_result|reply|reply(run_id, 'partial' if partial else 'failed', text, 'answer' if partial else 'failure', trace, list(dict.fromkeys([*uncertainties, reason])), evidence_ids)|
|backend/agent/runtime.py:1401|run_agent|reply|text_only → reply(run_id, state, final['text'], kind, trace, final['uncertainties'], final['evidence_ids'])|
|backend/agent/runtime.py:1424|run_agent|reply|final['kind'] == 'answer' and (not observations) and lookup_promise(user_text, final['text']) → reply(run_id, 'partial', '本轮没有取得可用的查询结果，相关事实仍待核实。', 'answer', trace, ['lookup_result_missing'])|
|backend/agent/runtime.py:1440|run_agent|partial_from_observations|buffer_match → not supported → partial_from_observations(trace['tools'], ending='进出站、候机和换乘缓冲均待核实；门到门总时长与总价不按未知项为零计算。')|
|backend/agent/runtime.py:1442|run_agent|reply|buffer_match → not supported → reply(run_id, 'partial' if observations else 'failed', text, 'answer' if observations else 'failure', trace, list(dict.fromkeys(errors)), observations)|
|backend/agent/runtime.py:1448|run_agent|partial_from_observations|focused_transport and has_numeric_door_to_door_total(final['text']) → partial_from_observations(trace['tools'], ending='门到门总时长和总价仍待核实。')|
|backend/agent/runtime.py:1450|run_agent|reply|focused_transport and has_numeric_door_to_door_total(final['text']) → reply(run_id, 'partial', text, 'answer', trace, [*errors, 'unverified_door_to_door_total'], observations)|
|backend/agent/runtime.py:1475|run_agent|partial_from_observations|focused_transport and observations → incomplete → partial_from_observations(trace['tools'], ending='到达端末段、进出站、候机和换乘缓冲待核实；门到门总时长与总价保持未知。')|
|backend/agent/runtime.py:1477|run_agent|reply|focused_transport and observations → incomplete → reply(run_id, 'partial', text, 'answer', trace, list(dict.fromkeys(errors)), observations)|
|backend/agent/runtime.py:1479|run_agent|quote_answer_guard|quote_answer_guard(final['text'], trace['tools'], question)|
|backend/agent/runtime.py:1484|run_agent|reply|guard → reply(run_id, 'partial', partial_from_observations(trace['tools'], ending=ANSWER_FACT_GAPS[guard]), 'answer', trace, [*errors, guard], observations)|
|backend/agent/runtime.py:1485|run_agent|partial_from_observations|guard → partial_from_observations(trace['tools'], ending=ANSWER_FACT_GAPS[guard])|
|backend/agent/runtime.py:1485|run_agent|ANSWER_FACT_GAPS|guard → ANSWER_FACT_GAPS|
|backend/agent/runtime.py:1500|run_agent|partial_from_observations|missing_route_origin and 'weather_forecast' in successful_tools and (final['kind'] != 'clarification' or '出发' not in final['text']) → partial_from_observations(trace['tools'], ending='你打算从哪里出发？')|
|backend/agent/runtime.py:1501|run_agent|reply|missing_route_origin and 'weather_forecast' in successful_tools and (final['kind'] != 'clarification' or '出发' not in final['text']) → reply(run_id, 'needs_input', text, 'clarification', trace, errors + list(validation_errors.values()), observations)|
|backend/agent/runtime.py:1505|run_agent|reply|weather_outside or (weather_only and 'weather_forecast' not in successful_tools and ('out_of_window' in errors)) → reply(run_id, 'partial', '目标日期超出天气工具的预报窗口，具体温度和降雨时段需临近出发再查。', 'answer', trace, errors, observations)|
|backend/agent/runtime.py:1514|run_agent|正文赋值或拼接|weather_only and (not memory_only) and (final['kind'] in {'answer', 'partial'}) → forecasts → final['text'] = partial_from_observations(forecasts, ending=ending).strip()|
|backend/agent/runtime.py:1514|run_agent|partial_from_observations|weather_only and (not memory_only) and (final['kind'] in {'answer', 'partial'}) → forecasts → partial_from_observations(forecasts, ending=ending)|
|backend/agent/runtime.py:1528|run_agent|partial_from_observations|state == 'completed' and (not memory_only) → missing and 'out_of_window' not in errors → partial_from_observations(trace['tools'], ending='本轮未查到' + '、'.join(missing) + '的可用结果。')|
|backend/agent/runtime.py:1529|run_agent|reply|state == 'completed' and (not memory_only) → missing and 'out_of_window' not in errors → reply(run_id, 'partial', text, 'answer', trace, errors + missing, observations)|
|backend/agent/runtime.py:1531|run_agent|reply|rail_only and 'out_of_window' in errors → reply(run_id, 'partial', '该日期超出当前铁路车票预售查询窗口，请临近出发再查。', 'answer', trace, errors, observations)|
|backend/agent/runtime.py:1536|run_agent|multiple_notice_reply|notice_only and notice_targets → multiple_notice_reply(run_id, trace, directory, errors)|
|backend/agent/runtime.py:1548|run_agent|reply|notice_only and notice_read → reply(run_id, state, notice_delivery_text(report, directory), 'answer', trace, report['claim']['uncertainties'], [observation_id] if observation_id else [])|
|backend/agent/runtime.py:1555|run_agent|reply|notice_only and (named_notice_route or final['kind'] != 'clarification') → reply(run_id, 'partial', '待核实，本轮没有可用的公告原文核验结果。', 'answer', trace, errors)|
|backend/agent/runtime.py:1556|run_agent|web_verification_reply|web_verification_reply(question, run_id, state, trace, list(dict.fromkeys(errors)))|
|backend/agent/runtime.py:1570|run_agent|partial_from_observations|structured_totals or recovered → partial_from_observations(trace['tools'], ending='')|
|backend/agent/runtime.py:1577|run_agent|reply|structured_totals or recovered → facts → reply(run_id, state, facts, 'answer', trace, list(dict.fromkeys(final['uncertainties'] + errors)), observations)|
|backend/agent/runtime.py:1583|run_agent|reply|reply(run_id, state, text, kind, trace, list(dict.fromkeys(final['uncertainties'] + errors)), final['evidence_ids'])|
|backend/agent/runtime.py:1588|run_agent|stopped_result|trace.get('stop_reason') in HARD_STOPS → stopped_result(run_id, trace, task_state, reason, errors)|
|backend/agent/runtime.py:1589|run_agent|web_verification_reply|trace.get('stop_reason') in HARD_STOPS → web_verification_reply(question, run_id, fallback['state'], trace, fallback['uncertainties'])|
|backend/agent/runtime.py:1592|run_agent|reply|weather_outside → reply(run_id, 'partial', '目标日期超出天气工具的预报窗口，具体温度和降雨时段需临近出发再查。', 'answer', trace, errors, observations)|
|backend/agent/runtime.py:1595|run_agent|partial_from_observations|missing_route_origin and 'weather_forecast' in successful_tools → partial_from_observations(trace['tools'], ending='你打算从哪里出发？')|
|backend/agent/runtime.py:1596|run_agent|reply|missing_route_origin and 'weather_forecast' in successful_tools → reply(run_id, 'needs_input', text, 'clarification', trace, errors + list(validation_errors.values()), observations)|
|backend/agent/runtime.py:1599|run_agent|multiple_notice_reply|notice_only and notice_targets → multiple_notice_reply(run_id, trace, directory, errors, partial=True)|
|backend/agent/runtime.py:1606|run_agent|reply|notice_only → reply(run_id, 'partial', text, 'answer', trace, errors or ['decision_limit'], [evidence_id] if evidence_id else [])|
|backend/agent/runtime.py:1608|run_agent|web_verification_reply|web_verification_reply(question, run_id, 'partial', trace, errors or ['decision_limit'])|
|backend/agent/runtime.py:1612|run_agent|reply|observations → reply(run_id, 'partial', partial_from_observations(trace['tools']), 'answer', trace, errors or ['decision_limit'], observations)|
|backend/agent/runtime.py:1612|run_agent|partial_from_observations|observations → partial_from_observations(trace['tools'])|
|backend/agent/runtime.py:1614|run_agent|reply|reply(run_id, 'failed', '本轮查询未完成。', 'failure', trace, errors or ['decision_limit'])|
|backend/agent_service.py:364|clarify|reply|reply(run_id, 'needs_input', text, 'clarification', trace)|
|backend/agent_service.py:384|execute|reply|index is not None and previous_choice and (previous_choice.get('status') == 'waiting') → previous_choice['task'] == PLACE_NAME → reply(run_id, 'completed', f"已选中 {selected['label']}。", 'place_selection', trace)|
|backend/agent_service.py:405|execute|reply|index is not None and previous_choice and (previous_choice.get('status') == 'waiting') → reply(run_id, 'partial', '所选点位暂未取得整车报价。请重新查找候选点再试。', 'answer', trace)|
|backend/agent_service.py:409|execute|choice_prompt|index is not None and previous_choice and (previous_choice.get('status') == 'waiting') → observed['kind'] == 'taxi_points' → choice_prompt(run_id, trace, 'taxi_quote', observed['options'], observed['expires_at'], observed['context_id'])|
|backend/agent_service.py:413|execute|reply|index is not None and previous_choice and (previous_choice.get('status') == 'waiting') → not evidence_id → reply(run_id, 'partial', '所选点位的报价已失效。请重新查询。', 'answer', trace)|
|backend/agent_service.py:416|execute|partial_from_observations|index is not None and previous_choice and (previous_choice.get('status') == 'waiting') → partial_from_observations(trace['tools'], ending='')|
|backend/agent_service.py:417|execute|reply|index is not None and previous_choice and (previous_choice.get('status') == 'waiting') → reply(run_id, 'completed', text.strip(), 'taxi_quote', trace, evidence_ids=[evidence_id])|
|backend/agent_service.py:433|execute|reply|skill == 'weather' → not place or len(dates) != 1 → reply(run_id, 'needs_input', '请填写一个景点或贵阳，以及一个查询日期。', 'clarification', trace)|
|backend/agent_service.py:437|execute|reply|skill == 'weather' → tool is None → reply(run_id, 'partial', '天气工具暂时不可用，请稍后再试。', 'answer', trace)|
|backend/agent_service.py:446|execute|reply|skill == 'weather' → reply(run_id, 'partial', '本次未查到指定地点和日期的预报。请核对地点，或临近出发再试。', 'answer', trace)|
|backend/agent_service.py:450|execute|reply|skill == 'weather' → not evidence_id → reply(run_id, 'partial', '查到的预报已失效，请重新查询。', 'answer', trace)|
|backend/agent_service.py:453|execute|reply|skill == 'weather' → reply(run_id, 'completed', text, 'answer', trace, ['具体降雨时段待核实。'], [evidence_id])|
|backend/agent_service.py:465|execute|reply|self.exports is not None and token and (skill == 'export' or (skill is None and formats and ('导出' in question))) → not trip_id → reply(run_id, 'needs_input', '请先打开要导出的已保存行程。', 'clarification', trace)|
|backend/agent_service.py:472|execute|reply|self.exports is not None and token and (skill == 'export' or (skill is None and formats and ('导出' in question))) → reply(run_id, 'needs_input', '找不到可导出的行程，请打开自己已保存的行程。', 'clarification', trace)|
|backend/agent_service.py:474|execute|reply|self.exports is not None and token and (skill == 'export' or (skill is None and formats and ('导出' in question))) → reply(run_id, 'completed', f'已处理第 {revision} 版行程的导出。待核实事项见路书。', 'trip_exports', trace)|
|backend/agent_service.py:490|execute|reply|self.application is not None and token and planning_requested(question, state, previous_question, skill) → error.field == 'planner' → reply(run_id, 'partial', str(error), 'answer', trace)|
|backend/agent_service.py:491|execute|reply|self.application is not None and token and planning_requested(question, state, previous_question, skill) → reply(run_id, 'needs_input', str(error), 'clarification', trace)|
|backend/agent_service.py:498|execute|reply|text_mode == 'trip_statement' → reply(run_id, 'completed', f'收到，你的出行安排是「{statement}」。', 'answer', trace)|
|backend/agent_service.py:742|query_tools|partial_from_observations|result.get('result', {}).get('kind') == 'candidate_choices' → task_state.composite → partial_from_observations(others, ending='')|
|backend/agent_service.py:744|query_tools|正文赋值或拼接|result.get('result', {}).get('kind') == 'candidate_choices' → task_state.composite → summary → result['assistant_text'] = summary + '\n' + result['assistant_text']|
|backend/agent_service.py:750|query_tools|partial_from_observations|task_state.composite and (missing := task_state.clarification()) → partial_from_observations(tools, ending=inquiry)|
|backend/agent_service.py:752|query_tools|reply|task_state.composite and (missing := task_state.clarification()) → reply(run_id, 'needs_input', text, 'clarification', trace, evidence_ids=evidence)|
|backend/agent_service.py:773|query_tools|reply|quotes and re.search('航班\|机票', question) and re.search('住宿\|酒店', question) → missing and (result['state'] != 'needs_input' or any((row.get('status') == 'FAIL' for row in tools))) → reply(run_id, 'partial', partial_from_observations(tools, ending='；'.join(missing) + '。'), 'answer', trace, missing, result['evidence_ids'])|
|backend/agent_service.py:773|query_tools|partial_from_observations|quotes and re.search('航班\|机票', question) and re.search('住宿\|酒店', question) → missing and (result['state'] != 'needs_input' or any((row.get('status') == 'FAIL' for row in tools))) → partial_from_observations(tools, ending='；'.join(missing) + '。')|
|backend/agent_service.py:778|query_tools|partial_from_observations|bound.get('required_tool') == 'hotel_search' → hit → partial_from_observations([hit], ending='')|
|backend/agent_service.py:779|query_tools|ANSWER_FACT_GAPS|bound.get('required_tool') == 'hotel_search' → hit → ANSWER_FACT_GAPS|
|backend/agent_service.py:782|query_tools|reply|bound.get('required_tool') == 'hotel_search' → hit → reply(run_id, 'partial', text, 'hotel_candidates', trace, result['uncertainties'], [hit['observation_evidence_id']] if hit.get('observation_evidence_id') else [|
|backend/agent_service.py:788|query_tools|reply|bound.get('required_tool') == 'hotel_search' → result['state'] != 'needs_input' → reply(run_id, 'partial', '本轮未查到符合入住条件的酒店房型或价格。请核对入住日期和房间要求后再试。', 'answer', trace)|
|backend/agent_service.py:794|query_tools|partial_from_observations|not task_state.composite and (map_parameters or (query['kind'] == 'rail' and rail_only_intent(question))) → hit → partial_from_observations(hit, ending='')|
|backend/agent_service.py:795|query_tools|reply|not task_state.composite and (map_parameters or (query['kind'] == 'rail' and rail_only_intent(question))) → hit → reply(run_id, 'completed', text, 'answer', trace, evidence_ids=[item['observation_evidence_id'] for item in hit if item.get('observation_evidence_id')])|
|backend/agent_service.py:811|query_tools|reply|not task_state.composite and (map_parameters or (query['kind'] == 'rail' and rail_only_intent(question))) → map_parameters or (result['state'] != 'needs_input' and (not any((item.get('error') == 'out_of_window' for item in tools)))) → reply(run_id, 'partial', f'{day} {context_label}：本轮未查到{label}，{reason}。'.strip(), 'answer', trace)|
|backend/agent_service.py:813|query_tools|partial_from_observations|task_state.composite and result.get('result', {}).get('kind') != 'candidate_choices' → partial_from_observations(tools, ending='')|
|backend/agent_service.py:820|query_tools|ANSWER_FACT_GAPS|task_state.composite and result.get('result', {}).get('kind') != 'candidate_choices' → incomplete or rendered → ANSWER_FACT_GAPS|
|backend/agent_service.py:825|query_tools|reply|task_state.composite and result.get('result', {}).get('kind') != 'candidate_choices' → incomplete or rendered → reply(run_id, state, text, 'answer', trace, result['uncertainties'], evidence)|
|backend/agent_service.py:846|_run|stopped_result|isinstance(exc, TimeoutError) → stopped_result(run_id, trace, task_state, 'deadline_exceeded')|
|backend/agent_service.py:848|_run|web_verification_reply|isinstance(exc, TimeoutError) → web_verification_reply(question, run_id, state, trace, [reason])|

## 容易漏计的改写与短路

- backend/agent/runtime.py:1493 run_agent 对目录同名结果调用 final.update，把正文和 kind 一并替换为消歧问题。随后 backend/agent_service.py:736 query_tools 经 chat_choices.py:29 displayed_choices 遍历成功观测，可再用 choice_prompt 整包替换。choice_prompt 限制最多 12 个显示选项；选项序号与结构化候选必须一致。
- runtime.py:1579–1583 run_agent 在常规出口依次执行 with_search_source、with_notice_source、with_quote_source、with_knowledge_source，再封装正文。属于附加来源的正常路径，不能将所有正文差异都归为事实检查失败。
- query_tools 在候选选择和复合澄清之后检查 HARD_STOPS，命中即交付已有结果，早于酒店或铁路成功分支。超时与无进展还可能走 stopped_result、multiple_notice_reply 或 web_verification_reply。不能仅以工具状态 PASS 预测游客最终看到哪一段。
- 对照索引时，reply 调用既包括直接返回，也包括先写入 packet、补结构化字段、再返回的路径。修改行程使用 revisions.py:331 的内部 answer 包装；其文本随提案、澄清或冲突而变化。规划正文在 planning.py:880 visitor_text 形成，1016 plan_reply 封装后按天气与返程条件追加。
