"""Validate model-proposed changes to the current run's ordinary conversation facts."""
from copy import deepcopy
from datetime import date, datetime, timedelta
from hashlib import sha256

from jsonschema import Draft202012Validator

from . import memory


ORDINARY_MEMORY_FIELDS = memory.EDITABLE | set(memory.PREFERENCES) | {
    "check_in", "stay_nights", "rooms", "excluded_places", "older_travelers", "旅行时段",
}
_INT_FIELDS = {
    "days": (1, 30), "adults": (1, 30), "children": (0, 30), "travelers_total": (1, 30),
    "budget_yuan": (1, 10**7), "stay_nights": (1, 14), "rooms": (1, 30), "older_travelers": (0, 30),
}
_DISCUSSION = {"hypothesis", "suggestion", "tentative"}
_EXPLICIT = {"explicit_statement", "explicit_correction", "explicit_retraction"}
_MAX_QUOTE = 500
_TEXT_VALUE = {"type": "string", "minLength": 1, "maxLength": 120, "pattern": r"\S"}
_PLACE_FIELDS = {"must_visit", "excluded_places"}
_DATE_FIELDS = {"start_date", "check_in"}
_NON_TEXT_FIELDS = {*_INT_FIELDS, "child_ages", "budget_scope"}


def value_schema_for_field(field):
    if field not in ORDINARY_MEMORY_FIELDS:
        raise KeyError(field)
    if field in _INT_FIELDS:
        minimum, maximum = _INT_FIELDS[field]
        return {"type": "integer", "minimum": minimum, "maximum": maximum}
    if field == "child_ages":
        return {"type": "array", "maxItems": 30, "items": {"type": "integer", "minimum": 0, "maximum": 17}}
    if field == "budget_scope":
        return {"type": "string", "enum": ["person", "group"]}
    if field in _DATE_FIELDS:
        return {"type": "string", "pattern": r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$", "format": "date"}
    if field in _PLACE_FIELDS:
        return {**_TEXT_VALUE, "description": "地点用字符串，多个地点用顿号（、）连接。"}
    return dict(_TEXT_VALUE)


_PATCH_STRUCTURE = {
    "type": "object",
    "required": ["base_version", "operations"],
    "additionalProperties": False,
    "properties": {
        "base_version": {"type": "integer", "minimum": 0},
        "operations": {
            "type": "array", "minItems": 1, "maxItems": 12,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["op", "field", "source_message_id", "quote", "semantic_status"],
                "properties": {
                    "op": {"type": "string", "enum": ["set", "retract"]},
                    "field": {"type": "string", "enum": sorted(ORDINARY_MEMORY_FIELDS)},
                    "value": {},
                    "source_message_id": {"type": "string", "minLength": 1, "maxLength": 128},
                    "quote": {"type": "string", "minLength": 1, "maxLength": _MAX_QUOTE},
                    "semantic_status": {"type": "string", "enum": sorted(_DISCUSSION | _EXPLICIT)},
                },
            },
        },
    },
}
_ORDINARY_OPERATION = _PATCH_STRUCTURE["properties"]["operations"]["items"]
_OPERATION_VALUE_SCHEMAS = [
    ({field}, value_schema_for_field(field)) for field in sorted(_NON_TEXT_FIELDS)
] + [
    (_DATE_FIELDS, value_schema_for_field("start_date")),
    (_PLACE_FIELDS, value_schema_for_field("must_visit")),
    (ORDINARY_MEMORY_FIELDS - _NON_TEXT_FIELDS - _DATE_FIELDS - _PLACE_FIELDS, dict(_TEXT_VALUE)),
]
_ORDINARY_OPERATION_SCHEMA = {
    **_ORDINARY_OPERATION,
    "allOf": [
        {"if": {"properties": {"op": {"const": "set"}}},
         "then": {"required": ["value"]}, "else": {"not": {"required": ["value"]}}},
        *({"if": {"properties": {"field": {"enum": sorted(fields)}}},
           "then": {"properties": {"value": schema}}} for fields, schema in _OPERATION_VALUE_SCHEMAS),
    ],
}
_SCOPE_OPERATIONS = {"start_trip", "select_trip"}
_SCOPE_REQUIRED = ["op", "source_message_id", "quote", "semantic_status"]
_SCOPE_COMMON = {name: _ORDINARY_OPERATION["properties"][name]
                 for name in ("source_message_id", "quote")}
