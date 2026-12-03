"""Turn displayed tool candidates into a scoped, single-use chat continuation."""
from datetime import datetime, timezone

from travel_candidate_context import CONTEXT_TTL

from .knowledge import PLACE_NAME
from .protocol import reply


def choice_prompt(run_id, trace, kind, options, expires_at, context_id=None, reference=None, evidence=(),
                  *, text=None, uncertainties=()):
    options = options[:12]
    labels = "；".join(f"{i}）{item['label']}" + (
        f"（{'上车' if item['role'] == 'pickup' else '下车'}点）" if item.get("role") in {"pickup", "dropoff"} else
        f"（{item['region']}）" if item.get("region") else ""
    ) for i, item in enumerate(options, 1))
    subject = "打车候选点" if kind == "taxi_quote" else "地点候选"
    names = [item["label"] for item in options]
    answer_format = "序号或完整候选名称" if len(names) == len(set(names)) else "序号"
    text = text or f"{reference or ''}{subject}：{labels}。你选哪一项？请回复{answer_format}。"
    outcome = reply(run_id, "needs_input", text, "clarification", trace, uncertainties, evidence)
    card = {"task": kind, "options": options, "expires_at": expires_at}
    if context_id:
        card["context_id"] = context_id
    if reference:
        card["reference"] = reference
    outcome["result"].update(kind="candidate_choices", **card)
    outcome["_waiting_choice"] = {**card, "status": "waiting", "run_id": run_id}
    return outcome


def with_place_choice(packet, options):
    if not options:
        return packet
    expires = (datetime.now(timezone.utc) + CONTEXT_TTL).isoformat()
    text = packet["assistant_text"]
    clarification = packet["result"]["kind"] == "clarification"
    choice = choice_prompt(packet["run_id"], packet["trace"], PLACE_NAME, options, expires,
                           evidence=packet["evidence_ids"], text=text if clarification else None,
                           uncertainties=packet["uncertainties"])
    if text and not clarification:
        choice["assistant_text"] = choice["result"]["question"] = f"{text}\n\n{choice['assistant_text']}"
    return choice


def displayed_choices(run_id, packet, *, infer_place_choice=True):
    trace = packet.get("trace", {})
    for tool in reversed(trace.get("tools", [])):
        if tool.get("status") != "PASS":
            continue
        item = tool.get("observed", {})
        evidence = [tool["observation_evidence_id"]] if tool.get("observation_evidence_id") else []
        if tool["name"] == "taxi_points" and item.get("options"):
            return choice_prompt(run_id, trace, "taxi_quote", item["options"], item["expires_at"],
                                 item["context_id"], item.get("destination_reference"), evidence)
        if infer_place_choice and tool["name"] == PLACE_NAME and item.get("status") == "ambiguous" and item.get("matches"):
            expires = (datetime.now(timezone.utc) + CONTEXT_TTL).isoformat()
            return choice_prompt(run_id, trace, PLACE_NAME, item["matches"], expires, evidence=evidence)
    return packet

