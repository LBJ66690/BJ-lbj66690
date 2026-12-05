import asyncio
import json
import math
import re
from contextlib import asynccontextmanager

import httpx2

from .radeon import RadeonError
from .stream_choice import MAX_STREAM_FIELD, StreamChoice
from backend.dispatch_budget import bounded_timeout, dispatch
from backend.retry_policy import RetryPolicy, http_retry_code, retry_after_seconds, retry_chain_active
from travel_radeon import RADEON_ENDPOINT, RADEON_MODEL


DEFAULT_REASONING_EFFORT = "max"
CHAT_REASONING_EFFORTS = ("low", "medium", "high", "xhigh", "max")
MAX_STREAM_WIRE = 2 * 1024 * 1024


def _error(code):
    return RadeonError(code)


class RadeonRuntime:
    provider = "radeon"
    endpoint = RADEON_ENDPOINT
    _turn_reasoning_efforts = CHAT_REASONING_EFFORTS

    @property
    def model_id(self):
        return RADEON_MODEL

    def __init__(self, key, *, max_concurrency=2, max_attempts=2,
                 max_output_tokens=4096, connect_timeout=8, idle_timeout=45,
                 total_timeout=120, transport=None, reasoning_effort=None, reserve_request=None):
        if not isinstance(key, str) or not key:
            raise ValueError("key is required")
        for name, value in (("max_concurrency", max_concurrency),
                            ("max_attempts", max_attempts),
                            ("max_output_tokens", max_output_tokens)):
            if type(value) is not int or not 1 <= value <= 1_000_000:
                raise ValueError(f"{name} must be a positive bounded integer")
        for name, value in (("connect_timeout", connect_timeout),
                            ("idle_timeout", idle_timeout),
                            ("total_timeout", total_timeout)):
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not math.isfinite(value) or not 0 < value <= 86_400):
                raise ValueError(f"{name} must be a positive bounded timeout")
        if reasoning_effort not in (None, "none", "minimal", "low", "medium", "high", "xhigh", "max"):
            raise ValueError("Invalid Radeon reasoning_effort")
        self._reasoning_effort = reasoning_effort
        self._key = key
        self._max_concurrency = max_concurrency
        self._max_attempts = max_attempts
        self._max_output_tokens = max_output_tokens
        self._connect_timeout = connect_timeout
        self._idle_timeout = idle_timeout
        self._total_timeout = total_timeout
        self._transport = transport
        self._reserve_request = reserve_request
        self._client = None
        self._semaphore = None

    async def __aenter__(self):
        options = {
            "verify": True,
            "trust_env": False,
            "timeout": httpx2.Timeout(
                self._total_timeout,
                connect=self._connect_timeout,
                read=self._idle_timeout,
            ),
        }
        if self._transport is not None:
            options["transport"] = self._transport
        self._client = httpx2.AsyncClient(**options)
        self._semaphore = asyncio.Semaphore(self._max_concurrency)
        return self

    async def __aexit__(self, exc_type, exc, tb):
        try:
            await self._client.aclose()
        finally:
            self._client = None

    def _deadline(self):
        return asyncio.get_running_loop().time() + bounded_timeout(self._total_timeout)

    def _body(self, messages, max_tokens, *, stream, reasoning_effort=None):
        if type(max_tokens) is not int or not 1 <= max_tokens <= self._max_output_tokens:
            raise ValueError("max_tokens must be an integer within the configured output limit")
        body = {
            "model": self.model_id,
            "messages": messages,
            "stream": stream,
            "max_tokens": max_tokens,
        }

        effort = self._reasoning_effort if reasoning_effort is None else reasoning_effort
        if effort is not None:
            body["reasoning_effort"] = effort
        return body

    def effective_max_tokens(self, requested, *, reasoning_effort=None):
        return self._body([], requested, stream=False, reasoning_effort=reasoning_effort)["max_tokens"]

    def _reserve(self, body, retry=False):
        if self._reserve_request is not None:
            self._reserve_request(body["max_tokens"], retry)

    def _headers(self):
        return {"Authorization": f"Bearer {self._key}"}

    async def _wait(self, awaitable, deadline, code, cap=None):
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            close = getattr(awaitable, "close", None)
            if close is not None:
                close()
            raise _error("total_timeout")
        limit = remaining if cap is None else min(remaining, cap)
        try:
            return await asyncio.wait_for(awaitable, limit)
        except asyncio.TimeoutError:
            raise _error("total_timeout" if limit == remaining else code) from None
        except httpx2.ConnectTimeout:
            raise _error("connect_timeout") from None
        except httpx2.ReadTimeout:
            raise _error("first_byte_timeout") from None
        except httpx2.TransportError:
            raise _error("transport_error") from None

    async def _acquire(self, deadline):
        if self._client is None or self._semaphore is None:
            raise _error("transport_error")
        await self._wait(self._semaphore.acquire(), deadline, "total_timeout")

    def _http_error(self, response, *, stream=False):
        status = response.status_code
        try:
            payload = response.json()
        except (TypeError, ValueError):
            payload = {}
        item = payload.get("error", payload) if isinstance(payload, dict) else {}
        item = item if isinstance(item, dict) else {}
        detail = " ".join(str(item.get(field, ""))[:512] for field in ("code", "type", "message", "param")).casefold()
        code, message = {
            400: ("bad_request", "模型服务拒绝了请求参数。"),
            401: ("auth_failed", "模型服务鉴权失败。"),
            403: ("forbidden", "模型服务拒绝了访问。"),
            429: ("rate_limited", "模型服务达到限流。"),
        }.get(status, ("service_unavailable", "模型服务暂不可用。") if status >= 500
              else ("model_http", "模型服务未能处理请求。"))
        if stream and status in {400, 422, 501} and ("stream" in detail or status == 501) and (
                status == 501 or any(term in detail for term in ("unsupported", "not support", "不支持"))):
            code, message = "unsupported_stream", "模型服务未接受本次流式请求。"
        elif status == 400 and any(term in detail for term in ("response_format", "json_schema")):
            code, message = "unsupported_response_format", "模型服务未接受本次结构化输出格式。"
        request_id = response.headers.get("x-request-id") or response.headers.get("request-id")
        if not isinstance(request_id, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", request_id) or self._key in request_id:
            request_id = None
        error_type = item.get("type")
        if error_type not in ("invalid_request_error", "authentication_error", "rate_limit_error", "server_error"):
            error_type = None
        return {"error": {"code": code, "status": status, "message": message, "provider_error_type": error_type,
                          "request_id": request_id, "retry_after": self._retry_after(response)}}

    @staticmethod
    def _retry_after(response):
        return retry_after_seconds(response.headers.get("Retry-After"))

    @asynccontextmanager
    async def _stream_response(self, body, deadline):
        candidate = self._client.stream(
            "POST", self.endpoint, json=body,
            headers={**self._headers(), "Accept": "text/event-stream"},
        )
        response = await self._wait(candidate.__aenter__(), deadline, "first_byte_timeout", self._idle_timeout)
        try:
            yield response
        finally:
            await candidate.__aexit__(None, None, None)

    async def _stream_packets(self, response, deadline):
        lines = response.aiter_lines().__aiter__()
        parts, length, total = [], 0, 0
        first = True
        while True:
            try:
                line = await self._wait(lines.__anext__(), deadline, "first_byte_timeout", self._idle_timeout)
            except StopAsyncIteration:
                raise _error("stream_incomplete") from None
            if first:
                line = line.removeprefix("\ufeff")
                first = False
            if line.startswith("data:"):
                data = line[5:].removeprefix(" ")
                length += len(data)
                total += len(data)
                if length > MAX_STREAM_FIELD or total > MAX_STREAM_WIRE:
                    raise _error("invalid_response")
                parts.append(data)
            if line or not parts:
                continue
            raw = "\n".join(parts)
            parts, length = [], 0
            if raw.strip() == "[DONE]":
                yield "[DONE]"
                return
            try:
                payload = json.loads(raw)
            except (ValueError, RecursionError):
                raise _error("invalid_response") from None
            if not isinstance(payload, dict):
                raise _error("invalid_response")
            yield payload

    def _json_result(self, response, body, budget):
        if not 200 <= response.status_code < 300:
            return self._http_error(response, stream=body["stream"])
        try:
            payload = response.json()
        except (TypeError, ValueError):
            raise _error("invalid_response") from None
        if not isinstance(payload, dict):
            raise _error("invalid_response")
        if budget is not None:
            budget.record_model_usage(body["max_tokens"], payload.get("usage"))
        if body["stream"]:
            payload["_stream_mode"] = "buffered"
        return payload

    async def _request_turn(self, body, deadline, budget, on_delta):
        if on_delta is None:
            response = await self._wait(
                self._client.post(self.endpoint, json=body, headers=self._headers()),
                deadline, "first_byte_timeout")
            return response, self._json_result(response, body, budget)
        async with self._stream_response(body, deadline) as response:
            content_type = response.headers.get("content-type", "").split(";", 1)[0].strip().casefold()
            if not 200 <= response.status_code < 300 or content_type != "text/event-stream":
                await self._wait(response.aread(), deadline, "first_byte_timeout", self._idle_timeout)
                return response, self._json_result(response, body, budget)
            merged = StreamChoice()
            try:
                async for packet in self._stream_packets(response, deadline):
                    if packet == "[DONE]":
                        return response, merged.payload()
                    if content := merged.consume(packet):
                        await on_delta(content)
            finally:
                if budget is not None:
                    budget.record_model_usage(body["max_tokens"], merged.usage)
            raise _error("stream_incomplete")

    async def turn(self, messages, *, max_tokens=400, tools=None, tool_choice=None,
                   response_format=None, reasoning_effort=None, on_delta=None, completion_budget=None):
        if reasoning_effort is not None and reasoning_effort not in self._turn_reasoning_efforts:
            raise ValueError("Invalid chat reasoning effort")
        body_options = {} if completion_budget is None else {"completion_budget": completion_budget}
        body = self._body(messages, max_tokens, stream=on_delta is not None,
                          reasoning_effort=reasoning_effort, **body_options)
        deadline = self._deadline()
        await self._acquire(deadline)
        delivered = False

        async def receive(content):
            nonlocal delivered
            delivered = True
            await on_delta(content)

        try:
            for name, value in (("tools", tools), ("tool_choice", tool_choice),
                                ("response_format", response_format)):
                if value is not None:
                    body[name] = value
            attempts = 1 if retry_chain_active() else min(2, self._max_attempts)
            policy = RetryPolicy(read_only=True, max_attempts=attempts)
            clock = asyncio.get_running_loop().time
            for attempt in range(1, policy.max_attempts + 1):
                self._reserve(body, retry=attempt > 1)
                try:
                    with dispatch("model", tokens=body["max_tokens"], retry=attempt > 1) as budget:
                        response, payload = await self._request_turn(body, deadline, budget,
                                                                     receive if on_delta is not None else None)
                except RadeonError as error:
                    decision = policy.decide(error.code, attempt, remaining=deadline-clock())
                    if delivered or not decision.retryable:
                        raise
                    await self._wait(policy.wait(decision), deadline, "total_timeout")
                    continue
                decision = policy.decide(http_retry_code(response.status_code), attempt,
                                         self._retry_after(response), remaining=deadline-clock())
                if decision.retryable:
                    await self._wait(policy.wait(decision), deadline, "total_timeout")
                    continue
                return response.status_code, payload
        finally:
            self._semaphore.release()

    async def events(self, messages, *, max_tokens=300):
        body = self._body(messages, max_tokens, stream=True)
        deadline = self._deadline()
        await self._acquire(deadline)
        usage = None
        completed = False
        try:
            self._reserve(body)
            with dispatch("model", tokens=body["max_tokens"]) as budget:
                try:
                    async with self._stream_response(body, deadline) as response:
                        if not 200 <= response.status_code < 300:
                            raise _error("transport_error")
                        async for packet in self._stream_packets(response, deadline):
                            if packet == "[DONE]":
                                completed = True
                                break
                            if isinstance(report := packet.get("usage"), dict) and report:
                                usage = report
                            yield packet
                finally:
                    if budget is not None:
                        budget.record_model_usage(body["max_tokens"], usage)
        finally:
            self._semaphore.release()
        if completed:
            yield "[DONE]"