_SCOPE_STATUS = {"type": "string", "enum": ["explicit_statement", "explicit_correction"]}
_SCOPE_SCHEMAS = [
    {"type": "object", "additionalProperties": False, "required": _SCOPE_REQUIRED,
     "properties": {**_SCOPE_COMMON, "op": {"const": "start_trip"}, "semantic_status": _SCOPE_STATUS}},
    {"type": "object", "additionalProperties": False, "required": [*_SCOPE_REQUIRED, "trip_ref"],
     "properties": {**_SCOPE_COMMON, "op": {"const": "select_trip"}, "semantic_status": _SCOPE_STATUS,
                    "trip_ref": {"type": "string", "minLength": 1, "maxLength": 128}}},
]


def _patch_schema(items):
    properties = _PATCH_STRUCTURE["properties"]
    return {**_PATCH_STRUCTURE, "properties": {**properties,
            "operations": {**properties["operations"], "items": items}}}


MEMORY_PATCH_SCHEMA = _patch_schema(_ORDINARY_OPERATION_SCHEMA)
TOOL_MEMORY_PATCH_SCHEMA = _patch_schema({"anyOf": [_ORDINARY_OPERATION_SCHEMA, *_SCOPE_SCHEMAS]})
APPLY_MEMORY_PATCH = "apply_memory_patch"
APPLY_MEMORY_PATCH_SPEC = {
    "alias": APPLY_MEMORY_PATCH, "original_name": APPLY_MEMORY_PATCH, "service_id": "local-memory",
    "description": "仅在后续工具依赖本轮新会话条件，或用户明确要求开启/选择旅行时使用。"
                   "开启用 start_trip，选择用 select_trip 和服务端提供的 trip_ref；只可作为首项，"
                   "同一批普通条件写入新的范围。每项带本轮真实用户消息 ID 和连续原话。"
                   "must_visit、excluded_places 用字符串，多个地点用顿号连接。"
                   "正式提交由会话版本和终态事务控制。",
    "input_schema": TOOL_MEMORY_PATCH_SCHEMA,
}
# Structural validation leaves field values to the provenance-bound operation validator.
_SCHEMA = Draft202012Validator(_PATCH_STRUCTURE)
_TOOL_SCHEMA = Draft202012Validator(_patch_schema({"anyOf": [_ORDINARY_OPERATION, *_SCOPE_SCHEMAS]}))


class MemoryPatchError(ValueError):
    def __init__(self, code, *, field=None, **data):
        super().__init__(code)
        self.detail = {"code": code, **data}
        if field is not None:
            self.detail["field"] = field


def _valid_value(field, value):
    if field in _INT_FIELDS:
        low, high = _INT_FIELDS[field]
        return type(value) is int and low <= value <= high
    if field == "child_ages":
        return isinstance(value, list) and len(value) <= 30 and all(type(i) is int and 0 <= i <= 17 for i in value)
    if not isinstance(value, str) or not value.strip() or len(value) > 120:
        return False
    if field == "budget_scope":
        return value in {"person", "group"}
    if field in _DATE_FIELDS:
        try:
            return date.fromisoformat(value).isoformat() == value
        except ValueError:
            return False
    return True


