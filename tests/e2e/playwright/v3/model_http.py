"""Observe ModelArts HTTP through its native client during the authorized V3 browser run."""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from threading import Lock
from unittest.mock import patch

from backend.agent.context_manager import estimated_tokens, serialized
from backend.providers.modelarts_runtime import MODELARTS_ENDPOINT, MODELARTS_MODEL, ModelArtsRuntime


_PRICE_CNY_PER_MILLION = {
    "day": {"input": 2, "cached_input": 0.04, "output": 8},
    "night": {"input": 1, "cached_input": 0.02, "output": 4},
}
_LOG_ID = re.compile(r"[A-Za-z0-9_.-]{1,96}")
_FINISH_REASONS = {"stop", "length", "tool_calls", "content_filter", "function_call"}
_REQUEST_EXTENSION = "v3_acceptance_request_id"


class ModelHttpRejected(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _count(value):
    return value if type(value) is int and value >= 0 else None


def _usage(payload):
    source = payload.get("usage") if isinstance(payload, dict) else None
    if not isinstance(source, dict):
        return None
    prompt = _count(source.get("prompt_tokens", source.get("input_tokens")))
    completion = _count(source.get("completion_tokens", source.get("output_tokens")))
    if prompt is None or completion is None:
        return None
    details = source.get("prompt_tokens_details")
    cached = _count(details.get("cached_tokens")) if isinstance(details, dict) else None
    if cached is None:
        cached = _count(source.get("prompt_cache_hit_tokens", source.get("cache_read_input_tokens")))
    return {"prompt_tokens": prompt, "completion_tokens": completion,
            "cached_prompt_tokens": cached if cached is not None and cached <= prompt else None}


def _finish_reason(payload):
    choices = payload.get("choices") if isinstance(payload, dict) else None
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        reason = choices[0].get("finish_reason")
        if isinstance(reason, str) and reason in _FINISH_REASONS:
            return reason
    return None


class ModelHttpLedger:
    def __init__(self, path, *, max_requests, authorization_reference):
        if type(max_requests) is not int or max_requests < 1:
            raise ValueError("max_requests must be a positive integer")
        if not isinstance(authorization_reference, str) or not 1 <= len(authorization_reference) <= 256:
            raise ValueError("authorization_reference must be a short label")
        self.path = Path(path)
        self.max_requests = max_requests
        self.authorization_reference = authorization_reference
        self._scope = ContextVar("v3_http_run_scope", default=(None, None))
        self._lock = Lock()
        self._requests = 0
        self._blocked = 0
        self._responses = {}
        self._usage = {}
        self._finalized = 0
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("x", encoding="utf-8", newline="\n"):
            pass
        self._write("authorization", max_requests=max_requests, model=MODELARTS_MODEL,
                    authorization_reference=authorization_reference, price_cny_per_million=_PRICE_CNY_PER_MILLION)

    def _write(self, kind, **fields):
        row = {"at_utc": datetime.now(timezone.utc).isoformat(), "kind": kind, **fields}
        with self.path.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
            stream.flush()
            os.fsync(stream.fileno())

    @contextmanager
    def run_scope(self, run_id, conversation_id):
        if any(not isinstance(value, str) or not _LOG_ID.fullmatch(value)
               for value in (run_id, conversation_id)):
            raise ValueError("invalid V3 run scope")
        mark = self._scope.set((run_id, conversation_id))
        try:
            yield
        finally:
            self._scope.reset(mark)

    def _reject(self, code, run_id, conversation_id):
        self._blocked += 1
        self._write("request_blocked", code=code, run_id=run_id, conversation_id=conversation_id)
        raise ModelHttpRejected(code)

    async def _before_request(self, request):
        run_id, conversation_id = self._scope.get()
        with self._lock:
            if not run_id:
                self._reject("model_http_run_scope_required", run_id, conversation_id)
            if request.method != "POST" or str(request.url) != MODELARTS_ENDPOINT:
                self._reject("model_http_endpoint_rejected", run_id, conversation_id)
            if self._requests >= self.max_requests:
                self._reject("model_http_budget_exceeded", run_id, conversation_id)
            try:
                body = json.loads(request.content)
            except (ValueError, UnicodeError):
                self._reject("model_http_body_rejected", run_id, conversation_id)
            decision = (isinstance(body, dict) and body.get("tool_choice") == "required"
                        and body.get("thinking") == {"type": "disabled"}
                        and isinstance(body.get("tools"), list)
                        and any(tool.get("function", {}).get("name") == "finish_answer"
                                for tool in body["tools"] if isinstance(tool, dict)))
            allowed_efforts = ("max", "low", "none") if decision else ("max", "low")
            if (not isinstance(body, dict) or body.get("model") != MODELARTS_MODEL
                    or body.get("reasoning_effort") not in allowed_efforts
                    or not isinstance(body.get("messages"), list)
                    or (body.get("tools") is not None and not isinstance(body["tools"], list))
                    or type(body.get("stream")) is not bool
                    or not _count(body.get("max_tokens"))
                    or any(key in body for key in ("temperature", "top_p", "seed"))):
                self._reject("model_http_body_rejected", run_id, conversation_id)
            messages = body["messages"]
            tools = body.get("tools") or []
            schema_tokens = estimated_tokens(tools) if tools else 0
            request_id = f"maas-{self._requests + 1:04d}"
            self._write("model_request", request_id=request_id, run_id=run_id, conversation_id=conversation_id,
                        model=MODELARTS_MODEL, stream=body["stream"], reasoning_effort=body["reasoning_effort"],
                        provider_max_tokens=body["max_tokens"], message_count=len(messages),
                        tool_schema_count=len(tools), tool_schema_tokens_estimated=schema_tokens,
                        context_tokens_estimated=estimated_tokens(messages) + schema_tokens,
                        tool_schema_sha256=sha256(serialized(tools)).hexdigest(),
                        wire_bytes=len(request.content))
            self._requests += 1
            request.extensions[_REQUEST_EXTENSION] = request_id

    def _response_headers(self, response, credential):
        request_id = response.request.extensions[_REQUEST_EXTENSION]
        provider_id = response.headers.get("x-request-id") or response.headers.get("request-id")
        if not (provider_id and _LOG_ID.fullmatch(provider_id) and credential not in provider_id):
            provider_id = None
        with self._lock:
            self._responses[request_id] = response.status_code
            self._write("response_headers", request_id=request_id,
                        http_status=response.status_code, provider_request_id=provider_id)

    def _parsed_response(self, response, payload):
        request_id = response.request.extensions[_REQUEST_EXTENSION]
        usage = _usage(payload)
        with self._lock:
            self._finalized += 1
            if usage is not None:
                self._usage[request_id] = usage
            self._write("model_response", request_id=request_id,
                        finish_reason=_finish_reason(payload), usage=usage)

    @contextmanager
    def install(self):
        original_enter = ModelArtsRuntime.__aenter__
        original_request_turn = ModelArtsRuntime._request_turn
        clients = []

        async def enter(runtime):
            result = await original_enter(runtime)

            async def response_hook(response):
                self._response_headers(response, runtime._key)

            hooks = runtime._client.event_hooks
            request_hook = self._before_request
            hooks["request"].append(request_hook)
            hooks["response"].append(response_hook)
            clients.append((hooks, request_hook, response_hook))
            return result

        async def observe_turn(runtime, *args, **kwargs):
            response, payload = await original_request_turn(runtime, *args, **kwargs)
            self._parsed_response(response, payload)
            return response, payload

        with patch.object(ModelArtsRuntime, "__aenter__", enter), \
                patch.object(ModelArtsRuntime, "_request_turn", observe_turn):
            try:
                yield self
            finally:
                for hooks, request_hook, response_hook in clients:
                    hooks["request"].remove(request_hook)
                    hooks["response"].remove(response_hook)

    def summary(self):
        with self._lock:
            prompt = sum(row["prompt_tokens"] for row in self._usage.values())
            completion = sum(row["completion_tokens"] for row in self._usage.values())
            cached = sum(row["cached_prompt_tokens"] or 0 for row in self._usage.values())
            costs = {}
            for period, tariff in _PRICE_CNY_PER_MILLION.items():
                amount = ((prompt - cached) * Decimal(str(tariff["input"]))
                          + cached * Decimal(str(tariff["cached_input"]))
                          + completion * Decimal(str(tariff["output"])))
                costs[period] = float(amount / 1_000_000)
            return {
                "authorization_reference": self.authorization_reference,
                "max_requests": self.max_requests, "physical_requests": self._requests,
                "http_responses": len(self._responses),
                "http_successes": sum(200 <= status < 300 for status in self._responses.values()),
                "parsed_responses": self._finalized, "blocked_requests": self._blocked,
                "usage_responses": len(self._usage), "missing_usage": self._requests - len(self._usage),
                "missing_cache_usage": sum(row["cached_prompt_tokens"] is None for row in self._usage.values()),
                "prompt_tokens_observed": prompt, "completion_tokens_observed": completion,
                "cached_prompt_tokens_observed": cached, "price_cny_per_million": _PRICE_CNY_PER_MILLION,
                "estimated_cost_cny": costs, "billed_cost_cny": None,
                "cost_basis": "Observed reported usage only. Reported prompt usage without cache detail "
                              "is estimated at the uncached rate.",
            }
