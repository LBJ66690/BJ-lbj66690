"""Sanitized provider and benchmark event records."""
from contextvars import ContextVar
from datetime import datetime, timezone
import json
import os
import re
from urllib.parse import quote
from uuid import uuid4

from .core import MODEL, digest, read

PRIVATE_FIELDS = re.compile(
    r"^(?:authorization|proxy.authorization|cookie|set.cookie|password|password_hash|salt|"
    r"csrf(?:_token)?|(?:x.)?api.?key|(?:access|refresh|auth|confirmation|choice|form)[_-]?token|"
    r"token|headers|reasoning_content|reasoning_details|next_cursor)$", re.I)
SECRET_QUERY = re.compile(r"([?&](?:key|api_key|token|access_token|secret|signature|sig|auth)=)[^&\s\"'<>]+", re.I)
BEARER = re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]+", re.I)
ACTIVE_RUN = ContextVar("benchmark_run", default=None)


class BudgetExceeded(RuntimeError):
    pass


def sanitize(value, secrets=()):
    if isinstance(value, dict):
        return {k: sanitize(v, secrets) for k, v in value.items() if not PRIVATE_FIELDS.fullmatch(k)}
    if isinstance(value, (tuple, list)):
        return [sanitize(x, secrets) for x in value]
    if isinstance(value, str):
        for secret in secrets:
            value = value.replace(secret, "[redacted]")
        return SECRET_QUERY.sub(r"\1[redacted]", BEARER.sub("Bearer [redacted]", value))
    return value


class Journal:
    def __init__(self, path, credentials=()):
        self.path = path
        self.secrets = sorted({variant for s in credentials if s and len(s) >= 8
                               for variant in (s, quote(s, safe=""))}, key=len, reverse=True)

    def add(self, kind, **values):
        entry = {"at": datetime.now(timezone.utc).isoformat(), "kind": kind,
                 "run_id": ACTIVE_RUN.get(), **values}
        with self.path.open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(sanitize(entry, self.secrets), ensure_ascii=False, allow_nan=False) + "\n")
            f.flush()
            os.fsync(f.fileno())

    def rows(self):
        return [json.loads(line) for line in read(self.path).splitlines()] if self.path.exists() else []


def attach_provider_hooks(client, journal, limit, *, mode, allow_tools, header_timeout=None):
    """Observe each actual HTTP serialization and response without copying auth headers."""
    requests = 0

    async def request_hook(request):
        nonlocal requests
        body = json.loads(request.content)
        tools = body.get("tools") or ()
        action_phase = allow_tools and body.get("tool_choice") == "required" and any(
            tool.get("function", {}).get("name") == "finish_answer" for tool in tools)
        valid_efforts = {"max", "none"} if action_phase else {"max", "low"} if allow_tools and not tools else {"max"}
        if (body.get("model") != MODEL or body.get("reasoning_effort") not in valid_efforts
                or any(key in body for key in ("temperature", "top_p", "seed"))
                or (not allow_tools and any(key in body for key in ("tools", "tool_choice", "response_format")))):
            raise ValueError("ModelArts body does not match the frozen treatment")
        if requests >= limit:
            journal.add("model_budget_exhausted", limit=limit)
            raise BudgetExceeded("model request budget reached")
        requests += 1
        call_id = request.extensions["benchmark_call_id"] = uuid4().hex
        if header_timeout is not None:
            # A non-streaming service can finish generation before sending HTTP headers.
            # Keep the outer deadline across retries; restore the body idle limit at headers.
            timeouts = request.extensions["timeout"]
            request.extensions["benchmark_body_idle"] = timeouts["read"]
            timeouts["read"] = header_timeout
        journal.add("model_request", request_id=call_id, mode=mode, body=body,
                    schema_sha256=digest(body.get("tools")))

    async def response_hook(response):
        extensions = response.request.extensions
        if "benchmark_body_idle" in extensions:
            extensions["timeout"]["read"] = extensions["benchmark_body_idle"]
        provider_id = response.headers.get("x-request-id") or response.headers.get("request-id", "")
        headers = {"http": response.status_code,
                   "provider_id": provider_id if re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", provider_id) else None}
        extensions["benchmark_response_headers"] = headers
        journal.add("response_headers", request_id=extensions["benchmark_call_id"], mode=mode, **headers)
        if response.headers.get("content-type", "").partition(";")[0].strip().casefold() == "text/event-stream":
            extensions["benchmark_record_stream"] = record_response
            return
        await response.aread()
        try:
            payload = response.json()
        except ValueError:
            payload = {"invalid_json": True}
        record_response(response, payload)

    def record_response(response, payload):
        if isinstance(payload, dict):
            payload = {k: payload[k] for k in ("id","model","choices","usage","error","invalid_json") if k in payload}
        else:
            payload = {"invalid_shape": True}
        journal.add("model_response", request_id=response.request.extensions["benchmark_call_id"],
                    mode=mode, http=response.status_code, payload=payload)

    client.event_hooks["request"].append(request_hook)
    client.event_hooks["response"].append(response_hook)


def packets(events):
    """Match response body to the exact serialized model request."""
    sent = {row["request_id"]: row for row in events if row["kind"] == "model_request"}
    return [(sent[row["request_id"]], row) for row in events
            if row["kind"] == "model_response" and row["request_id"] in sent]


def valid_responses(events):
    valid = []
    for sent, row in packets(events):
        if not 200 <= row["http"] < 300:
            continue
        for choice in row["payload"].get("choices") or []:
            message = choice.get("message") or {}
            if message.get("tool_calls") or str(message.get("content") or "").strip():
                valid.append((sent, row, message))
    return valid
