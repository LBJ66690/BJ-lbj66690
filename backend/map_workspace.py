"""Serve the AMap document on the map-only loopback origin."""
import hmac
import re
import secrets
import time

from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.responses import FileResponse, Response

from . import map_sdk
from .config import ROOT

_FILES = ROOT / "frontend" / "chat" / "tasks" / "map"
PRIVATE_ASSETS = {_FILES / name for name in ("workbench.html", "frame.html", "frame.js", "frame.css")}
_GRANT_KEY = secrets.token_bytes(32)
_GRANT_AGE = 1800
_PROXY = {map_sdk.REVERSE_PATH, map_sdk.POI_PATH, "v3/log/init", "v3/assistant/coordinate/convert"}
_STYLE = "sha256-1gVIG4aTDLDD8S61E9bq6qJJZSWqYTdMiqmwLw6vCk0="
_JS_URL = "sha256-rRMdkshZyJlCmDX27XnL7g3zXaxv7ei6Sg+yt4R3svU="


def _signature(prefix):
    return hmac.digest(_GRANT_KEY, prefix.encode(), "sha256").hex()


def make_grant():
    prefix = f"{int(time.time()) + _GRANT_AGE}.{secrets.token_hex(16)}"
    return f"{prefix}.{_signature(prefix)}"


def _valid_grant(grant):
    if not re.fullmatch(r"[0-9]{1,16}\.[0-9a-f]{32}\.[0-9a-f]{64}", grant):
        return False
    expires, nonce, signature = grant.split(".")
    return int(expires) > time.time() and hmac.compare_digest(signature, _signature(f"{expires}.{nonce}"))


def _isolated_policy(chat_origin):
    base = ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
            "img-src 'self' data:; font-src 'self'; base-uri 'none'; form-action 'none'; "
            f"frame-ancestors {chat_origin}")
    raster = " ".join(f"https://webrd0{i}.is.autonavi.com/appmaptile" for i in range(1, 5))
    policy = map_sdk.sdk_csp(base)
    return (policy.replace("script-src 'self'", f"script-src 'self' 'unsafe-eval' 'unsafe-hashes' '{_JS_URL}'", 1)
            .replace("style-src 'self' 'unsafe-inline'", f"style-src 'self' '{_STYLE}'", 1)
            .replace("connect-src 'self'", "connect-src 'self' https://jsapi.amap.com/web_map/get_tile", 1)
            .replace("img-src 'self'", f"img-src 'self' {raster} https://o4.amap.com/icon/2.0.2.45/v1/1_0_s/", 1))


def workbench_page(port):
    policy = ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
              "img-src 'self' data:; font-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
              f"form-action 'self'; frame-src http://localhost:{port}")
    return FileResponse(_FILES / "workbench.html", headers={"Content-Security-Policy": policy,
                        "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


class MapOrigin:
    """Route the map Host to a closed route list before any main application handler."""

    def __init__(self, app, port, settings):
        self.app, self.settings = app, settings
        self.host = f"localhost:{port}"
        self.origin = f"http://{self.host}"
        self.policy = _isolated_policy(f"http://127.0.0.1:{port}")

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and Headers(scope=scope).get("host") == self.host:
            response = await self.serve(Request(scope, receive))
            await response(scope, receive, send)
        else:
            await self.app(scope, receive, send)

    async def serve(self, request):
        if request.method != "GET":
            return Response(status_code=405, headers={"Allow": "GET"})
        path = request.url.path
        headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                   "Referrer-Policy": "strict-origin-when-cross-origin"}
        if path == "/map-frame":
            return FileResponse(_FILES / "frame.html", headers={**headers, "Content-Security-Policy": self.policy})
        if path in {"/frame.js", "/frame.css"}:
            return FileResponse(_FILES / path[1:], headers={**headers, "Cross-Origin-Resource-Policy": "same-origin"})
        parts = path.split("/", 3)
        if len(parts) == 4 and parts[2] == "_AMapService" and parts[3] in _PROXY:
            if (not _valid_grant(parts[1]) or request.headers.get("sec-fetch-site") != "same-origin"
                    or len(request.scope["query_string"]) > 8192):
                return Response(status_code=403)
            if parts[3] == map_sdk.POI_PATH and not request.query_params.get("keywords"):
                return Response(status_code=404)
            response = await run_in_threadpool(map_sdk.forward, self.settings(), parts[3], request.query_params,
                                               self.origin + "/", True)
            response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
            return response
        return Response(status_code=404)
