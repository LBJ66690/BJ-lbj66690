"""Run-private business observations and the bounded pages read by the model."""
from datetime import datetime, timezone
import re
from uuid import uuid4

from backend.tools.model_probe import ProbeError

READ_OBSERVATION = "read_observation"
KNOWLEDGE_TOOL = "search_guizhou_knowledge"
READ_OBSERVATION_SPEC = {
    "alias": READ_OBSERVATION, "original_name": READ_OBSERVATION, "service_id": "local-observation",
    "description": "继续读取本轮已接受的业务观察。仅使用工具回读中的 observation_id 和 next_cursor。",
    "input_schema": {
        "type": "object", "additionalProperties": False, "required": ["observation_id", "cursor"],
        "properties": {"observation_id": {"type": "string", "maxLength": 112},
                       "cursor": {"type": "string", "maxLength": 40}},
    },
}

# Field projections preserve date, monetary scope and source metadata separately from candidate pages.
FIELDS = {
    "weather_forecast": "location date coverage temperature_c rain_probability_pct weather_periods provider source_url",
    "route": "origin destination origin_id destination_id origin_basis origin_coordinate_source "
             "destination_coordinate_source coordinate_system mode distance_m duration_s estimated provider source_url",
    "get-tickets": "origin destination date adults children currency checked_at station_basis provider source_url "
                   "price_scope door_to_door_min total_fen last_service note trains",
    "search_flights": "origin destination date depart_date adults currency checked_at party_status source "
                      "source_url publisher price_scope requested_adults tax_status door_to_door_min total_fen note options flights",
    "hotel_search": "kind detail_status missing_requested_fields check_in check_out nights adults rooms children child_ages "
                    "place_id next_stop_id candidates booking_status inventory_status tax_status note",
    "family_fare": "kind park_id park_label date season policy_id effective_from effective_to lines totals conditions "
                   "alternatives sources missing_fields note",
    "taxi_points": "kind from_id to_id from_label to_label departure_at vehicle_class matches context_id expires_at options price_status note",
    "taxi_quote": "kind from_id to_id from_label to_label departure_at vehicle_class checked_at source source_url currency quote_scope quote_status price_status options context_id expires_at note",
    "dining_search": "kind place_id place_label meal_at party_size budget_fen preferences candidates source_url "
                     "booking_status inventory_status note",
    "cost_summary": "kind currency_totals known_lower_fen total_fen range_items missing_items items alternative_items source_url note",
    "verify_travel_notice": "mode claim evidence fields stages official_links summary_candidates data_mode source_mode "
                            "corpus_status booking_conflict",
    "search_guizhou_knowledge": "corpus_version upstream_commit index_version retrieval_mode vector_index_version "
                                "retrieval_status evidence_status historical_only freshness_notice "
                                "candidate_count reason query hits",
    "resolve_guizhou_place": "status catalog_version matches",
    "read_saved_trip": "status trip_id revision poi_ids",
    "search_map_places": "query provider places",
    "resolve_airports": "query airports",
    "search_travel_sources": "status sources source_kind",
    "web_search": "results source_kind",
    "web_fetch": "results read_failures",
}

PAGE_FIELDS = {
    "get-tickets": ("trains", 4), "search_flights": (("flights", "options"), 5),
    "hotel_search": ("candidates", 3), "family_fare": ("lines", 5), "taxi_points": ("options", 4),
    "taxi_quote": ("options", 4), "dining_search": ("candidates", 4), "cost_summary": ("items", 5),
    "verify_travel_notice": ("evidence", 3), KNOWLEDGE_TOOL: ("hits", 2),
    "resolve_guizhou_place": ("matches", 5), "resolve_airports": ("airports", 5),
    "read_saved_trip": ("poi_ids", 20),
    "search_map_places": ("places", 5),
    "search_travel_sources": ("sources", 5), "web_search": ("results", 5), "web_fetch": ("results", 2),
}

