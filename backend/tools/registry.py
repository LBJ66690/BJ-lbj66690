import copy
import hashlib
import json
import math
import os
import re
import time
from contextvars import ContextVar
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

try:
    from builtins import BaseExceptionGroup
except ImportError:
    from exceptiongroup import BaseExceptionGroup

import anyio
import httpx2
import jsonschema
import referencing
from jsonschema.validators import validator_for
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client
from mcp.types import PaginatedRequestParams


PROVIDER_TRACE = ContextVar("travel_provider_trace", default=None)


class MCPRegistryError(Exception):
    def __init__(self, code: str, *, reason=None):
        self.reason = reason
        self.code = code
        self.category = code
        super().__init__(code)


def _error_code(error):
    if isinstance(error, BaseExceptionGroup):
        for member in error.exceptions:
            code = _error_code(member)
            if code is not None:
                return code
        return None
    if isinstance(error, httpx2.HTTPStatusError):
        status = getattr(getattr(error, "response", None), "status_code", None)
        return {401: "auth_failed", 403: "auth_failed", 429: "rate_limited"}.get(
            status, "transport"
        )
    if isinstance(error, (TimeoutError, httpx2.TimeoutException)):
        return "timeout"
    if isinstance(error, httpx2.TransportError):
        return "transport"
    return None


def _flight_failure_reason(result):
    known = {"no_results", "unpriced", "unknown_place", "ambiguous_place", "timeout", "upstream"}
    prefix = "Error executing tool "
    for part in result.content:
        value = getattr(part, "text", None)
        if not isinstance(value, str) or not value.startswith(prefix):
            continue
        _, separator, payload = value.partition(": ")
        if not separator:
            continue
        try:
            data = json.loads(payload)
        except (TypeError, ValueError):
            continue
        reason = data.get("code") if isinstance(data, dict) else None
        if isinstance(reason, str) and reason in known:
            return reason
    return None


@dataclass(frozen=True)
class _Tool:
    service_id: str
    original_name: str
    alias: str
    input_schema: dict[str, Any]
    description: str
    output_schema: dict[str, Any] | None
    validator: Any

    def public(self) -> dict[str, Any]:
        result = {
            "service_id": self.service_id,
            "original_name": self.original_name,
            "alias": self.alias,
            "input_schema": copy.deepcopy(self.input_schema),
            "description": self.description,
        }
        if self.output_schema is not None:
            result["output_schema"] = copy.deepcopy(self.output_schema)
        return result


