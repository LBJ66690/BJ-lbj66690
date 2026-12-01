import asyncio
import copy
import hashlib
import json
import logging
import math
import os
import re
import time
from contextvars import ContextVar
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass
from typing import Any
from threading import Thread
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


from backend.dispatch_budget import (
    ACTIVE_BATCH_BUDGET, ACTIVE_BUDGET, DispatchLimit, batch_mcp_http_hooks, bounded_timeout, dispatch,
    retry_dispatch_active,
)

from backend.retry_policy import RetryPolicy, http_retry_code, retry_after_seconds, retry_chain_active

RETRYABLE_READ_TOOLS = frozenset({"searchHotels", "getHotelDetail", "weather_forecast", "route",
                                  "search_flights", "get-tickets", "get-station-code-by-names"})

PROVIDER_TRACE = ContextVar("travel_provider_trace", default=None)
MCP_SCOPE = ContextVar("travel_mcp_scope", default=None)


def _safe_http_log(record):
    # AMap authenticates via the URL. HTTP clients can log it even on a successful request.
    text = record.getMessage()
    if record.exc_info:
        text += logging.Formatter().formatException(record.exc_info)
    return not re.search(r"[?&](?:key|api_key|access_token)=|authorization['\": ]+bearer ", text, re.I)


for _logger_name in ("httpx2", "mcp.client.streamable_http"):
    logging.getLogger(_logger_name).addFilter(_safe_http_log)


class MCPRegistryError(Exception):
    def __init__(self, code: str, *, reason=None, retry_after=None):
        self.reason = reason
        self.retry_after = retry_after
        self.code = code
        self.category = code
        super().__init__(code)


def _classified_error(error, fallback=None):
    if isinstance(error, BaseExceptionGroup):
        for member in error.exceptions:
            classified = _classified_error(member)
            if classified is not None:
                return classified
    elif isinstance(error, (MCPRegistryError, DispatchLimit)):
        return error
    elif isinstance(error, httpx2.HTTPStatusError):
        response = error.response
        code = ("auth_failed" if response.status_code == 401 else "forbidden" if response.status_code == 403
                else http_retry_code(response.status_code) or "provider_error")
        return MCPRegistryError(code, retry_after=retry_after_seconds(response.headers.get("Retry-After")))
    elif isinstance(error, (TimeoutError, httpx2.TimeoutException)):
        return MCPRegistryError("timeout")
    elif isinstance(error, (httpx2.TransportError, anyio.EndOfStream, anyio.ClosedResourceError,
                            anyio.BrokenResourceError, ConnectionError)):
        return MCPRegistryError("transport")
    return MCPRegistryError(fallback) if fallback is not None else None


def _flight_failure_reason(result):
    known = {"no_results", "unpriced", "unknown_place", "ambiguous_place", "timeout", "upstream",
             "credential_missing", "auth_failed", "forbidden", "invalid_response", "business_failed"}
    prefix = "Error executing tool "
    for part in result.content:
        value = getattr(part, "text", None)
        if not isinstance(value, str):
            continue
        payload = value.partition(": ")[2] if value.startswith(prefix) else value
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
    output_validator: Any = None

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


class StdioDiagnostics:
    """Drain a subprocess pipe continuously and keep only fixed diagnostic labels."""

    def __enter__(self):
        reader, writer = os.pipe()
        self._reader = os.fdopen(reader, "rb", buffering=0)
        self._writer = os.fdopen(writer, "wb", buffering=0)
        self._prefix = b""
        self._categories = set()
        self._seen = 0
        self._thread = Thread(target=self._drain, daemon=True)
        self._thread.start()
        return self._writer

    def _drain(self):
        with self._reader:
            while chunk := self._reader.read(2048):
                self._seen += len(chunk)
                prefix = self._prefix + chunk.lower()
                for word, label in ((b"connection", "connection"), (b"timeout", "timeout"),
                                    (b"not found", "missing_entry"), (b"authentication", "auth")):
                    if word in prefix:
                        self._categories.add(label)
                self._prefix = prefix[-32:]

    def __exit__(self, *_exc):
        self._writer.close()
        self._thread.join(timeout=0.1)
        self._prefix = b""

    def summary(self):
        return {"stderr_present": bool(self._seen), "prefix_bytes_checked": min(self._seen, 2048),
                "categories": sorted(self._categories)}