REFERENCE_FIELDS = (
    "source_url", "url", "publisher", "provider", "source_kind", "data_mode", "retrieved_at", "collected_at",
    "read_at", "published_at", "effective_from", "effective_start", "effective_to", "effective_end",
    "expires_at", "freshness", "content_hash", "source_group_id", "evidence_id", "valid_from", "valid_to",
)
APPLICABILITY_FIELDS = (
    "place", "place_id", "location", "date", "depart_date", "check_in", "check_out", "nights",
    "origin", "destination", "origin_id", "destination_id", "from_id", "to_id", "direction", "subject",
    "subject_id", "target_date", "line_direction", "claim_type", "coverage", "adults", "children",
    "child_ages", "rooms", "currency", "mode", "effective_from", "effective_to",
)
SENSITIVE_FIELDS = re.compile(
    r"session[_-]?id|model_name|businessdata|authorization|cookie|set-cookie|(?:[a-z0-9]+[_-])?api[_-]?key"
    r"|(?:access[_-]?|refresh[_-]?)?token|password|(?:[a-z0-9]+[_-])?secret|reasoning_content", re.I,
)
TEXT_LIMITS = {"excerpt": 1200, "excerpts": 2600, "text": 1800, "description": 500, "note": 700,
               "source_url": 2048, "url": 2048}
LIST_LIMITS = {"excerpts": 4, "page_links": 5, "terms": 8, "conditions": 12, "legs": 12}
OMIT_FROM_MODEL = {"provider_calls", "support", "embedding_text"}
LEAD_TOOLS = {"web_search", "search_travel_sources"}
KNOWLEDGE_SUMMARY_HITS = 2
KNOWLEDGE_SUMMARY_EXCERPT = 240
KNOWLEDGE_HIT_FIELDS = (
    "doc_id", "chunk_id", "title", "excerpt", "source_type", "statement_kind", "source_url", "category", "city",
    "place_refs", "observed_at", "observed_display", "valid_from", "valid_to", "applicable_dates", "collected_at",
)
KNOWLEDGE_MATERIAL_FIELDS = ("kind", "upstream_commit", "upstream_path", "sha256", "indexed_on", "text")


def clean_payload(value):
    if isinstance(value, dict):
        return {key: clean_payload(item) for key, item in value.items()
                if isinstance(key, str) and not SENSITIVE_FIELDS.fullmatch(key)}
    if isinstance(value, (list, tuple)):
        return [clean_payload(item) for item in value]
    return value


def utc_now():
    return datetime.now(timezone.utc)


def expired(row, now):
    if row.get("freshness") == "expired":
        return True
    end = row.get("expires_at")
    if not isinstance(end, str):
        return False
    try:
        value = datetime.fromisoformat(end)
        return value.utcoffset() is None or value <= now
    except ValueError:
        return True


def covers_target(row, target):
    start = row.get("effective_from") or row.get("valid_from")
    end = row.get("effective_to") or row.get("valid_to")
    return not target or ((not start or start <= target) and (not end or target <= end))


def citation_scope(name, data, status, now):
    if name in LEAD_TOOLS:
        return "lead"
    if name == "verify_travel_notice":
        claim = data.get("claim") or {}
        refs = [row for row in data.get("evidence", ()) if row.get("excerpt")]
        if not refs:
            return "none"
        target = claim.get("target_date")
        usable = [row for row in refs if not expired(row, now) and covers_target(row, target)]
        if claim.get("status") in {"confirmed", "contradicted"}:
            supports = set(claim.get("evidence_ids", ()))
            return "current" if any(row.get("evidence_id") in supports for row in usable) else "historical"
        return "document" if any(row.get("data_mode") != "snapshot" for row in usable) else "historical"
    if status in {"no_evidence", "unavailable", "failed"}:
        return "none"
    # A travel note can support the author's past experience alongside a live forecast.
    if expired(data, now) or (data.get("historical_only") and name != "search_guizhou_knowledge"):
        return "historical"
    if name in {"search_guizhou_knowledge", "resolve_guizhou_place", "resolve_airports", "family_fare", "web_fetch"}:
        return "document"
    return "current"


