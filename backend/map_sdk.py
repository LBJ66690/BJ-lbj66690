"""Browser-only AMap configuration and narrowly scoped, authenticated SDK proxy."""
from collections import deque, OrderedDict
from threading import Lock
import time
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


REVERSE_PATH = "v3/geocode/regeo"
POI_PATH = "v3/place/text"
_poi_lock = Lock()
_poi_calls = deque()
_poi_points = OrderedDict()


def admit_search(params):
    allowed = {"keywords", "city", "citylimit", "page", "offset", "extensions", "children", "type_", "antiCrab",
               "appname", "callback", "csid", "key", "logversion", "platform", "s", "sdkversion"}
    keyword = params.get("keywords", "")
    if (set(params) - allowed or not 1 <= len(keyword.strip()) <= 64 or len(keyword) > 64
            or any(params.get(k) != v for k, v in {"city": "贵阳", "citylimit": "true", "page": "1",
                                                    "offset": "10", "extensions": "base"}.items())):
        return False
    return admit_map_call()


def admit_map_call():
    with _poi_lock:
        now = time.monotonic()
        while _poi_calls and _poi_calls[0] <= now - 60:
            _poi_calls.popleft()
        if len(_poi_calls) >= 40:
            return False
        _poi_calls.append(now)
    return True


def remember_places(payload):
    rows = payload.get("pois")
    if not isinstance(rows, list):
        return []
    places = {}
    with _poi_lock:
        for row in rows[:10]:
            if not isinstance(row, dict):
                continue
            pid = row.get("id")
            if not isinstance(pid, str) or not re.fullmatch(r"[A-Za-z0-9]{1,64}", pid):
                continue
            try:
                lng, lat = map(float, row["location"].split(","))
            except (ValueError, KeyError, AttributeError):
                continue
            label = row.get("name")
            if not isinstance(label, str) or not label.strip() or len(label) > 120:
                continue
            if not (-180 <= lng <= 180 and -90 <= lat <= 90):
                continue
            address = row.get("address")
            point = dict(point_id="amap:" + pid, provider_id=pid, label=label,
                         address=address[:300] if isinstance(address,str) else "", longitude=lng,
                         latitude=lat, source="amap_poi", coordinate_system="GCJ02")
            places[pid] = point
            _poi_points[pid] = (time.monotonic(),point)
            _poi_points.move_to_end(pid)
            if len(_poi_points) > 1024:
                _poi_points.popitem(last=False)
    return list(places.values())


def reverse_coordinates(params):
    allowed = {"appname", "callback", "csid", "extensions", "key", "language", "location",
               "logversion", "platform", "radius", "s", "sdkversion"}
    location = params.get("location", "")
    if (set(params) - allowed or params.get("extensions") != "base" or params.get("radius") != "500"
            or not re.fullmatch(r"-?\d{1,3}(?:\.\d{1,6})?,-?\d{1,2}(?:\.\d{1,6})?", location)):
        return None
    lng, lat = map(float, location.split(","))
    return (lng, lat) if abs(lng) <= 180 and abs(lat) <= 90 else None


def remember_click(position, payload):
    geo = payload.get("regeocode")
    address = geo.get("formatted_address") if isinstance(geo, dict) else None
    if str(payload.get("status")) != "1" or not isinstance(address, str) or not 1 <= len(address.strip()) <= 300:
        return
    lng, lat = position
    point_id = f"amap:click:{round(lng * 1e6)}_{round(lat * 1e6)}"
    point = dict(point_id=point_id, label=address[:120], address=address, longitude=lng, latitude=lat,
                 coordinate_system="GCJ02", source="amap_click")
    with _poi_lock:
        _poi_points[point_id] = (time.monotonic(), point)
        _poi_points.move_to_end(point_id)
        if len(_poi_points) > 1024:
            _poi_points.popitem(last=False)


def known_place(point):
    with _poi_lock:
        entry = _poi_points.get(point.get("provider_id") or point.get("point_id"))
        return bool(entry and time.monotonic() - entry[0] < 1800 and entry[1] == point)


def forward(settings, path, query, origin, isolated=False):
    """Only public read operations, fixed upstreams, no redirects, cookies or URL logs."""
    host = ENDPOINTS.get(path)
    poi = isolated and path == POI_PATH
    if poi:
        host = "restapi.amap.com"
        if not admit_search(dict(query)):
            return _failure("search_limit", 429)
    reverse = isolated and path == REVERSE_PATH
    if reverse:
        position = reverse_coordinates(dict(query))
        if position is None:
            return _failure("invalid_request", 400)
        if not admit_map_call():
            return _failure("request_limit", 429)
        host = "restapi.amap.com"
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
        limit = 256 * 1024 if poi or reverse else MAX_RESPONSE
        body = result.read(limit + 1)
        if len(body) > limit:
            return _failure("response_limit", 502)
        if secret.encode() in body:
            return _failure("invalid_response", 502)
        mime = result.headers.get_content_type()
        if callback or mime == "application/json":
            payload = json.loads(body)
            if isinstance(payload, dict) and str(payload.get("infocode")) in AUTH_CODES:
                return _failure("upstream_auth", 502)
            if poi and isinstance(payload, dict):
                remember_places(payload)
            if reverse and isinstance(payload, dict):
                remember_click(position, payload)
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
