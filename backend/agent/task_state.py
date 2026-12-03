"""Conversation-scoped service goals, independent of the public reply protocol."""
from copy import deepcopy
from dataclasses import asdict, dataclass, field, replace
from graphlib import CycleError, TopologicalSorter
from uuid import uuid4

from backend.tools.registry import MCPRegistryError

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

    @classmethod
    def for_choice(cls, conversation, run_id, version, previous, choice):
        if (not previous or previous.get("conversation") != conversation
                or previous.get("run_id") != choice.get("run_id") or previous["version"] >= version):
            return None
        task = cls(conversation, run_id, version, ())
        task.goals = {row["capability_ids"][0]: Goal(**row) for row in previous["goals"]}
        goal = task.goals.get("taxi.quote")
        if goal and goal.status == "needs_input" and goal.goal_id == choice.get("goal_id"):
            return task
        return None

    @classmethod
    def for_place_choice(cls, conversation, run_id, version, previous, selected, evidence_id, available_refs):
        task = cls(conversation, run_id, version, ())
        if previous is None or previous["version"] >= version:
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
        return {"conversation": self.conversation, "run_id": self.run_id, "version": self.version,
                "goals": [asdict(goal) for goal in self.goals.values()]}

    @property
    def composite(self):
        return len(self.goals) > 1

    def clarification(self):
        return next(iter(self.questions.values()), None)

    def ready(self, goal, *, allow_place_refinement=False):
        queryable = goal.status in {"pending", "running"} or (
            allow_place_refinement and (goal.status == "empty" or (
                goal.status == "needs_input" and goal.blocked_reason == "location_missing_or_ambiguous")))
        by_id = {row.goal_id: row for row in self.goals.values()}
        return queryable and all(by_id[dependency].status == "satisfied" for dependency in goal.depends_on)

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
        if goal and goal.status != "satisfied":
            goal.status = "unconfirmed" if has_material else "unavailable"
            goal.blocked_reason = reason

    def observe_notice_scope(self, observation, *, all_seen, all_confirmed):
        goal = self.goals.get("notice.verify")
        if goal is None:
            return
        if evidence_id := observation.get("evidence_id"):
            goal.evidence_ids.append(evidence_id)
        if all_seen and all_confirmed:
            goal.status, goal.blocked_reason = "satisfied", None
        elif all_seen:
            goal.status = "unconfirmed" if goal.evidence_ids else "unavailable"
            goal.blocked_reason = notice_gap_reason(observation.get("data") or {})

    def observe(self, name, observation):
        data = observation.get("data") or {}
        if name == "resolve_guizhou_place" and "place.resolve" in self.previously_satisfied:
            return  # The new lookup has its own observation; preserve the retained endpoint.
        if name == "resolve_guizhou_place" and observation.get("status") == "ambiguous":
            if goal := self.goals.get("place.resolve"):
                goal.status, goal.blocked_reason = "needs_input", "location_missing_or_ambiguous"
            return
        if name == "taxi_points" and data.get("kind") == "taxi_clarification":
            if goal := self.goals.get("taxi.quote"):
                goal.status = "needs_input"
                goal.blocked_reason = "location_missing_or_ambiguous"
            return
        if name == "verify_travel_notice" and data.get("claim", {}).get("status") not in {"confirmed", "contradicted"}:
            self.notice_unconfirmed(notice_gap_reason(data), bool(observation.get("evidence_id")))
            return
        if observation.get("status") == "no_evidence" or empty_goal_result(name, data):
            self.record_failure(name, "empty_result")
            return
        if observation.get("status") != "ok" or not observation.get("evidence_id"):
            return
        for capability, goal in self.goals.items():
            if CAPABILITIES[capability][1] != name or not self.permits(name):
                continue
            if name == "hotel_search" and data.get("detail_status") in {"missing", "partial"}:
                goal.status = "partial"
                goal.blocked_reason = "hotel_detail_missing"
            elif name == "hotel_search" and data.get("missing_requested_fields"):
                goal.status = "partial"
                goal.blocked_reason = "hotel_terms_missing"
            elif name == "taxi_points" and data.get("options"):
                goal.status = "needs_input"
                goal.missing_slots = ["pickup_choice"]
                goal.blocked_reason = "user_choice_required"
            else:
                goal.status = "satisfied"
            if name == "resolve_guizhou_place" and data.get("status") == "resolved":
                goal.known_slots["places"] = [
                    {"id": place["id"], "label": place["label"],
                     "access_points": [{"id": point["id"], "label": point["label"]}
                                       for point in place.get("access_points", ())]}
                    for place in data["matches"]]
            goal.evidence_ids.append(observation["evidence_id"])

    def continuation(self, previous):
        if (previous and previous.get("conversation") == self.conversation and previous.get("version") == self.version - 1
                and any(g["status"] != "satisfied" for g in previous["goals"])):
            return previous
        return None

    def registration(self, allowed, *, allow_new=False, previous=None):
        supported = sorted((CAPABILITIES.keys() if allow_new else self.goals.keys()) & allowed)
        item = {"type": "string", "enum": supported}
        schema = {"type": "object", "additionalProperties": False, "required": ["goals"], "properties": {
            "goals": {"type": "array", "minItems": 1, "maxItems": len(supported), "items": {
                "type": "object", "additionalProperties": False, "required": ["capability_id", "depends_on"],
                "properties": {"capability_id": item,
                               "depends_on": {"type": "array", "uniqueItems": True, "items": item}},
            }},
        }}
        if allow_new:
            props = schema["properties"]["goals"]["items"]["properties"]
            props["deliverable"] = {"type": "string", "minLength": 1, "maxLength": 100,
                                    "description": "游客想要的具体结果，例如查到出发当天的贵阳市区预报。"}
            props["missing_input"] = {"type": "string", "minLength": 1, "maxLength": 100,
                                      "description": "需要游客补充的条件，例如步行起点。已有条件时省略。"}
            if previous:
                schema["properties"]["resume_previous"] = {"type": "boolean", "description": "继续前一轮已登记的任务时为 true。"}
        return {"alias": REGISTER, "original_name": REGISTER, "service_id": "local-task",
                "description": "登记本轮已有用户目标及实际依赖。每个目标只写一次，独立目标的 depends_on 为空。",
                "input_schema": schema}

    def register(self, rows, *, allowed=None, previous=None):
        if len({row["capability_id"] for row in rows}) != len(rows):
            raise MCPRegistryError("invalid_goal_dependencies")
        goals = self.goals.copy()
        if previous:
            if goals or self.continuation(previous) is None:
                raise MCPRegistryError("invalid_goal_dependencies")
            goals = {row["capability_ids"][0]: Goal(**deepcopy(row)) for row in previous["goals"]}
        by_id = {row.goal_id: key for key, row in goals.items()}
        edges = {key: [by_id[item] for item in goal.depends_on] for key, goal in goals.items()}
        editable = {"pending", "needs_input"} if allowed is not None else {"pending"}
        for row in rows:
            key = row["capability_id"]
            if allowed is not None and (key not in allowed or key not in CAPABILITIES):
                raise MCPRegistryError("invalid_goal_dependencies")
            goal = goals.get(key)
            if previous and goal is not None and goal.status == "satisfied":
                continue  # A repeated entry acknowledges the retained receipt.
            if goal is None and allowed is not None:
                goal = Goal(uuid4().hex, CAPABILITIES[key][0], [key], {}, [])
            if goal is None or (not previous and goal.status not in editable):
                raise MCPRegistryError("invalid_goal_dependencies")
            if allowed is not None:
                missing = (row.get("missing_input") or "").strip()
                goal = replace(goal, deliverable=row.get("deliverable") or goal.deliverable,
                               status="needs_input" if missing else "pending",
                               missing_slots=[missing] if missing else [], blocked_reason="missing_user_input" if missing else None)
            goals[key] = goal
            edges[key] = row["depends_on"]
        if any(dep not in goals for deps in edges.values() for dep in deps):
            raise MCPRegistryError("invalid_goal_dependencies")
        try:
            TopologicalSorter(edges).prepare()
        except CycleError:
            raise MCPRegistryError("invalid_goal_dependencies") from None
        for key, dependencies in edges.items():
            goals[key] = replace(goals[key], depends_on=[goals[item].goal_id for item in dependencies])
        self.goals = goals
        receipt = {"goal_ids": {key: goal.goal_id for key, goal in self.goals.items()}}
        if previous:
            self.previously_satisfied = {key for key, goal in goals.items() if goal.status == "satisfied"}
            receipt["retained_evidence"] = {key: goals[key].evidence_ids for key in sorted(self.previously_satisfied)}
            if place := goals.get("place.resolve"):
                receipt["prior_places"] = place.known_slots.get("places", [])
        return receipt
