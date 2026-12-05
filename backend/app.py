import asyncio
import ctypes
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from contextlib import asynccontextmanager
from dataclasses import asdict, is_dataclass

import uvicorn
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse

from travel_state_app import AuthRequired, Conflict, NotFound, TravelApplication
from . import agent_storage, map_sdk, map_workspace, repository, structured_tasks
from .agent_service import ChatService
from .agent import memory
from .agent.dates import clock as travel_clock, use_time
from .config import MAX_BODY, ROOT, load_data_dir, parse_args
from .exports import ExportStore, list_trips
from .providers.radeon_runtime import CHAT_REASONING_EFFORTS
from scripts.phase2 import database as database_tools

COOKIE = "travel_session"
DATABASE_NAME = repository.DATABASE_NAME
SCHEMA_VERSION = repository.SCHEMA_VERSION
CONFIRMATION_KEY = secrets.token_bytes(32)


def _process_created_ticks():
    if os.name != "nt":
        return 0

    class FileTime(ctypes.Structure):
        _fields_ = (("low", ctypes.c_uint32), ("high", ctypes.c_uint32))

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    get_process = kernel32.GetCurrentProcess
    get_process.restype = ctypes.c_void_p
    get_times = kernel32.GetProcessTimes
    get_times.argtypes = (
        ctypes.c_void_p,
        ctypes.POINTER(FileTime),
        ctypes.POINTER(FileTime),
        ctypes.POINTER(FileTime),
        ctypes.POINTER(FileTime),
    )
    get_times.restype = ctypes.c_int
    creation, exit_time, kernel_time, user_time = (FileTime() for _ in range(4))
    if not get_times(
        get_process(),
        ctypes.byref(creation),
        ctypes.byref(exit_time),
        ctypes.byref(kernel_time),
        ctypes.byref(user_time),
    ):
        raise ServiceRuntimeError("无法读取当前进程创建时间")
    value = (creation.high << 32) | creation.low
    return value - 116444736000000000


class ServiceRuntimeError(RuntimeError):
    pass


class ServiceRuntime:
    def __init__(self, data_dir, port):
        self.directory = data_dir / "run"
        self.lock_path = self.directory / "local-service.lock"
        self.state_path = self.directory / "local-service.json"
        self.stop_path = self.directory / "local-service.stop"
        self.data_dir = data_dir
        self.port = port
        self.instance_id = secrets.token_hex(16)
        self.lock_stream = None
        self.closed = threading.Event()

    def acquire(self):
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            stream = self.lock_path.open("a+b")
        except OSError:
            raise ServiceRuntimeError("数据目录不可写，无法创建服务管理状态") from None
        try:
            stream.seek(0, os.SEEK_END)
            if stream.tell() == 0:
                stream.write(b"\0")
                stream.flush()
            stream.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            stream.close()
            raise ServiceRuntimeError("同一数据目录已有服务实例，拒绝同库并发启动") from None
        self.lock_stream = stream
        try:
            self._write_state()
        except Exception:
            self.close()
            raise

    def _write_state(self):
        state = {
            "schema_version": 1,
            "pid": os.getpid(),
            "created_ticks": _process_created_ticks(),
            "instance_id": self.instance_id,
            "data_dir": str(self.data_dir),
            "database": str(self.data_dir / DATABASE_NAME),
            "port": self.port,
            "stop_file": self.stop_path.name,
        }
        temporary = self.state_path.with_name(self.state_path.name + ".tmp")
        try:
            self.stop_path.unlink(missing_ok=True)
            temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(temporary, self.state_path)
        except OSError:
            raise ServiceRuntimeError("无法写入服务管理状态，启动已取消") from None
        finally:
            try:
                temporary.unlink()
            except OSError:
                pass

    def watch(self, server):
        while not self.closed.wait(0.25):
            try:
                requested = self.stop_path.read_text(encoding="utf-8").strip()
            except OSError:
                requested = ""
            if requested == self.instance_id:
                server.should_exit = True
                return
            if server.should_exit:
                return

    def close(self):
        self.closed.set()
        try:
            state = json.loads(self.state_path.read_text(encoding="utf-8"))
            if state.get("instance_id") == self.instance_id:
                self.state_path.unlink()
        except (OSError, ValueError):
            pass
        try:
            self.stop_path.unlink()
        except OSError:
            pass
        if self.lock_stream is not None:
            self.lock_stream.close()
            self.lock_stream = None


class ApiError(Exception):
    def __init__(self, status, code, message, details=None, retryable=False):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details
        self.retryable = retryable


def _error(status, code, message, details=None, retryable=False):
    content = {
        "error": {
            "code": code,
            "message": message,
            "details": details if details is not None else {},
            "retryable": retryable,
        }
    }
    return JSONResponse(status_code=status, content=content)


def _object_data(value):
    if is_dataclass(value):
        return asdict(value)
    if isinstance(value, dict):
        return dict(value)
    try:
        return dict(value)
    except (TypeError, ValueError):
        data = {}
        for key in ("id", "owner_id", "username"):
            if hasattr(value, key):
                data[key] = getattr(value, key)
        if not data and isinstance(value, (str, int)):
            data["id"] = value
        return data


def _owner_data(owner):
    data = _object_data(owner)
    if "id" not in data and "owner_id" in data:
        data["id"] = data["owner_id"]
    return {key: data[key] for key in ("id", "username") if key in data}


def _owner_id(owner):
    return str(_owner_data(owner).get("id", ""))


def _request_token(request):
    token = request.cookies.get(COOKIE)
    if not token:
        raise ApiError(401, "AUTH_REQUIRED", "authentication required")
    return token


def _csrf_token(token):
    return hmac.new(token.encode("utf-8"), b"travel-csrf-v1", hashlib.sha256).hexdigest()


