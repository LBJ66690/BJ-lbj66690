"""Run-local observations and bounded session reuse of read-only data."""
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from time import monotonic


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


SESSION_TTL = {"weather_forecast": 90, "route": 120, "search_guizhou_knowledge": 120}


def session_fingerprint(capability, tool, arguments, bound, *, owner, conversation,
                        trip_context, data_version, question=None):
    scope = ("v2-session-read-v1", owner, conversation, trip_context, data_version, question)
    return query_fingerprint(capability, tool, arguments, bound, scope)


def cacheable_read(name, data):
    if name == "weather_forecast":
        temperatures = data.get("temperature_c")
        chance = data.get("rain_probability_pct")
        return bool(data.get("date") and data.get("location") and isinstance(temperatures, list)
                    and len(temperatures) == 2 and all(type(value) in {int, float} for value in temperatures)
                    and type(chance) in {int, float} and 0 <= chance <= 100)
    if name == "route":
        return (data.get("mode") in {"car", "walk"} and isinstance(data.get("origin_id"), str)
                and isinstance(data.get("destination_id"), str)
                and type(data.get("duration_s")) is int and data["duration_s"] >= 0
                and type(data.get("distance_m")) is int and data["distance_m"] >= 0)
    return name == "search_guizhou_knowledge" and bool(
        data.get("corpus_version") and data.get("index_version") and data.get("hits"))


@dataclass(frozen=True)
class ReusableRead:
    data_json: bytes
    received_at: datetime
    cache_valid_until: datetime
    deadline: float
    source_published_at: str | None
    source_collected_at: str | None
    source_expires_at: str | None

    def data(self):
        return json.loads(self.data_json)

    def trace(self, *, hit):
        return {"cache_layer": "session", "cache_hit": hit, "received_at": self.received_at.isoformat(),
                "source_published_at": self.source_published_at, "source_collected_at": self.source_collected_at,
                "source_expires_at": self.source_expires_at, "cache_valid_until": self.cache_valid_until.isoformat(),
                "age_ms": max(0, int((clock() - self.received_at).total_seconds() * 1000))}


@dataclass(frozen=True)
class BatchReadResult:
    call_id: str
    data: dict | None
    error: str | None
    received_at: datetime | None
    from_session_cache: bool = False


class SessionReadCache:
    """Owned by one service event loop. Updates are synchronous and contain no await."""

    def __init__(self, *, max_entries=128, max_total_bytes=8 * 1024 * 1024, max_entry_bytes=256 * 1024):
        self.entries = OrderedDict()
        self.max_entries = max_entries
        self.max_total_bytes = max_total_bytes
        self.max_entry_bytes = max_entry_bytes
        self.total_bytes = 0

    def discard(self, key):
        if row := self.entries.pop(key, None):
            self.total_bytes -= len(row.data_json)

    def get(self, key):
        tick = monotonic()
        now = clock()
        for entry, row in tuple(self.entries.items()):
            if tick >= row.deadline or not row.received_at <= now < row.cache_valid_until:
                self.discard(entry)
        if row := self.entries.get(key):
            self.entries.move_to_end(key)
        return row

    def store(self, key, name, data, *, received_at=None):
        if not isinstance(data, dict) or name not in SESSION_TTL or not cacheable_read(name, data):
            return None
        source_expiry = data.get("source_expires_at") if "source_expires_at" in data else data.get("expires_at")
        stamp = received_at or clock()
        usable_until = stamp + timedelta(seconds=SESSION_TTL[name])
        if source_expiry is not None:
            try:
                expiry = datetime.fromisoformat(source_expiry)
            except (TypeError, ValueError):
                return None
            if expiry.tzinfo is None:
                return None
            usable_until = min(usable_until, expiry)
        seconds_left = (usable_until - clock()).total_seconds()
        if seconds_left <= 0:
            return None
        try:
            business = {key: value for key, value in data.items() if key not in {
                "provider_calls", "observation_id", "evidence_id", "next_cursor", "elapsed_ms",
            }}
            raw = json.dumps(business, ensure_ascii=False, allow_nan=False).encode("utf-8")
        except (TypeError, ValueError, OverflowError):
            return None
        if len(raw) > min(self.max_entry_bytes, self.max_total_bytes):
            return None
        row = ReusableRead(raw, stamp, usable_until, monotonic() + seconds_left,
                           data.get("source_published_at"), data.get("source_collected_at"), source_expiry)
        self.discard(key)
        self.entries[key] = row
        self.total_bytes += len(raw)
        while len(self.entries) > self.max_entries or self.total_bytes > self.max_total_bytes:
            self.discard(next(iter(self.entries)))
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
