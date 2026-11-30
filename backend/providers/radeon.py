import asyncio
import json
from dataclasses import dataclass

import httpx2

from travel_radeon import RADEON_ENDPOINT, RADEON_MODEL


@dataclass
class ModelUsage:
    prompt: int | float | None = None
    completion: int | float | None = None
    total: int | float | None = None


Usage = ModelUsage


@dataclass
class ModelTurn:
    text: str | None
    actual_model: str | None
    request_id: str | None
    finish_reason: str | None
    usage: ModelUsage | None
    truncated: bool | None


class RadeonError(RuntimeError):
    def __init__(self, status, *, http_status=None, request_id=None):
        self.status = status
        self.code = status
        self.http_status = http_status
        self.status_code = http_status
        self.request_id = request_id
        self.retryable = status in {
            "connect_timeout", "first_byte_timeout", "read_timeout", "total_timeout",
            "transport_error", "rate_limited",
        } or (http_status is not None and http_status >= 500)
        super().__init__(status)

    def as_dict(self):
        return {
            "code": self.code,
            "http_status": self.http_status,
            "request_id": self.request_id,
            "retryable": self.retryable,
        }


def _request_id(response, payload=None):
    for source, key in ((response.headers, "x-request-id"), (response.headers, "request-id")):
        value = source.get(key)
        if isinstance(value, str):
            return value
    if isinstance(payload, dict):
        for key in ("request_id", "id"):
            value = payload.get(key)
            if isinstance(value, str):
                return value
    return None


def _number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _usage(value):
    if not isinstance(value, dict):
        return None
    return ModelUsage(
        prompt=_number(value.get("prompt_tokens")),
        completion=_number(value.get("completion_tokens")),
        total=_number(value.get("total_tokens")),
    )


def _model_turn(response, payload):
    request_id = _request_id(response, payload)
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise RadeonError("invalid_response", request_id=request_id)
    choice = choices[0]
    message = choice.get("message") or {}
    if not isinstance(message, dict):
        raise RadeonError("invalid_response", request_id=request_id)
    text = message.get("content")
    if text is not None and not isinstance(text, str):
        raise RadeonError("invalid_response", request_id=request_id)
    model = payload.get("model")
    finish_reason = choice.get("finish_reason")
    return ModelTurn(
        text=text,
        actual_model=model if isinstance(model, str) else None,
        request_id=request_id,
        finish_reason=finish_reason if isinstance(finish_reason, str) else None,
        usage=_usage(payload.get("usage")),
        truncated=None if not isinstance(finish_reason, str) else finish_reason == "length",
    )


class RadeonClient:
    def __init__(self, key, connect_timeout=10.0, first_byte_timeout=45.0, total_timeout=120.0):
        if not isinstance(key, str) or not key:
            raise ValueError("key is required")
        if any(
            isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0
            for value in (connect_timeout, first_byte_timeout, total_timeout)
        ):
            raise ValueError("timeouts must be positive numbers")
        self._key = key
        self.connect_timeout = connect_timeout
        self.first_byte_timeout = first_byte_timeout
        self.total_timeout = total_timeout

    async def complete(self, messages, max_tokens=2048, temperature=0, response_format=None):
        if type(max_tokens) is not int or max_tokens < 1:
            raise ValueError("max_tokens must be a positive integer")
        body = {
            "model": RADEON_MODEL,
            "messages": list(messages),
            "stream": False,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if response_format is not None:
            body["response_format"] = response_format
        headers = {"Authorization": "Bearer " + self._key, "Accept": "application/json"}
        timeout = httpx2.Timeout(
            connect=self.connect_timeout,
            read=self.first_byte_timeout,
            write=self.first_byte_timeout,
            pool=self.connect_timeout,
        )
        phase = "connect"
        request_id = None
        try:
            async with asyncio.timeout(self.total_timeout):
                async with httpx2.AsyncClient(
                    timeout=timeout, follow_redirects=False, trust_env=False
                ) as client:
                    phase = "headers"
                    stream = client.stream("POST", RADEON_ENDPOINT, headers=headers, json=body)
                    try:
                        async with asyncio.timeout(self.first_byte_timeout):
                            response = await stream.__aenter__()
                    except TimeoutError:
                        raise RadeonError("first_byte_timeout") from None
                    request_id = _request_id(response)
                    try:
                        if not 200 <= response.status_code < 300:
                            status = {401: "auth_failed", 403: "auth_failed", 429: "rate_limited"}.get(
                                response.status_code, "provider_error"
                            )
                            raise RadeonError(
                                status, http_status=response.status_code, request_id=request_id
                            )
                        chunks = []
                        received_body = False
                        iterator = response.aiter_bytes()
                        while True:
                            phase = "read" if received_body else "first_body"
                            try:
                                async with asyncio.timeout(self.first_byte_timeout):
                                    chunk = await iterator.__anext__()
                            except StopAsyncIteration:
                                break
                            except TimeoutError:
                                status = "read_timeout" if received_body else "first_byte_timeout"
                                raise RadeonError(status, request_id=request_id) from None
                            chunks.append(chunk)
                            received_body = received_body or bool(chunk)
                    finally:
                        await stream.__aexit__(None, None, None)
                    try:
                        payload = json.loads(b"".join(chunks))
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        raise RadeonError("invalid_response", request_id=request_id) from None
                    if not isinstance(payload, dict):
                        raise RadeonError("invalid_response", request_id=request_id)
                    return _model_turn(response, payload)
        except RadeonError:
            raise
        except httpx2.ConnectTimeout:
            raise RadeonError("connect_timeout", request_id=request_id) from None
        except httpx2.TimeoutException:
            status = "read_timeout" if phase == "read" else "first_byte_timeout"
            raise RadeonError(status, request_id=request_id) from None
        except httpx2.TransportError:
            raise RadeonError("transport_error", request_id=request_id) from None
        except TimeoutError:
            raise RadeonError("total_timeout", request_id=request_id) from None
