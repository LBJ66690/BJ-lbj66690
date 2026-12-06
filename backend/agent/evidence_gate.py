"""Validate model-selected web supplements against actual local and user receipts."""
from copy import deepcopy

from jsonschema import Draft202012Validator

from backend.tools.model_probe import ProbeError

from .knowledge import NAME as KB_NAME


SEARCH_TOOLS = {"search_travel_sources", "web_search"}
MODES = ("partial", "insufficient", "explicit_web")
LOCAL_FIELDS = {"local_observation_ids", "missing"}
USER_FIELDS = {"source_message_id", "user_quote"}

LEG_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["mode"],
    "description": "本地证据准入参数，仅由本服务校验，不转给搜索供应商。",
    "properties": {
        "mode": {"type": "string", "enum": list(MODES)},
        "local_observation_ids": {"type": "array", "minItems": 1, "maxItems": 2, "uniqueItems": True,
                                  "items": {"type": "string", "minLength": 1, "maxLength": 128}},
        "missing": {"type": "string", "minLength": 1, "maxLength": 360},
        "source_message_id": {"type": "string", "minLength": 1, "maxLength": 128},
        "user_quote": {"type": "string", "minLength": 1, "maxLength": 400},
    },
}
VALIDATE = Draft202012Validator(LEG_SCHEMA)

LEG_FEEDBACK = {
    "leg_invalid_shape": "补查须提供实际已读的本地回执 ID 和具体缺项。明确联网时只提供用户消息 ID 与原话。",
    "leg_kb_readback_required": "普通网络补查前须实际查询本地知识库，并在后续模型回合读到回执。"
                                "未执行的本地检索不满足条件。",
    "leg_unknown_receipt": "使用当前运行内真实本地知识库回执的 observation_id。",
    "leg_missing_gap": "说明本地回执缺少的具体信息。",
    "leg_user_source_invalid": "只允许引用本轮用户消息或当前未完成且已恢复的任务来源。",
    "leg_user_quote_invalid": "联网委托须引用来源中的连续用户原话。",
}


def search_schema(provider_schema):
    schema = deepcopy(provider_schema)
    schema.setdefault("properties", {})["leg"] = deepcopy(LEG_SCHEMA)
    schema.setdefault("required", []).append("leg")
    return schema


def authorize_web_supplement(leg, *, records, readback_ids, user_sources, web_allowed):
    if not web_allowed:
        raise ProbeError("leg_web_disallowed", "arguments")
    if not VALIDATE.is_valid(leg):
        raise ProbeError("leg_invalid_shape", "arguments")
    explicit = leg["mode"] == "explicit_web"
    if leg.keys() - {"mode"} != (USER_FIELDS if explicit else LOCAL_FIELDS):
        raise ProbeError("leg_invalid_shape", "arguments")
    if explicit:
        source = user_sources.get(leg["source_message_id"])
        if source is None:
            raise ProbeError("leg_user_source_invalid", "arguments")
        if not leg["user_quote"].strip() or leg["user_quote"] not in source:
            raise ProbeError("leg_user_quote_invalid", "arguments")
        return
    for observation_id in leg["local_observation_ids"]:
        receipt = records.get(observation_id)
        if receipt is None:
            raise ProbeError("leg_unknown_receipt", "arguments")
        data = receipt.get("data", {})
        retrieval = data.get("result", data).get("retrieval_status")
        if (receipt["tool"] != KB_NAME or receipt["tool_call_id"] not in readback_ids
                or retrieval in {"not_queried", "provider_unavailable"}
                or receipt["status"] not in {"ok", "no_evidence", "unavailable", "failed"}):
            raise ProbeError("leg_kb_readback_required", "arguments")
    if not leg["missing"].strip():
        raise ProbeError("leg_missing_gap", "arguments")


def leg_trace(leg, readback_ids, provider, sanitize):
    row = {"decision": "rejected", "readback_ids": readback_ids, "provider": provider, "external_requests": 0}
    if VALIDATE.is_valid(leg):
        row["mode"] = leg["mode"]
        if leg["mode"] in {"partial", "insufficient"}:
            row["local_observation_ids"] = leg.get("local_observation_ids", [])
            if sanitize is not None and leg.get("missing"):
                row["missing"] = sanitize({"missing": leg["missing"][:160]}).get("missing")
    return row