def notice_without_current_support(body):
    claim = body.get("claim")
    if not claim or claim.get("status") not in {"confirmed", "contradicted"}:
        return body
    claim = {**claim, "status": "unconfirmed", "value": None, "confidence_basis": "unconfirmed",
             "simulation_status": None, "evidence_ids": [], "independent_source_count": 0,
             "uncertainties": [*claim.get("uncertainties", ()), "来源已失效或不适用于目标日期。"]}
    return {**body, "claim": claim}


def mode_for(name, data, refs):
    if name=="read_saved_trip":
        return "snapshot"
    if name in LEAD_TOOLS:
        return "search_summary"
    explicit = data.get("data_mode")
    if isinstance(explicit, str) and explicit:
        return explicit
    modes = {row["data_mode"] for row in refs if isinstance(row.get("data_mode"), str)}
    if len(modes) == 1:
        return next(iter(modes))
    if modes:
        return "mixed"
    if name in {"search_guizhou_knowledge", "resolve_guizhou_place", "family_fare"}:
        return "snapshot"
    if name == "verify_travel_notice" and not refs:
        return "unavailable"
    return "provider_observation"


def references(data, page_rows=()):
    values = [*page_rows, data]
    for key in ("evidence", "sources", "results", "hits", "matches", "candidates", "flights", "options", "trains"):
        rows = data.get(key)
        if isinstance(rows, list):
            for item in rows:
                if isinstance(item, dict):
                    values.append(item)
                    if isinstance(item.get("material"), dict):
                        values.append(item["material"])
    seen = {}
    for item in values:
        if not isinstance(item, dict):
            continue
        url = item.get("source_url") or item.get("url")
        if not isinstance(url, str) or not url:
            continue
        fingerprint = tuple(str(value) for value in (url, item.get("evidence_id"), item.get("content_hash")))
        seen.setdefault(fingerprint, {key: item[key] for key in REFERENCE_FIELDS if key in item})
    return list(seen.values())


def visitor_sources(archive, evidence_ids, answer, *, include_knowledge=False):
    """Project only source metadata that the delivered answer can attribute."""
    from travel_evidence_reader import original_url

    used = set(evidence_ids)
    sources = {}
    live_tools = {"weather_forecast", "route", "get-tickets", "search_flights", "hotel_search", "taxi_quote"}
    for row in archive:
        if row.get("evidence_id") not in used:
            continue
        body = row["data"].get("result", row["data"])
        tool = row["tool"]
        items = []
        if tool == "verify_travel_notice":
            support = set((body.get("claim") or {}).get("evidence_ids", ()))
            items = [(item, "official", item.get("evidence_id") in support) for item in body.get("evidence", ())
                     if isinstance(item, dict) and item.get("data_mode") != "snapshot"]
        elif tool == "search_guizhou_knowledge":
            scope = "history" if body.get("historical_only") else "local_kb"
            items = [(item, scope, include_knowledge) for item in body.get("hits", ()) if isinstance(item, dict)]
        elif tool == "web_fetch":
            items = [(item, "web", False) for item in body.get("results", ()) if isinstance(item, dict)]
        elif tool in live_tools:
            items = [(body, "supplier" if row.get("data_mode") != "fixture" else "fixture", True)]
        for item, scope, directly_attributed in items:
            raw = item.get("source_url") or item.get("url")
            url = original_url(raw) if isinstance(raw, str) else None
            if not directly_attributed and (not url or url not in answer):
                continue
            title = item.get("title") or item.get("publisher") or item.get("provider")
            if not url and not isinstance(title, str):
                continue
            stamp = (item.get("valid_from") or item.get("effective_from") or item.get("published_at")
                     or item.get("checked_at") or item.get("observed_at") or item.get("date"))
            packet = {"scope": scope, "needs_verification": scope in {"history", "web"}}
            if isinstance(title, str):
                packet["title"] = title[:180]
            if url:
                packet["url"] = url
            if isinstance(stamp, str):
                packet["applicable_at"] = stamp[:64]
            title_key = None if tool == KNOWLEDGE_TOOL and url else packet.get("title")
            sources.setdefault((scope, url, title_key), packet)
    return list(sources.values())[:12]


