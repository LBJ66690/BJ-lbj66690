"""Native, read-only access to validated local skill procedures."""
import hashlib

from backend.skills.registry import (
    RegistryError, SKILL_IDS, _read_document, _resolve_reference, _skills_directory, load_registry,
)

MAX_BODY_BYTES = 8192
READ = "read_skill"
READ_SPEC = {
    "alias": READ, "original_name": READ, "service_id": "local-skill",
    "description": "按注册 ID 读取当前任务所需的操作规程。",
    "input_schema": {"type": "object", "additionalProperties": False,
                     "properties": {"skill_id": {"type": "string", "enum": list(SKILL_IDS)}},
                     "required": ["skill_id"]},
}
CAPABILITY_NAMES = {
    "catalog.resolve": "place.resolve", "route.leg": "map.route", "route.driving": "map.route",
    "taxi.quote": "taxi.points",  # Same provider, resumed server-side after the traveler chooses.
    "hotel.detail": "hotel.search",  # Wrapper requires both search and detail discovery.
    "rail.search": "rail.tickets", "flights.search": "flight.search",
    "search.travel_sources": "travel.search", "knowledge.retrieve": "knowledge.search",
    "source.fetch": "web.fetch",
}


def skill_index(registry, capabilities):
    return [{
        "id": entry["id"], "name": entry["name"], "description": entry["description"],
        "interaction_mode": entry.get("interaction_mode"),
        "executable": False,  # No approved standalone skill executors are registered.
        "tasks": entry["trigger"], "readable": entry["readable"], "binding_status": entry["binding_status"],
        "required_capabilities": entry["allowed_capabilities"],
        **({"server_continuation": entry["server_continuation"], "context_store": entry["context_store"]}
           if "server_continuation" in entry else {}),
        **({"failure_code": entry["failure_code"]} if "failure_code" in entry else {}),
        "missing_capabilities": [key for key in entry["allowed_capabilities"]
                                 if CAPABILITY_NAMES.get(key, key) not in capabilities],
        **({"content_hash": entry["content_hash"]} if entry["content_hash"] else {}),
    } for entry in registry.values()]


def record_delivery(result, goals):
    trace = result.get("trace", {})
    if "skill_reads" not in trace:
        return
    traces = trace["skill_reads"]
    trace["skill_load_counts"] = {origin: sum(row["origin"] == origin for row in traces)
                                 for origin in ("model_requested", "server_preload")}
    delivered = set(result.get("evidence_ids", []))
    trace["skill_activity"] = []
    for read in trace["skill_reads"]:
        activity = {"skill_id": read["skill_id"], "tool_call_id": read["tool_call_id"],
                    "load_origin": read["origin"], "content_hash": read["content_hash"],
                    "related_goal_ids": [], "executed_capabilities": [],
                    "observation_call_ids": [], "consumed_evidence_ids": []}
        for tool in trace["tools"]:
            cap = tool.get("capability_id")
            if read["tool_call_id"] not in tool.get("skill_readback_ids", []):
                continue
            if cap not in activity["executed_capabilities"]:
                activity["executed_capabilities"].append(cap)
            goal_cap = tool.get("goal_capability_id", cap)
            if goals and goal_cap in goals and goals[goal_cap].goal_id not in activity["related_goal_ids"]:
                activity["related_goal_ids"].append(goals[goal_cap].goal_id)
            evidence = tool.get("observation_evidence_id")
            if evidence and any(tool["id"] in turn["readback_ids"] and turn.get("http_status") == 200
                                for turn in trace["model"]):
                activity["observation_call_ids"].append(tool["id"])
                if evidence in delivered:
                    activity["consumed_evidence_ids"].append(evidence)
        trace["skill_activity"].append(activity)


def read_skill(skill_id, *, registry=None, root=None):
    if skill_id not in SKILL_IDS:
        raise ValueError("unknown_skill")
    entries = registry if registry is not None else load_registry(root, include_documents=False)
    item = entries.get(skill_id)
    if item is None or item.get("failure_code"):
        code = item["failure_code"] if item else "skills.not_available"
        raise RegistryError(code, "当前规程不可读取", skill_id)
    skills_dir = _skills_directory(root if root is not None else item["skills_root"])
    path = _resolve_reference(skills_dir, item["doc"], skill_id, "doc")
    document = _read_document(path, skill_id).encode("utf-8")
    return {"skill_id": skill_id, "version": item["version"],
            "content_hash": hashlib.sha256(document).hexdigest(),
            "body": document[:MAX_BODY_BYTES].decode("utf-8", errors="ignore"),
            "truncated": len(document) > MAX_BODY_BYTES}
