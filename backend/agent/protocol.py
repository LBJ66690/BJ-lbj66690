"""Validate final model actions and build the public Reply v2 envelope."""
import json
import re

FINAL_KINDS = {"answer", "clarification", "partial"}
FINAL_KEYS = {"kind", "text", "uncertainties", "evidence_ids"}
FINAL_TEXT_LIMIT = 6000
FINAL_LIST_LIMIT = 16
FINAL_ITEM_LIMIT = 400
FINAL_EXAMPLE = {"kind": "answer", "text": "给游客的中文答复", "uncertainties": [], "evidence_ids": []}
FINAL_INSTRUCTIONS = (
    "只输出一个 JSON 对象，必需字段为 kind、text、uncertainties、evidence_ids。"
    f"格式示例：{json.dumps(FINAL_EXAMPLE, ensure_ascii=False, separators=(',', ':'))}。"
    "kind 按游客要求本轮交付的内容判断。任务已完成或直接回答时用 answer，已交付一部分且仍有本轮请求未完成时用 partial，"
    "并说明具体缺项。确实缺少关键输入、需要游客补充时用 clarification。"
    "表单卡就绪时，告诉游客可以打开卡片、还缺什么、确认提交后才查询。只要表单时本轮用 answer。"
    "若还要求核实其他事实，先判断已有条件是否确定了游客想核实的那一个对象。"
    "例如接驳班次按线路和方向区分，航班两端的城市不能代替游客选定上下车点。"
    "缺少这种选择时，交付就绪卡，用 partial 明说哪件事尚未核实，问清该条件，等游客补充再查。"
    "对象明确时用可用工具核实，按适用证据给出结论；证据不足用 partial 并写明缺项。"
    f"text 用自然中文，第一句直接给结论或建议，每项用具体理由说明。正文说清会影响决定的不确定性，其他细项放 uncertainties。简单问题简短，复合任务逐项交付，最多 {FINAL_TEXT_LIMIT} 字符。"
    "最多问一个会影响决定的问题，clarification 必须恰好包含一个问号。"
    f"uncertainties 和 evidence_ids 是字符串数组，各最多 {FINAL_LIST_LIMIT} 项，"
    f"每项 1 至 {FINAL_ITEM_LIMIT} 字符；没有内容时写空数组。"
    "evidence_ids 只引用本轮工具摘要外层可用的 evidence_id，或本轮已验证的历史候选所附证据 ID。"
    "部分失败时保留已有结果。"
    "本地检索没有找到或证据不足时，只说明本轮查到的范围和缺项，不能据此断言官方未发布或事实不存在。"
    "每项现行事实只用与同一事项、地点、日期和适用范围匹配的已读证据支持，其他事项的当前回执不能补足证据缺口。"
    "引用旧游记或历史报道时，按该次经历表述，保留来源和适用范围。"
    "查询意向和假设保持条件式。助手历史正文不证明游客已选择，查到候选不等于游客选定。"
    "草案只写用户已确认的出发、到达城市。只有用户确实选定或已确认的票据才能落实具体到站。"
    "若只有查询候选或假设，写「车站待定，接驳待核实」，省略具体站名及该站接驳估时。"
    "用户本轮要求比较车站或询问假设路线时，可以按明确的条件分别说明。"
    "餐厅距离只沿用回执中的原始起点，每个数字同时写明从哪里出发，酒店未定时不用这组数字描述酒店附近。"
    "去程估时不能当作返程估时；方向或起点不同就说明预计耗时待查。"
    "路线回执的 road_route 表示按回执方式计算的道路里程，只有单独测量了直线距离才可给出直线距离。"
    "游客只补充条件时简短确认这一项，用 answer 并保存明确条件即可。需要追问时只问一个具体问题。"
    "只在游客要求规划时写草案。明确需要的连续午休是行程约束，先留出完整的休息时段，"
    "在每个适用日逐日写明午休安排和时长。到达日和返程日也要交代。返程时刻未知时，"
    "先留足午休再倒推出发条件，给出当天明确的午休起止，完整加上接驳和候车时间后才出发。"
    "返程如冲突，减少游览或选更晚的同日下午班次，必须赶早班时请游客确认取舍，缩短午休不能作为默认方案。"
    "只有实际读回且适用于本次路段、方向和日期的证据，才能确认是否直达或必须换乘、班次、车程和上下车点。"
    "证据不足时，在对应步骤标为待核实。可以按已确认的入口建议调整出行方向、住宿和接车点，"
    "将观光车和返程写成有条件的安排。入园时段未核实就不写具体钟点。"
    "天气、酒店、交通等查询可在 text 中用【资料1】插入 evidence_ids 第一项的核实明细，"
    "【资料2】对应第二项。将占位符单独放一行，每项最多插入一次。已用文字写出明细时省略对应占位符。"
    "本地知识库和餐厅回执请用自己的话概括。推荐几家就先写这几家和选择理由，省略整份候选清单和【资料】占位符。出处通过 evidence_ids 放进参考资料，"
    "正文省略资料标题清单、原文摘录和来源链接。查询次数、预算和内部处理状态不写进正文。"
    "不要展示内部字段和状态码。"
)


