"""Browser-only AMap configuration and narrowly scoped, authenticated SDK proxy."""
import http.client
import json
import re
from urllib.parse import urlencode

from starlette.responses import Response

KEY_NAME = "AMAP_JSAPI_KEY"
SECRET_NAME = "AMAP_JSAPI_SECRET"
PREFIX = "/_AMapService"
MAX_RESPONSE = 4 * 1024 * 1024
AUTH_CODES = {"10001", "10002", "10005", "10006", "10007", "10008", "10009", "10012", "10013"}

# Base map styling, SDK session initialization and WGS84 coordinate conversion.
ENDPOINTS = {
    "v4/map/styles": "webapi.amap.com",
    "v4/map/styles/": "webapi.amap.com",
    "v4/coord/convert": "restapi.amap.com",
    "v3/assistant/coordinate/convert": "restapi.amap.com",
    "v4/map/tiles": "restapi.amap.com",
    "v3/log/init": "restapi.amap.com",
}


def public_config(settings):
    key = settings.get(KEY_NAME) if settings else None
    secret = settings.get(SECRET_NAME) if settings else None
    if not key or not secret:
        return {"enabled": False}
    private_names = (*settings.SERVICE_KEYS.values(), "MAAS_API_KEY", "RADEON_API_KEY", SECRET_NAME)
    if any(key == settings.get(name) for name in private_names):
        return {"enabled": False}
    return {"enabled": True, "browser_key": key, "service_host": PREFIX, "api_version": "2.0"}


def sdk_csp(base):
    # The JS SDK injects styles, creates workers and fetches base tiles over HTTPS.
    tiles = " ".join(f"https://{prefix}{n}.is.autonavi.com"
                     for prefix in ("webst0", "wprd0") for n in range(1, 5))
    images = "https://webapi.amap.com https://a.amap.com https://vdata.amap.com " + tiles
    return (base.replace("script-src 'self'", "script-src 'self' 'wasm-unsafe-eval' https://webapi.amap.com https://jsapi-service.amap.com/mapsplugincdn")
            .replace("style-src 'self'", "style-src 'self' 'unsafe-inline' https://webapi.amap.com")
            .replace("connect-src 'self'", "connect-src 'self' https://webapi.amap.com https://vdata.amap.com https://jsapi.amap.com/web/init https://o4.amap.com/style/ " + tiles)
            .replace("img-src 'self' data:", "img-src 'self' data: blob: " + images)
            + "; worker-src 'self' blob:")


def _failure(code, status):
    return Response(status_code=status, headers={"X-AMap-Error": code, "Cache-Control": "no-store"})


def forward(settings, path, query, origin):
    """Only public read operations, fixed upstreams, no redirects, cookies or URL logs."""
    host = ENDPOINTS.get(path)
    if not host:
        return _failure("path_not_allowed", 404)
    if not settings or not settings.get(KEY_NAME):
        return _failure("missing_browser_key", 503)
    secret = settings.get(SECRET_NAME)
    if not secret:
        return _failure("missing_security_code", 503)
    config = public_config(settings)
    if not config["enabled"]:
        return _failure("invalid_browser_key_config", 503)
    params = dict(query)
    if "jscode" in params or params.get("key", config["browser_key"]) != config["browser_key"]:
        return _failure("invalid_request", 400)
    callback = params.pop("callback", None)
    if callback and not re.fullmatch(r"[a-zA-Z_$][\w$]*(?:\.[a-zA-Z_$][\w$]*)*", callback, re.ASCII):
        return _failure("invalid_request", 400)
    params.update(key=config["browser_key"], jscode=secret)
    encoded = urlencode(params)
    if len(encoded) > 8192:
        return _failure("request_limit", 400)
    connection = http.client.HTTPSConnection(host, timeout=8)
    try:
        connection.request("GET", "/" + path + "?" + encoded, headers={"Referer": origin})
        result = connection.getresponse()
        if result.status in (401, 403):
            return _failure("upstream_auth", 502)
        if result.status != 200:
            return _failure("upstream_status", 502)
        body = result.read(MAX_RESPONSE + 1)
        if len(body) > MAX_RESPONSE:
            return _failure("response_limit", 502)
        if secret.encode() in body:
            return _failure("invalid_response", 502)
        mime = result.headers.get_content_type()
        if callback or mime == "application/json":
            payload = json.loads(body)
            if isinstance(payload, dict) and str(payload.get("infocode")) in AUTH_CODES:
                return _failure("upstream_auth", 502)
            if callback:
                body = f"{callback}({json.dumps(payload, ensure_ascii=True, allow_nan=False)});".encode()
                mime = "application/javascript"
                if len(body) > MAX_RESPONSE:
                    return _failure("response_limit", 502)
        elif mime not in {"application/octet-stream", "application/x-protobuf",
                          "image/png", "image/jpeg", "image/webp", "text/plain"}:
            return _failure("invalid_response", 502)
        return Response(body, media_type=mime, headers={"Cache-Control": "private, no-store",
                                                        "X-Content-Type-Options": "nosniff"})
    except (OSError, http.client.HTTPException):
        return _failure("upstream_network", 502)
    except ValueError:
        return _failure("invalid_response", 502)
    finally:
        connection.close()
