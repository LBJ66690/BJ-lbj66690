"""One bounded retry owner per supplier request or model decision."""
import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from math import isfinite

from backend.dispatch_budget import ACTIVE_BUDGET, DispatchLimit

_TRANSIENT = frozenset({
    "timeout", "rate_limited", "service_unavailable", "transport",
    "connect_timeout", "first_byte_timeout", "total_timeout", "transport_error", "stream_incomplete",
})
_CHAIN = ContextVar("travel_retry_chain", default=False)
_HTTP_CODES = {429: "rate_limited", 502: "service_unavailable",
               503: "service_unavailable", 504: "service_unavailable"}


async def _sleep(delay):
    await asyncio.sleep(delay)


def http_retry_code(status):
    return _HTTP_CODES.get(status)


def retry_after_seconds(raw):
    if raw is None:
        return None
    try:
        delay = float(raw)
    except (TypeError, ValueError):
        try:
            deadline = parsedate_to_datetime(raw)
            if deadline.tzinfo is None:
                deadline = deadline.replace(tzinfo=timezone.utc)
            delay = (deadline - datetime.now(timezone.utc)).total_seconds()
        except (TypeError, ValueError, OverflowError):
            return None
    return max(0.0, delay) if isfinite(delay) else None


@contextmanager
def retry_chain():
    """Keep nested transport layers to one attempt while the caller owns recovery."""
    token = _CHAIN.set(True)
    try:
        yield
    finally:
        _CHAIN.reset(token)


def retry_chain_active():
    return _CHAIN.get()


@dataclass(frozen=True)
class RetryDecision:
    retryable: bool
    remaining_attempts: int
    next_delay: float | None


@dataclass(frozen=True)
class RetryPolicy:
    read_only: bool
    max_attempts: int = 2

    def decide(self, code, attempt, retry_after=None, *, remaining=None):
        attempts = max(0, self.max_attempts - attempt)
        if code not in _TRANSIENT or not self.read_only or not attempts:
            return RetryDecision(False, 0, None)
        delay = retry_after
        if not isinstance(delay, (float, int)) or not isfinite(delay) or delay < 0:
            delay = 1.0 if code == "rate_limited" else 0.0
        budget = ACTIVE_BUDGET.get()
        if budget is not None:
            budget_remaining = budget.remaining()
            remaining = budget_remaining if remaining is None else min(remaining, budget_remaining)
        if remaining is not None and delay >= remaining:
            return RetryDecision(False, 0, None)
        return RetryDecision(True, attempts, float(delay))

    async def wait(self, decision, *, kind=None):
        budget = ACTIVE_BUDGET.get()

        def check():
            if budget is None:
                return
            if code := budget.stop_reason:
                raise DispatchLimit(code)
            if kind and not budget.can_dispatch(kind):
                raise DispatchLimit("budget_exhausted")

        check()
        if decision.next_delay is not None:
            await _sleep(decision.next_delay)
        check()