def memory_final_instructions(base_version, source_message_id):
    quoted_patch = {
        "base_version": base_version,
        "operations": [{
            "op": "set", "field": "budget_yuan", "value": 5000,
            "source_message_id": source_message_id, "quote": "预算改成5000元",
            "semantic_status": "explicit_correction",
        }],
    }
    example = {**FINAL_EXAMPLE, "memory_patch": quoted_patch}
    format_rule = (
        "只输出一个 JSON 对象，必需字段为 kind、text、uncertainties、evidence_ids。"
        "若本轮游客原话明确新增、纠正或撤回本趟普通条件，必须在同一个 JSON 对象加入 memory_patch，"
        "即使本轮只需一句答复，也要提交这项更新。单写答复正文不会存入会话条件。"
        "没有新的明确条件，或仅在讨论假设、备选或建议时，省略该字段。"
        "以下仅演示游客确实说了“预算改成5000元”时协议怎样写，实际内容和值取本轮游客原话。"
        f"{json.dumps(example, ensure_ascii=False, separators=(',', ':'))}。"
        "纠正沿用原字段，如入口或目的地用 destination。每项 quote 必须是本轮用户的连续原话；"
        "set 带 value，retract 不带 value。must_visit、excluded_places 用字符串，多个地点用顿号（、）连接。"
        "child_ages 用整数数组（0–17 岁）。天数、人数、预算金额、住宿晚数、房间数用整数。"
        "start_date、check_in 用本轮明确确认的日历日期 YYYY-MM-DD，星期和时段保留原来的相对表达。"
        "往返约束用 return_constraint，值保留回程地点与时段。origin 是进入旅行地区的起点，"
        "destination 是旅行目的地，不用于代替返程地点。具体休息要求用 pace，保留时长和时段。"
        "按上下文推断的成人数或儿童数只用于讨论，不能作为本轮明确陈述写入。"
        "budget_scope 用 person 或 group。"
        "明确陈述用 explicit_statement，更正用 explicit_correction，"
        "撤回用 explicit_retraction。若依赖新条件的工具马上要执行，先在同批首项调用 apply_memory_patch。"
        "记录的是用户陈述，不创建或修改正式行程，不授予表单确认或供应商操作权限。后续用已有条件完成可直接给出的调整，未核实的车程、班次或价格明确标为待查。"
    )
    return format_rule + FINAL_INSTRUCTIONS[FINAL_INSTRUCTIONS.index("kind 按游客"):]


def final_repair_instruction(evidence, *, instructions=FINAL_INSTRUCTIONS):
    return (
        "把上一轮回答转换为此 JSON。保留真实结果和待核实项。"
        f"{instructions}本轮可引用 ID：{json.dumps(sorted(evidence), ensure_ascii=False)}。"
    )


MEMORY_RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "travel_memory_reply",
        "strict": True,
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "required": sorted(FINAL_KEYS),
            "properties": {
                "kind": {"type": "string", "enum": sorted(FINAL_KINDS)},
                "text": {"type": "string"},
                "uncertainties": {"type": "array", "items": {"type": "string"}},
                "evidence_ids": {"type": "array", "items": {"type": "string"}},
            },
        },
    },
}


