"""Private, per-run reuse of successful tool observations."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json


TTL_BY_TOOL = {
    "weather_forecast": 90,
    "search_flights": 45,
    "get-tickets": 45,
    "hotel_search": 45,
    "verify_travel_notice": 120,
    "web_fetch": 60,
    "web_search": 60,
    "search_travel_sources": 60,
    "route": 120,
    "taxi_points": 60,
}


def clock():
    return datetime.now(timezone.utc)


def query_fingerprint(capability, tool, arguments, bound, scope):
    # The caller normalizes and validates arguments before using this key. Runtime-generated
    # observation time and tool call IDs never participate in the identity of the lookup.
    value = [capability, tool["service_id"], tool["original_name"],
             tool["input_schema"], tool.get("provider_schema"), arguments, bound, scope]
    canonical = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class CachedObservation:
    body: str
    source_tool_call_id: str
    observed_at: datetime
    expires_at: datetime

    def trace(self):
        return {"source_tool_call_id": self.source_tool_call_id,
                "observed_at": self.observed_at.isoformat(), "expires_at": self.expires_at.isoformat()}


class QueryCache:
    def __init__(self):
        self.entries = {}

    def get(self, key):
        row = self.entries.get(key)
        if row is None:
            return None
        if not row.observed_at <= clock() < row.expires_at:
            self.entries.pop(key)
            return None
        return row

    def store(self, key, name, body, source_tool_call_id):
        observed_at = clock()
        row = CachedObservation(body, source_tool_call_id, observed_at,
                                observed_at + timedelta(seconds=TTL_BY_TOOL.get(name, 120)))
        self.entries[key] = row
        return row


class ToolErrorHistory:
    """Separate historical failures from still-unresolved tool actions."""
    def __init__(self, trace):
        self.rows = trace["error_history"] = []
        self.pending = trace["unresolved_errors"] = []
        self.keys = {}

    def fail(self, *, tool, key, call_id, code, validation=False):
        row = {"tool": tool, "tool_call_id": call_id, "code": code, "layer": "tool"}
        self.rows.append(row)
        identity = (tool, None if validation else key, validation)
        self.keys.setdefault(identity, []).append(row)
        self.pending.append(row.copy())

    def recover(self, tool, key, call_id):
        for identity in ((tool, key, False), (tool, None, True)):
            for row in self.keys.pop(identity, ()):
                row["recovered_by_tool_call_id"] = call_id
                self.pending[:] = [item for item in self.pending
                                   if item["tool_call_id"] != row["tool_call_id"]]

    def provider_attempts(self, tool, call_id, attempts):
        returned = set()
        rows = []
        for attempt in reversed(attempts):
            name = attempt.get("tool")
            if attempt.get("status", attempt.get("transport_status")) in {"returned", "success"}:
                returned.add(name)
            elif attempt.get("error"):
                row = {"tool": tool, "provider_tool": name, "tool_call_id": call_id,
                       "code": attempt["error"], "layer": "provider", "attempt": attempt.get("attempt")}
                if name in returned:
                    row["recovered_by_tool_call_id"] = call_id
                rows.append(row)
        self.rows.extend(reversed(rows))

    def codes(self):
        return list(dict.fromkeys(row["code"] for row in self.pending))
