"""Browser-only AMap configuration and narrowly scoped, authenticated SDK proxy."""
import http.client
import json
import re
from urllib.parse import urlencode

from starlette.responses import Response

KEY_NAME = "AMAP_JSAPI_KEY"
SECRET_NAME = "AMAP_JSAPI_SECRET"
PREFIX = "/_AMapService"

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
    return {"enabled": True, "browser_key": key, "service_host": PREFIX}


def sdk_csp(base):
    # The JS SDK injects styles, creates workers and fetches base tiles over HTTPS.
    tiles = " ".join(f"https://{prefix}{n}.is.autonavi.com"
                     for prefix in ("webst0", "wprd0") for n in range(1, 5))
    images = "https://webapi.amap.com https://a.amap.com https://vdata.amap.com " + tiles
    return (base.replace("script-src 'self'", "script-src 'self' https://webapi.amap.com")
            .replace("style-src 'self'", "style-src 'self' 'unsafe-inline' https://webapi.amap.com")
            .replace("connect-src 'self'", "connect-src 'self' https://webapi.amap.com https://vdata.amap.com " + tiles)
            .replace("img-src 'self' data:", "img-src 'self' data: blob: " + images)
            + "; worker-src 'self' blob:")


def forward(settings, path, query, origin):
    """Only public read operations, fixed upstreams, no redirects, cookies or URL logs."""
    config = public_config(settings)
    host = ENDPOINTS.get(path)
    if not config["enabled"] or not host:
        return Response(status_code=404)
    params = dict(query)
    if ("jscode" in params or params.get("key", config["browser_key"]) != config["browser_key"]
            or len(urlencode(params)) > 8192):
        return Response(status_code=400)
    callback = params.pop("callback", None)
    if callback and not re.fullmatch(r"[a-zA-Z_$][\w$]*(?:\.[a-zA-Z_$][\w$]*)*", callback, re.ASCII):
        return Response(status_code=400)
    secret = settings.get(SECRET_NAME)
    params.update(key=config["browser_key"], jscode=secret)
    connection = http.client.HTTPSConnection(host, timeout=8)
    try:
        connection.request("GET", "/" + path + "?" + urlencode(params), headers={"Referer": origin})
        result = connection.getresponse()
        if result.status != 200:
            return Response(status_code=502)
        body = result.read(4 * 1024 * 1024 + 1)
        if len(body) > 4 * 1024 * 1024 or secret.encode() in body:
            return Response(status_code=502)
        mime = result.headers.get_content_type()
        if callback:
            payload = json.dumps(json.loads(body), ensure_ascii=True, allow_nan=False)
            body, mime = f"{callback}({payload});", "application/javascript"
        elif mime not in {"application/json", "application/octet-stream", "application/x-protobuf",
                          "image/png", "image/jpeg", "image/webp", "text/plain"}:
            return Response(status_code=502)
        return Response(body, media_type=mime, headers={"Cache-Control": "private, no-store",
                                                        "X-Content-Type-Options": "nosniff"})
    except (OSError, http.client.HTTPException, ValueError):
        return Response(status_code=502)
    finally:
        connection.close()
