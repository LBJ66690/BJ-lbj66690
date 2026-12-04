"""Per-dispatch diagnostics for the four text baselines."""
import asyncio
import time

import httpx2


def observe_dispatches(client, journal, turn):
    send = client.send
    retry = 0

    async def observed(request, **kwargs):
        nonlocal retry
        started = time.monotonic()
        data = {"turn":turn,"retry":retry}
        retry += 1
        try:
            response = await send(request, **kwargs)
        except httpx2.ReadTimeout:
            headers = request.extensions.get("benchmark_response_headers")
            data.update(outcome="network_read_timeout", phase="reading_body" if headers else "waiting_headers")
            if headers:
                data.update(headers)
            raise
        except httpx2.TransportError as error:
            data.update(outcome="network_error", error_type=type(error).__name__)
            raise
        except asyncio.CancelledError:
            data["outcome"] = "cancelled"
            raise
        else:
            data.update(outcome="http", **request.extensions["benchmark_response_headers"])
            return response
        finally:
            call_id = request.extensions.get("benchmark_call_id")
            if call_id and "outcome" in data:
                journal.add("request_outcome",request_id=call_id, elapsed_s=round(time.monotonic()-started,3),**data)
    return observed