def bounded_details(value, omitted, *, key="", depth=0):
    """Project supplementary content and record everything omitted from this page."""
    if depth >= 8 and isinstance(value, (dict, list)):
        omitted.add(key)
        return None
    if isinstance(value, dict):
        output = {}
        for name, item in value.items():
            if name in OMIT_FROM_MODEL or len(output) >= 40:
                omitted.add(name)
                continue
            output[name] = bounded_details(item, omitted, key=name, depth=depth + 1)
        return output
    if isinstance(value, list):
        limit = LIST_LIMITS.get(key, 12)
        if len(value) > limit:
            omitted.add(key)
        return [bounded_details(item, omitted, key=key, depth=depth + 1) for item in value[:limit]]
    if isinstance(value, str) and len(value) > TEXT_LIMITS.get(key, 1400):
        omitted.add(key)
        return value[:TEXT_LIMITS.get(key, 1400)]
    return value


def knowledge_hit_page(hit, omitted, *, summary):
    projected = {key: hit[key] for key in KNOWLEDGE_HIT_FIELDS if key in hit}
    if isinstance(material := hit.get("material"), dict) and material:
        if summary:
            omitted.add("material")
        else:
            projected["material"] = {key: material[key] for key in KNOWLEDGE_MATERIAL_FIELDS if key in material}
    if summary and isinstance(excerpt := projected.get("excerpt"), str) and len(excerpt) > KNOWLEDGE_SUMMARY_EXCERPT:
        projected["excerpt"] = excerpt[:KNOWLEDGE_SUMMARY_EXCERPT]
        omitted.add("excerpt")
    return bounded_details(projected, omitted, key="hits")


