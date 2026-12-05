"""Execute an already authorized batch of independent travel reads."""

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
import time

from backend.dispatch_budget import DispatchLimit
from backend.skills.registry import RegistryError
from backend.tools.model_probe import ProbeError
from backend.tools.registry import MCPRegistryError, PROVIDER_TRACE

from .knowledge import NAME as KB_NAME


@dataclass(frozen=True)
class PreparedRead:
    call_id: str
    alias: str
    name: str
    arguments: dict
    query_id: str
    schema_sha256: str


@dataclass(frozen=True)
class ReadOutcome:
    data: dict | None
    error: Exception | None
    attempts: list
    elapsed_ms: int
    received_at: datetime | None


async def execute_independent_reads(prepared, registry, event, check_running, budget):
    limit = asyncio.Semaphore(3)

    async def still_running():
        if check_running:
            await check_running()
        if budget and budget.stop_reason:
            raise DispatchLimit(budget.stop_reason)

    async def read(item):
        attempts = []
        token = PROVIDER_TRACE.set(attempts)
        started = time.monotonic()
        data, error, received_at = None, None, None
        try:
            async with asyncio.timeout(budget.remaining() if budget else None):
                async with limit:
                    await still_running()
                    await event("tool.started", {"tool": item.name, "call_id": item.call_id,
                                                 "schema_sha256": item.schema_sha256})
                    await still_running()
                    data = await registry.call(item.alias, item.arguments)
                    received_at = datetime.now(timezone.utc)
                    await still_running()
        except TimeoutError:
            error = DispatchLimit(budget.stop_reason) if budget and budget.stop_reason else MCPRegistryError("timeout")
        except (ProbeError, MCPRegistryError, RegistryError, DispatchLimit) as exc:
            error = exc
        except (OSError, RuntimeError):
            if item.name != KB_NAME:
                raise
            error = ProbeError("knowledge_lookup_failed", "tool_execution")
        finally:
            PROVIDER_TRACE.reset(token)
        elapsed = round((time.monotonic() - started) * 1000)
        # I/O has finished. The main loop has yet to validate and register the result.
        await event("tool.finished", {"name": item.name, "id": item.call_id,
                                      "status": "FAIL" if error else "returned", "elapsed_ms": elapsed})
        return ReadOutcome(data, error, attempts, elapsed, received_at)

    tasks = [asyncio.create_task(read(item)) for item in prepared]
    try:
        outcomes = await asyncio.gather(*tasks)
    finally:
        # On parent cancellation or an unexpected worker failure, finish cleanup before returning.
        pending = [task for task in tasks if not task.done()]
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
    return {item.call_id: outcome for item, outcome in zip(prepared, outcomes)}
