"""Saved-trip proposal endpoints backed by the existing patch transaction."""
from starlette.concurrency import run_in_threadpool

from travel_patch import PatchError
from travel_recheck import RecheckError


def register_trip_revisions(route):
    from .app import _check_csrf, _error, _json_body, _request_token

    prefix = "/api/v2/trips/{trip_id}/patch"
    rechecks = "/api/v2/trips/{trip_id}/rechecks"

    async def apply(request, action, *, write=True):
        token = _request_token(request)
        patch = request.app.state.application.get_patch_service()
        if write:
            _check_csrf(request, token)
        try:
            return await action(patch, token, request.path_params["trip_id"])
        except PatchError as exc:
            return _error(exc.status, exc.code.upper(), str(exc))

    @route(prefix + "/preview", "POST")
    async def preview(request):
        body = await _json_body(request)
        if set(body) != {"date", "stop_id", "arrival", "departure", "base_revision"}:
            raise ValueError("invalid saved-trip preview")

        async def retime(patch, token, trip):
            return await patch.preview_retime(token, trip, **body)

        return await apply(request, retime)

    def check_proposal_body(body, fields):
        scope = body.get("conversation_id")
        if set(body) - {"conversation_id"} != fields or (
                "conversation_id" in body and (not isinstance(scope, str) or not 1 <= len(scope) <= 64)):
            raise ValueError("invalid proposal request")

    @route(prefix + "/discard", "POST")
    async def discard(request):
        body = await _json_body(request)
        check_proposal_body(body, {"proposal_id", "base_revision"})

        async def reject(patch, token, trip):
            return await run_in_threadpool(patch.discard, token, trip, **body)

        return await apply(request, reject)

    @route(prefix + "/commit", "POST")
    async def commit(request):
        body = await _json_body(request)
        check_proposal_body(body, {"proposal_id", "base_revision", "confirmed", "idempotency_key"})

        async def save(patch, token, trip):
            return await run_in_threadpool(patch.commit, token, trip, **body)

        return await apply(request, save)

    @route(prefix + "/operations/{idempotency_key}", "GET")
    async def operation(request):
        async def find(patch, token, trip):
            return await run_in_threadpool(patch.operation_status, token, trip,
                                           request.path_params["idempotency_key"])

        return await apply(request, find, write=False)

    @route(rechecks, "POST")
    async def start_recheck(request):
        body = await _json_body(request)
        if set(body) != {"base_revision", "trigger", "target_date", "kinds"}:
            raise ValueError("invalid recheck scope")
        token = _request_token(request)
        _check_csrf(request, token)
        service = request.app.state.application.get_recheck_service()
        try:
            return await run_in_threadpool(service.start, token, request.path_params["trip_id"], **body)
        except RecheckError as exc:
            return _error(exc.status, exc.code.upper(), str(exc))

    @route(rechecks + "/{run_id}", "GET")
    async def read_recheck(request):
        service = request.app.state.application.get_recheck_service()
        return await run_in_threadpool(service.get, _request_token(request), request.path_params["trip_id"],
                                       request.path_params["run_id"])