class MemoryPatch:
    """Stage server-bound changes. The storage transaction can replay the same inputs."""

    def __init__(self, state, *, source_message_id, source_text, created_at, scope_context=None):
        self.state = deepcopy(state)
        self.source_message_id = source_message_id
        self.source_text = source_text
        self.created_at = created_at
        self.base_version = state["version"]
        self._initial = memory.slot_values(state)
        self._payloads = []
        self._applied = {}
        self.quote_scopes = set()
        self._scope_context = deepcopy(scope_context)
        if scope_context is not None:
            self.state.setdefault("history_segments", deepcopy(scope_context.get("history_segments", [])))
            self.state.setdefault("trip_scope_provenance", deepcopy(scope_context.get("scope_provenance")))
        self._scope_patch = None

    def _scope_refs(self):
        archive = (self._scope_context or {}).get("archive", {})
        return {f"trip_{sha256(f'{self.source_message_id}:{trip}'.encode()).hexdigest()[:24]}": trip
                for trip in archive}

    @property
    def trip_options(self):
        refs = self._scope_refs()
        if self._scope_patch is not None:
            return []
        result = []
        for ref, trip in refs.items():
            entry = self._scope_context["archive"][trip]
            slots = entry["slots"]
            label = " · ".join(str(slots[key]["value"]) for key in
                               ("destination", "旅行时段", "start_date", "同行关系", "同行需求")
                               if key in slots)
            if not label and (origin := entry.get("scope_provenance")):
                label = origin["quote"][:100]
            result.append({"trip_ref": ref, "label": label or f"第{trip}趟旅行",
                           "updated_at": entry.get("updated_at")})
        return result

    def _switch_scope(self, op, working):
        if self._scope_context is None:
            raise MemoryPatchError("trip_scope_unavailable")
        if (op["source_message_id"] != self.source_message_id or not op["quote"].strip()
                or op["quote"] not in self.source_text):
            raise MemoryPatchError("invalid_memory_source", field="trip_scope")
        archive = deepcopy(self._scope_context["archive"])
        active = int(working.get("trip_context_id", 1))
        reference = working.get("trip_ref") or {}
        history_segments = deepcopy(working.get("history_segments", []))
        history_segments.append([working.get("trip_start_message"), self.source_message_id])
        archive[str(active)] = {
            "slots": working["slots"], "updated_at": working.get("trip_updated_at"),
            "trip_ref": {key: reference[key] for key in ("trip_id", "revision")} if reference else None,
            "history_segments": history_segments,
            "scope_provenance": working.get("trip_scope_provenance"),
        }
        if op["op"] == "select_trip":
            target = self._scope_refs().get(op["trip_ref"])
            if target is None:
                raise MemoryPatchError("invalid_trip_scope_ref")
            restored = archive.pop(target)
            target = int(target)
        else:
            target = max(int(trip) for trip in archive) + 1
            restored = {"slots": {}}
        # Restore the trip's facts. Candidate authorizations, active task receipts,
        # and interactive controls belong to the old uninterrupted scope.
        view = memory.empty_state()
        view.update(version=self.base_version, slots=restored["slots"], trip_context_id=target,
                    previous_trip_id=active, trip_start_message=self.source_message_id,
                    history_segments=restored.get("history_segments", []), trip_archive=archive,
                    trip_ref=deepcopy(self._scope_context["attached"].get(str(target))),
                    trip_updated_at=self.created_at,
                    trip_scope_provenance={"message_id": self.source_message_id, "quote": op["quote"],
                                           "source": "message", "operation": op["op"]},
                    quote_context_versions=dict.fromkeys(("hotel", "taxi", "fare", "dining"), self.base_version))
        return view

    @property
    def payloads(self):
        return tuple(deepcopy(self._payloads))

    @property
    def changed_fields(self):
        current = memory.slot_values(self.state)
        return {key for key in current.keys() | self._initial.keys() if current.get(key) != self._initial.get(key)}

    def _explicit_operation(self, item, working, applied):
        field, op, status = item["field"], item["op"], item["semantic_status"]
        if item["source_message_id"] != self.source_message_id or not item["quote"].strip() or item["quote"] not in self.source_text:
            raise MemoryPatchError("invalid_memory_source", field=field)
        if (op == "set") != ("value" in item) or (op == "set" and not _valid_value(field, item["value"])):
            expected = value_schema_for_field(field) if op == "set" else {"value_allowed": False}
            raise MemoryPatchError("invalid_memory_value", field=field, expected=expected)
        if status in _DISCUSSION:
            return "skipped"
        if (op == "retract") != (status == "explicit_retraction"):
            raise MemoryPatchError("invalid_memory_status", field=field)
        value = item.get("value")
        if field in applied:
            if applied[field] == (op, value):
                return "duplicate"
            raise MemoryPatchError("conflicting_run_memory_patch", field=field)
        slots = working["slots"]
        previous = slots.get(field, {})
        if previous.get("value") == value:
            # A legacy date can become usable when the visitor repeats it with a source.
            if field != "start_date" or op != "set" or previous.get("quote") or previous.get("confirmed_input"):
                return "skipped"
        if field in memory.LOCK_SENSITIVE and (working.get("trip_ref") or {}).get("locked_items"):
            raise MemoryPatchError("locked_trip_condition", field=field, current=previous.get("value"))
        if previous.get("source") == "form_patch" and previous.get("confirmed_input"):
            raise MemoryPatchError("confirmed_form_conflict", field=field, current=previous["value"])
        if op == "set":
            slots[field] = {"value": deepcopy(value), "source": "message", "message_id": self.source_message_id,
                            "recorded_at": self.created_at, "quote": item["quote"], "semantic_status": status,
                            "state_version": self.base_version}
        else:
            slots.pop(field)
        applied[field] = (op, deepcopy(value))
        return "applied"

    def _derived(self, value):
        return {"value": value, "source": "derived", "message_id": self.source_message_id,
                "recorded_at": self.created_at, "state_version": self.base_version}

    def _derive(self, working, changed):
        slots = working["slots"]
        values = memory.slot_values(working)
        party = {"adults", "children", "travelers_total", "child_ages"}
        if changed & party:
            explicit_total = values.get("travelers_total") if "travelers_total" in changed else None
            if explicit_total is not None:
                known_count = sum(values.get(key, 0) for key in ("adults", "children"))
                if not {"adults", "children"} <= values.keys() or known_count != explicit_total:
                    for key in party - changed:
                        if not slots.get(key, {}).get("confirmed_input"):
                            slots.pop(key, None)
                    values = memory.slot_values(working)
            if {"adults", "children"} <= values.keys():
                total = values["adults"] + values["children"]
                declared = slots.get("travelers_total", {})
                fixed_total = explicit_total if explicit_total is not None else (
                    declared.get("value") if declared.get("confirmed_input") else None)
                if total > 30 or (fixed_total is not None and fixed_total != total):
                    raise MemoryPatchError("inconsistent_traveler_count", field="travelers_total")
                if "travelers_total" not in changed and changed & {"adults", "children"} and fixed_total is None:
                    slots["travelers_total"] = self._derived(total)
            elif explicit_total is not None and any(values.get(key, 0) > explicit_total for key in ("adults", "children")):
                raise MemoryPatchError("inconsistent_traveler_count", field="travelers_total")
            if "children" in values and len(values.get("child_ages", [])) > values["children"]:
                if "child_ages" in changed or slots.get("child_ages", {}).get("confirmed_input"):
                    raise MemoryPatchError("inconsistent_child_ages", field="child_ages")
                slots.pop("child_ages", None)
            elif "children" in changed and "child_ages" not in changed and not slots.get("child_ages", {}).get("confirmed_input"):
                slots.pop("child_ages", None)
        if changed & {"start_date", "days"}:
            if {"start_date", "days"} <= values.keys():
                try:
                    end = date.fromisoformat(values["start_date"]) + timedelta(days=values["days"] - 1)
                except (ValueError, OverflowError) as error:
                    raise MemoryPatchError("invalid_memory_value", field="start_date") from error
                slots["end_date"] = self._derived(end.isoformat())
            else:
                slots.pop("end_date", None)

    @staticmethod
    def _offer_affected(offer, conditions, current):
        relevant = conditions.get(offer.get("task_type"), {})
        parameters = offer.get("parameters") or {}
        for field, keys in relevant.items():
            value = current.get(field)
            if value is None or not any(key in parameters and value == parameters[key] for key in keys):
                return True
        return False

    def _invalidate(self, working, previous):
        from .chat_conditions import PARTY_FIELDS, quote_changes

        current = memory.slot_values(working)
        changed = {key for key in current.keys() | previous.keys() if current.get(key) != previous.get(key)}
        scopes = quote_changes("", working, None, datetime.fromisoformat(self.created_at), previous)
        if changed & {"check_in", "stay_nights", "rooms"}:
            scopes.add("hotel")
        if scopes:
            working.setdefault("quote_context_versions", {}).update(dict.fromkeys(scopes, self.base_version))
        party = {key: (key,) for key in PARTY_FIELDS - {"travelers_total"} if key in changed}
        endpoints = {side: (side, side + "_city") for side in {"origin", "destination"} & changed}
        conditions = {"map_route": endpoints}
        for task, day in (("rail_search", "date"), ("flight_search", "depart_date")):
            conditions[task] = {**party, **endpoints}
            if "start_date" in changed:
                conditions[task]["start_date"] = (day,)
        if "hotel" in scopes:
            hotel = dict(party)
            for key, names in {"check_in": ("check_in",), "stay_nights": ("nights",), "rooms": ("rooms",),
                               "start_date": ("check_in",), "destination": ("place_id", "place_label")}.items():
                if key in changed:
                    hotel[key] = names
            conditions["hotel_search"] = hotel
        affected_results = {kind for kind, fields in conditions.items() if fields}
        if "travelers_total" in changed and not party:
            for task in ("rail_search", "flight_search", "hotel_search"):
                if task != "hotel_search" or "hotel" in scopes:
                    affected_results.add(task)
                    conditions.setdefault(task, {})["travelers_total"] = ("travelers_total",)
        groups = working.get("structured_results", {})
        stale = {key for key, group in groups.items() if self._offer_affected(group, conditions, current)}
        if stale:
            working["structured_results"] = {key: group for key, group in groups.items() if key not in stale}
        selected = working.get("selected_query_candidate") or {}
        output = working.get("selected_query_result") or {}
        output_id = output.get("query_id")
        if (selected.get("query_id") in stale or output_id in stale
                or (output_id not in groups and self._offer_affected(output, conditions, current))):
            for key in ("selected_query_ref", "selected_query_candidate", "selected_query_result"):
                working.pop(key, None)
        if "confirmed_transport_queries" in working:
            working["confirmed_transport_queries"] = [group for group in working["confirmed_transport_queries"]
                                                       if not self._offer_affected(group, conditions, current)]
        if "candidate_context_refs" in working:
            categories = {task.removesuffix("_search") for task in affected_results}
            keep_anonymous = not changed & {"start_date", "origin", "destination"}
            working["candidate_context_refs"] = [
                row for row in working["candidate_context_refs"]
                if row.get("source_run_id") not in stale
                and (row.get("source_run_id") in groups or
                     (row.get("category") not in categories and (row.get("category") or keep_anonymous)))]
            if not any(row.get("id") == working.get("selected_candidate") for row in working["candidate_context_refs"]):
                working.pop("selected_candidate", None)
            if affected_results:
                working.pop("review_options", None)
        waiting = working.get("waiting_choice") or {}
        if "taxi" in scopes and waiting.get("task") == "taxi_quote" and waiting.get("status") == "waiting":
            working["waiting_choice"] = {"task": "taxi_quote", "status": "invalidated"}
        return scopes

    def apply(self, patch, *, allow_trip_scope=False):
        """Validate a complete patch and replace the effective view only if all operations pass."""
        validator = _TOOL_SCHEMA if allow_trip_scope else _SCHEMA
        error = next(validator.iter_errors(patch), None)
        if error is not None:
            raise MemoryPatchError("invalid_memory_patch", path=list(error.absolute_path))
        if type(patch["base_version"]) is not int or patch["base_version"] != self.base_version:
            raise MemoryPatchError("stale_memory_version", expected=self.base_version, actual=patch["base_version"])
        operations = patch["operations"]
        scope_positions = [i for i, item in enumerate(operations) if item["op"] in _SCOPE_OPERATIONS]
        if scope_positions and scope_positions != [0]:
            raise MemoryPatchError("trip_scope_must_be_first")
        scope_op = operations[0] if scope_positions else None
        if scope_op is not None and self._scope_patch is not None:
            if self._scope_patch == patch:
                return {"base_version": self.base_version, "applied_fields": [], "skipped_fields": [],
                        "scope_changed": False, "duplicate": True}
            raise MemoryPatchError("trip_scope_already_changed")
        if scope_op is not None and self._applied:
            raise MemoryPatchError("trip_scope_after_conditions")
        working = deepcopy(self.state)
        if scope_op is not None:
            working = self._switch_scope(scope_op, working)
            operations = operations[1:]
        before = memory.slot_values(working)
        applied = dict(self._applied)
        changed, skipped = [], []
        duplicate = False
        for item in operations:
            outcome = self._explicit_operation(item, working, applied)
            if outcome == "applied":
                changed.append(item["field"])
            elif outcome == "duplicate":
                duplicate = True
            else:
                skipped.append(item["field"])
        if changed:
            self._derive(working, set(changed))
            self.quote_scopes.update(self._invalidate(working, before))
            pending = working.get("pending_question") or {}
            if pending.get("field") in changed:
                working["pending_question"] = None
        if changed or scope_op is not None:
            self.state.clear()
            self.state.update(working)
            self._applied = applied
            if scope_op is None:
                self._payloads.append(deepcopy(patch))
            else:
                self.quote_scopes.update(("hotel", "taxi", "fare", "dining"))
                self._scope_patch = deepcopy(patch)
                self._payloads.append({"_scope_tool_patch": deepcopy(patch)})
        receipt = {"base_version": self.base_version, "applied_fields": changed,
                   "skipped_fields": skipped, "duplicate": duplicate and not changed}
        if scope_op is not None:
            receipt.update(scope_changed=True, scope_operation=scope_op["op"],
                           trip_context_id=working["trip_context_id"])
        return receipt
