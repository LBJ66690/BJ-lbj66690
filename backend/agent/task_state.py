"""Conversation-scoped service goals, independent of the public reply protocol."""
from copy import deepcopy
from dataclasses import asdict, dataclass, field, replace
from graphlib import CycleError, TopologicalSorter
from hashlib import sha256
import json
from uuid import uuid4

from backend.tools.registry import MCPRegistryError
from travel_catalog import public_catalog

# Stable business capabilities map to the tool's original name, not a provider alias.
CAPABILITIES = {
    "weather.forecast": ("查天气", "weather_forecast"),
    "map.route": ("查路线", "route"),
    "rail.tickets": ("查铁路车票", "get-tickets"),
    "flight.search": ("查航班", "search_flights"),
    "hotel.search": ("查酒店", "hotel_search"),
    "dining.search": ("查餐饮", "dining_search"),
    "fare.family": ("查门票", "family_fare"),
    "taxi.quote": ("查打车费用", "taxi_points"),
    "notice.verify": ("核对公告", "verify_travel_notice"),
    "knowledge.search": ("查贵州知识库", "search_guizhou_knowledge"),
    "place.resolve": ("核对地点", "resolve_guizhou_place"),
    "fare.summary": ("汇总已知费用和缺项", "cost_summary"),
    "travel.form": ("准备查询表单", "offer_travel_form"),
}
REGISTER = "register_goals"
MAX_GOALS = 12
TERMINAL = {"satisfied", "cancelled"}
INPUT_FIELDS = {
    "weather.forecast": {"place", "date"},
    "map.route": {"origin", "destination", "mode"},
    "rail.tickets": {"origin", "destination", "date", "adults"},
    "flight.search": {"origin", "destination", "depart_date", "adults"},
    "hotel.search": {"place_id", "check_in", "nights", "rooms", "adults", "children"},
    "dining.search": {"place", "date"},
    "fare.family": {"park_id", "date", "adults"},
    "taxi.quote": {"origin", "destination", "departure_at", "vehicle_class"},
    "notice.verify": {"subject", "target_date", "claim_type", "direction"},
    "knowledge.search": {"query", "city", "historical_only"},
    "place.resolve": {"query", "kind", "region"},
    "fare.summary": set(),
    "travel.form": {"task_type"},
}
PLACE_INPUTS = {"place", "place_id", "origin", "destination", "park_id", "subject"}
INPUT_SCHEMA = {
    "type": "object", "minProperties": 1, "maxProperties": 8, "additionalProperties": False,
    "properties": {name: {"type": ["string", "integer", "boolean"], "maxLength": 160}
                   for name in sorted(set().union(*INPUT_FIELDS.values()))},
}
RESULT_ROWS = {"hotel_search": ("candidates",), "search_flights": ("options", "flights"),
               "get-tickets": ("trains",), "taxi_points": ("options",), "family_fare": ("lines",),
               "dining_search": ("candidates",)}
EMPTY_CODES = {"empty", "empty_result", "no_match", "not_found"}
UNAVAILABLE_CODES = {"timeout", "unbound", "provider_error", "auth_failed", "rate_limited",
                     "quota_exhausted", "out_of_window", "invalid_response", "parameter_repair_exhausted"}


def empty_goal_result(name, data):
    if name == "taxi_points" and data.get("kind") == "taxi_clarification":
        return False
    fields = RESULT_ROWS.get(name)
    if fields is None:
        return False
    body = data.get("result", data)
    return not isinstance(body, dict) or not any(isinstance(body.get(key), list) and body[key] for key in fields)


@dataclass
class Goal:
    goal_id: str
    deliverable: str
    capability_ids: list[str]
    known_slots: dict
    missing_slots: list[str]
    status: str = "pending"
    depends_on: list[str] = field(default_factory=list)
    evidence_ids: list[str] = field(default_factory=list)
    blocked_reason: str | None = None
    source_message_id: str | None = None
    input_constraints: dict = field(default_factory=dict)
    revision: int = 1
    receipt_input_sha256: str | None = None


@dataclass(frozen=True)
class GoalTicket:
    run_id: str
    trip_context_id: int | None
    goal_id: str
    revision: int
    tool: str
    inputs_sha256: str


