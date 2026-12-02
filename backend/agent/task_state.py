"""Conversation-scoped service goals, independent of the public reply protocol."""
from dataclasses import asdict, dataclass, field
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

    def snapshot(self):
        return {"conversation": self.conversation, "run_id": self.run_id, "version": self.version,
                "goals": [asdict(goal) for goal in self.goals.values()]}

    @property
    def composite(self):
        return len(self.goals) > 1

    def clarification(self):
        return next(iter(self.questions.values()), None)

    def ready(self, goal):
        by_id = {row.goal_id: row for row in self.goals.values()}
        return goal.status in {"pending", "running"} and all(
            by_id[dependency].status == "satisfied" for dependency in goal.depends_on)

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

    def permits(self, tool_name):
        matching = [goal for capability, goal in self.goals.items() if CAPABILITIES[capability][1] == tool_name]
        return not matching or any(self.ready(goal) or (goal.status == "satisfied" and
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
        if name == "taxi_points" and data.get("kind") == "taxi_clarification":
            if goal := self.goals.get("taxi.quote"):
                goal.status = "needs_input"
                goal.blocked_reason = "location_missing_or_ambiguous"
            return
        if name == "verify_travel_notice" and data.get("claim", {}).get("status") not in {"confirmed", "contradicted"}:
            self.notice_unconfirmed(notice_gap_reason(data), bool(observation.get("evidence_id")))
            return
        if empty_goal_result(name, data):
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
            goal.evidence_ids.append(observation["evidence_id"])

    def registration(self, allowed):
        supported = sorted(set(self.goals) & allowed)
        item = {"type": "string", "enum": supported}
        schema = {"type": "object", "additionalProperties": False, "required": ["goals"], "properties": {
            "goals": {"type": "array", "minItems": 1, "maxItems": len(supported), "items": {
                "type": "object", "additionalProperties": False, "required": ["capability_id", "depends_on"],
                "properties": {"capability_id": item,
                               "depends_on": {"type": "array", "uniqueItems": True, "items": item}},
            }},
        }}
        return {"alias": REGISTER, "original_name": REGISTER, "service_id": "local-task",
                "description": "登记本轮已有用户目标及实际依赖。每个目标只写一次，独立目标的 depends_on 为空。",
                "input_schema": schema}

    def register(self, rows):
        if len({row["capability_id"] for row in rows}) != len(rows):
            raise MCPRegistryError("invalid_goal_dependencies")
        by_id = {row.goal_id: key for key, row in self.goals.items()}
        edges = {key: [by_id[item] for item in goal.depends_on] for key, goal in self.goals.items()}
        for row in rows:
            key = row["capability_id"]
            if self.goals[key].status != "pending":
                raise MCPRegistryError("invalid_goal_dependencies")
            edges[key] = row["depends_on"]

        def reaches_self(key, visited):
            return key in visited or any(reaches_self(edge, visited | {key}) for edge in edges[key])

        if any(reaches_self(key, set()) for key in edges):
            raise MCPRegistryError("invalid_goal_dependencies")
        for key, dependencies in edges.items():
            self.goals[key].depends_on = [self.goals[item].goal_id for item in dependencies]
        return {"goal_ids": {key: goal.goal_id for key, goal in self.goals.items()}}
