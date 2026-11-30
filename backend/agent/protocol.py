"""Validate final model actions and build the public Reply v2 envelope."""
import json
import re

FINAL_KINDS = {"answer", "clarification", "partial"}
FINAL_KEYS = {"kind", "text", "uncertainties", "evidence_ids"}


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


def decode_final(text, known_evidence):
    if not isinstance(text, str):
        raise ValueError("empty_final")
    block = re.fullmatch(r"\s*```(?:json)?\s*(.*?)\s*```\s*", text, re.DOTALL | re.IGNORECASE)
    item = json.loads(block.group(1) if block else text)
    if not isinstance(item, dict) or set(item) != FINAL_KEYS or item.get("kind") not in FINAL_KINDS:
        raise ValueError("invalid_final_shape")
    message = item["text"]
    if not isinstance(message, str) or not message.strip() or len(message) > 6000:
        raise ValueError("invalid_final_text")
    for name in ("uncertainties", "evidence_ids"):
        values = item[name]
        if not isinstance(values, list) or len(values) > 16 or any(
            not isinstance(v, str) or not 1 <= len(v) <= 400 for v in values
        ):
            raise ValueError("invalid_final_list")
    if set(item["evidence_ids"]) - known_evidence:
        raise ValueError("unknown_evidence")
    prose = re.sub(r"https?://[^\s）)】>，。]+", "", message)
    questions = prose.count("？") + prose.count("?")
    if questions > 1:
        raise ValueError("multiple_questions")
    if item["kind"] == "clarification" and questions != 1:
        raise ValueError("missing_question")
    return item


def reply(run_id, state, text, kind, trace, uncertainties=(), evidence_ids=()):
    result = {"kind": kind}
    if kind == "clarification":
        result["question"] = text
    return {"schema_version": "2.0", "run_id": run_id, "state": state, "assistant_text": text,
            "result": result, "uncertainties": list(uncertainties),
            "evidence_ids": list(evidence_ids), "trace": trace}