def _unique_object(pairs):
    item = dict(pairs)
    if len(item) != len(pairs):
        raise ValueError("invalid_final_shape")
    return item


def decode_final(text, known_evidence, *, fallback_question=None, place_options=None, evidence_aliases=None,
                 allow_memory_patch=False):
    if not isinstance(text, str):
        raise ValueError("empty_final")
    block = re.fullmatch(r"\s*```(?:json)?\s*(.*?)\s*```\s*", text, re.DOTALL | re.IGNORECASE)
    item = json.loads(block.group(1) if block else text, object_pairs_hook=_unique_object)
    try:
        json.dumps(item, ensure_ascii=False).encode("utf-8")
    except UnicodeError:
        raise ValueError("invalid_final_text") from None
    has_patch = allow_memory_patch and isinstance(item, dict) and "memory_patch" in item
    patch = item.pop("memory_patch") if has_patch else None
    if isinstance(item, dict) and "place_option_ids" in item and place_options is not None:
        ids = item.pop("place_option_ids")
        if (item.get("kind") != "clarification" or not isinstance(ids, list) or not 2 <= len(ids) <= 12
                or any(not isinstance(key, str) or key not in place_options for key in ids)
                or len(set(ids)) != len(ids)):
            raise ValueError("invalid_final_shape")
    else:
        ids = None
    if (not isinstance(item, dict) or set(item) != FINAL_KEYS
            or not isinstance(item["kind"], str) or item["kind"] not in FINAL_KINDS):
        raise ValueError("invalid_final_shape")
    message = item["text"]
    if not isinstance(message, str) or not message.strip() or len(message) > FINAL_TEXT_LIMIT:
        raise ValueError("invalid_final_text")
    for name in ("uncertainties", "evidence_ids"):
        values = item[name]
        if not isinstance(values, list) or len(values) > FINAL_LIST_LIMIT or any(
            not isinstance(v, str) or not 1 <= len(v) <= FINAL_ITEM_LIMIT for v in values
        ):
            raise ValueError("invalid_final_list")
    if evidence_aliases:
        item["evidence_ids"] = [evidence_aliases.get(ref, ref) for ref in item["evidence_ids"]]
    if set(item["evidence_ids"]) - known_evidence:
        raise ValueError("unknown_evidence")
    prose = re.sub(r"https?://[^\s）)】>，。]+", "", message)
    if (re.search(r"(?<![a-zA-Z])(?:[a-z]+(?:_[a-z0-9]+)+|businessData|tool_calls|timeout|"
                  r"unbound|authorization|evidence-\d+|PASS|FAIL|NOT_RUN|BLOCKED|SKIPPED)(?![a-zA-Z])", prose)
            or any(ref in prose for ref in known_evidence)
            or re.search(r"我(?:已经?|刚刚)?(?:帮你|为你|替你)(?:付了款|付好款|下了单|订好了?|取消了)", prose)):
        raise ValueError("invalid_final_text")
    questions = prose.count("？") + prose.count("?")
    if questions > 1:
        raise ValueError("multiple_questions")
    if item["kind"] == "clarification" and not questions:
        if ids:
            fallback_question = "你想选哪一个？"
        if fallback_question is None:
            raise ValueError("missing_question")
        item["text"] = message.rstrip("。；; ") + "。" + fallback_question
        if len(item["text"]) > FINAL_TEXT_LIMIT:
            raise ValueError("invalid_final_text")
    if ids:
        item["place_option_ids"] = ids
    if has_patch:
        item["memory_patch"] = patch
    return item


def reply(run_id, state, text, kind, trace, uncertainties=(), evidence_ids=()):
    result = {"kind": kind}
    if kind == "clarification":
        result["question"] = text
    return {"schema_version": "2.0", "run_id": run_id, "state": state, "assistant_text": text,
            "result": result, "uncertainties": list(uncertainties),
            "evidence_ids": list(evidence_ids), "trace": trace}
