import asyncio
import json
from datetime import datetime, timedelta, timezone

import httpx2

from travel_radeon import RADEON_ENDPOINT, RADEON_MODEL

from .radeon import RadeonError, _request_id


LOCAL_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "local_clock",
            "description": "Get the current time in China.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "local_add",
            "description": "Add two integers exactly.",
            "parameters": {
                "type": "object",
                "properties": {
                    "a": {"type": "integer"},
                    "b": {"type": "integer"},
                },
                "required": ["a", "b"],
                "additionalProperties": False,
            },
        },
    },
]


class ToolCallError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def execute_tool_call(call):
    if not isinstance(call, dict):
        raise ToolCallError("invalid_tool_call")
    call_id = call.get("id")
    if not isinstance(call_id, str) or not call_id.strip():
        raise ToolCallError("invalid_tool_call_id")
    if call.get("type") != "function":
        raise ToolCallError("invalid_tool_call_type")
    function = call.get("function")
    if not isinstance(function, dict):
        raise ToolCallError("invalid_tool_function")
    name = function.get("name")
    if not isinstance(name, str) or not name:
        raise ToolCallError("invalid_tool_name")
    if name not in {"local_clock", "local_add"}:
        raise ToolCallError("unknown_tool")
    encoded_arguments = function.get("arguments")
    if not isinstance(encoded_arguments, str):
        raise ToolCallError("invalid_tool_arguments")
    try:
        arguments = json.loads(encoded_arguments)
    except json.JSONDecodeError:
        raise ToolCallError("invalid_tool_arguments") from None
    if not isinstance(arguments, dict):
        raise ToolCallError("invalid_tool_arguments")

    if name == "local_clock":
        if arguments:
            raise ToolCallError("invalid_tool_arguments_shape")
        china_timezone = timezone(timedelta(hours=8), name="Asia/Shanghai")
        observation = datetime.now(china_timezone).isoformat(timespec="seconds")
    else:
        if set(arguments) != {"a", "b"}:
            raise ToolCallError("invalid_tool_arguments_shape")
        a = arguments["a"]
        b = arguments["b"]
        if type(a) is not int or type(b) is not int:
            raise ToolCallError("tool_arguments_must_be_integers")
        observation = str(a + b)

    return {
        "role": "tool",
        "tool_call_id": call_id,
        "content": json.dumps(
            {"observation": observation}, ensure_ascii=False, separators=(",", ":")
        ),
    }


def tool_result_or_repair(call, already_repaired=False):
    try:
        return execute_tool_call(call)
    except ToolCallError as exc:
        call_id = call.get("id") if isinstance(call, dict) else None
        if already_repaired or not isinstance(call_id, str) or not call_id.strip():
            raise
        return {
            "role": "tool",
            "tool_call_id": call_id,
            "content": json.dumps(
                {
                    "error": exc.code,
                    "instruction": "call a known tool again with valid arguments",
                },
                ensure_ascii=False,
                separators=(",", ":"),
            ),
        }


class RadeonProtocol:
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

    def _timeout(self):
        return httpx2.Timeout(
            connect=self.connect_timeout,
            read=self.first_byte_timeout,
            write=self.first_byte_timeout,
            pool=self.connect_timeout,
        )

    def _headers(self, accept):
        return {"Authorization": "Bearer " + self._key, "Accept": accept}

    @staticmethod
    def _validate_max_tokens(max_tokens):
        if type(max_tokens) is not int or max_tokens < 1:
            raise ValueError("max_tokens must be a positive integer")

    @staticmethod
    def _http_error(status, request_id):
        code = {401: "auth_failed", 403: "auth_failed", 429: "rate_limited"}.get(
            status, "provider_error"
        )
        return RadeonError(code, http_status=status, request_id=request_id)

    @staticmethod
    def _decode_event(lines, request_id):
        raw = "\n".join(lines)
        if raw.strip() == "[DONE]":
            return "[DONE]"
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            raise RadeonError("invalid_response", request_id=request_id) from None
        if not isinstance(payload, dict):
            raise RadeonError("invalid_response", request_id=request_id)
        return payload

    async def turn(
        self,
        messages,
        max_tokens=400,
        tools=None,
        tool_choice=None,
        response_format=None,
    ):
        self._validate_max_tokens(max_tokens)
        body = {
            "model": RADEON_MODEL,
            "messages": list(messages),
            "stream": False,
            "max_tokens": max_tokens,
            "temperature": 0,
        }
        if tools is not None:
            body["tools"] = tools
        if tool_choice is not None:
            body["tool_choice"] = tool_choice
        if response_format is not None:
            body["response_format"] = response_format

        phase = "connect"
        request_id = None
        try:
            async with asyncio.timeout(self.total_timeout):
                async with httpx2.AsyncClient(
                    timeout=self._timeout(), follow_redirects=False, trust_env=False
                ) as client:
                    phase = "headers"
                    stream = client.stream(
                        "POST",
                        RADEON_ENDPOINT,
                        headers=self._headers("application/json"),
                        json=body,
                    )
                    try:
                        async with asyncio.timeout(self.first_byte_timeout):
                            response = await stream.__aenter__()
                    except TimeoutError:
                        raise RadeonError("first_byte_timeout") from None
                    request_id = _request_id(response)
                    try:
                        if not 200 <= response.status_code < 300:
                            return response.status_code, {}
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
                    return response.status_code, payload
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

    async def events(self, messages, max_tokens=300):
        self._validate_max_tokens(max_tokens)
        body = {
            "model": RADEON_MODEL,
            "messages": list(messages),
            "stream": True,
            "max_tokens": max_tokens,
            "temperature": 0,
        }
        phase = "connect"
        request_id = None
        try:
            async with asyncio.timeout(self.total_timeout):
                async with httpx2.AsyncClient(
                    timeout=self._timeout(), follow_redirects=False, trust_env=False
                ) as client:
                    phase = "headers"
                    stream = client.stream(
                        "POST",
                        RADEON_ENDPOINT,
                        headers=self._headers("text/event-stream"),
                        json=body,
                    )
                    try:
                        async with asyncio.timeout(self.first_byte_timeout):
                            response = await stream.__aenter__()
                    except TimeoutError:
                        raise RadeonError("first_byte_timeout") from None
                    request_id = _request_id(response)
                    try:
                        if not 200 <= response.status_code < 300:
                            raise self._http_error(response.status_code, request_id)
                        received_body = False
                        data_lines = []
                        iterator = response.aiter_lines()
                        while True:
                            phase = "read" if received_body else "first_body"
                            try:
                                async with asyncio.timeout(self.first_byte_timeout):
                                    line = await iterator.__anext__()
                            except StopAsyncIteration:
                                break
                            except TimeoutError:
                                status = "read_timeout" if received_body else "first_byte_timeout"
                                raise RadeonError(status, request_id=request_id) from None
                            received_body = received_body or bool(line)
                            if line == "":
                                if not data_lines:
                                    continue
                                event = self._decode_event(data_lines, request_id)
                                data_lines = []
                            elif line == "data":
                                data_lines.append("")
                                continue
                            elif line.startswith("data:"):
                                value = line[5:]
                                data_lines.append(value[1:] if value.startswith(" ") else value)
                                continue
                            else:
                                continue
                            if event == "[DONE]":
                                yield "[DONE]"
                                return
                            yield event
                        if data_lines:
                            event = self._decode_event(data_lines, request_id)
                            if event == "[DONE]":
                                yield "[DONE]"
                                return
                            yield event
                        raise RadeonError("stream_incomplete", request_id=request_id)
                    finally:
                        await stream.__aexit__(None, None, None)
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