def _token_matches(supplied, expected):
    return isinstance(supplied, str) and hmac.compare_digest(
        supplied.encode("utf-8"), expected.encode("ascii")
    )


def _form_signature(session, owner, conversation, kind, suggestion_id, version, expires):
    scope = agent_storage.encode(["task-form-v1", session, owner, conversation, kind,
                                  suggestion_id, version, expires])
    return hmac.new(CONFIRMATION_KEY, scope.encode("utf-8"), hashlib.sha256).hexdigest()


def _form_version(request, owner, conversation, kind, suggestion_id):
    proof = request.headers.get("x-task-form", "")
    match = re.fullmatch(r"([0-9]{1,18})\.([0-9]{1,18})\.([a-f0-9]{64})", proof)
    if match:
        version, expires = map(int, match.groups()[:2])
        signature = _form_signature(_request_token(request), owner, conversation, kind,
                                    suggestion_id, version, expires)
        if _token_matches(match[3], signature) and expires >= int(time.time()):
            return version
    raise ApiError(403, "TASK_FORM_REQUIRED", "Open and confirm the corresponding task form")


def _check_csrf(request, token):
    supplied = request.headers.get("x-csrf-token", "")
    if not _token_matches(supplied, _csrf_token(token)):
        raise ApiError(403, "CSRF_REJECTED", "CSRF validation failed")


def _current_owner(application, token):
    with application.repository.connection() as db:
        return application._owner(db, token)


def _save_confirmed_trip(application, save_lock, token, draft_id, key):
    with save_lock:
        with application.repository.connection() as db:
            owner = application._owner(db, token)
            existing = db.execute(
                "SELECT request_key FROM save_keys WHERE owner_id=? AND draft_id=?",
                (owner, draft_id),
            ).fetchone()
        if existing is not None and existing["request_key"] != key:
            raise Conflict("此草稿已使用其他幂等键保存")
        draft = application.get_draft(token, draft_id)
        return application.create_trip(token, draft_id, save=True, idempotency_key=key,
                                       require_timeline=draft.planning is not None)


def _draft_data(draft):
    data = asdict(draft)
    planning = data.pop("planning", None)
    if planning is not None and data.get("timeline"):
        data["unknowns"] = data["timeline"]["result"]["pending"]
    draft_id = data.get("draft_id", data.get("id"))
    if draft_id is None:
        raise ValueError("invalid draft")
    data["draft_id"] = draft_id
    data["draft_version"] = 1
    return data


def _confirmation(owner, data):
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":"), default=str)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    message = "\0".join((_owner_id(owner), str(data["draft_id"]), str(data["draft_version"]), digest))
    return hmac.new(CONFIRMATION_KEY, message.encode("utf-8"), hashlib.sha256).hexdigest()


def _draft_response(owner, draft):
    data = _draft_data(draft)
    data["confirmation_token"] = _confirmation(owner, data)
    return data


def _trip_data(trip):
    data = asdict(trip)
    trip_id = data.get("trip_id", data.get("id"))
    if trip_id is None:
        raise ValueError("invalid trip")
    data["trip_id"] = trip_id
    return data


async def _json_body(request):
    chunks = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_BODY:
            raise ApiError(413, "BODY_TOO_LARGE", "request body too large")
        chunks.append(chunk)
    if not chunks:
        return {}
    try:
        value = json.loads(b"".join(chunks))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ApiError(400, "INVALID_JSON", "invalid JSON body") from None
    if not isinstance(value, dict):
        raise ApiError(400, "INVALID_JSON", "JSON body must be an object")
    return value


def _credentials(body):
    username = body.get("username")
    password = body.get("password")
    if not isinstance(username, str) or not username or not isinstance(password, str) or not password:
        raise ValueError("invalid credentials")
    return username, password


def _auth_token(login_result):
    if isinstance(login_result, str):
        return login_result
    for source in (login_result if isinstance(login_result, dict) else {},):
        for key in ("token", "auth_token", "session_token"):
            if isinstance(source.get(key), str):
                return source[key]
    for key in ("token", "auth_token", "session_token"):
        value = getattr(login_result, key, None)
        if isinstance(value, str):
            return value
    raise RuntimeError("authentication failed")


def _read_schema(path):
    if not path.exists() or path.stat().st_size == 0:
        return 0
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    try:
        return int(db.execute("PRAGMA user_version").fetchone()[0])
    finally:
        db.close()


def _open_application(data_dir):
    path = data_dir / DATABASE_NAME
    try:
        database_tools.prepare_database(path, SCHEMA_VERSION)
        if _read_schema(path) > SCHEMA_VERSION:
            raise RuntimeError("unsupported schema")
        application = TravelApplication(str(path))
        repository.migrate(application.repository)
        with application.repository.connection() as db:
            version = int(db.execute("PRAGMA user_version").fetchone()[0])
        if version != SCHEMA_VERSION:
            raise RuntimeError("schema mismatch")
        return application
    except Exception:
        raise RuntimeError("database initialization failed") from None


CHAT_CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
            "img-src 'self' data:; font-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
            "form-action 'self'")


def _chat_page(settings=None):
    try:
        body = (ROOT / "frontend" / "chat" / "index.html").read_bytes()
    except OSError:
        raise ApiError(500, "CHAT_PAGE_MISSING", "chat page is missing") from None
    maps_enabled = map_sdk.public_config(settings)["enabled"]
    policy = map_sdk.sdk_csp(CHAT_CSP) if maps_enabled else CHAT_CSP
    return HTMLResponse(body, headers={"Content-Security-Policy": policy,
                                       "X-Content-Type-Options": "nosniff",
                                       "Referrer-Policy": "strict-origin-when-cross-origin" if maps_enabled else "no-referrer",
                                       "Cache-Control": "no-store"})


