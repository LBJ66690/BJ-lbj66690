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
    f"text 用自然中文，简单问题简短，复合任务逐项交付，最多 {FINAL_TEXT_LIMIT} 字符。"
    "最多问一个会影响决定的问题，clarification 必须恰好包含一个问号。"
    f"uncertainties 和 evidence_ids 是字符串数组，各最多 {FINAL_LIST_LIMIT} 项，"
    f"每项 1 至 {FINAL_ITEM_LIMIT} 字符；没有内容时写空数组。"
    "evidence_ids 只引用本轮工具摘要外层可用的 evidence_id，或本轮已验证的历史候选所附证据 ID。"
    "部分失败时保留已有结果。"
    "天气、酒店、交通等查询可在 text 中用【资料1】插入 evidence_ids 第一项的核实明细，"
    "【资料2】对应第二项。将占位符单独放一行，每项最多插入一次。已用文字写出明细时省略对应占位符。"
    "不要展示内部字段和状态码。"
)


def final_repair_instruction(evidence):
    return (
        "把上一轮回答转换为此 JSON。保留真实结果和待核实项。"
        f"{FINAL_INSTRUCTIONS}本轮可引用 ID：{json.dumps(sorted(evidence), ensure_ascii=False)}。"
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


def decode_final(text, known_evidence, *, fallback_question=None, place_options=None, evidence_aliases=None):
    if not isinstance(text, str):
        raise ValueError("empty_final")
    block = re.fullmatch(r"\s*```(?:json)?\s*(.*?)\s*```\s*", text, re.DOTALL | re.IGNORECASE)
    item = json.loads(block.group(1) if block else text, object_pairs_hook=_unique_object)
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
    return item


def reply(run_id, state, text, kind, trace, uncertainties=(), evidence_ids=()):
    result = {"kind": kind}
    if kind == "clarification":
        result["question"] = text
    return {"schema_version": "2.0", "run_id": run_id, "state": state, "assistant_text": text,
            "result": result, "uncertainties": list(uncertainties),
            "evidence_ids": list(evidence_ids), "trace": trace}