def notice_gap_reason(report):
    for stage in reversed(report.get("stages", [])):
        if stage.get("status") == "timeout" or stage.get("reason") == "timeout":
            return "notice_timeout"
    if report.get("claim", {}).get("status") == "conflicted":
        return "notice_conflict"
    return "notice_unconfirmed"


class TaskState:
    def __init__(self, conversation, run_id, version, rows, previous=None):
        self.conversation = conversation
        self.run_id = run_id
        self.version = version
        self.trip_context_id = None
        self.source_message_id = None
        former = {}
        if previous and previous.get("conversation") == conversation and previous.get("version", version) < version:
            former = {row["capability_ids"][0]: row for row in previous["goals"]}
        self.goals = {}
        self.questions = {}
        self.previously_satisfied = set()
        for capability, known, missing in rows:
            old = former.get(capability, {})
            if len(former) > 1 and old.get("status") == "satisfied" and old["known_slots"] == known and not missing:
                self.goals[capability] = Goal(**old)
                self.previously_satisfied.add(capability)
                continue
            self.goals[capability] = Goal(
                old.get("goal_id") or uuid4().hex, CAPABILITIES[capability][0], [capability],
                known, [missing[0]] if missing else [],
                status="needs_input" if missing else "pending",
                blocked_reason=missing[0] if missing else None,
            )
            if missing:
                self.questions[capability] = missing

        # A reused result may have depended on an earlier goal absent from this turn.
        active_ids = {goal.goal_id for goal in self.goals.values()}
        for capability in self.previously_satisfied:
            goal = self.goals[capability]
            goal.depends_on = [goal_id for goal_id in goal.depends_on if goal_id in active_ids]

    def bind_scope(self, trip_context_id, source_message_id):
        if self.trip_context_id is not None and self.trip_context_id != trip_context_id:
            self.goals.clear()
            self.questions.clear()
            self.previously_satisfied.clear()
        self.trip_context_id = trip_context_id
        self.source_message_id = source_message_id

    def same_scope(self, previous):
        if not previous or previous.get("conversation") != self.conversation:
            return False
        if self.trip_context_id is None:
            return True
        return previous.get("trip_context_id", 1) == self.trip_context_id

    def retain_cancellations(self, previous):
        if (not self.same_scope(previous) or previous["version"] >= self.version
                or not self.source_message_id):
            return
        for row in previous["goals"]:
            if row["status"] == "cancelled" or row.get("blocked_reason") == "dependency_cancelled":
                goal = Goal(**deepcopy(row))
                self.goals.setdefault(goal.capability_ids[0], goal)

    @classmethod
    def for_choice(cls, conversation, run_id, version, previous, choice, *,
                   trip_context_id=None, source_message_id=None):
        task = cls(conversation, run_id, version, ())
        task.bind_scope(trip_context_id, source_message_id)
        if (not task.same_scope(previous) or previous.get("run_id") != choice.get("run_id")
                or previous["version"] >= version):
            return None
        task.goals = {row["capability_ids"][0]: Goal(**deepcopy(row)) for row in previous["goals"]}
        goal = task.goals.get("taxi.quote")
        if goal and goal.status == "needs_input" and goal.goal_id == choice.get("goal_id"):
            return task
        return None

    @classmethod
    def for_place_choice(cls, conversation, run_id, version, previous, selected, evidence_id, available_refs, *,
                         trip_context_id=None, source_message_id=None):
        task = cls(conversation, run_id, version, ())
        task.bind_scope(trip_context_id, source_message_id)
        if not task.same_scope(previous) or previous["version"] >= version:
            return task, set()
        task.goals = {row["capability_ids"][0]: Goal(**deepcopy(row)) for row in previous["goals"]}
        goal = task.goals.get("place.resolve")
        invalidated = {row.goal_id for row in task.goals.values()
                       if row.status == "satisfied" and row.evidence_ids and available_refs.isdisjoint(row.evidence_ids)}
        changed = set(invalidated)
        if evidence_id and goal and (goal.status == "satisfied" or (
                goal.status == "needs_input" and goal.blocked_reason == "location_missing_or_ambiguous")):
            if [item["id"] for item in goal.known_slots.get("places", ())] != [selected["id"]]:
                changed.add(goal.goal_id)
            goal.known_slots["places"] = [deepcopy(selected)]
            goal.status, goal.blocked_reason = "satisfied", None
            goal.missing_slots = []
            goal.evidence_ids = [evidence_id]
            invalidated.discard(goal.goal_id)
        while dependents := {row.goal_id for row in task.goals.values()
                             if row.goal_id not in changed and changed.intersection(row.depends_on)}:
            changed.update(dependents)
            invalidated.update(dependents)
        discarded = set()
        for row in task.goals.values():
            if row.goal_id in invalidated and row.status == "satisfied":
                discarded.update(row.evidence_ids)
                row.status, row.blocked_reason = "pending", None
                row.evidence_ids = []
        task.previously_satisfied = {key for key, goal in task.goals.items() if goal.status == "satisfied"}
        return task, discarded

    def snapshot(self):
        packet = {"conversation": self.conversation, "run_id": self.run_id, "version": self.version,
                  "goals": [asdict(goal) for goal in self.goals.values()]}
        if self.trip_context_id is not None:
            packet["trip_context_id"] = self.trip_context_id
        return packet

    @property
    def composite(self):
        return sum(goal.status != "cancelled" for goal in self.goals.values()) > 1

    def clarification(self):
        return next((text for key, text in self.questions.items()
                     if self.goals[key].status == "needs_input"), None)

    def workload_tier(self, available):
        pending = {goal.goal_id: goal for capability, goal in self.goals.items()
                   if capability in available and goal.status == "pending"}
        satisfied = {goal.goal_id for goal in self.goals.values() if goal.status == "satisfied"}
        while blocked := [key for key, goal in pending.items()
                          if any(dep not in pending and dep not in satisfied for dep in goal.depends_on)]:
            for key in blocked:
                del pending[key]
        if len(pending) > 3 or any(dep in pending for goal in pending.values() for dep in goal.depends_on):
            return "dependent"
        if len(pending) > 1:
            return "composite"
        return None

    def ready(self, goal, *, allow_place_refinement=False):
        queryable = goal.status in {"pending", "running"} or (
            allow_place_refinement and (goal.status == "empty" or (
                goal.status == "needs_input" and goal.blocked_reason == "location_missing_or_ambiguous")))
        by_id = {row.goal_id: row for row in self.goals.values()}
        return queryable and all(dependency in by_id and by_id[dependency].status == "satisfied"
                                 for dependency in goal.depends_on)

    def actionable(self, available):
        for capability, goal in self.goals.items():
            if capability not in available or not self.ready(goal):
                continue
            slots = goal.known_slots
            if capability == "hotel.search" and not (
                slots.get("party", {}).get("adults") and all(slots.get(field) for field in ("check_in", "nights", "rooms"))
            ):
                continue
            if capability in {"rail.tickets", "flight.search", "taxi.quote"} and not all(
                slots.get("route", {}).get(field) for field in ("origin", "destination")
            ):
                continue
            if capability in {"rail.tickets", "flight.search"} and len(slots.get("dates", ())) != 1:
                continue
            yield {"capability": capability, "goal_id": goal.goal_id, "task": goal.deliverable,
                   "known": slots, "tool": available[capability]["alias"]}

    def permits(self, tool_name, *, seen_goals=None):
        place_lookup = tool_name == "resolve_guizhou_place"
        if place_lookup and "place.resolve" in self.previously_satisfied:
            # A retained destination does not resolve a newly supplied origin.
            return True
        matching = [goal for capability, goal in self.goals.items() if CAPABILITIES[capability][1] == tool_name]
        return not matching or any((self.ready(goal, allow_place_refinement=place_lookup)
                                    and (seen_goals is None or seen_goals.issuperset(goal.depends_on)))
                                   or (goal.status == "satisfied" and
                                   goal.capability_ids[0] not in self.previously_satisfied) for goal in matching)

    def ticket(self, tool_name, arguments):
        if self.source_message_id is None:
            return None
        for capability, goal in self.goals.items():
            if CAPABILITIES[capability][1] != tool_name or not self.permits(tool_name):
                continue
            if capability == "place.resolve" and capability in self.previously_satisfied:
                return None
            for key, expected in goal.input_constraints.items():
                actual = self._canonical_input(key, arguments.get(key))
                expected = self._canonical_input(key, expected)
                if type(actual) is not type(expected) or actual != expected:
                    raise MCPRegistryError("goal_input_mismatch")
            canonical = {key: self._canonical_input(key, value) for key, value in arguments.items()}
            digest = sha256(json.dumps(canonical, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
            return GoalTicket(self.run_id, self.trip_context_id, goal.goal_id, goal.revision, tool_name, digest)
        return None

    @staticmethod
    def _canonical_input(key, value):
        if key in PLACE_INPUTS and isinstance(value, str):
            matches = public_catalog().resolve(value)
            if len(matches) == 1:
                return matches[0].id
        return value.strip() if isinstance(value, str) else value

    def _matching_goal(self, name, ticket):
        for capability, goal in self.goals.items():
            if CAPABILITIES[capability][1] != name or not self.permits(name):
                continue
            if self.source_message_id is None:
                return goal
            if (ticket is not None and ticket.run_id == self.run_id and ticket.trip_context_id == self.trip_context_id
                    and ticket.goal_id == goal.goal_id and ticket.revision == goal.revision and ticket.tool == name
                    and (goal.receipt_input_sha256 is None or goal.status != "satisfied"
                         or goal.receipt_input_sha256 == ticket.inputs_sha256)):
                return goal
        return None

    def link_choice(self, packet):
        goal = self.goals.get("taxi.quote")
        choice = packet.get("_waiting_choice")
        if goal and choice and choice["task"] == "taxi_quote":
            choice["goal_id"] = goal.goal_id
        return packet

    def choose_taxi(self, evidence_id):
        goal = self.goals["taxi.quote"]
        goal.status = "satisfied"
        goal.missing_slots = []
        goal.evidence_ids.append(evidence_id)
        goal.blocked_reason = None

    def record_taxi_failure(self, reason):
        goal = self.goals["taxi.quote"]
        goal.status = "failed"
        goal.missing_slots = []
        goal.blocked_reason = reason

    def reconcile(self, available):
        for capability, goal in self.goals.items():
            if goal.status == "pending" and capability not in available:
                goal.status = "unavailable"
                goal.blocked_reason = "capability_unavailable"

    def record_failure(self, name, reason):
        for capability, goal in self.goals.items():
            if CAPABILITIES[capability][1] != name or not self.ready(goal):
                continue
            if reason in EMPTY_CODES:
                goal.status = "empty"
            elif reason in UNAVAILABLE_CODES:
                goal.status = "unavailable"
            else:
                continue
            goal.blocked_reason = reason

    def notice_unconfirmed(self, reason, has_material=False):
        goal = self.goals.get("notice.verify")
        if goal and goal.status not in TERMINAL:
            goal.status = "unconfirmed" if has_material else "unavailable"
            goal.blocked_reason = reason

    def observe_notice_scope(self, observation, *, all_seen, all_confirmed, ticket=None):
        goal = self._matching_goal("verify_travel_notice", ticket)
        if goal is None:
            return
        if evidence_id := observation.get("evidence_id"):
            goal.evidence_ids.append(evidence_id)
        if all_seen and all_confirmed:
            goal.status, goal.blocked_reason = "satisfied", None
            if ticket is not None:
                goal.receipt_input_sha256 = ticket.inputs_sha256
        elif all_seen:
            goal.status = "unconfirmed" if goal.evidence_ids else "unavailable"
            goal.blocked_reason = notice_gap_reason(observation.get("data") or {})

    def observe(self, name, observation, *, ticket=None):
        data = observation.get("data") or {}
        if name == "resolve_guizhou_place" and "place.resolve" in self.previously_satisfied:
            return  # The new lookup has its own observation; preserve the retained endpoint.
        goal = self._matching_goal(name, ticket)
        if goal is None:
            return
        if (name == "resolve_guizhou_place" and observation.get("status") == "ambiguous"
                or name == "taxi_points" and data.get("kind") == "taxi_clarification"):
            goal.status, goal.blocked_reason = "needs_input", "location_missing_or_ambiguous"
            return
        if name == "verify_travel_notice" and data.get("claim", {}).get("status") not in {"confirmed", "contradicted"}:
            self.notice_unconfirmed(notice_gap_reason(data), bool(observation.get("evidence_id")))
            return
        if observation.get("status") == "no_evidence" or empty_goal_result(name, data):
            self.record_failure(name, "empty_result")
            return
        if observation.get("status") != "ok" or not observation.get("evidence_id"):
            return
        if name == "hotel_search" and data.get("detail_status") in {"missing", "partial"}:
            goal.status, goal.blocked_reason = "partial", "hotel_detail_missing"
        elif name == "hotel_search" and data.get("missing_requested_fields"):
            goal.status, goal.blocked_reason = "partial", "hotel_terms_missing"
        elif name == "taxi_points" and data.get("options"):
            goal.status, goal.blocked_reason = "needs_input", "user_choice_required"
            goal.missing_slots = ["pickup_choice"]
        else:
            goal.status, goal.blocked_reason = "satisfied", None
        if name == "resolve_guizhou_place" and data.get("status") == "resolved":
            goal.known_slots["places"] = [
                {"id": place["id"], "label": place["label"],
                 "access_points": [{"id": point["id"], "label": point["label"]}
                                   for point in place.get("access_points", ())]}
                for place in data["matches"]]
        if observation["evidence_id"] not in goal.evidence_ids:
            goal.evidence_ids.append(observation["evidence_id"])
        if ticket is not None:
            goal.receipt_input_sha256 = ticket.inputs_sha256

    def continuation(self, previous):
        if (self.same_scope(previous) and previous.get("version") == self.version - 1
                and (self.source_message_id is not None or any(g["status"] != "satisfied" for g in previous["goals"]))):
            return previous
        return None

    def registration(self, allowed, *, allow_new=False, previous=None):
        supported = sorted((CAPABILITIES.keys() if allow_new else self.goals.keys()) & allowed)
        item = {"type": "string", "enum": supported}
        goal_fields = {"deliverable": {"type": "string", "minLength": 1, "maxLength": 100},
                       "missing_input": {"type": "string", "minLength": 1, "maxLength": 100},
                       "inputs": INPUT_SCHEMA, "depends_on": {"type": "array", "uniqueItems": True, "items": item}}
        schema = {"type": "object", "additionalProperties": False, "required": ["goals"], "properties": {
            "goals": {"type": "array", "minItems": 1, "maxItems": min(MAX_GOALS, len(supported)), "items": {
                "type": "object", "additionalProperties": False, "required": ["capability_id", "depends_on"],
                "properties": {"capability_id": item, "depends_on": goal_fields["depends_on"]},
            }},
        }}
        if allow_new:
            schema["properties"]["goals"]["items"]["properties"].update(goal_fields)
            if previous:
                schema["properties"]["resume_previous"] = {
                    "type": "boolean", "description": "继续前一轮已登记的任务时为 true。"}
            if self.source_message_id is not None:
                schema.pop("required")
                schema["anyOf"] = [{"required": ["goals"]}, {"required": ["goal_updates"]}]
                if not supported:
                    schema["properties"].pop("goals")
                    schema["anyOf"] = [{"required": ["goal_updates"]}]
                schema["properties"]["goal_updates"] = {
                    "type": "array", "minItems": 1, "maxItems": MAX_GOALS, "items": {
                        "type": "object", "additionalProperties": False,
                        "required": ["goal_id", "op", "source_message_id"],
                        "properties": {**goal_fields, "goal_id": {"type": "string", "maxLength": 128},
                                       "op": {"type": "string", "enum": ["continue", "cancel", "replace"]},
                                       "source_message_id": {"type": "string", "enum": [self.source_message_id]}},
                    }}
        return {"alias": REGISTER, "original_name": REGISTER, "service_id": "local-task",
                "description": "登记本轮用户目标及依赖。已有目标按服务端 goal_id 继续、取消或替换。"
                               "简单答复和单项查询无需登记。独立目标的 depends_on 为空。",
                "input_schema": schema}

    def _checked_inputs(self, capability, inputs):
        if (not isinstance(inputs, dict) or set(inputs) - INPUT_FIELDS[capability]
                or any(type(value) not in (str, int, bool) or (isinstance(value, str) and not 1 <= len(value) <= 160)
                       for value in inputs.values())):
            raise MCPRegistryError("invalid_goal_inputs")
        return inputs

    def _set_goal_details(self, goal, row):
        missing = (row.get("missing_input") or "").strip()
        return replace(goal, deliverable=row.get("deliverable") or goal.deliverable,
                       status="needs_input" if missing else "pending", missing_slots=[missing] if missing else [],
                       blocked_reason="missing_user_input" if missing else None)

    def register(self, rows, *, allowed=None, previous=None, updates=(), available_refs=None):
        if (len(rows) > MAX_GOALS or len(updates) > MAX_GOALS
                or not rows and not updates or len({row["capability_id"] for row in rows}) != len(rows)):
            raise MCPRegistryError("invalid_goal_dependencies")
        goals = deepcopy(self.goals)
        if previous:
            if (any(g.status != "cancelled" and g.blocked_reason != "dependency_cancelled" for g in goals.values())
                    or self.continuation(previous) is None):
                raise MCPRegistryError("invalid_goal_dependencies")
            goals = {row["capability_ids"][0]: Goal(**deepcopy(row)) for row in previous["goals"]}
        by_id = {row.goal_id: key for key, row in goals.items()}
        # A cancellation guard may be projected without its already satisfied prerequisites.
        edges = {key: [by_id[item] for item in goal.depends_on if item in by_id] for key, goal in goals.items()}
        invalidated = set()
        if self.source_message_id and available_refs is not None and previous:
            for goal in goals.values():
                if goal.status == "satisfied" and not set(goal.evidence_ids) <= available_refs:
                    invalidated.update(goal.evidence_ids)
                    goal.evidence_ids = []
                    goal.receipt_input_sha256 = None
                    goal.status, goal.blocked_reason = "unavailable", "evidence_unavailable"
        editable = {"pending", "needs_input"} if allowed is not None else {"pending"}
        for row in rows:
            key = row["capability_id"]
            if allowed is not None and (key not in allowed or key not in CAPABILITIES):
                raise MCPRegistryError("invalid_goal_dependencies")
            goal = goals.get(key)
            if goal is not None and goal.status == "cancelled":
                raise MCPRegistryError("goal_cancelled")
            inputs = self._checked_inputs(key, row.get("inputs", {})) if key in CAPABILITIES else {}
            if previous and goal is not None and goal.status == "satisfied":
                if inputs and goal.input_constraints != inputs:
                    raise MCPRegistryError("goal_replacement_required")
                continue
            if goal is None and allowed is not None:
                goal = Goal(uuid4().hex, CAPABILITIES[key][0], [key], {}, [],
                            source_message_id=self.source_message_id)
            if goal is None or (not previous and goal.status not in editable):
                raise MCPRegistryError("invalid_goal_dependencies")
            if inputs:
                if goal.input_constraints and goal.input_constraints != inputs:
                    raise MCPRegistryError("goal_replacement_required")
                goal.input_constraints = inputs
            if allowed is not None:
                goal = self._set_goal_details(goal, row)
            goals[key] = goal
            edges[key] = row["depends_on"]

        changed = self._apply_updates(goals, edges, by_id, allowed, updates, invalidated)
        if len(goals) > MAX_GOALS or any(dep not in goals for deps in edges.values() for dep in deps):
            raise MCPRegistryError("invalid_goal_dependencies")
        try:
            TopologicalSorter(edges).prepare()
        except CycleError:
            raise MCPRegistryError("invalid_goal_dependencies") from None
        for key, dependencies in edges.items():
            goals[key].depends_on = [goals[item].goal_id for item in dependencies]
        self.goals = goals
        self.previously_satisfied.intersection_update(
            key for key, goal in goals.items() if goal.status == "satisfied")
        receipt = {"goal_ids": {key: goal.goal_id for key, goal in self.goals.items()}}
        if previous:
            self.previously_satisfied = {key for key, goal in goals.items() if goal.status == "satisfied"}
            receipt["retained_evidence"] = {key: goals[key].evidence_ids for key in sorted(self.previously_satisfied)}
            if place := goals.get("place.resolve"):
                if place.status == "satisfied":
                    receipt["prior_places"] = place.known_slots.get("places", [])
        if updates:
            receipt["updated_goals"] = changed
        if invalidated:
            current_evidence = {ref for goal in goals.values() if goal.status == "satisfied" for ref in goal.evidence_ids}
            receipt["invalidated_evidence"] = sorted(invalidated - current_evidence)
        return receipt

    def _apply_updates(self, goals, edges, by_id, allowed, updates, invalidated):
        touched = set()
        changed = []
        for update in updates:
            goal_id, action = update.get("goal_id"), update.get("op")
            if (not self.source_message_id or update.get("source_message_id") != self.source_message_id
                    or goal_id not in by_id or goal_id in touched or action not in {"continue", "cancel", "replace"}):
                raise MCPRegistryError("invalid_goal_update")
            touched.add(goal_id)
            key = by_id[goal_id]
            goal = goals[key]
            if action == "cancel":
                if set(update) - {"goal_id", "op", "source_message_id"}:
                    raise MCPRegistryError("invalid_goal_update")
                if goal.status != "cancelled":
                    goal.status, goal.blocked_reason = "cancelled", "cancelled_by_user"
                    goal.missing_slots = []
                    goal.revision += 1
                    self._dependent_updates(key, goals, edges, invalidated, cancelled=True)
            elif allowed is not None and key not in allowed:
                raise MCPRegistryError("goal_capability_unavailable")
            elif action == "replace":
                inputs = self._checked_inputs(key, update.get("inputs", {}))
                invalidated.update(goal.evidence_ids)
                goal = Goal(uuid4().hex, goal.deliverable, [key], {}, [],
                            source_message_id=self.source_message_id, input_constraints=inputs,
                            revision=goal.revision + 1)
                goals[key] = self._set_goal_details(goal, update)
                if "depends_on" in update:
                    edges[key] = update["depends_on"]
                self._dependent_updates(key, goals, edges, invalidated, cancelled=False)
            else:
                if goal.status == "cancelled" or goal.blocked_reason == "dependency_cancelled":
                    raise MCPRegistryError("goal_replacement_required")
                if "depends_on" in update or "deliverable" in update:
                    raise MCPRegistryError("goal_replacement_required")
                inputs = self._checked_inputs(key, update.get("inputs", {}))
                if goal.status == "satisfied":
                    if inputs or "missing_input" in update:
                        raise MCPRegistryError("goal_replacement_required")
                    changed.append({"goal_id": goal.goal_id, "op": action, "status": goal.status})
                    continue
                if any(name in goal.input_constraints and goal.input_constraints[name] != value
                       for name, value in inputs.items()):
                    raise MCPRegistryError("goal_replacement_required")
                goal.input_constraints.update(inputs)
                if inputs or "missing_input" in update:
                    goals[key] = self._set_goal_details(goal, update)
                elif goal.status not in {"pending", "needs_input"}:
                    goal.status, goal.blocked_reason = "pending", None
            changed.append({"goal_id": goals[key].goal_id, "op": action, "status": goals[key].status})
        return changed

    @staticmethod
    def _dependent_updates(key, goals, edges, invalidated, *, cancelled):
        affected = {key}
        while found := {dep for dep, needs in edges.items() if dep not in affected and affected.intersection(needs)}:
            affected.update(found)
        for name in affected - {key}:
            goal = goals[name]
            if goal.status == "cancelled":
                continue
            invalidated.update(goal.evidence_ids)
            goal.revision += 1
            goal.receipt_input_sha256 = None
            if cancelled:
                goal.status, goal.blocked_reason = "blocked", "dependency_cancelled"
            elif goal.blocked_reason != "dependency_cancelled":
                goal.evidence_ids = []
                goal.status = "needs_input" if goal.missing_slots else "pending"
                goal.blocked_reason = "missing_user_input" if goal.missing_slots else None
