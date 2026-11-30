import asyncio
import json
import math

import httpx2

from .radeon import RadeonError
from travel_radeon import RADEON_ENDPOINT, RADEON_MODEL


DEFAULT_REASONING_EFFORT = "max"
CHAT_REASONING_EFFORTS = ("low", "medium", "high", "xhigh", "max")


def _error(code):
    return RadeonError(code)


class RadeonRuntime:
    provider = "radeon"
    endpoint = RADEON_ENDPOINT

    @property
    def model_id(self):
        return RADEON_MODEL

    def __init__(self, key, *, max_concurrency=2, max_attempts=2,
                 max_output_tokens=4096, connect_timeout=8, idle_timeout=45,
                 total_timeout=120, transport=None, reasoning_effort=None):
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
        return asyncio.get_running_loop().time() + self._total_timeout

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

    @staticmethod
    def _retry_delay(response):
        try:
            return min(5.0, max(0.0, float(response.headers.get("Retry-After", "1"))))
        except (TypeError, ValueError):
            return 1.0

    async def turn(self, messages, *, max_tokens=400, tools=None,
                   tool_choice=None, response_format=None, reasoning_effort=None):
        if reasoning_effort is not None and reasoning_effort not in CHAT_REASONING_EFFORTS:
            raise ValueError("Invalid chat reasoning effort")
        body = self._body(messages, max_tokens, stream=False, reasoning_effort=reasoning_effort)
        deadline = self._deadline()
        await self._acquire(deadline)
        try:
            for name, value in (("tools", tools), ("tool_choice", tool_choice),
                                ("response_format", response_format)):
                if value is not None:
                    body[name] = value
            attempts = min(2, max(1, self._max_attempts))
            for attempt in range(attempts):
                response = await self._wait(
                    self._client.post(self.endpoint, json=body, headers=self._headers()),
                    deadline, "first_byte_timeout")
                if response.status_code == 429 and attempt + 1 < attempts:
                    await self._wait(asyncio.sleep(self._retry_delay(response)),
                                     deadline, "total_timeout")
                    continue
                if not 200 <= response.status_code < 300:
                    return response.status_code, {}
                try:
                    payload = response.json()
                except (TypeError, ValueError):
                    raise _error("invalid_response") from None
                if not isinstance(payload, dict):
                    raise _error("invalid_response")
                return response.status_code, payload
        finally:
            self._semaphore.release()

    async def events(self, messages, *, max_tokens=300):
        body = self._body(messages, max_tokens, stream=True)
        deadline = self._deadline()
        await self._acquire(deadline)
        stream = None
        try:
            stream = self._client.stream(
                "POST", self.endpoint,
                json=body, headers=self._headers())
            response = await self._wait(stream.__aenter__(), deadline,
                                        "first_byte_timeout", self._idle_timeout)
            if not 200 <= response.status_code < 300:
                raise _error("transport_error")
            lines = response.aiter_lines().__aiter__()
            while True:
                try:
                    line = await self._wait(lines.__anext__(), deadline,
                                            "first_byte_timeout", self._idle_timeout)
                except StopAsyncIteration:
                    break
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if not data:
                    continue
                if data == "[DONE]":
                    yield "[DONE]"
                    return
                try:
                    payload = json.loads(data)
                except (TypeError, ValueError):
                    raise _error("invalid_response") from None
                if not isinstance(payload, dict):
                    raise _error("invalid_response")
                yield payload
            raise _error("stream_incomplete")
        finally:
            try:
                if stream is not None:
                    await stream.__aexit__(None, None, None)
            finally:
                self._semaphore.release()