class MCPRegistry:
    def __init__(self, services, allowed, timeout=20):
        self.services = dict(services)
        self.allowed = {service: set(names) for service, names in allowed.items()}
        self.timeout = float(timeout)
        if not math.isfinite(self.timeout) or self.timeout <= 0:
            raise ValueError("timeout must be positive and finite")
        self._by_service: dict[str, dict[str, _Tool]] = {}
        self._by_alias: dict[str, _Tool] = {}

    @staticmethod
    def _alias(service_id: str, name: str) -> str:
        def safe(value: str) -> str:
            return re.sub(r"[^A-Za-z0-9_-]", "_", value).strip("_") or "x"

        digest = hashlib.sha256(f"{service_id}\0{name}".encode("utf-8")).hexdigest()
        return f"{safe(service_id)[:17]}__{safe(name)[:17]}_{digest[:24]}"

    @asynccontextmanager
    async def _session(self, service_id: str):
        config = self.services.get(service_id)
        if not isinstance(config, dict):
            raise MCPRegistryError("unknown_service")

        if "command" in config:
            parameters = StdioServerParameters(
                command=config["command"],
                args=list(config.get("args", [])),
                env=config.get("env"),
            )
            with open(os.devnull, "w", encoding="utf-8") as stderr:
                async with stdio_client(parameters, errlog=stderr) as (read, write):
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        yield session
            return

        if "url" in config:
            parsed = urlsplit(config["url"])
            if parsed.scheme != "https" or not parsed.hostname:
                raise MCPRegistryError("protocol")
            async with httpx2.AsyncClient(
                headers=dict(config.get("headers", {})),
                verify=True,
                follow_redirects=False,
                timeout=self.timeout,
                trust_env=False,
            ) as client:
                async with streamable_http_client(
                    config["url"], http_client=client
                ) as channel:
                    read, write = channel[:2]
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        yield session
            return

        raise MCPRegistryError("protocol")

    async def discover(self, service_id):
        try:
            with anyio.fail_after(self.timeout):
                async with self._session(service_id) as session:
                    page_tools = []
                    cursor = None
                    cursors = set()
                    for _ in range(1000):
                        page = await session.list_tools(
                            params=PaginatedRequestParams(cursor=cursor)
                        )
                        page_tools.extend(page.tools)
                        cursor = page.next_cursor
                        if cursor is None:
                            break
                        if not isinstance(cursor, str) or not cursor or cursor in cursors:
                            raise MCPRegistryError("protocol")
                        cursors.add(cursor)
                    else:
                        raise MCPRegistryError("protocol")

            allowed = self.allowed.get(service_id, set())
            discovered = {}
            original_names = set()
            for item in page_tools:
                name = item.name
                if not isinstance(name, str) or not name or name in original_names:
                    raise MCPRegistryError("protocol")
                original_names.add(name)
                if name not in allowed:
                    continue
                schema = item.input_schema
                output_schema = getattr(item, "output_schema", None)
                if not isinstance(schema, dict) or (
                    output_schema is not None and not isinstance(output_schema, dict)
                ):
                    raise MCPRegistryError("protocol")
                description = item.description or ""
                if not isinstance(description, str):
                    raise MCPRegistryError("protocol")
                validator_type = validator_for(schema)
                validator_type.check_schema(schema)
                alias = self._alias(service_id, name)
                discovered[alias] = _Tool(
                    service_id=service_id,
                    original_name=name,
                    alias=alias,
                    input_schema=schema,
                    description=description,
                    output_schema=output_schema,
                    validator=validator_type(schema, registry=referencing.Registry()),
                )

            for alias in discovered:
                previous = self._by_alias.get(alias)
                if previous is not None and previous.service_id != service_id:
                    raise MCPRegistryError("protocol")
            all_aliases = {
                alias: tool
                for alias, tool in self._by_alias.items()
                if tool.service_id != service_id
            }
            all_aliases.update(discovered)
            self._by_service = {**self._by_service, service_id: discovered}
            self._by_alias = all_aliases
            return [tool.public() for tool in discovered.values()]
        except TimeoutError:
            raise MCPRegistryError("timeout") from None
        except MCPRegistryError:
            raise
        except Exception as error:
            raise MCPRegistryError(_error_code(error) or "protocol") from None

    async def call(self, alias, arguments):
        tool = self._by_alias.get(alias)
        if tool is None or tool.original_name not in self.allowed.get(tool.service_id, set()):
            raise MCPRegistryError("authorization")
        attempts = 2 if tool.original_name in {"searchHotels", "getHotelDetail", "weather_forecast", "route"} else 1
        for attempt in range(1, attempts + 1):
            if tool != self._by_alias.get(alias) or tool.original_name not in self.allowed.get(tool.service_id, set()):
                raise MCPRegistryError("authorization")
            row = {"service": tool.service_id, "tool": tool.original_name, "attempt": attempt, "dispatched": False}
            started = time.monotonic()
            try:
                data = await self._call_once(tool, arguments, row)
                row["status"] = "returned"
                return data
            except MCPRegistryError as error:
                row.update(status="failed", error=error.reason or error.code)
                if error.code != "timeout" or attempt == attempts:
                    raise
            finally:
                row["elapsed_ms"] = round((time.monotonic() - started) * 1000)
                if PROVIDER_TRACE.get() is not None:
                    PROVIDER_TRACE.get().append(row)

    async def _call_once(self, tool, arguments, row):
        if not isinstance(arguments, dict):
            raise MCPRegistryError("invalid_arguments")
        try:
            tool.validator.validate(arguments)
        except jsonschema.ValidationError:
            raise MCPRegistryError("invalid_arguments") from None
        except Exception:
            raise MCPRegistryError("protocol") from None

        try:
            with anyio.fail_after(self.timeout):
                async with self._session(tool.service_id) as session:
                    row["dispatched"] = True
                    result = await session.call_tool(
                        tool.original_name,
                        arguments,
                        read_timeout_seconds=self.timeout,
                    )
            if result.is_error:
                reason = _flight_failure_reason(result) if tool.service_id == "flights" else None
                raise MCPRegistryError("business", reason=reason)
            structured = result.structured_content
            if structured is not None:
                if not isinstance(structured, dict):
                    raise MCPRegistryError("protocol")
                return structured
            texts = [
                item.text
                for item in result.content
                if getattr(item, "type", None) == "text"
                and isinstance(getattr(item, "text", None), str)
            ]
            if len(texts) != 1:
                raise MCPRegistryError("protocol")
            try:
                data = json.loads(texts[0])
            except (json.JSONDecodeError, TypeError, ValueError):
                raise MCPRegistryError("protocol") from None
            if isinstance(data, list) and tool.service_id == "12306" and tool.original_name == "get-tickets":
                return {"result": data}
            if not isinstance(data, dict):
                raise MCPRegistryError("protocol")
            return data
        except TimeoutError:
            raise MCPRegistryError("timeout") from None
        except MCPRegistryError:
            raise
        except Exception as error:
            raise MCPRegistryError(_error_code(error) or "protocol") from None