def _readiness(application):
    try:
        with application.repository.connection() as db:
            db.execute("SELECT 1").fetchone()
            version = int(db.execute("PRAGMA user_version").fetchone()[0])
        if version != SCHEMA_VERSION:
            return None
        return version
    except Exception:
        return None


def create_service(data_dir, port, *, execute_structured_fixtures=False):
    @asynccontextmanager
    async def lifespan(service):
        service.state.application = await run_in_threadpool(_open_application, data_dir)
        service.state.trip_save_lock = threading.Lock()
        service.state.exports = ExportStore(service.state.application, data_dir / "exports")
        try:
            async with ChatService(service.state.application.repository, ROOT, service.state.application) as chat:
                chat.exports = service.state.exports
                service.state.chat = chat
                yield
        finally:
            if recheck := service.state.application.recheck_service:
                await run_in_threadpool(recheck.close)
            service.state.chat = None
            service.state.exports = None
            service.state.application = None
            service.state.trip_save_lock = None

    service = Starlette(lifespan=lifespan)

    def route(path, method):
        def decorator(handler):
            async def endpoint(request):
                result = await handler(request)
                if isinstance(result, Response):
                    return result
                if isinstance(result, (dict, list)):
                    return JSONResponse(result)
                raise TypeError("unsupported response type")

            endpoint.__name__ = handler.__name__
            service.add_route(path, endpoint, methods=[method])
            return handler

        return decorator

    async def same_origin(request, call_next):
        expected_host = f"127.0.0.1:{port}"
        if request.headers.get("host") != expected_host:
            return _error(400, "INVALID_HOST", "invalid Host header")
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            if request.headers.get("origin") != f"http://{expected_host}":
                return _error(403, "ORIGIN_REJECTED", "Origin must match the loopback service")
        return await call_next(request)

    service.add_middleware(BaseHTTPMiddleware, dispatch=same_origin)
    service.add_middleware(map_workspace.MapOrigin, port=port, settings=lambda: service.state.chat.settings)

    async def api_error_handler(request, exc):
        return _error(exc.status, exc.code, exc.message, exc.details, exc.retryable)

    service.add_exception_handler(ApiError, api_error_handler)
    for error_type, status, code, message in (
        (AuthRequired, 401, "AUTH_REQUIRED", "authentication required"),
        (NotFound, 404, "NOT_FOUND", "resource not found"),
        (Conflict, 409, "CONFLICT", "resource conflict"),
        (ValueError, 422, "INVALID_REQUEST", "invalid request"),
    ):
        def handler(request, exc, status=status, code=code, message=message):
            return _error(status, code, message)
        service.add_exception_handler(error_type, handler)

    async def http_error_handler(request, exc):
        code = {404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED"}.get(exc.status_code, "HTTP_ERROR")
        message = {404: "resource not found", 405: "method not allowed"}.get(exc.status_code, "request failed")
        response = _error(exc.status_code, code, message)
        if exc.headers:
            response.headers.update(exc.headers)
        return response

    async def internal_error_handler(request, exc):
        return _error(500, "INTERNAL_ERROR", "internal server error", retryable=True)

    service.add_exception_handler(HTTPException, http_error_handler)
    service.add_exception_handler(Exception, internal_error_handler)

    @route("/", "GET")
    async def homepage(request):
        if any(key in request.query_params for key in ("conversation", "tool", "trip", "revision", "edition")):
            return _chat_page(request.app.state.chat.settings)
        return RedirectResponse("/chat/react", headers={"Cache-Control": "no-store"})

    @route("/chat", "GET")
    @route("/chat/legacy", "GET")
    async def legacy_chat_page(request):
        return _chat_page(request.app.state.chat.settings)

    @route("/chat/react", "GET")
    @route("/chat/react/c/{conversation_id}", "GET")
    @route("/chat/react/workbench/{kind}", "GET")
    @route("/chat/react/c/{conversation_id}/workbench/{kind}", "GET")
    async def react_chat_page(request):
        if request.path_params.get("kind") not in {None, "rail", "flight", "hotel", "map", "itinerary"}:
            raise NotFound()
        path = ROOT / "frontend" / "react-app" / "dist" / "index.html"
        if not path.is_file():
            raise ApiError(503, "REACT_BUILD_MISSING", "React chat build is missing")
        return FileResponse(path, headers={"Content-Security-Policy": CHAT_CSP + f"; frame-src http://localhost:{port}",
                                           "X-Content-Type-Options": "nosniff",
                                           "Referrer-Policy": "no-referrer", "Cache-Control": "no-store"})

    @route("/static/react-chat/assets/{asset:path}", "GET")
    async def react_chat_asset(request):
        assets = (ROOT / "frontend" / "react-app" / "dist" / "assets").resolve()
        path = (assets / request.path_params["asset"]).resolve()
        if assets not in path.parents or not path.is_file():
            raise NotFound()
        return FileResponse(path, headers={"X-Content-Type-Options": "nosniff"})

    @route("/frontends", "GET")
    async def frontend_gallery(request):
        return FileResponse(ROOT / "frontend" / "chat" / "editions" / "index.html",
                            headers={"Content-Security-Policy": CHAT_CSP, "X-Content-Type-Options": "nosniff"})

    @route("/map-workspace", "GET")
    async def map_workbench(request):
        return map_workspace.workbench_page(port)

    @route("/static/shared/{asset:path}", "GET")
    async def shared_asset(request):
        allowed = {"travel_result.js": ROOT / "frontend" / "travel_result.js"}
        path = allowed.get(request.path_params["asset"])
        if path is None or not path.is_file():
            raise NotFound()
        return FileResponse(path, headers={"X-Content-Type-Options": "nosniff",
                                           "Cache-Control": "no-store"})

    @route("/static/{asset:path}", "GET")
    async def static_asset(request):
        directory = (ROOT / "frontend" / "chat").resolve()
        path = (directory / request.path_params["asset"]).resolve()
        if directory not in path.parents or path in map_workspace.PRIVATE_ASSETS or not path.is_file():
            raise NotFound()
        return FileResponse(path, headers={"X-Content-Type-Options": "nosniff",
                                           "Cache-Control": "no-store"})

    @route("/api/v2/health/live", "GET")
    async def live(request):
        return {"status": "ok", "live": True}

    @route("/api/v2/health/ready", "GET")
    async def ready(request):
        version = await run_in_threadpool(_readiness, request.app.state.application)
        if version is None:
            return JSONResponse(status_code=503, content={"status": "not_ready", "ready": False, "database": "unavailable"})
        return {"status": "ok", "ready": True, "database": "ok", "migration_version": version}

    async def owner_content(application, owner):
        content = _owner_data(owner)
        record = await run_in_threadpool(repository.account, application.repository, _owner_id(owner))
        if record is not None and record.get("username"):
            content["username"] = record["username"]
        return content

    async def establish_session(application, username, password):
        result = await run_in_threadpool(application.login, username, password)
        token = _auth_token(result)
        owner = await run_in_threadpool(_current_owner, application, token)
        content = await owner_content(application, owner)
        content["csrf_token"] = _csrf_token(token)
        response = JSONResponse(content)
        response.set_cookie(COOKIE, token, httponly=True, samesite="strict", secure=False, path="/")
        return response

    @route("/api/v2/auth/register", "POST")
    async def register(request):
        body = await _json_body(request)
        username, password = _credentials(body)
        application = request.app.state.application
        await run_in_threadpool(application.create_account, username, password)
        return await establish_session(application, username, password)

    @route("/api/v2/auth/login", "POST")
    async def login(request):
        body = await _json_body(request)
        username, password = _credentials(body)
        return await establish_session(request.app.state.application, username, password)

    @route("/api/v2/auth/me", "GET")
    async def me(request):
        token = _request_token(request)
        application = request.app.state.application
        owner = await run_in_threadpool(_current_owner, application, token)
        content = await owner_content(application, owner)
        content["csrf_token"] = _csrf_token(token)
        content["memory_enabled"] = await run_in_threadpool(
            agent_storage.preference_enabled, request.app.state.application.repository, owner
        )
        return content

    @route("/api/v2/ui/reply-schema", "GET")
    async def reply_schema(request):
        owner, _chat = await chat_owner(request)
        path = ROOT / "contracts" / "travel_agent" / "v1" / "reply.schema.json"
        try:
            schema = await run_in_threadpool(lambda: json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            raise ApiError(500, "SCHEMA_UNAVAILABLE", "reply schema is unavailable")
        return JSONResponse(schema, headers={"Cache-Control": "no-store"})

    @route("/api/v2/auth/logout", "POST")
    async def logout(request):
        await _json_body(request)
        token = _request_token(request)
        application = request.app.state.application
        await run_in_threadpool(_current_owner, application, token)
        _check_csrf(request, token)
        await run_in_threadpool(application.logout, token)
        response = JSONResponse({"ok": True})
        response.delete_cookie(COOKIE, path="/")
        return response

    @route("/api/v2/conversations", "POST")
    async def create_conversation(request):
        body = await _json_body(request)
        token = _request_token(request)
        application = request.app.state.application
        owner = await run_in_threadpool(_current_owner, application, token)
        _check_csrf(request, token)
        title = body.get("title", "新会话")
        if not isinstance(title, str):
            raise ValueError("invalid title")
        title = title.strip()
        if not title or len(title) > 200:
            raise ValueError("invalid title")
        result = await run_in_threadpool(repository.create_conversation, application.repository, owner, title)
        return _object_data(result)

    @route("/api/v2/conversations", "GET")
    async def list_conversations(request):
        token = _request_token(request)
        application = request.app.state.application
        owner = await run_in_threadpool(_current_owner, application, token)
        try:
            limit = int(request.query_params.get("limit", "20"))
        except ValueError:
            raise ValueError("invalid limit") from None
        if not 1 <= limit <= 100:
            raise ValueError("invalid limit")
        cursor = request.query_params.get("cursor")
        listing = (repository.list_recent_conversations if request.query_params.get("order") == "activity"
                   else repository.list_conversations)
        rows = await run_in_threadpool(listing, application.repository, owner, limit, cursor)
        items = [_object_data(row) for row in rows[:limit]]
        next_cursor = items[-1]["id"] if len(rows) > limit else None
        return {"items": items, "next_cursor": next_cursor}

    @route("/api/v2/conversations/{conversation_id}", "GET")
    async def get_conversation(request):
        token = _request_token(request)
        application = request.app.state.application
        owner = await run_in_threadpool(_current_owner, application, token)
        conversation_id = request.path_params["conversation_id"]
        result = await run_in_threadpool(repository.get_conversation, application.repository, owner, conversation_id)
        if result is None:
            raise NotFound()
        return _object_data(result)

    async def chat_owner(request, *, write=False):
        token = _request_token(request)
        application = request.app.state.application
        owner = await run_in_threadpool(_current_owner, application, token)
        if write:
            _check_csrf(request, token)
        return owner, request.app.state.chat

    @route("/api/v2/conversations/{conversation_id}/suggestions/{suggestion_id}/cancel", "POST")
    async def dismiss_suggestion(request):
        owner, chat = await chat_owner(request, write=True)
        return await run_in_threadpool(agent_storage.cancel_suggestion, chat.repo, owner,
                                       request.path_params["conversation_id"], request.path_params["suggestion_id"])

    @route("/api/v2/conversations/{conversation_id}/state", "GET")
    async def get_conversation_state(request):
        owner, chat = await chat_owner(request)
        conversation = request.path_params["conversation_id"]
        snapshot = await run_in_threadpool(agent_storage.conversation_snapshot, chat.repo, owner, conversation)
        kind, sid = request.query_params.get("form_type"), request.query_params.get("suggestion_id")
        if kind is None and sid is None:
            return snapshot
        if kind not in structured_tasks.TASK_SCHEMAS or (sid is not None and not 1 <= len(sid) <= 100):
            raise ValueError("invalid form context")
        if sid is not None and snapshot.get("suggestion_states", {}).get(sid) != "ready":
            raise Conflict()
        version = snapshot["version"]
        expires = int(time.time()) + 1800
        signature = _form_signature(_request_token(request), owner, conversation, kind, sid, version, expires)
        snapshot["form_context"] = {"version": version, "token": f"{version}.{expires}.{signature}"}
        return JSONResponse(snapshot, headers={"Cache-Control": "private, no-store"})

    @route("/api/v2/conversations/{conversation_id}/state/map-selection", "PATCH")
    async def patch_map_selection(request):
        owner, chat = await chat_owner(request, write=True)
        version_tag = re.fullmatch(r'"([0-9]{1,18})"', request.headers.get("if-match", ""))
        if not version_tag:
            raise ValueError("invalid map selection version")
        body = await _json_body(request)
        previous = None
        if isinstance(body, dict) and any(isinstance(body.get(side), dict) and body[side].get("source") in ("amap_poi", "amap_click")
                                          for side in ("origin","destination")):
            snapshot = await run_in_threadpool(agent_storage.conversation_snapshot, chat.repo, owner,
                                               request.path_params["conversation_id"])
            previous = snapshot["map_selection"]
        selection = structured_tasks.validate_map_selection(body, previous)
        try:
            return await run_in_threadpool(agent_storage.save_map_selection, chat.repo, owner,
                                           request.path_params["conversation_id"], int(version_tag[1]), selection)
        except agent_storage.MapSelectionBusy:
            raise ApiError(409, "MAP_SELECTION_BUSY", "Wait for the current conversation run to finish") from None

    @route("/api/v2/conversations/{conversation_id}", "DELETE")
    async def delete_conversation(request):
        owner, chat = await chat_owner(request, write=True)
        stopped = await run_in_threadpool(agent_storage.delete_conversation, chat.repo, owner,
                                          request.path_params["conversation_id"])
        for run_id in stopped:
            if (task := chat.tasks.get(run_id)) is not None:
                task.cancel()
        return {"deleted": True}

    @route("/api/v2/conversations/{conversation_id}", "PATCH")
    async def rename_conversation(request):
        body = await _json_body(request)
        token = _request_token(request)
        application = request.app.state.application
        owner = await run_in_threadpool(_current_owner, application, token)
        _check_csrf(request, token)
        if set(body) != {"title"}:
            raise ValueError("invalid conversation title")
        title = body.get("title")
        if not isinstance(title, str) or not title.strip() or len(title.strip()) > 200:
            raise ValueError("invalid conversation title")
        row = await run_in_threadpool(
            repository.rename_conversation, application.repository, owner,
            request.path_params["conversation_id"], title.strip(),
        )
        if row is None:
            raise NotFound()
        return _object_data(row)

    @route("/api/v2/preferences", "GET")
    async def get_preferences(request):
        owner, chat = await chat_owner(request)
        return await run_in_threadpool(agent_storage.preferences, chat.repo, owner)

    @route("/api/v2/preferences", "PUT")
    async def put_preferences(request):
        owner, chat = await chat_owner(request, write=True)
        return await run_in_threadpool(memory.put_preferences, chat.repo, owner, await _json_body(request),
                                       agent_storage.now())

    @route("/api/v2/chat/capabilities", "GET")
    async def chat_capabilities(request):
        _, chat = await chat_owner(request)
        from backend.skills.registry import load_runtime_registry
        registry = await run_in_threadpool(load_runtime_registry, include_documents=True)
        skills = [{"id": row["id"], "name": row["name"], "binding_status": row["binding_status"],
                   "readable": row["readable"], "executable": False,
                   **({"failure_code": row["failure_code"]} if "failure_code" in row else {}),
                   "content_hash": row["content_hash"], "required_capabilities": row["allowed_capabilities"]}
                  for row in registry.values()]
        states = chat.capability_status()
        degraded = not skills or any(not row["readable"] for row in skills) or chat.mcp_config["status"] == "degraded" or any(
            (row["enabled"] or row["configured"] or row["failure_code"] == "credential_missing") and row["failure_code"]
            for row in states.values())
        return {"services": sorted(chat.limits), "skills": skills, "capabilities": states,
                "mcp_config": chat.mcp_config, "diagnostics": chat.capability_diagnostics(),
                "configuration": chat.configuration_diagnostics(), "degraded": bool(degraded)}

    @route("/api/v2/chat/task-options", "GET")
    async def task_options(request):
        _, chat = await chat_owner(request)
        return JSONResponse({**structured_tasks.task_options(), "map_config": map_sdk.public_config(chat.settings)},
                            headers={"Cache-Control": "private, no-store"})

    @route("/_AMapService/{path:path}", "GET")
    async def map_sdk_request(request):
        _, chat = await chat_owner(request)
        return await run_in_threadpool(map_sdk.forward, chat.settings, request.path_params["path"],
                                       request.query_params, f"http://127.0.0.1:{port}/")

    @route("/api/v2/chat/map-frame", "GET")
    async def map_frame_access(request):
        _, chat = await chat_owner(request)
        config = map_sdk.public_config(chat.settings)
        if not config["enabled"]:
            raise NotFound()
        return JSONResponse({"key": config["browser_key"], "grant": map_workspace.make_grant()},
                            headers={"Cache-Control": "private, no-store"})

    @route("/api/v2/chat/task-stations", "GET")
    async def task_stations(request):
        _, chat = await chat_owner(request)
        return await structured_tasks.station_options(chat, request.query_params.get("city"),
                                                       catalog_only=not execute_structured_fixtures)

    @route("/api/v2/conversations/{conversation_id}/messages", "POST")
    async def post_message(request):
        owner, chat = await chat_owner(request, write=True)
        body = await _json_body(request)
        request_id, question = body.get("client_request_id"), body.get("text")
        reasoning_effort = body.get("reasoning_effort")
        from .agent_service import MANUAL_SKILLS
        skill = body.get("skill")
        task = body.get("task_request")
        action = body.get("result_action")
        choice = body.get("choice_action")
        entry_point = structured_tasks.validate_entry_point(body)
        conversation = request.path_params["conversation_id"]
        if "result_action" in body:
            if (set(body) - {"client_request_id", "result_action", "text", "reasoning_effort", "trip_ref", "entry_point"}
                    or not isinstance(action, dict) or set(action) != {"action", "query_id", "candidate_id"}
                    or action["action"] not in ("select", "ask", "requery")
                    or any(not isinstance(action[key], str) or not 1 <= len(action[key]) <= 128
                           for key in ("query_id", "candidate_id"))):
                raise ValueError("invalid result action")
        if "choice_action" in body and (
                set(body) - {"client_request_id", "choice_action", "text", "reasoning_effort", "entry_point"}
                or not isinstance(choice, dict) or set(choice) != {"run_id", "candidate_id"}
                or any(not isinstance(value, str) or not 1 <= len(value) <= 128 for value in choice.values())):
            raise ValueError("invalid choice action")
        expected_version = None
        if "if-match" in request.headers:
            version_tag = re.fullmatch(r'"([0-9]{1,18})"', request.headers["if-match"])
            if entry_point not in ("frontend_form", "chat", "controlled_action") or not version_tag:
                raise ValueError("invalid message version")
            expected_version = int(version_tag.group(1))
        if choice and expected_version is None:
            raise ValueError("candidate selection requires a conversation version")
        suggestion_id = request.headers.get("x-task-suggestion")
        if suggestion_id is not None and (not task or expected_version is None or len(suggestion_id) > 100 or not suggestion_id):
            raise ValueError("invalid form reference")
        if "task_request" in body:
            if set(body) - {"client_request_id", "task_request", "text", "reasoning_effort", "trip_ref", "entry_point"}:
                raise ValueError("incompatible structured task options")
            if "text" in body and (not isinstance(question, str) or len(question) > 4000):
                raise ValueError("invalid display text")
            question = structured_tasks.validate_request(task)
            reference_version = _form_version(request, owner, conversation, task["task_type"], suggestion_id)
            if expected_version is not None and expected_version != reference_version:
                raise Conflict()
            expected_version = reference_version
        elif "x-task-form" in request.headers:
            raise ValueError("unexpected form proof")
        if (set(body) - {"client_request_id", "text", "form_patch", "trip_ref", "reasoning_effort", "skill",
                         "task_request", "result_action", "choice_action", "entry_point"}
                or ("skill" in body and skill not in MANUAL_SKILLS)
                or ("reasoning_effort" in body and reasoning_effort not in CHAT_REASONING_EFFORTS)
                or not isinstance(request_id, str)
                or not 1 <= len(request_id.strip()) <= 128 or not isinstance(question, str)
                or not 1 <= len(question.strip()) <= 4000):
            raise ValueError("invalid chat message")
        if chat.model is None and not await run_in_threadpool(
                agent_storage.can_send_without_model, chat.repo, owner, request.path_params["conversation_id"],
                question.strip(), body):
            raise ApiError(503, "MODEL_UNAVAILABLE", "Chat model is not configured")
        run_id, message_id, prior = await run_in_threadpool(
            agent_storage.start, chat.repo, owner, request.path_params["conversation_id"],
            request_id.strip(), question.strip(), body.get("form_patch"), body.get("trip_ref"), reasoning_effort, skill,
            task, action, expected_version, suggestion_id,
            verified_form=entry_point == "frontend_form",
            choice_action=choice, model_memory=True,
        )
        if prior is not None:
            chat.launch(owner, run_id, prior.get("question", question.strip()), prior, request.path_params["conversation_id"],
                        token=_request_token(request))
        return JSONResponse({"run_id": run_id, "message_id": message_id,
                             "events_url": f"/api/v2/runs/{run_id}/events"}, status_code=202)

    @route("/api/v2/conversations/{conversation_id}/messages", "GET")
    async def list_messages(request):
        owner, chat = await chat_owner(request)
        limit = int(request.query_params.get("limit", "30"))
        if not 1 <= limit <= 100:
            raise ValueError("invalid message limit")
        return await run_in_threadpool(agent_storage.messages, chat.repo, owner,
                                       request.path_params["conversation_id"], limit,
                                       request.query_params.get("cursor"))

    @route("/api/v2/conversations/{conversation_id}/runs", "GET")
    async def list_runs(request):
        owner, chat = await chat_owner(request)
        try:
            limit = int(request.query_params.get("limit", "20"))
        except ValueError:
            raise ValueError("invalid run limit") from None
        if not 1 <= limit <= 100:
            raise ValueError("invalid run limit")
        client_request_id = request.query_params.get("client_request_id")
        if client_request_id is not None and not 1 <= len(client_request_id.strip()) <= 128:
            raise ValueError("invalid client request id")
        return await run_in_threadpool(agent_storage.runs, chat.repo, owner,
                                       request.path_params["conversation_id"], limit,
                                       client_request_id=client_request_id)

    @route("/api/v2/runs/{run_id}", "GET")
    async def get_run(request):
        owner, chat = await chat_owner(request)
        snapshot, _ = await run_in_threadpool(
            agent_storage.run_snapshot, chat.repo, owner, request.path_params["run_id"],
        )
        return snapshot

    @route("/api/v2/runs/{run_id}/events", "GET")
    async def run_events(request):
        owner, chat = await chat_owner(request)
        run_id = request.path_params["run_id"]
        after = int(request.headers.get("last-event-id") or request.query_params.get("after_seq", "0"))
        if after < 0:
            raise ValueError("invalid event cursor")
        await run_in_threadpool(agent_storage.is_running, chat.repo, owner, run_id)

        async def stream():
            cursor = after
            signal = chat.watch_events(run_id)
            try:
                while True:
                    # Capture the generation before reading. Any intervening write wakes
                    # this wait; persisted seq remains the source of truth.
                    changed = signal.changed
                    snapshot, events = await run_in_threadpool(
                        agent_storage.run_snapshot, chat.repo, owner, run_id, cursor)
                    for event in events:
                        cursor = event["seq"]
                        if visible := agent_storage.public_run_event(event):
                            payload = json.dumps(visible, ensure_ascii=False, separators=(",", ":"))
                            yield f"id: {cursor}\nevent: {event['type']}\ndata: {payload}\n\n"
                    if snapshot["state"] != "running" or await request.is_disconnected():
                        return
                    try:
                        await asyncio.wait_for(changed.wait(), 0.5)
                    except TimeoutError:
                        pass
            finally:
                chat.unwatch_events(run_id, signal)

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store"})

    @route("/api/v2/runs/{run_id}/cancel", "POST")
    async def cancel_run(request):
        owner, chat = await chat_owner(request, write=True)
        run_id = request.path_params["run_id"]
        return {"run_id": run_id, "state": await chat.cancel(owner, run_id)}

    @route("/api/v2/runs/{run_id}/regenerate", "POST")
    async def regenerate_run(request):
        owner, chat = await chat_owner(request, write=True)
        body = await _json_body(request)
        request_id = body.get("client_request_id")
        if (set(body) != {"client_request_id"} or not isinstance(request_id, str)
                or not 1 <= len(request_id.strip()) <= 128):
            raise ValueError("invalid regeneration")
        if chat.model is None and not await run_in_threadpool(
                agent_storage.can_regenerate_without_model, chat.repo, owner, request.path_params["run_id"]):
            raise ApiError(503, "MODEL_UNAVAILABLE", "Chat model is not configured")
        run_id, snapshot = await run_in_threadpool(
            agent_storage.regenerate, chat.repo, owner, request.path_params["run_id"], request_id.strip(),
            execute_structured_fixtures=execute_structured_fixtures,
        )
        if not snapshot.get("already_started"):
            chat.launch(owner, run_id, snapshot["execution_question"], snapshot, snapshot["conversation_id"])
        return JSONResponse({"run_id": run_id, "message_id": snapshot["message_id"],
                             "events_url": f"/api/v2/runs/{run_id}/events"}, status_code=202)

    @route("/api/v2/drafts", "POST")
    async def create_draft(request):
        body = await _json_body(request)
        token = _request_token(request)
        application = request.app.state.application
        owner = await run_in_threadpool(_current_owner, application, token)
        _check_csrf(request, token)
        current = body.get("current")
        form = body.get("form")
        if not isinstance(current, dict) or (form is not None and not isinstance(form, dict)):
            raise ValueError("invalid trip draft")
        if body.get("intent") == "itinerary":
            from backend.agent.planning import PlanInput, TripPlanner

            chat = request.app.state.chat
            if chat.model is None:
                raise ApiError(503, "MODEL_UNAVAILABLE", "Chat model is not configured")
            trace = {"model": [], "tools": []}
            try:
                with use_time(travel_clock(application.clock)):
                    async with chat.run_slots:
                        draft = await asyncio.wait_for(TripPlanner(chat, application).draft(
                            token, owner, "按表单安排行程。", [], {**(form or {}), **current}, trace), timeout=180)
            except PlanInput as error:
                return {"next_question": str(error), "field": error.field, "trace": trace}
            return {**_draft_response(owner, draft), "trace": trace}
        draft = await run_in_threadpool(application.preview_trip, token, current, form)
        return _draft_response(owner, draft)

    @route("/api/v2/drafts/{draft_id}", "GET")
    async def read_draft(request):
        token = _request_token(request)
        application = request.app.state.application
        owner = await run_in_threadpool(_current_owner, application, token)
        draft = await run_in_threadpool(application.get_draft, token, request.path_params["draft_id"])
        return _draft_response(owner, draft)

    @route("/api/v2/drafts/{draft_id}/edit", "POST")
    async def edit_draft(request):
        from backend.agent.planning import edit_time, replace_stop

        token = _request_token(request)
        application = request.app.state.application
        owner = await run_in_threadpool(_current_owner, application, token)
        _check_csrf(request, token)
        body = await _json_body(request)
        if (set(body) not in ({"stop_id", "arrival", "departure"}, {"stop_id", "poi_id"}) or
                any(not isinstance(value, str) for value in body.values())):
            raise ValueError("invalid trip draft edit")
        draft_id = request.path_params["draft_id"]
        lock = request.app.state.trip_save_lock
        if "poi_id" in body:
            chat = request.app.state.chat
            async with chat.run_slots:
                draft = await asyncio.wait_for(replace_stop(chat, application, lock, token, owner, draft_id, body),
                                               timeout=90)
        else:
            draft = await run_in_threadpool(edit_time, application, lock, token, owner, draft_id, body)
        return _draft_response(owner, draft)

    @route("/api/v2/trips", "POST")
    async def create_trip(request):
        body = await _json_body(request)
        token = _request_token(request)
        application = request.app.state.application
        owner = await run_in_threadpool(_current_owner, application, token)
        _check_csrf(request, token)
        if body.get("confirmed") is not True:
            raise ApiError(400, "CONFIRMATION_REQUIRED", "explicit confirmation required")
        draft_id = body.get("draft_id")
        key = body.get("idempotency_key")
        accepted = body.get("accepted_unknowns")
        draft_version = body.get("draft_version")
        if (
            not isinstance(draft_id, str)
            or not draft_id
            or not isinstance(key, str)
            or not key
            or not isinstance(accepted, list)
            or type(draft_version) is not int
        ):
            raise ValueError("invalid trip confirmation")
        draft = await run_in_threadpool(application.get_draft, token, draft_id)
        data = _draft_data(draft)
        supplied_token = body.get("confirmation_token")
        if draft_version != data["draft_version"]:
            raise ApiError(409, "DRAFT_VERSION_CONFLICT", "draft version changed")
        if not _token_matches(supplied_token, _confirmation(owner, data)):
            raise ApiError(403, "CONFIRMATION_REJECTED", "draft confirmation is invalid")
        if accepted != list(data.get("unknowns") or []):
            raise ApiError(400, "UNKNOWNS_NOT_ACCEPTED", "all current unknowns must be accepted")
        if draft.planning is not None and data["timeline"]["result"]["feasibility"] == "conflict":
            raise ApiError(409, "ITINERARY_CONFLICT", "这份行程有时间或路段冲突，请调整后重新确认。")
        trip = await run_in_threadpool(
            _save_confirmed_trip,
            application,
            request.app.state.trip_save_lock,
            token,
            draft_id,
            key,
        )
        return _trip_data(trip)

    @route("/api/v2/trips", "GET")
    async def list_saved_trips(request):
        token = _request_token(request)
        application = request.app.state.application
        owner = await run_in_threadpool(_current_owner, application, token)
        try:
            limit = int(request.query_params.get("limit", "20"))
        except ValueError:
            raise ValueError("invalid trip limit") from None
        if not 1 <= limit <= 100:
            raise ValueError("invalid trip limit")
        items = await run_in_threadpool(list_trips, application, owner, limit)
        return {"items": items}

    @route("/api/v2/trips/{trip_id}", "GET")
    async def read_trip(request):
        token = _request_token(request)
        application = request.app.state.application
        await run_in_threadpool(_current_owner, application, token)
        trip_id = request.path_params["trip_id"]
        trip = await run_in_threadpool(application.read_trip, token, trip_id)
        return _trip_data(trip)

    from .trip_revisions import register_trip_revisions

    register_trip_revisions(route)

    @route("/api/v2/trips/{trip_id}/exports", "POST")
    async def create_export(request):
        token = _request_token(request)
        application = request.app.state.application
        await run_in_threadpool(_current_owner, application, token)
        _check_csrf(request, token)
        body = await _json_body(request)
        revision, export_format = body.get("revision"), body.get("format")
        if (set(body) != {"revision", "format"} or type(revision) is not int or revision < 1
                or export_format not in {"html", "pdf"}):
            raise ValueError("invalid export request")
        card = await run_in_threadpool(
            request.app.state.exports.create, token, request.path_params["trip_id"], revision, export_format,
        )
        card["download_url"] = None
        return {"result": card, "download_url": f"/api/v2/exports/{card['artifact_id']}"}

    @route("/api/v2/exports/{artifact_id}", "GET")
    async def download_export(request):
        token = _request_token(request)
        application = request.app.state.application
        await run_in_threadpool(_current_owner, application, token)
        meta, body = await run_in_threadpool(
            request.app.state.exports.download, token, request.path_params["artifact_id"],
        )
        suffix = "pdf" if str(meta.get("content_type", "")).startswith("application/pdf") else "html"
        disposition = "attachment" if request.query_params.get("download") == "1" else "inline"
        headers = {
            "Content-Disposition": f'{disposition}; filename="travel-r{meta["revision"]}.{suffix}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        }
        return Response(body, media_type=meta["content_type"], headers=headers)

    return service


def main():
    args = parse_args()
    if not 1 <= args.port <= 65535:
        raise SystemExit("启动失败：端口必须在 1 到 65535 之间")
    try:
        data_dir = load_data_dir(args.data_dir)
    except (OSError, ValueError):
        raise SystemExit("启动失败：数据目录不可用；请检查本地路径、父目录和写权限") from None
    runtime = ServiceRuntime(data_dir, args.port)
    try:
        runtime.acquire()
    except ServiceRuntimeError as exc:
        raise SystemExit(f"启动失败：{exc}") from None
    service = create_service(data_dir, args.port)
    config = uvicorn.Config(
        service,
        host="127.0.0.1",
        port=args.port,
        reload=False,
        access_log=False,
    )
    server = uvicorn.Server(config)
    watcher = threading.Thread(target=runtime.watch, args=(server,), daemon=True)
    watcher.start()
    try:
        server.run()
    finally:
        runtime.close()
        watcher.join(timeout=2)
    if not server.started:
        raise SystemExit("启动失败：端口绑定或数据库迁移未完成；已有升级前备份不会被删除")


if __name__ == "__main__":
    main()
