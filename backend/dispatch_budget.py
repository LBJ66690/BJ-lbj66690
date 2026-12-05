"""Count logical actions and real outbound attempts against one absolute deadline."""
import asyncio
from collections import Counter
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from threading import Lock
from time import monotonic

ACTIVE_BUDGET = ContextVar("travel_dispatch_budget", default=None)
ACTIVE_BATCH_BUDGET = ContextVar("travel_batch_dispatch_budget", default=None)
_MODEL_DISPATCH = ContextVar("travel_model_dispatch", default=(True, False))
_RETRY_DISPATCH = ContextVar("travel_retry_dispatch", default=False)
LOCAL_LIMITS = {"local.read_skill": 2, "local.discover_capabilities": 2, "local.register_goals": 2,
                "local.read_observation": 2, "local.read_conversation_history": 2, "local.apply_memory_patch": 2, "local.offer_travel_form": 4, "local.propose_trip_draft": 2,
                "local.preview_saved_trip_edit": 2}

# Elapsed time, model HTTP requests, logical tool calls, external requests.
TURN_PROFILES = {
    "simple": (120, 6, 4, 6),
    "composite": (180, 12, 8, 16),
    "dependent": (240, 16, 12, 24),
    "planner": (180, 6, 4, 64),
}


class DispatchLimit(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


class DispatchBudget:
    def __init__(self, *, deadline, max_external_requests, max_model_requests=None, max_output_tokens=None,
                 max_logical_tool_calls=None, final_output_tokens=0, profile=None, accepted_at=None,
                 hard_deadline=None):
        self.deadline = deadline
        self.max_external_requests = max_external_requests
        self.max_model_requests = max_model_requests
        self.max_output_tokens = max_output_tokens
        self.max_logical_tool_calls = max_logical_tool_calls
        self.final_output_tokens = final_output_tokens
        self.profile = profile
        self._accepted_at = accepted_at
        self._hard_deadline = hard_deadline
        self._profile_changes = []
        self._timeout = None
        self._lock = Lock()
        self._counts = Counter()
        self._results = Counter()
        self._cancelled = False

    def remaining(self):
        return 0 if self._cancelled else max(0, self.deadline - monotonic())

    @property
    def stop_reason(self):
        if self._cancelled:
            return "cancelled"
        if not self.remaining():
            return "deadline_exceeded"
        return None

    def cancel(self):
        with self._lock:
            self._cancelled = True

    @contextmanager
    def enforce_deadline(self, timeout, *, earlier=None):
        if earlier is not None:
            self.deadline = min(self.deadline, earlier)
            if self._hard_deadline is not None:
                self._hard_deadline = min(self._hard_deadline, earlier)
        self._timeout = timeout
        timeout.reschedule(asyncio.get_running_loop().time() + self.remaining())
        try:
            yield
        finally:
            self._timeout = None

    def admit(self, *, reason, profile=None, quote=False):
        """Use an existing tier after the execution path has established the work."""
        with self._lock:
            if self._accepted_at is None or self.stop_reason:
                return
            old_profile, old_deadline = self.profile, self.deadline
            profile = profile or old_profile
            seconds, models, actions, external = TURN_PROFILES[profile]
            # Planning and multi-goal work have distinct limits. Once either
            # workflow owns the turn, do not pool the two sets of allowances.
            if profile != old_profile and (old_profile == "simple" or
                                             (old_profile, profile) == ("composite", "dependent")):
                self.profile = profile
                self.max_model_requests = models
                self.max_logical_tool_calls = actions
                self.max_external_requests = external
                self.max_output_tokens = models * self.final_output_tokens
            elif profile != old_profile:
                seconds = TURN_PROFILES[old_profile][0]
            admitted_deadline = min(self._hard_deadline, self._accepted_at + (240 if quote else seconds))
            self.deadline = max(old_deadline, admitted_deadline)
            if old_profile == self.profile and old_deadline == self.deadline:
                return
            self._profile_changes.append({
                "from": old_profile, "to": self.profile, "reason": reason,
                "model_requests": self._counts["model_requests"],
                "logical_tool_calls": self._counts["logical_tool_calls"],
                "external_requests": self._counts["external_requests"],
                "deadline": self.deadline,
            })
            if self._timeout is not None and old_deadline != self.deadline:
                self._timeout.reschedule(asyncio.get_running_loop().time() + self.remaining())

    def _model_available(self, tokens, final):
        kept_requests = int(not final)
        kept_tokens = 0 if final else self.final_output_tokens
        return ((self.max_model_requests is None or
                 self._counts["model_requests"] + 1 + kept_requests <= self.max_model_requests)
                and (self.max_output_tokens is None or
                     self._counts["output_tokens_consumed_or_held"] + tokens + kept_tokens <= self.max_output_tokens))

    def can_model(self, tokens, *, final=False):
        with self._lock:
            return bool(self.remaining()) and self._model_available(tokens, final)

    def _dispatch_counter(self, kind):
        if kind == "logical_tool":
            return "logical_tool_calls", self.max_logical_tool_calls
        if kind in LOCAL_LIMITS:
            return kind, LOCAL_LIMITS[kind]
        if kind == "control":
            return "mcp_control_requests", None
        return "external_requests", self.max_external_requests

    def can_dispatch(self, kind):
        with self._lock:
            counter, limit = self._dispatch_counter(kind)
            return bool(self.remaining()) and (limit is None or self._counts[counter] < limit)

    def _check_reservation(self, kind, tokens, final):
        if reason := self.stop_reason:
            raise DispatchLimit(reason)
        if kind == "model":
            if not self._model_available(tokens, final):
                raise DispatchLimit("budget_exhausted")
        else:
            counter, limit = self._dispatch_counter(kind)
            if limit is not None and self._counts[counter] >= limit:
                raise DispatchLimit("budget_exhausted")

    def _apply_reservation(self, kind, tokens, retry):
        if kind == "model":
            self._counts["model_requests"] += 1
            self._counts["reserved_output_tokens"] += tokens
            self._counts["output_tokens_consumed_or_held"] += tokens
        else:
            counter, _ = self._dispatch_counter(kind)
            self._counts[counter] += 1
        if kind not in {"control", "logical_tool"} and kind not in LOCAL_LIMITS:
            self._counts["retry_requests"] += int(retry)

    def reserve(self, kind, *, tokens=0, retry=None):
        final, model_retry = _MODEL_DISPATCH.get() if kind == "model" else (True, False)
        is_retry = retry_dispatch_active() if retry is None else retry
        with self._lock:
            self._check_reservation(kind, tokens, final)
            self._apply_reservation(kind, tokens, is_retry or model_retry)

    def record_model_usage(self, reserved, usage):
        self._record_model_usage(reserved, usage)
        if (batch := ACTIVE_BATCH_BUDGET.get()) is not None and batch is not self:
            batch._record_model_usage(reserved, usage)

    def _record_model_usage(self, reserved, usage):
        if not isinstance(usage, dict):
            return
        input_tokens = usage.get("prompt_tokens", usage.get("input_tokens"))
        output_tokens = usage.get("completion_tokens", usage.get("output_tokens"))
        with self._lock:
            if type(input_tokens) is int and input_tokens >= 0:
                self._counts["observed_input_tokens"] += input_tokens
                self._counts["input_usage_reports"] += 1
            if type(output_tokens) is int and output_tokens >= 0:
                # Completion tokens already include reasoning tokens when the provider breaks them out.
                self._counts["observed_output_tokens"] += output_tokens
                self._counts["output_usage_reports"] += 1
                self._counts["output_tokens_consumed_or_held"] += output_tokens - reserved

    def record_result(self, status):
        with self._lock:
            self._results[status] += 1

    def summary(self):
        with self._lock:
            counts = self._counts
            return {
                **{key: counts[key] for key in (
                    "external_requests", "logical_tool_calls", "model_requests", "retry_requests",
                    "reserved_output_tokens", "output_tokens_consumed_or_held", "mcp_control_requests",
                    "observed_input_tokens", "observed_output_tokens", "input_usage_reports",
                    "output_usage_reports")},
                "input_tokens": counts["observed_input_tokens"] if counts["input_usage_reports"]
                == counts["model_requests"] and counts["input_usage_reports"] else None,
                "output_tokens": counts["observed_output_tokens"] if counts["output_usage_reports"]
                == counts["model_requests"] and counts["output_usage_reports"] else None,
                "profile": self.profile,
                "profile_changes": list(self._profile_changes),
                "deadline": self.deadline,
                "limits": {
                    "external_requests": self.max_external_requests, "model_requests": self.max_model_requests,
                    "logical_tool_calls": self.max_logical_tool_calls, "output_tokens": self.max_output_tokens,
                    "final_output_tokens": self.final_output_tokens,
                },
                "local_actions": {name.removeprefix("local."): counts[name] for name in LOCAL_LIMITS},
                "remote_internal_requests": None,
                "results": dict(self._results),
            }


class BatchDispatchBudget(DispatchBudget):
    """Independent evaluation cap, shared across turns, threads and client requests."""

    def _model_available(self, tokens, final):
        # Approved output allowance is cumulative serialized max_tokens, including retries.
        return (self._counts["model_requests"] < self.max_model_requests
                and self._counts["reserved_output_tokens"] + tokens <= self.max_output_tokens)

    def _dispatch_counter(self, kind):
        # The actual outbound HTTP hooks account for remote MCP envelope requests.
        # For stdio, the initialize/list/tool request is the observable boundary.
        return "external_requests", self.max_external_requests

    def _apply_reservation(self, kind, tokens, retry):
        super()._apply_reservation(kind, tokens, retry)
        if kind == "control":
            self._counts["mcp_control_requests"] += 1
        elif kind == "mcp_http_request":
            self._counts["mcp_http_requests"] += 1

    def summary(self):
        summary = super().summary()
        with self._lock:
            summary["mcp_http_requests"] = self._counts["mcp_http_requests"]
        return summary


@contextmanager
def use_batch_budget(limits):
    fields = ("max_model_requests", "max_external_requests",
              "max_output_token_allowance", "max_seconds")
    if not isinstance(limits, dict) or any(type(limits.get(key)) is not int or limits[key] < 0 for key in fields):
        raise ValueError("invalid batch dispatch limits")
    if ACTIVE_BATCH_BUDGET.get() is not None:
        raise RuntimeError("batch budget already active")
    budget = BatchDispatchBudget(deadline=monotonic() + limits["max_seconds"],
                                 max_external_requests=limits["max_external_requests"],
                                 max_model_requests=limits["max_model_requests"],
                                 max_output_tokens=limits["max_output_token_allowance"],
                                 profile="evaluation_batch")
    token = ACTIVE_BATCH_BUDGET.set(budget)
    try:
        yield budget
    finally:
        budget.cancel()
        ACTIVE_BATCH_BUDGET.reset(token)


def batch_mcp_http_hooks():
    budget = ACTIVE_BATCH_BUDGET.get()
    if budget is None:
        return None

    async def before_request(request):
        budget.reserve("mcp_http_request", retry=False)
        timeout = request.extensions.get("timeout", {})
        remaining = bounded_timeout(float("inf"), budget)
        request.extensions["timeout"] = {
            stage: min(remaining, timeout[stage]) if timeout.get(stage) is not None else remaining
            for stage in ("connect", "read", "write", "pool")
        }

    return {"request": [before_request]}


@contextmanager
def model_dispatch_scope(*, final, retry=False):
    token = _MODEL_DISPATCH.set((final, retry))
    try:
        yield
    finally:
        _MODEL_DISPATCH.reset(token)


def retry_dispatch_active():
    return _RETRY_DISPATCH.get()


@contextmanager
def retry_dispatch_scope(*, enabled=True):
    token = _RETRY_DISPATCH.set(enabled or _RETRY_DISPATCH.get())
    try:
        yield
    finally:
        _RETRY_DISPATCH.reset(token)


@contextmanager
def dispatch(kind, *, tokens=0, retry=None, budget=None, remote_mcp=False):
    budget = budget if budget is not None else ACTIVE_BUDGET.get()
    batch = ACTIVE_BATCH_BUDGET.get()
    if remote_mcp or kind == "logical_tool" or kind in LOCAL_LIMITS:
        batch = None
    budgets = [item for item in (batch, budget) if item is not None]
    if not budgets:
        yield None
        return
    final, model_retry = _MODEL_DISPATCH.get() if kind == "model" else (True, False)
    is_retry = retry_dispatch_active() if retry is None else retry
    # Acquire in batch -> turn order and reserve both or neither.
    with ExitStack() as locks:
        for item in budgets:
            locks.enter_context(item._lock)
        for item in budgets:
            item._check_reservation(kind, tokens, final or item is batch)
        for item in budgets:
            item._apply_reservation(kind, tokens, is_retry or model_retry)
    try:
        yield budget or batch
    except asyncio.CancelledError:
        for item in budgets:
            item.record_result("cancelled")
        raise
    except BaseException:
        for item in budgets:
            item.record_result("error")
        raise
    else:
        for item in budgets:
            item.record_result("returned")


def bounded_timeout(configured, budget=None):
    budget = budget if budget is not None else ACTIVE_BUDGET.get()
    for item in (budget, ACTIVE_BATCH_BUDGET.get()):
        if item is not None:
            remaining = item.remaining()
            if not remaining:
                raise DispatchLimit(item.stop_reason)
            configured = min(configured, remaining)
    return configured