class _SessionWorker:
    """One task enters, uses, and exits an SDK session within its own cancel scopes."""

    def __init__(self, registry, service, initial):
        self.registry = registry
        self.service = service
        self.queue = asyncio.Queue()
        self.queue.put_nowait(initial)
        self.active = initial[1]
        self.closing = False
        self.task = asyncio.create_task(self.run())

    def close(self):
        if not self.closing:
            self.closing = True
            self.task.cancel()

    async def run(self):
        try:
            async with self.registry._session(self.service) as session:
                while self.queue.qsize() or not self.closing:
                    try:
                        async with asyncio.timeout(self.registry.timeout):
                            action, future = await self.queue.get()
                    except TimeoutError:
                        return
                    if future.cancelled():
                        continue
                    self.active = future
                    try:
                        value = await action(session)
                    except Exception as error:
                        self.closing = True
                        if not future.done():
                            future.set_exception(_classified_error(error, "protocol"))
                        return
                    finally:
                        self.active = None
                    if not future.done():
                        future.set_result(value)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            if self.active is not None and not self.active.done():
                self.active.set_exception(_classified_error(error, "mcp_initialize"))
        finally:
            self.closing = True
            pending = [self.active]
            while not self.queue.empty():
                pending.append(self.queue.get_nowait()[1])
            for future in pending:
                if future and not future.done():
                    future.set_exception(MCPRegistryError("transport"))