class ObservationStore:
    def __init__(self, run_id, trace, *, sanitize=None):
        self.run_id = run_id
        self.sanitize = sanitize
        self.archive = trace["_observation_archive"] = []
        self.index = trace["observations"] = []
        self.records = {}
        self.cursors = {}
        self.pages = {}
        self.evidence_count = 0

    def accept(self, name, call_id, data, arguments, bound, status, *, reuse=None):
        now = utc_now()
        full = clean_payload(data)
        if self.sanitize:
            full = self.sanitize(full)
        if not isinstance(full, dict) or not isinstance(full.get("result", full), dict):
            raise ProbeError("invalid_response", "tool_execution")
        body = full.get("result", full)
        refs = references(body)
        applicability = {key: value for source in (arguments, bound.get("party", {}), body,
                                                   body.get("claim") or {})
                         for key, value in source.items() if key in APPLICABILITY_FIELDS}
        if self.sanitize:
            applicability = self.sanitize(applicability)
        scope = citation_scope(name, body, status, now)
        evidence_id = None
        if scope in {"current", "document"}:
            self.evidence_count += 1
            evidence_id = f"{self.run_id}-e{self.evidence_count}"
        observation_id = f"{self.run_id}-o{len(self.archive) + 1}"
        meta = {"observation_id": observation_id, "tool": name, "tool_call_id": call_id,
                "data_mode": mode_for(name, body, refs), "observed_at": now.isoformat(),
                "applicability": applicability, "citation_scope": scope, "evidence_id": evidence_id,
                "source_refs": refs}
        if status not in {"unavailable", "failed"} and scope in {"historical", "none"}:
            status = "no_evidence"
        if reuse is not None:
            meta["cache_reuse"] = reuse
        record = {**meta, "status": status, "data": full}
        self.archive.append(record)
        self.records[observation_id] = record
        summary = self._page(record, 0, initial=True)
        self.index.append({**meta, "source_refs": summary["source_refs"], "truncated": summary["truncated"],
                           "status": status})
        return summary

    def usable_data(self, observation_id):
        record = self.records[observation_id]
        full = record["data"]
        if record["tool"] == "verify_travel_notice" and record["citation_scope"] == "historical":
            return notice_without_current_support(full)
        return full

    def _page(self, record, offset, *, initial=False):
        omitted = set()
        original = self.usable_data(record["observation_id"])
        nested = "result" in original
        data = original.get("result", original)
        tool = record["tool"]
        knowledge = tool == KNOWLEDGE_TOOL
        compact = knowledge and initial
        reuse = record.get("cache_reuse") or {}
        duplicate = compact and reuse.get("cache_layer") == "batch"
        projection = FIELDS[tool].split()
        fields, limit = PAGE_FIELDS.get(tool, ((), 0))
        fields = (fields,) if isinstance(fields, str) else fields
        primary = next((key for key in fields if isinstance(data.get(key), list)), None)
        clean = {key: bounded_details(value, omitted, key=key)
                 for key, value in data.items() if key in projection and key != primary}
        if tool == "route" and "distance_m" in clean:
            clean["distance_basis"] = "road_route"
        next_offset = None
        page_rows = ()
        if primary is not None:
            rows = data[primary]
            if compact:
                page_rows = () if duplicate else rows[:KNOWLEDGE_SUMMARY_HITS]
                clean[primary] = [knowledge_hit_page(hit, omitted, summary=True) for hit in page_rows]
                if len(page_rows) < len(rows) or omitted & {"material", "excerpt"}:
                    next_offset = 0
            else:
                page_rows = rows[offset:offset + limit]
                clean[primary] = ([knowledge_hit_page(hit, omitted, summary=False) for hit in page_rows] if knowledge
                                  else bounded_details(page_rows, omitted, key=primary))
                if offset + limit < len(rows):
                    next_offset = offset + limit
        next_cursor = None
        if next_offset is not None:
            next_cursor = uuid4().hex
            self.cursors[next_cursor] = (record["observation_id"], next_offset)
        if tool in {"hotel_search", "search_flights"}:
            clean.setdefault("tax_status", "unknown")
        packet = {key: value for key, value in record.items() if key not in {"data", "source_refs", "evidence_id"}}
        source_data = clean if knowledge or tool == "web_fetch" else data
        source_refs = references(source_data, () if knowledge else page_rows)[:4]
        packet.update(data={"result": clean} if nested else clean,
                      source_refs=bounded_details(source_refs, omitted, key="source_refs"),
                      truncated=bool(next_cursor or omitted), next_cursor=next_cursor)
        if record["evidence_id"]:
            packet["evidence_id"] = record["evidence_id"]
        if knowledge:
            packet.update(page_kind="summary" if initial else "detail", page_offset=offset)
        if duplicate:
            packet["note"] = "同批同条件数据，查看 source_tool_call_id 的回执摘要。"
        if omitted:
            packet["omitted_fields"] = sorted(omitted)
        return packet

    def has_unread_pages(self):
        return len(self.pages) < len(self.cursors)

    def invalidate(self, evidence_ids):
        if not evidence_ids:
            return
        obsolete = {identifier for identifier, record in self.records.items()
                    if record["evidence_id"] in evidence_ids}
        for identifier in obsolete:
            del self.records[identifier]
        for cursor, (identifier, _) in tuple(self.cursors.items()):
            if identifier in obsolete:
                del self.cursors[cursor]
                self.pages.pop(cursor, None)

    def invalidate_all(self):
        self.records.clear()
        self.cursors.clear()
        self.pages.clear()

    def read(self, observation_id, cursor):
        record = self.records.get(observation_id)
        if record is None:
            raise ProbeError("unknown_observation", "tool_execution")
        target = self.cursors.get(cursor)
        if target is None or target[0] != observation_id:
            raise ProbeError("invalid_observation_cursor", "tool_execution")
        if cursor not in self.pages:
            self.pages[cursor] = self._page(record, target[1])
        return self.pages[cursor]