class MCPRegistry:
    def __init__(self, services, allowed, timeout=20, *, reuse=True):
        self.services = dict(services)
        self.allowed = {service: set(names) for service, names in allowed.items()}
        self.timeout = float(timeout)
        if not math.isfinite(self.timeout) or self.timeout <= 0:
            raise ValueError("timeout must be positive and finite")
        self._by_service: dict[str, dict[str, _Tool]] = {}
        self._by_alias: dict[str, _Tool] = {}
        self._reuse = reuse
        self._workers = {}
        self._closing_workers = set()
        self._closed = False
        self._stdio_diagnostics = {}

    @property
    def active_worker_count(self):
        return sum(not worker.task.done() for worker in self._workers.values()) + len(self._closing_workers)

    async def aclose(self):
        self._closed = True
        workers = set(self._workers.values()) | self._closing_workers
        for worker in workers:
            worker.close()
        if workers:
            await asyncio.gather(*(worker.task for worker in workers), return_exceptions=True)
        self._workers.clear()
        self._closing_workers.clear()

    async def _operate(self, service, action, *, retry_row=None):
        def record_reopened():
            if retry_row is not None and retry_row["retry"]:
                retry_row["connection_recovered"] = True

        if self._closed:
            raise MCPRegistryError("transport")
        if not self._reuse:
            async with self._session(service) as session:
                record_reopened()
                return await action(session)
        scope = MCP_SCOPE.get()
        config = self.services.get(service)
        signature = hashlib.sha256(json.dumps([config, sorted(self.allowed.get(service, ()))],
                                              sort_keys=True).encode()).digest()
        key = (service, scope, ACTIVE_BATCH_BUDGET.get())
        previous = self._workers.get(key)
        worker = previous if previous and previous.signature == signature and not previous.closing else None
        if previous and worker is None:
            previous.close()
            self._closing_workers.add(previous)
            self._workers.pop(key)
        if worker is None and len(self._workers) + len(self._closing_workers) >= 24:
            # Fall back to a one-shot session rather than interrupt a different traveller.
            async with self._session(service) as session:
                record_reopened()
                return await action(session)
        future = asyncio.get_running_loop().create_future()
        if worker is None:
            async def first_action(session):
                record_reopened()
                return await action(session)

            worker = _SessionWorker(self, service, (first_action, future))
            worker.signature = signature
            self._workers[key] = worker

            def finished(_):
                self._closing_workers.discard(worker)
                if self._workers.get(key) is worker:
                    self._workers.pop(key)

            worker.task.add_done_callback(finished)
        else:
            worker.queue.put_nowait((action, future))
        try:
            return await future
        except asyncio.CancelledError:
            if worker.active is future:
                worker.close()
            raise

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
                env=config.get("env"), cwd=config.get("cwd"),
            )
            captured = StdioDiagnostics()
            try:
                with captured as stderr:
                    async with stdio_client(parameters, errlog=stderr) as (read, write):
                        async with ClientSession(read, write) as session:
                            with dispatch("control"):
                                await session.initialize()
                            yield session
            finally:
                self._stdio_diagnostics[(service_id, MCP_SCOPE.get())] = captured.summary()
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
                event_hooks=batch_mcp_http_hooks(),
            ) as client:
                async with streamable_http_client(
                    config["url"], http_client=client
                ) as channel:
                    read, write = channel[:2]
                    async with ClientSession(read, write) as session:
                        with dispatch("control", remote_mcp=True):
                            await session.initialize()
                        yield session
            return

        raise MCPRegistryError("protocol")

    def _remote(self, service_id):
        config = self.services.get(service_id)
        return isinstance(config, dict) and "url" in config and "command" not in config

    async def discover(self, service_id):
        budget = ACTIVE_BUDGET.get()
        try:
            async def list_pages(session):
                page_tools = []
                cursor = None
                cursors = set()
                for _ in range(1000):
                    with dispatch("control", budget=budget, remote_mcp=self._remote(service_id)):
                        page = await session.list_tools(params=PaginatedRequestParams(cursor=cursor))
                    page_tools.extend(page.tools)
                    cursor = page.next_cursor
                    if cursor is None:
                        break
                    if not isinstance(cursor, str) or not cursor or cursor in cursors:
                        raise MCPRegistryError("protocol")
                    cursors.add(cursor)
                else:
                    raise MCPRegistryError("protocol")
                return page_tools

            with anyio.fail_after(bounded_timeout(self.timeout, budget)):
                page_tools = await self._operate(service_id, list_pages)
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
                    raise MCPRegistryError("schema_invalid")
                description = item.description or ""
                if not isinstance(description, str):
                    raise MCPRegistryError("protocol")
                validator_type = validator_for(schema)
                validator_type.check_schema(schema)
                output_validator = None
                if output_schema is not None:
                    output_type = validator_for(output_schema)
                    output_type.check_schema(output_schema)
                    output_validator = output_type(output_schema, registry=referencing.Registry())
                alias = self._alias(service_id, name)
                discovered[alias] = _Tool(
                    service_id=service_id,
                    original_name=name,
                    alias=alias,
                    input_schema=schema,
                    description=description,
                    output_schema=output_schema,
                    validator=validator_type(schema, registry=referencing.Registry()),
                    output_validator=output_validator,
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
        except jsonschema.SchemaError:
            raise MCPRegistryError("schema_invalid") from None
        except DispatchLimit as error:
            raise MCPRegistryError(error.code) from None
        except TimeoutError:
            raise MCPRegistryError("timeout") from None
        except MCPRegistryError:
            raise
        except Exception as error:
            raise _classified_error(error, "protocol") from None

    async def call(self, alias, arguments):
        tool = self._by_alias.get(alias)
        if tool is None or tool.original_name not in self.allowed.get(tool.service_id, set()):
            raise MCPRegistryError("authorization")
        policy = RetryPolicy(read_only=tool.original_name in RETRYABLE_READ_TOOLS,
                             max_attempts=1 if retry_chain_active() else 2)
        for attempt in range(1, policy.max_attempts + 1):
            if tool != self._by_alias.get(alias) or tool.original_name not in self.allowed.get(tool.service_id, set()):
                raise MCPRegistryError("authorization")
            row = {"service": tool.service_id, "tool": tool.original_name, "attempt": attempt, "dispatched": False,
                   "retry": attempt > 1 or retry_dispatch_active()}
            started = time.monotonic()
            try:
                data = await self._call_once(tool, arguments, row)
                row["status"] = "returned"
                return data
            except MCPRegistryError as error:
                row.update(status="failed", error=error.reason or error.code)
                if diagnostic := self._stdio_diagnostics.pop((tool.service_id, MCP_SCOPE.get()), None):
                    row["stdio_diagnostic"] = diagnostic
                code = error.reason if error.code == "business" and error.reason == "timeout" else error.code
                decision = policy.decide(code, attempt, error.retry_after)
                row["retry_policy"] = asdict(decision)
                if not decision.retryable:
                    raise
                try:
                    await policy.wait(decision, kind="mcp")
                except asyncio.CancelledError:
                    row["retry_wait_cancelled"] = True
                    raise
                except DispatchLimit as stop:
                    row["retry_stop_reason"] = stop.code
                    raise MCPRegistryError(stop.code) from None
            except asyncio.CancelledError:
                row["status"] = "cancelled"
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

        budget = ACTIVE_BUDGET.get()
        # The reusable session worker may carry an older ContextVar snapshot.
        retry = row["retry"]
        try:
            async def invoke(session):
                timeout = bounded_timeout(self.timeout, budget)
                with dispatch("mcp", budget=budget, retry=retry, remote_mcp=self._remote(tool.service_id)):
                    row["dispatched"] = True
                    return await session.call_tool(tool.original_name, arguments, read_timeout_seconds=timeout)

            with anyio.fail_after(bounded_timeout(self.timeout, budget)):
                result = await self._operate(tool.service_id, invoke, retry_row=row)
            if result.is_error:
                reason = _flight_failure_reason(result) if tool.service_id == "flights" else None
                if reason in {"credential_missing", "auth_failed", "forbidden", "invalid_response", "upstream", "timeout", "unpriced", "no_results"}:
                    raise MCPRegistryError(reason)
                raise MCPRegistryError("business", reason=reason)
            structured = result.structured_content
            if structured is not None:
                if not isinstance(structured, dict):
                    raise MCPRegistryError("protocol")
                return self._validated_output(tool, structured)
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
                self._validated_output(tool, data)
                return {"result": data}
            if not isinstance(data, dict):
                raise MCPRegistryError("protocol")
            return self._validated_output(tool, data)
        except DispatchLimit as error:
            raise MCPRegistryError(error.code) from None
        except TimeoutError:
            raise MCPRegistryError("timeout") from None
        except MCPRegistryError:
            raise
        except Exception as error:
            raise _classified_error(error, "protocol") from None


    @staticmethod
    def _validated_output(tool, data):
        if tool.output_validator is not None:
            try:
                tool.output_validator.validate(data)
            except jsonschema.ValidationError:
                raise MCPRegistryError("invalid_tool_output") from None
        return data
