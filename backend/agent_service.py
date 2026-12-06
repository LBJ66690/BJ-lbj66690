"""The authenticated app's single chat runtime and bounded background jobs."""
import asyncio
import time
from contextvars import ContextVar
from contextlib import AsyncExitStack
from datetime import date, datetime
from functools import partial
import json
import re
from pathlib import Path
from urllib.parse import quote
from types import SimpleNamespace

from starlette.concurrency import run_in_threadpool

from backend import agent_storage
from backend.agent import memory
from backend.agent.answer_stream import AnswerStream
from backend.agent.memory_patch import MemoryPatch
from backend.agent import task_handoff
from backend.agent.chat_choices import choice_prompt, displayed_choices
from backend.agent.chat_conditions import (PARTY_FIELDS, query_conditions,
                                          task_requests,
                                          suggestion_inputs, weather_reference)
from backend.agent.context import text_only_intent
from backend.agent.reply_composer import ReplyComposer
from backend.agent.query_cache import SessionReadCache
from backend.agent.dates import clock as travel_clock, use_time
from backend.agent.task_state import CAPABILITIES, TaskState
from backend.agent.run_completion import DEFAULT_NO_PROGRESS_LIMIT, finish_trace
from backend.tools.capabilities import CapabilityDirectory, valid_tool
from backend.agent.journey import NUMERIC_INPUT_FIELDS, endpoint, selection_index
from travel_catalog import public_catalog
from travel_candidate_context import ToolContextStore
from travel_evidence import EvidenceCache
from travel_state import BEIJING
from backend.agent.knowledge import KnowledgeBase, PLACE_NAME, PLACE_TOOL, SERVICE as KB_SERVICE, TOOL as KB_TOOL
from backend.agent import saved_trip
from backend.agent import map_places
from backend.agent.notice_verification import (
    NAME as NOTICE_NAME, TOOL as NOTICE_TOOL, NoticeVerifier,
)
from backend.agent.official_corpus import OfficialCorpus
from backend.agent.quotes import CANDIDATE_PROVIDERS, QUOTE_ENDPOINTS, QUOTE_SERVICE, QuoteCalls, build_quote_tools, quote_services
from backend.agent.transport import PROVIDERS, RAIL_SERVICE, RAIL_STATION_CODES, RAIL_TICKETS, TransportCalls, adapt_catalog
from backend.providers.modelarts_runtime import MODELARTS_REASONING_TOKEN_RESERVE, ModelArtsRuntime
from backend.providers.radeon_runtime import RadeonRuntime
from backend.tools.model_probe import _ALLOWED
from backend.tools.registry import MCPRegistry, MCPRegistryError, MCP_SCOPE, PROVIDER_TRACE
from backend.config import RuntimeSettings
from backend.dispatch_budget import ACTIVE_BUDGET, TURN_PROFILES, DispatchBudget


_SECRET_FIELD = re.compile(r"^(?:authorization|cookie|set-cookie|api[_-]?key|access[_-]?token|"
                           r"password|secret|businessdata|reasoning_content)$", re.I)
_QUERY_SECRET = re.compile(r"(?i)([?&](?:key|token|api[_-]?key|sig|signature|auth)\s*=)[^&\s\"'#]+")
_BEARER = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9_./+~\-=]+")


SAFE_FAILURE_CODES = {"credential_missing", "timeout", "unpriced", "invalid_arguments", "schema_invalid",
                      "protocol", "invalid_response", "invalid_tool_output", "transport", "rate_limited", "auth_failed",
                      "forbidden", "upstream", "provider_error", "business", "business_failed", "no_results",
                      "empty_result", "no_allowed_tools", "discovery_failed", "authorization", "entry_missing",
                      "configuration_conflict", "invalid_auth_mode", "invalid_endpoint", "connection_error", "protocol_failed"}


def business_failure(errors):
    for code in ("credential_missing", "timeout", "unpriced", "invalid_arguments", "schema_invalid"):
        if code in errors:
            return code
    if errors & {"protocol", "invalid_tool_output", "invalid_response"}:
        return "protocol_failed"
    if errors & {"transport", "rate_limited", "auth_failed", "forbidden", "upstream", "connection_error", "provider_error"}:
        return "provider_failed"
    if errors & {"empty", "empty_result", "no_match", "no_results", "no_matches"}:
        return "empty_result"
    return "business_failed"


def budget_for_turn(_question, snapshot, *, queued_at, deadline=None):
    profile = "planner" if snapshot.get("skill") == "itinerary" else "simple"
    seconds, model, actions, external = TURN_PROFILES[profile]
    max_serialized = 1600 + MODELARTS_REASONING_TOKEN_RESERVE
    hard_deadline = queued_at + TURN_PROFILES["dependent"][0]
    if deadline is not None:
        hard_deadline = min(hard_deadline, deadline)
    return DispatchBudget(deadline=min(queued_at + seconds, hard_deadline), accepted_at=queued_at,
                          hard_deadline=hard_deadline,
                          max_external_requests=external, max_model_requests=model,
                          max_logical_tool_calls=actions, max_output_tokens=model * max_serialized,
                          final_output_tokens=max_serialized, profile=profile)


_PUBLIC_PROSE_FIELDS = {
    "assistant_text", "accepted_final_text", "model_final_text", "delivered_text", "text",
    "question", "uncertainties", "description", "title", "label", "excerpt", "note", "message",
    "deliverable", "summary", "suggested_action",
}


def public_run_data(value, secrets, *, prose_secrets=None):
    if isinstance(value, dict):
        return {
            public_run_data(key, secrets): public_run_data(
                item, prose_secrets if prose_secrets and key in _PUBLIC_PROSE_FIELDS
                and (isinstance(item, str) or key == "uncertainties") else secrets,
                prose_secrets=prose_secrets)
            for key, item in value.items() if not _SECRET_FIELD.fullmatch(key)
        }
    if isinstance(value, (tuple, list)):
        return [public_run_data(item, secrets, prose_secrets=prose_secrets) for item in value]
    if isinstance(value, str):
        for secret in secrets:
            value = value.replace(secret, "[redacted]")
        return _QUERY_SECRET.sub(r"\1[redacted]", _BEARER.sub("Bearer [redacted]", value))
    return value


DISCOVERY_TRACE = ContextVar("travel_discovery_trace", default=None)
# Shared by all nested discovery in one conversational run, including planners.
NATURAL_CHAT = ContextVar("travel_natural_chat", default=False)
FORM_PROVIDERS = frozenset({RAIL_SERVICE, "flights", "rollinggo"})
FORM_TOOLS = frozenset({RAIL_TICKETS, RAIL_STATION_CODES, "searchTrainTickets", "search_flights",
                        "resolve_airports", "searchHotels", "getHotelDetail", "hotel_search"})

MANUAL_SKILLS = ("weather", "itinerary", "export")


def memory_query_conditions(query, state, changed):
    """Project accepted current-turn edits into existing tool binding shapes."""
    slots = memory.slot_values(state)
    party = {key: slots[key] for key in PARTY_FIELDS if key in slots}
    route = dict(query["route"])
    hotel_fields = dict(query["hotel_fields"])
    dates = query["dates"]
    for side in changed & {"origin", "destination"}:
        value = slots.get(side)
        if value is None:
            route.pop(side, None)
        else:
            route[side] = endpoint(public_catalog(), value, origin=side == "origin")
    if "start_date" in changed:
        dates = [slots["start_date"]] if slots.get("start_date") else []
    if query["kind"] == "hotel":
        for field, key in (("check_in", "check_in"), ("rooms", "rooms"), ("stay_nights", "nights")):
            if field in changed:
                if field in slots:
                    hotel_fields[key] = slots[field]
                else:
                    hotel_fields.pop(key, None)
        if changed & {"check_in", "start_date"} and "check_in" in slots:
            dates = [slots["check_in"]]
        elif "check_in" in changed:
            dates = []
    return {**query, "route": route, "dates": dates, "hotel_fields": hotel_fields}, party


_MEMORY_TRAVEL = {"origin", "destination", "start_date"}
_MEMORY_PEOPLE = set(PARTY_FIELDS) | {"older_travelers"}
_MEMORY_DEPENDENCIES = {
    "route": {"origin", "destination"},
    "map_route": {"origin", "destination"},
    "weather_forecast": {"destination", "start_date"},
    "get-tickets": _MEMORY_TRAVEL | _MEMORY_PEOPLE,
    "rail_search": _MEMORY_TRAVEL | _MEMORY_PEOPLE,
    "search_flights": _MEMORY_TRAVEL | _MEMORY_PEOPLE,
    "flight_search": _MEMORY_TRAVEL | _MEMORY_PEOPLE,
    "hotel_search": {"destination", "start_date", "check_in", "rooms", "stay_nights"} | _MEMORY_PEOPLE,
    "taxi_points": _MEMORY_TRAVEL | _MEMORY_PEOPLE,
    "taxi_quote": _MEMORY_TRAVEL | _MEMORY_PEOPLE,
    "family_fare": {"destination", "start_date"} | _MEMORY_PEOPLE,
    "dining_search": {"destination", "start_date"} | _MEMORY_PEOPLE,
    "cost_summary": _MEMORY_TRAVEL | _MEMORY_PEOPLE | {"check_in", "rooms", "stay_nights"},
}


def memory_invalidates(row, changed, slots):
    """An observation remains usable when its own parameters match the new condition."""
    name = row.get("name") or row.get("task_type")
    fields = _MEMORY_DEPENDENCIES.get(name, set()) & changed
    parameters = row.get("parameters") or {}
    observed = row.get("observed") or {}
    if not fields:
        return False
    for field in fields:
        value = slots.get(field)
        aliases = {"start_date": ("date", "depart_date", "check_in"),
                   "destination": ("destination", "destination_id", "place", "location"),
                   "origin": ("origin", "origin_id"),
                   "stay_nights": ("nights",)}
        actual = next((mapping[key] for mapping in (parameters, observed)
                       for key in aliases.get(field, (field,)) if key in mapping), None)
        if value is None or actual is None:
            return True
        if field in {"origin", "destination"} and value != actual:
            directory = public_catalog()
            expected, used = directory.resolve(value), directory.resolve(actual) if isinstance(actual, str) else ()
            if len(expected) == 1 and len(used) == 1 and expected[0].id == used[0].id:
                continue
        if actual != value:
            return True
    return False


def manual_query_groups(state, conversation, stamp):
    """Project current cards in the order shown by the structured result UI."""
    from backend.agent.form_queries import active_groups, current

    groups = [group for group in active_groups(state) if group.get("conversation_id") == conversation
              and group.get("evidence_ids") and current(group, stamp)]
    projected = []
    recent = {group["query_id"] for group in groups[-3:]}
    for group in groups:
        selected_id = group.get("selected_candidate_id")
        if not selected_id and group["query_id"] not in recent:
            continue
        cards = [{"candidate_id": card["candidate_id"], "title": card["title"],
                  "displayed_order": order, "fields": card["fields"]}
                 for order, card in enumerate(group["cards"], 1)
                 if card["candidate_id"] == selected_id or (order <= 8 and group["query_id"] in recent)]
        if cards:
            projected.append({key: group.get(key) for key in (
                "task_type", "query_id", "created_at", "expires_at", "parameters",
                "evidence_ids", "selected_candidate_id", "source_run",
            )} | {"cards": cards, "displayed_count": len(group["cards"])})
    return projected


class RunEventsSignal:
    """Wake subscribers after a SQLite write. The event carries no data."""

    def __init__(self):
        self.subscribers = 0
        self.changed = asyncio.Event()

    def notify(self):
        previous, self.changed = self.changed, asyncio.Event()
        previous.set()


class ChatService:
    def __init__(self, repo, project: Path, application=None):
        self.repo = repo
        self.project = project
        self.application = application
        self.exports = None
        self.settings = None
        self.stack = AsyncExitStack()
        self.tasks = {}
        self.run_budgets = {}
        self.event_signals = {}
        self.model = None
        self.registry = None
        self.knowledge = None
        self.official_corpus = None
        self.corpus_status = "not_configured"
        self.public_evidence = EvidenceCache()
        self.session_reads = SessionReadCache()
        self.limits = {}
        self.catalog_cache = {}
        self.discovery_status = {}
        self.business_status = {}
        self.business_errors = {}
        self.configured_ids = set()
        self.setup_errors = {}
        self.config_sources = {}
        self.child_credentials = {}
        self.mcp_config = {"status": "unchecked", "failure_code": None}
        self.discovery_failures = {}
        self.discovery_locks = {}
        self.run_slots = asyncio.Semaphore(2)
        self.candidate_store = ToolContextStore(lambda: datetime.now(BEIJING), repo)
        self.cost_ledger = {}

    async def __aenter__(self):
        await run_in_threadpool(agent_storage.interrupt_running, self.repo)
        self.settings = RuntimeSettings.load(self.project)
        if self.application is not None:
            self.application.runtime_settings = self.settings
        provider = self.settings.provider
        providers = {
            "modelarts": (ModelArtsRuntime, "MAAS_API_KEY", 75, 85),
            "radeon": (RadeonRuntime, "RADEON_API_KEY", 55, 65),
        }
        runtime, key_name, idle_timeout, total_timeout = providers[provider]
        key = self.settings.get(key_name)
        if key:
            self.model = await self.stack.enter_async_context(
                runtime(key, max_concurrency=2, idle_timeout=idle_timeout, total_timeout=total_timeout,
                        reasoning_effort=self.settings.reasoning_effort)
            )
        services = self.load_mcp_config()
        services = self.configure_services(services)
        allowed = {}
        candidate_pairs = {(service, name) for service, names in CANDIDATE_PROVIDERS.items() for name in names}
        for service, name in _ALLOWED | set(PROVIDERS.items()) | candidate_pairs | {(RAIL_SERVICE, RAIL_STATION_CODES), ("flights", "searchTrainTickets")}:
            if isinstance(services, dict) and isinstance(services.get(service), dict):
                allowed.setdefault(service, set()).add(name)
        self.registry = MCPRegistry(services if isinstance(services, dict) else {}, allowed, timeout=45)
        self.limits = {name: asyncio.Semaphore(1) for name in allowed}
        corpus = self.project / "data" / "guizhou_kb_snapshot.json"
        if corpus.is_file():
            self.knowledge = await run_in_threadpool(KnowledgeBase, corpus)
        self.official_corpus, self.corpus_status = await run_in_threadpool(
            OfficialCorpus.load_configured, self.project, self.settings.get("TRAVEL_OFFICIAL_CORPUS"))
        return self

    async def __aexit__(self, *_exc):
        tasks = tuple(self.tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await run_in_threadpool(agent_storage.interrupt_running, self.repo)
        if isinstance(self.registry, MCPRegistry):
            await self.registry.aclose()
        await self.stack.aclose()

    def load_mcp_config(self):
        try:
            raw = json.loads((self.project / ".mcp.json").read_text(encoding="utf-8-sig"))
            services = raw.get("mcpServers") if isinstance(raw, dict) else None
            if not isinstance(services, dict):
                code = "invalid_mcp_services"
            else:
                self.mcp_config = {"status": "configured", "failure_code": None}
                return services
        except FileNotFoundError:
            code = "missing_mcp_config"
        except (ValueError, UnicodeError):
            code = "invalid_mcp_json"
        except OSError:
            code = "unreadable_mcp_config"
        self.mcp_config = {"status": "degraded", "failure_code": code,
                           "action": "检查 .mcp.json 是否存在、可读，并包含有效的 mcpServers 对象。"}
        return {}

    def configure_services(self, services):
        from backend.config import project_flight_key, trusted_python_service
        settings = self.settings
        services = dict(services)
        self.configured_ids = set(services)
        self.setup_errors = {}
        self.config_sources = {}
        for service, path in settings.entries.items():
            self.configured_ids.add(service)
            if path.is_file():
                services[service] = {"command": "node", "args": [str(path)], "cwd": str(path.parent)}
            else:
                self.setup_errors[service] = "entry_missing"
        for service in settings.conflicts:
            self.configured_ids.add(service)
            self.setup_errors[service] = "configuration_conflict"
        for service in self.setup_errors:
            services.pop(service, None)
        self.child_credentials = {}
        quotes = quote_services(settings, services)
        for service in QUOTE_ENDPOINTS:
            declared = services.pop(service, None)
            if service in quotes:
                services[service] = quotes[service]
                if declared:
                    from urllib.parse import parse_qs, urlsplit
                    key = (quotes[service]["headers"]["Authorization"][7:] if service == "rollinggo"
                           else parse_qs(urlsplit(quotes[service]["url"]).query)["key"][0])
                    self.child_credentials[service] = key
                    if key != settings.get(settings.SERVICE_KEYS[service]):
                        self.config_sources[settings.SERVICE_KEYS[service]] = ".mcp.json"
            elif declared is not None and settings.enabled(service):
                self.setup_errors[service] = ("invalid_endpoint" if settings.get(settings.SERVICE_KEYS[service])
                                              else "credential_missing")
        if not settings.enabled("flights"):
            services.pop("flights", None)
        for service in ("flights", "travel-search"):
            config = services.get(service)
            executable = trusted_python_service(service, config, self.project)
            if not executable:
                continue
            env = dict(config.get("env") or {})
            key_name = settings.SERVICE_KEYS[service]
            key = (env.get(key_name) or "").strip() or settings.get(key_name)
            if (env.get(key_name) or "").strip():
                self.config_sources[key_name] = ".mcp.json env"
            if service == "flights":
                target = self.project / (env.get("TRAVEL_VARIFLIGHT_PROJECT") or settings.get("TRAVEL_VARIFLIGHT_PROJECT") or ".")
                if env.get("TRAVEL_VARIFLIGHT_PROJECT") and not (env.get(key_name) or "").strip():
                    alternate_key, source = project_flight_key(target)
                    if alternate_key:
                        key = alternate_key
                        self.config_sources[key_name] = f"flight project {source}"
                if not key:
                    self.setup_errors[service] = "credential_missing"
                    services.pop(service)
                    continue
                env["TRAVEL_VARIFLIGHT_PROJECT"] = str(target.resolve())
            else:
                mode = (env.get("ANYSEARCH_AUTH_MODE") or settings.get("ANYSEARCH_AUTH_MODE")
                        or ("key" if key else "anonymous")).strip().lower()
                if mode not in {"key", "anonymous"} or (mode == "key" and not key):
                    self.setup_errors[service] = "credential_missing" if mode == "key" else "invalid_auth_mode"
                    services.pop(service)
                    continue
                if (env.get("ANYSEARCH_AUTH_MODE") or "").strip():
                    self.config_sources["ANYSEARCH_AUTH_MODE"] = ".mcp.json env"
                env["ANYSEARCH_AUTH_MODE"] = mode
                if mode == "anonymous":
                    env.pop(key_name, None)
                    key = None
            if key:
                env[key_name] = key
                self.child_credentials[service] = key
            services[service] = {**config, "command": str(executable), "env": env, "cwd": str(self.project.resolve())}
        self.configured_ids.update(services)
        return services

    def discovery_state(self, name, observed):
        configured = name in self.limits
        if not configured:
            if error := self.setup_errors.get(name):
                return error
            if self.settings and name in {"rollinggo", "amap-taxi", "flights"}:
                if not self.settings.enabled(name):
                    return "disabled"
                if name != "flights" and not self.settings.get(self.settings.SERVICE_KEYS[name]):
                    return "credential_missing"
            return "not_configured"
        if observed.get("status") == "failed":
            return "schema_invalid" if observed.get("error") == "schema_invalid" else "discovery_failed"
        if observed.get("status") in {"discovered", "cached", "no_allowed_tools"}:
            required = {"rollinggo": {"searchHotels", "getHotelDetail"}, RAIL_SERVICE: {RAIL_TICKETS, RAIL_STATION_CODES},
                        "flights": {"search_flights"}, "osm": {"route"}}.get(name)
            names = set(observed.get("tools", []))
            return "ready" if names and (not required or required <= names) else "no_allowed_tools"
        return "configured"

    def capability_status(self):
        declared = getattr(self.registry, "services", {})
        states = {}
        known = RuntimeSettings.SERVICE_KEYS.keys() | RuntimeSettings.ENTRIES.keys()
        for name in sorted(known | declared.keys() | self.limits.keys() | self.discovery_status.keys()
                           | self.configured_ids | self.setup_errors.keys()):
            observed = self.discovery_status.get(name, {})
            status = observed.get("status")
            configured = name in self.configured_ids or name in declared or name in self.limits
            readiness = self.discovery_state(name, observed)
            problem = readiness if readiness in {"no_allowed_tools", "credential_missing"} else None
            states[name] = {
                "business_readiness": readiness,
                "configured": configured,
                "enabled": name in self.limits,
                "discovered": status in {"discovered", "cached", "no_allowed_tools"},
                "schema_valid": True if status in {"discovered", "cached"} and observed.get("tools") else None,
                "last_call_status": self.business_status.get(name, "unknown"),
                "last_checked_at": observed.get("checked_at"),
                "failure_code": (self.setup_errors.get(name) or observed.get("error") or self.business_errors.get(name)
                                 or problem),
            }
        return states

    def record_business_calls(self, attempts, observations):
        # A transport return alone cannot establish a usable hotel, route, train or forecast.
        by_tool = {"searchHotels": "hotel_search", "getHotelDetail": "hotel_search", "get_taxi_service": "taxi_points",
                   "searchTrainTickets": RAIL_TICKETS}
        for attempt in attempts:
            if not attempt.get("dispatched"):
                continue
            service, tool = attempt["service"], attempt["tool"]
            error = attempt.get("error")
            status = business_failure({error}) if error else "returned"
            matched = [row for row in observations if row.get("name") == by_tool.get(tool, tool)]
            if matched and not error:
                row = matched[-1]
                if row.get("status") == "PASS" and (row.get("observation_evidence_id") or
                        (tool == "search_travel_sources" and row.get("observed", {}).get("sources"))):
                    status = "available_with_data"
                elif row.get("error"):
                    error = row["error"]
                    status = business_failure({error})
                elif row.get("status") == "no_evidence":
                    status = "empty_result"
            self.business_status[service] = status
            self.business_errors[service] = error if error in SAFE_FAILURE_CODES else status if error else None

    def configuration_diagnostics(self):
        if not self.settings:
            return []
        rows = self.settings.diagnostics()
        for row in rows:
            if source := self.config_sources.get(row["name"]):
                row.update(source=source, present=True)
        return rows

    def capability_diagnostics(self):
        actions = {"disabled": "检查该业务的独立开关。", "credential_missing": "检查现有凭据来源。",
                   "entry_missing": "检查本地入口文件。", "configuration_conflict": "将新旧入口指向同一文件。",
                   "auth_failed": "检查供应商凭据有效性。", "forbidden": "检查账户权限或供应商拒绝原因。",
                   "schema_invalid": "核对工具声明。", "no_allowed_tools": "核对允许的工具名称。",
                   "invalid_endpoint": "检查该服务的官方 MCP 地址。", "invalid_auth_mode": "选择 key 或 anonymous。", "timeout": "稍后重试查询。"}
        rows = []
        for name, state in self.capability_status().items():
            observed = self.discovery_status.get(name, {})
            key = RuntimeSettings.SERVICE_KEYS.get(name)
            credential = bool(self.child_credentials.get(name) or (self.settings and self.settings.get(key))) if key else None
            failure = state["failure_code"]
            if failure and failure not in SAFE_FAILURE_CODES:
                failure = "discovery_failed" if observed.get("status") == "failed" else "business_failed"
            rows.append(dict(service_id=name, configured=state["configured"], enabled=state["enabled"],
                             credential_present=credential, discovery_status=observed.get("status") or "not_checked",
                             allowed_tool_count=len(observed.get("tools", ())), last_call_status=state["last_call_status"],
                             failure_code=failure, action=actions.get(failure or state["business_readiness"],
                                                                      "检查服务连接和启动配置。" if failure else None)))
        return rows

    async def catalog(self, service_ids=None):
        names = sorted(self.limits if service_ids is None else service_ids)
        if NATURAL_CHAT.get():
            names = [name for name in names if name not in FORM_PROVIDERS]
        async def discover(name):
            started = time.monotonic()
            row = {"service": name}
            try:
                if name not in self.limits:
                    row["status"] = "not_configured"
                    return []
                async with self.discovery_locks.setdefault(name, asyncio.Lock()):
                    signature = json.dumps(getattr(self.registry, "services", {}).get(name), sort_keys=True), tuple(
                        sorted(getattr(self.registry, "allowed", {}).get(name, ())))
                    # Only requests already waiting for this refresh share its failure.
                    failure = self.discovery_failures.get(name)
                    if failure and failure[0] == signature and started <= failure[1]:
                        row.update(status="failed", error=failure[2])
                        return []
                    cached = self.catalog_cache.get(name)
                    if cached and cached[0] == signature and time.monotonic() < cached[1]:
                        entries = cached[2]
                        row["status"] = "cached" if entries else "no_allowed_tools"
                    else:
                        try:
                            entries = await self.registry.discover(name)
                        except MCPRegistryError as error:
                            self.discovery_failures[name] = signature, time.monotonic(), error.code
                            raise
                        self.discovery_failures.pop(name, None)
                        self.catalog_cache[name] = signature, time.monotonic() + 60, entries
                        row["status"] = "discovered" if entries else "no_allowed_tools"
                    row["tools"] = [entry["original_name"] for entry in entries]
                    return entries
            except MCPRegistryError as error:
                row.update(status="failed", error=error.code)
                return []
            finally:
                row["checked_at"] = datetime.now(BEIJING).isoformat()
                self.discovery_status[name] = row.copy()
                row["elapsed_ms"] = round((time.monotonic() - started) * 1000)
                if DISCOVERY_TRACE.get() is not None:
                    DISCOVERY_TRACE.get().append(row)
        groups = await asyncio.gather(*(discover(name) for name in names))
        return list(adapt_catalog([item for group in groups for item in group]))

    def watch_events(self, run_id):
        signal = self.event_signals.get(run_id)
        if signal is None:
            signal = self.event_signals[run_id] = RunEventsSignal()
        signal.subscribers += 1
        return signal

    def unwatch_events(self, run_id, signal):
        signal.subscribers -= 1
        if not signal.subscribers and self.event_signals.get(run_id) is signal:
            self.event_signals.pop(run_id)

    def notify_events(self, run_id):
        if signal := self.event_signals.get(run_id):
            signal.notify()

    def launch(self, owner, run_id, question, prior, conversation, token=None):
        queued_at = time.monotonic()
        reference = datetime.fromisoformat(prior["turn_at"]) if "turn_at" in prior else travel_clock()
        with use_time(reference):
            budget = budget_for_turn(question, prior, queued_at=queued_at)
            task = asyncio.create_task(self._run(owner, run_id, question, prior, conversation, token,
                                                 queued_at=queued_at, budget=budget))
        self.tasks[run_id] = task
        self.run_budgets[run_id] = budget

        def forget_run(_task):
            self.tasks.pop(run_id, None)
            self.run_budgets.pop(run_id, None)

        task.add_done_callback(forget_run)

    async def _run(self, owner, run_id, question, snapshot, conversation, token=None, *,
                   deadline=None, queued_at=None, budget=None):
        original_question = question
        queued_at = time.monotonic() if queued_at is None else queued_at
        if budget is None:
            budget = budget_for_turn(question, snapshot, queued_at=queued_at, deadline=deadline)
        budget_token = ACTIVE_BUDGET.set(budget)
        timings = {}
        execution_started = None
        discoveries = []
        provider_log = []
        completed_tools = []
        model_turns = []
        runtime_trace = {}
        routing = {"route_type": "chat"}
        offered_forms = []
        handoff_rule = (None if snapshot.get("memory_patch_allowed") else task_handoff.arrival_dependency(question))
        natural_token = NATURAL_CHAT.set(True)
        scope_token = MCP_SCOPE.set((owner, conversation))
        provider_token = PROVIDER_TRACE.set(provider_log)
        trace_token = DISCOVERY_TRACE.set(discoveries)
        prior = snapshot["history"]
        message_id = snapshot.get("message_id")
        memory_session = None
        if snapshot.get("memory_patch_allowed") and message_id and snapshot.get("conversation_id") == conversation:
            memory_session = MemoryPatch(snapshot["state"], source_message_id=message_id,
                                         source_text=original_question, created_at=snapshot["turn_at"],
                                         scope_context=snapshot.get("memory_scope"))
            snapshot = {**snapshot, "state": memory_session.state}
        anchor = snapshot["state"].get("trip_start_message")
        history_store = None
        if message_id and anchor != message_id and snapshot.get("conversation_id") == conversation:
            history_store = agent_storage.RunHistoryStore(self.repo, owner, conversation, run_id, snapshot)
        composer = ReplyComposer(snapshot.get("question", question), prior, snapshot["state"],
                                 history_page=history_store.page if history_store else None)
        composer.history_store = history_store
        composer.memory_session = memory_session
        credentials = self.settings.credential_values() if self.settings else ()
        credentials = (*credentials, *getattr(self, "child_credentials", {}).values())
        display_secrets = sorted({form for value in credentials if isinstance(value, str) and value
                                  for form in (value, quote(value, safe=""))}, key=len, reverse=True)
        # Short credentials still protect human-facing text. Do not replace
        # incidental matches in the protocol's field names or state enums.
        secrets = [value for value in display_secrets if len(value) >= 8]


        emit_lock = asyncio.Lock()

        async def emit(kind, payload):
            payload = public_run_data(payload, secrets)
            payload = {"run_id": run_id, "observed_at": datetime.now(BEIJING).isoformat(), **payload}
            if kind in {"tool.started", "tool.finished"} and payload.get("tool"):
                key = "call_id" if kind == "tool.started" else "id"
                payload.setdefault(key, f"{run_id}-{payload['tool']}")
            if kind == "tool.finished":
                completed_tools.append(payload)
                payload = {key: payload[key] for key in ("run_id", "observed_at", "id", "tool", "name", "status",
                                                         "observation_id", "elapsed_ms", "cache_reuse") if key in payload}
            elif kind == "model.started":
                model_turns.append(payload)
            if kind not in {"run.started", "run.completed", "run.partial", "run.failed",
                            "run.needs_input", "run.cancelled", "run.interrupted"}:
                async with emit_lock:
                    if await run_in_threadpool(agent_storage.event, self.repo, owner, run_id, kind, payload):
                        self.notify_events(run_id)

        answer_stream = AnswerStream(emit, display_secrets) if isinstance(self.model, RadeonRuntime) else None

        query = task_state = None
        generated_itinerary = None

        def accept_direct_observation(trace, action, data):
            from backend.agent.observations import ObservationStore

            name = action["name"]
            call_id = f"{run_id}-{name}"
            observation = ObservationStore(run_id, trace, sanitize=lambda value: public_run_data(value, secrets))
            summary = observation.accept(name, call_id, data, action["parameters"], {}, "ok")
            action.update(id=call_id, observation_id=summary["observation_id"])
            if evidence_id := summary.get("evidence_id"):
                action["observation_evidence_id"] = evidence_id
            return evidence_id

        async def execute():
            nonlocal query, task_state, execution_started
            from backend.agent.runtime import partial_from_observations
            from backend.agent.planning import PlanInput, TripPlanner, plan_reply, plan_start_dates
            from backend.agent.protocol import reply
            from backend.agent.revisions import replacement_question, revision_intent, run_revision

            async with self.run_slots:
                if not budget.remaining():
                    raise TimeoutError()
                execution_started = time.monotonic()
                timings["queue_ms"] = round((execution_started - queued_at) * 1000)
                await emit("config.loaded", {
                    "provider": self.settings.provider if self.settings else getattr(self.model, "provider", None),
                    "reasoning_effort": snapshot.get("reasoning_effort") or (
                        self.settings.reasoning_effort if self.settings else None),
                    "mcp_status": self.mcp_config["status"], "enabled_services": sorted(self.limits),
                })
                skill = snapshot.get("skill")
                state = snapshot["state"]
                previous_question = snapshot.get("previous_question")
                trace = {"model": [], "tools": []}
                place_request = ""

                async def structured(request, *, refresh=False):
                    from backend.agent.form_queries import execute_query
                    from backend.structured_tasks import validate_request
                    validate_request(request)
                    routing.update(route_type="execute_structured_task", task_type=request["task_type"])
                    permit = NATURAL_CHAT.set(False)
                    try:
                        return await execute_query(self, owner, conversation, run_id,
                                                   {**snapshot, "task_request": request}, emit,
                                                   accept_direct_observation, runtime_trace, force_refresh=refresh)
                    finally:
                        NATURAL_CHAT.reset(permit)

                def suggest(kind, text, *, separate=False):
                    reason = {"rail_search": "请确认具体车站、日期和人数，再查询车次。",
                              "flight_search": "请确认出发地、目的地、日期和乘机条件，再查询航班。",
                              "hotel_search": "请确认入住区域、日期、人数和房间数，再查可住的酒店。",
                              "map_route": "请在地图中选择准确的起点和终点，再查看路线。"}[kind]
                    conditions = state
                    if separate:
                        # The current message has already updated conversation memory. Each
                        # card must read this turn's conditions only from its own clause.
                        slots = {key: entry for key, entry in state.get("slots", {}).items()
                                 if entry.get("recorded_at") != snapshot["turn_at"] and
                                 (not snapshot.get("message_id") or entry.get("message_id") != snapshot["message_id"])}
                        conditions = {"slots": slots}
                    prefill, missing = suggestion_inputs(kind, text, travel_clock(), conditions)
                    return {"kind": "task_suggestion", "task_type": kind, "prefill": prefill, "missing_inputs": missing,
                            "reason": reason, "trip_context_id": state.get("trip_context_id", 1),
                            "state_version": state["version"]}

                def prepare_form(kind, clause, arrival_gate=None):
                    nonlocal handoff_rule
                    supplied_clause = clause if clause and (clause in question or clause in place_request) else ""
                    if arrival_gate is not None:
                        condition, minutes = arrival_gate.get("condition"), arrival_gate.get("cutoff")
                        if (not supplied_clause or condition not in {"arrival", "arrival_after", "manual"}
                                or (kind != "hotel_search" and condition != "manual")
                                or (minutes is not None and (
                                    condition != "arrival_after" or type(minutes) is not int
                                    or minutes not in {task_handoff.clock_minutes(match)
                                                       for match in task_handoff.CLOCK.finditer(supplied_clause)}))):
                            raise MCPRegistryError("invalid_arguments")
                        proposed = {"condition": condition, "cutoff": minutes, "task_type": kind}
                        if handoff_rule and handoff_rule != proposed:
                            raise MCPRegistryError("invalid_arguments")
                        handoff_rule = proposed
                    existing = next((f for f in offered_forms if f["task_type"] == kind), None)
                    if existing:
                        return existing
                    # Use only text supplied by the visitor to prefill a confirmation form.
                    form = suggest(kind, supplied_clause, separate=True)
                    form.update(suggestion_id=f"{run_id}.{kind}", availability="ready")
                    if handoff_rule and kind == handoff_rule.get("task_type", "hotel_search"):
                        form.update(availability="waiting", reason="请先确认前置条件，再提交查询。")
                        group, card = task_handoff.selected_flight(state, conversation, snapshot["turn_at"])
                        if group and handoff_rule["condition"] != "manual":
                            enabled, note = task_handoff.activate({"rule": handoff_rule, "suggestion": form},
                                                                 card, state["version"])
                            form.update(enabled or {}, reason=note)
                    offered_forms.append(form)
                    return form

                def offer_form(suggestion):
                    routing.update(route_type="open_structured_task", task_type=suggestion["task_type"])
                    packet = reply(run_id, "completed", suggestion["reason"], "task_suggestion", trace)
                    packet["result"].update(suggestion)
                    return packet

                def release_hotel(packet, sid, item, group, card):
                    enabled, note = task_handoff.activate(item, card, state["version"])
                    packet["assistant_text"] += " " + note
                    packet["evidence_ids"] = list(group["evidence_ids"])
                    packet["_form_gate"] = {"id": sid, "query_id": group["query_id"],
                        "candidate_id": card["candidate_id"], "ready": bool(enabled)}
                    if enabled:
                        packet["result"]["task_suggestion"] = enabled
                    return packet

                if response := snapshot.get("arrival_threshold"):
                    sid, minutes = response
                    group, card = task_handoff.selected_flight(state, conversation, snapshot["turn_at"])
                    item = task_handoff.scoped(state).get(sid)
                    if (group and item and item.get("source_query") == group["query_id"]
                            and item.get("candidate_id") == card["candidate_id"]):
                        routing.update(route_type="open_structured_task", task_type="hotel_search")
                        return release_hotel(reply(run_id, "completed", "已按你说的时间核对。", "answer", trace),
                                             sid, item, group, card)
                    return reply(run_id, "needs_input", "原航班候选已失效，请重新选择航班。", "clarification", trace)

                if snapshot.get("task_request") is not None:
                    return await structured(snapshot["task_request"])

                def clarify(text, field):
                    packet = reply(run_id, "needs_input", text, "clarification", trace)
                    packet["result"]["field"] = field
                    return packet

                from backend.agent.form_queries import (
                    CANDIDATE_REFERENCE, active_groups, candidate_snapshot, comparable_rail_groups, flight_guidance,
                    confirmed_transport_queries, resolve_action, selected_result,
                )
                selected = None
                hint = None
                if skill is None and (state.get("structured_results") or snapshot.get("result_action")
                                      or CANDIDATE_REFERENCE.match(question)):
                    action = snapshot.get("result_action") or {}
                    group = None
                    if action:
                        group, selected = resolve_action(state, action, conversation, snapshot["turn_at"])
                        if not selected:
                            return clarify("候选已失效，请重新查询。", "candidate")
                    elif memory_session is None:
                        selected, hint = selected_result(state, question, snapshot["turn_at"], conversation=conversation)
                        if hint:
                            if self.model is None:
                                return clarify(hint, "candidate")
                            composer.state = {**state, "candidate_selection_hint": hint}
                        group = next((g for g in active_groups(state)
                                      if any(card is selected for card in g["cards"])), None)
                    candidate_referenced = selected is not None
                    if not (action or hint or selected) and (ref := state.get("selected_query_candidate")):
                        group, selected = resolve_action(state, {**ref, "action": "ask"}, conversation, snapshot["turn_at"])
                    if selected:
                        if action.get("action") == "ask" and revision_intent(question, state.get("trip_ref")) == "map_add":
                            routing.update(route_type="revision_preview", confirmation_required=True)
                            return await run_revision(self, owner, run_id, question, snapshot, token, "map_add")
                        identifier = {"query_id": group.get("query_id"), "candidate_id": selected.get("candidate_id")}
                        if action.get("action") == "select":
                            packet = reply(run_id, "completed", f"已选中{selected['title']}。", "query_selection", trace)
                            packet["result"].update(query_id=group["query_id"], candidate_id=selected["candidate_id"])
                            packet["trace"].update(selected_query_ref=selected["reference"], selected_query_candidate=identifier)
                            gate = task_handoff.hotel_gate(state, group["query_id"])
                            if gate and group["task_type"] == "flight_search" and group.get("evidence_ids"):
                                sid, item = gate
                                release_hotel(packet, sid, item, group, selected)
                            return packet
                        if action.get("action") == "requery":
                            if (not group.get("parameters") or not group.get("query_id")
                                    or group.get("conversation_id") != conversation):
                                return clarify("请打开旅行工具重新填写查询条件。", "candidate")
                            request = {"task_type": group["task_type"], "parameters": group["parameters"]}
                            dates = [request["parameters"][key] for key in ("date", "depart_date", "check_in")
                                     if key in request["parameters"]]
                            if any(day < travel_clock().date().isoformat() for day in dates):
                                return offer_form(suggest(group["task_type"], ""))
                            return await structured(request, refresh=True)
                        if self.model is None and group["task_type"] == "flight_search" and (guidance := flight_guidance(
                                question, selected, state, group, snapshot["turn_at"])):
                            text, additional_evidence = guidance
                            trace.update(selected_query_ref=selected["reference"], selected_query_candidate=identifier)
                            return reply(run_id, "completed", text, "answer", trace,
                                         evidence_ids=[*group["evidence_ids"], *additional_evidence])
                        candidate = candidate_snapshot(group, selected)
                        composer.state = {**state, "selected_query_result": candidate}
                        if group["task_type"] == "flight_search":
                            fields = {field["label"]: field["value"] for field in selected["fields"]}
                            directory = public_catalog()
                            if airport := directory.get(fields.get("到达机场", "").lower()):
                                candidate["arrival_airport"] = airport.label
                                arrival_cities = directory.resolve(airport.region or "", kind="city")
                                if len(arrival_cities) == 1:
                                    candidate["arrival_city"] = arrival_cities[0].label
                            composer.state["related_query_results"] = [
                                candidate_snapshot(rail, card)
                                for rail in comparable_rail_groups(state, group, fields, snapshot["turn_at"])
                                for card in rail["cards"]
                            ][:8]
                        if candidate_referenced:
                            runtime_trace.update(selected_query_ref=selected["reference"],
                                                 selected_query_candidate=identifier)

                if memory_session is not None:
                    composer.set_manual_context(manual_query_groups(state, conversation, snapshot["turn_at"]))
                    if receipts := await run_in_threadpool(
                            agent_storage.retained_task_receipts, self.repo, owner, conversation,
                            state.get("task_state"), state.get("trip_context_id", 1), state["version"],
                            datetime.fromisoformat(snapshot["turn_at"])):
                        composer.state = {**composer.state, "retained_task_receipts": receipts}
                else:
                    transport_queries = confirmed_transport_queries(state, conversation, snapshot["turn_at"])
                    if transport_queries:
                        composer.state = {**composer.state, "confirmed_transport_queries": transport_queries}

                if snapshot.get("trip_scope_unclear"):
                    return clarify(snapshot["trip_scope_unclear"] if isinstance(snapshot["trip_scope_unclear"], str) else "你指的是哪一趟？", "trip_scope")
                choice_action = snapshot.get("choice_action")
                review = (memory.candidate_opinion(question, state, previous_question, snapshot["turn_at"])
                          if (skill is None and (memory_session is None or self.model is None)
                              and not (selected or hint or choice_action)) else None)
                if review is not None:
                    trace["candidate_review"] = True
                    if review.options:
                        trace["review_options"] = list(review.options)
                        return clarify(review.text, "review_candidate")
                    if review.selected:
                        trace["candidate_source"] = {key: review.selected[key] for key in ("source_run_id", "observation_id", "id")}
                    return reply(run_id, "completed" if review.selected else "partial", review.text, "answer", trace)
                previous_choice = snapshot.get("previous_choice")
                current = state.get("waiting_choice") or {}
                index = snapshot["choice_index"] if "choice_index" in snapshot else selection_index(question, previous_choice)
                pending_field = (previous_question or {}).get("field")
                if index is not None and pending_field not in NUMERIC_INPUT_FIELDS and current.get("status") == "invalidated":
                    return clarify("查询条件已变更。请重新查询候选后再选。", "choice")
                if index is not None and previous_choice and previous_choice.get("status") == "waiting":
                    if current.get("status") == "expired":
                        return clarify("这组候选已过期。请重新查询后再选择。", "choice")
                    if not 1 <= index <= len(previous_choice["options"]):
                        return clarify(f"这组候选共有 {len(previous_choice['options'])} 项。请选择其中一个序号。", "choice")
                    if current.get("consumed_by") != run_id:
                        return clarify("这组候选当前不可选。请重新查询。", "choice")
                    selected = previous_choice["options"][index - 1]
                    if current.get("selected_id") != selected["id"]:
                        return clarify("这组候选当前不可选。请重新查询。", "choice")
                    if previous_choice["task"] == PLACE_NAME:
                        def confirm_place():
                            packet = reply(run_id, "completed", f"已选中 {selected['label']}。", "place_selection", trace)
                            packet["result"]["place"] = selected
                            return packet

                        if not choice_action or self.model is None:
                            return confirm_place()
                        source_id = previous_choice["run_id"]
                        context, previous = await run_in_threadpool(
                            agent_storage.place_choice_context, self.repo, owner, conversation, source_id,
                            state.get("task_state"), datetime.fromisoformat(snapshot["turn_at"]))
                        place_evidence = next((item["evidence_id"] for item in context["receipts"]
                                               if item["tool"] == PLACE_NAME and any(
                                                   entry["id"] == selected["id"]
                                                   for match in item["data"].get("matches", ())
                                                   for entry in (match, *match.get("access_points", ())))), None)
                        task_state, discarded = TaskState.for_place_choice(
                            conversation, run_id, state["version"], previous, selected, place_evidence,
                            {row["evidence_id"] for row in context["receipts"]},
                            trip_context_id=state.get("trip_context_id", 1), source_message_id=message_id)
                        if all(goal.status in {"satisfied", "cancelled"} for goal in task_state.goals.values()):
                            return confirm_place()
                        context["receipts"] = [row for row in context["receipts"] if row["evidence_id"] not in discarded]
                        place_request = context["request"]
                        goal_capabilities = {goal.goal_id: capability for capability, goal in task_state.goals.items()}
                        composer.state = {**composer.state, "confirmed_place_choice": {
                            **context, "source_run_id": source_id, "selected": selected,
                            "goals": [{"capability": goal.capability_ids[0], "task": goal.deliverable,
                                       "status": goal.status, "missing": goal.missing_slots,
                                       "depends_on": [goal_capabilities[key] for key in goal.depends_on]}
                                      for goal in task_state.goals.values()],
                        }}
                        routing.update(route_type="agent", place_choice_source=source_id)
                        query, party, _, _ = query_conditions(place_request or question, state, previous_question, travel_clock())
                        return await query_tools(question, query, party, prepare_form=prepare_form, place_request=place_request)
                    if previous_choice.get("goal_id"):
                        task_state = TaskState.for_choice(conversation, run_id, state["version"],
                                                          state.get("task_state"), previous_choice,
                                                          trip_context_id=state.get("trip_context_id", 1),
                                                          source_message_id=message_id)
                        if task_state is None:
                            return clarify("这组选点已不对应当前查询。请重新查询候选。", "choice")
                    catalog = await self.catalog({"amap-taxi"})
                    quote = QuoteCalls(self.registry, catalog, owner=owner, conversation=conversation,
                                       store=self.candidate_store, limits=self.limits, ledger_state=self.cost_ledger,
                                       quote_versions=state.get("quote_context_versions"))
                    params = {"context_id": previous_choice["context_id"], "choice_id": selected["id"]}
                    entry = {"name": "taxi_quote", "parameters": params}
                    trace["tools"].append(entry)
                    try:
                        observed = await quote.taxi_quote(params)
                    except MCPRegistryError as error:
                        entry.update(status="FAIL", error=error.code, provider_calls=quote.provider_calls)
                        if task_state is not None:
                            task_state.record_taxi_failure(error.code)
                        return reply(run_id, "partial", f"已选中{selected['label']}。这次没查到整车报价，暂时无法比较车型价格。",
                                     "answer", trace)
                    entry.update(status="PASS", observed=observed, provider_calls=quote.provider_calls)
                    evidence_id = accept_direct_observation(trace, entry, observed)
                    if observed["kind"] == "taxi_points":
                        packet = choice_prompt(run_id, trace, "taxi_quote", observed["options"],
                                               observed["expires_at"], observed["context_id"])
                        return task_state.link_choice(packet) if task_state is not None else packet
                    if not evidence_id:
                        return reply(run_id, "partial", "所选点位的报价已失效。请重新查询。", "answer", trace)
                    if task_state is not None:
                        task_state.choose_taxi(evidence_id)
                    text = partial_from_observations(trace["tools"], ending="")
                    packet = reply(run_id, "completed", text.strip(), "taxi_quote", trace, evidence_ids=[evidence_id])
                    packet["result"].update(observed, selected_id=selected["id"])
                    if not choice_action:
                        await composer.quote_draft(self.model, packet, snapshot.get("reasoning_effort"), budget, emit)
                    return packet
                if previous_choice and index is not None and pending_field not in NUMERIC_INPUT_FIELDS:
                    return clarify("当前没有等待选择的选项。请告诉我这个数字指什么，或重新查询候选。", "choice")

                if skill == "weather":
                    routing.update(route_type="natural_readonly")
                    from backend.agent.notice_verification import question_dates
                    trace = {"model": [], "tools": [], "manual_skill": skill}
                    dates = question_dates(question)
                    transport = TransportCalls(self.registry, [question])
                    places = {point.id: point.label for point in transport.directory.entities.values()
                              if point.kind == "poi" and any(name in question for name in (point.label, *point.aliases))}
                    if not places:
                        places = {point.id: point.label for point in transport.directory.entities.values()
                                  if point.kind == "city" and point.coordinates
                                  and any(name in question for name in (point.label, *point.aliases))}
                        if re.search(r"贵阳(?:市)?(?!北站|东站|站|机场|龙洞堡)", question):
                            places["guiyang"] = "贵阳"
                    if len(places) != 1 or len(dates) != 1:
                        return reply(run_id, "needs_input", "请填写一个城市或景点，以及一个查询日期。", "clarification", trace)
                    place = next(iter(places.values()))
                    catalog = await self.catalog({"open-meteo"})
                    tool = next((entry for entry in catalog if entry["original_name"] == "weather_forecast"), None)
                    if tool is None:
                        return reply(run_id, "partial", "天气工具暂时不可用，请稍后再试。", "answer", trace)
                    date = next(iter(dates))
                    attempt = {"name": "weather_forecast", "service": "open-meteo", "parameters": {"place": place, "date": date}}
                    trace["tools"].append(attempt)
                    try:
                        async with self.limits["open-meteo"]:
                            data = await transport.call(tool, attempt["parameters"])
                    except MCPRegistryError as exc:
                        attempt.update(status="FAIL", error=exc.code)
                        return reply(run_id, "partial", "本次未查到指定地点和日期的预报。请核对地点，或临近出发再试。", "answer", trace)
                    attempt.update(status="PASS", observed=data)
                    evidence_id = accept_direct_observation(trace, attempt, data)
                    if not evidence_id:
                        return reply(run_id, "partial", "查到的预报已失效，请重新查询。", "answer", trace)
                    low, high = data["temperature_c"]
                    text = f"{place} {date} 预报约 {low}–{high}℃，降雨概率 {data['rain_probability_pct']}%。来源 Open-Meteo，覆盖{data['coverage']}。"
                    return reply(run_id, "completed", text, "answer", trace, ["具体降雨时段待核实。"], [evidence_id])
                formats = [fmt for fmt in ("html", "pdf") if re.search(rf"\b{fmt}\b", question, re.I | re.ASCII)]
                if self.exports is not None and token and skill == "export":
                    routing.update(route_type="confirmed_action")
                    from travel_state_app import NotFound
                    trace = {"model": [], "tools": []}
                    if skill:
                        trace["manual_skill"] = skill
                    formats = formats or ["pdf"]
                    ref = snapshot["state"].get("trip_ref") or {}
                    match = re.search(r"(?<![0-9a-z])[0-9a-f]{32}(?![0-9a-z])", question, re.I)
                    trip_id = match[0] if match else ref.get("trip_id")
                    if not trip_id:
                        return reply(run_id, "needs_input", "请先打开要导出的已保存行程。", "clarification", trace)
                    try:
                        trip = await run_in_threadpool(self.application.read_trip, token, trip_id)
                        revision = ref["revision"] if ref.get("trip_id") == trip_id else trip.revision
                        cards = [await run_in_threadpool(self.exports.create, token, trip_id, revision, fmt)
                                 for fmt in formats]
                    except NotFound:
                        return reply(run_id, "needs_input", "找不到可导出的行程，请打开自己已保存的行程。", "clarification", trace)
                    trace["tools"].append({"name": "export_saved_trip", "status": "PASS", "revision": revision})
                    result = reply(run_id, "completed", f"已处理第 {revision} 版行程的导出。待核实事项见路书。", "trip_exports", trace)
                    result["result"]["exports"] = cards
                    return result
                record_only = skill is None and memory.records_only(question)
                if skill is None and (state.get("trip_ref") or state.get("revision_flow")) and not record_only and self.application is not None and token and not text_only_intent(question):
                    revision_text = replacement_question(question, state, previous_question)
                    action = revision_intent(revision_text, state.get("trip_ref"))
                    # A plain conversation uses model-authored previews. The existing
                    # explicit save/cancel/receipt operation still has its own proof gate.
                    if action and (memory_session is None or action in {"confirm", "discard", "receipt", "stale", "recheck", "alternative"}):
                        routing.update(route_type="confirmed_action" if action == "confirm" else "revision_preview",
                                       confirmation_required=action != "confirm")
                        return await run_revision(self, owner, run_id, revision_text, snapshot, token, action)
                planner = TripPlanner(self, self.application) if self.application is not None and token else None
                form = memory.planner_form(state)

                async def create_draft(trace, proposal):
                    nonlocal query
                    routing.update(route_type="planning")
                    query = {"kind": "plan"}
                    if skill:
                        trace["manual_skill"] = skill
                    try:
                        current_form = memory.planner_form(state)
                        if (state.get("trip_ref") or {}).get("locked_items"):
                            raise PlanInput("trip_ref", "已保存的行程含锁定安排。请用现有行程修改预览保留锁定项，"
                                            "或明确开启一趟新旅行。", code="locked_trip_requires_edit")
                        sources = {}
                        for field, entry in state["slots"].items():
                            plan_field = "budget_fen" if field == "budget_yuan" else field
                            if entry.get("source") == "form_patch" and entry.get("confirmed_input"):
                                sources[plan_field] = "confirmed_form"
                            elif entry.get("quote"):
                                if field == "start_date" and entry["value"] not in plan_start_dates(
                                        entry["quote"], datetime.fromisoformat(entry["recorded_at"])):
                                    continue
                                sources[plan_field] = ("current_message" if entry.get("message_id") == message_id
                                                       else "user_quote")
                        return_slot = state["slots"].get("return_constraint")
                        retracted_conditions = ({"origin", "return_constraint"} & memory_session.changed_fields
                                                - state["slots"].keys()) if memory_session is not None else ()
                        draft = await planner.draft(token, owner, question, prior, current_form, trace,
                                                    snapshot.get("reasoning_effort"), proposal=proposal,
                                                    form_sources=sources,
                                                    return_recorded_at=(return_slot or {}).get("recorded_at"),
                                                    retracted_conditions=retracted_conditions)
                    except PlanInput as error:
                        if error.field == "planner":
                            return reply(run_id, "partial", str(error), "answer", trace)
                        result = reply(run_id, "needs_input", str(error), "clarification", trace)
                        result["result"]["field"] = error.field
                        result["_planning_feedback"] = {"field": error.field, "code": error.code or "missing_plan_input",
                                                        **error.details}
                        return result
                    return plan_reply(run_id, draft, trace)

                if self.model is None:
                    # Offline workbench can still display a form; only its explicit submission is authorized.
                    requests, _ = task_requests(question)
                    if requests:
                        forms = [prepare_form(kind, clause) for kind, clause in requests]
                        return offer_form(forms[0])
                # Explicit tasks and accepted choices have their own confirmation protocol.
                # For a free-text turn only the model decides whether to use a tool.
                routing.update(route_type="agent")
                query, party, _, _ = query_conditions(question, state, previous_question, travel_clock())
                task_state = TaskState(conversation, run_id, state["version"], ())
                draft_action = None
                if planner is not None:
                    _, directory, spec = planner.proposal_context(question, prior, form, model_driven=True)
                    if skill == "itinerary":
                        runtime_trace["manual_skill"] = skill
                        spec["description"] += "游客从行程草案入口进入，请按本轮需求交付文字草案或行程卡。"

                    async def execute_proposal(arguments, trace):
                        nonlocal generated_itinerary
                        plan_trace = {"model": [], "tools": []}
                        eligible, _, _ = planner.proposal_context(
                            question, prior, memory.planner_form(state), model_driven=True)
                        packet = await create_draft(plan_trace, (arguments, eligible))
                        if packet["result"]["kind"] == "itinerary":
                            generated_itinerary = packet["result"]
                        trace["tools"].extend(plan_trace["tools"])
                        packet["trace"] = trace
                        return packet

                    async def discard_proposal():
                        nonlocal generated_itinerary
                        draft_id = generated_itinerary["draft_id"]
                        await run_in_threadpool(self.application.discard_draft, token, draft_id)
                        generated_itinerary = None

                    draft_action = (spec, directory, execute_proposal, discard_proposal)
                edit_action = None
                if skill is None and planner is not None and (ref := state.get("trip_ref")):
                    from backend.agent import revision_tool
                    from travel_state_app import NotFound
                    patch = self.application.get_patch_service()
                    try:
                        version = await run_in_threadpool(patch.recent_version, token, ref["trip_id"])
                    except NotFound:
                        version = None
                    if version is not None:
                        directory = revision_tool.context(version, planner, question)

                        async def execute_edit(arguments):
                            if state.get("trip_ref") != ref:
                                return reply(run_id, "needs_input", "行程范围已变更，请重新选择要编辑的已保存行程。",
                                             "clarification", {"tools": [], "model": []})
                            routing.update(route_type="revision_preview", confirmation_required=True)
                            return await run_revision(self, owner, run_id, question, snapshot, token,
                                                      "edit", edit_decision=arguments)

                        edit_action = (directory, execute_edit)
                return await query_tools(question, query, party, prepare_form=prepare_form,
                                         draft_action=draft_action, edit_action=edit_action)

        async def query_tools(question, query, party, *, prepare_form, draft_action=None, edit_action=None, place_request=""):
            task_state.bind_scope(snapshot["state"].get("trip_context_id", 1), snapshot.get("message_id"))
            from backend.agent.runtime import run_agent
            from backend.agent.url_policy import web_read_declined
            evidence_mode = self.settings.evidence_mode if self.settings else "live"
            web_declined = web_read_declined(place_request or original_question)
            notice_evidence_mode = "offline" if web_declined else evidence_mode
            prefer_official = not (self.settings and self.settings.get("TRAVEL_EVIDENCE_MODE"))
            official = self.official_corpus
            corpus_status = self.corpus_status
            services = set(self.limits)
            if notice_evidence_mode == "offline":
                services.difference_update({"travel-search", "parallel-search"})
            catalog = await self.catalog(services)
            dining = bool(self.settings and self.settings.enabled("dining") and self.settings.get("AMAP_KEY"))
            catalog.extend(build_quote_tools(catalog, food=dining))
            limits = self.limits
            registry, repo = self.registry, self.repo
            tool_question = f"{place_request}\n{question}" if place_request else question
            user_messages = [row["content"] for row in prior if row["role"] == "user"] + [tool_question]

            def bind_transport():
                return TransportCalls(registry, user_messages, catalog, route=query["route"],
                                      party=party, dates=query["dates"] or None,
                                      weather_reference=weather_reference(snapshot["state"], prior),
                                      weather_city=(composer.state.get("selected_query_result") or {}).get("arrival_city"))

            transport = bind_transport()
            knowledge = self.knowledge
            public_evidence = self.public_evidence
            if knowledge is not None:
                catalog.extend((KB_TOOL, PLACE_TOOL))
            if token and self.application is not None:
                catalog.append(saved_trip.TOOL)
            application = self.application
            map_key = self.settings.get("AMAP_KEY") if self.settings else None
            if map_key and evidence_mode != "offline":
                catalog.append(map_places.TOOL)
            catalog.append(NOTICE_TOOL)
            quote = QuoteCalls(registry, catalog, owner=owner, conversation=conversation,
                               store=self.candidate_store, limits=limits,
                               food=dining, settings=self.settings,
                               ledger_state=self.cost_ledger,
                               quote_versions=snapshot["state"].get("quote_context_versions"))
            quote.bind_question(tool_question, route=query["route"], party=party, hotel_fields=query["hotel_fields"])
            # A quote can only be triggered by consuming the displayed choice through the message endpoint.
            catalog = [entry for entry in catalog if entry["original_name"] != "taxi_quote"]
            catalog = [entry for entry in catalog if valid_tool(entry)
                       and entry["service_id"] not in FORM_PROVIDERS and entry["original_name"] not in FORM_TOOLS]
            if task_state.composite:
                task_state.reconcile(CapabilityDirectory(catalog).goal_entries)
            tools = {entry["alias"]: entry for entry in catalog}

            def on_memory_change(receipt):
                nonlocal transport, prior, generated_itinerary, handoff_rule
                changed = set(receipt.get("applied_fields", ())) | memory_session.changed_fields
                scope_changed = receipt.get("scope_changed") and not receipt.get("duplicate")
                if not changed and not scope_changed:
                    return set()
                effective_state = memory_session.state
                if scope_changed:
                    invalidated = composer.historical_evidence()
                    if history_store is not None:
                        history_store.stage_scope(effective_state)
                        prior, _ = history_store.page(limit=12)
                    else:
                        prior = []
                    user_messages[:] = [row["content"] for row in prior if row["role"] == "user"] + [question]
                    composer.reset_scope(effective_state, prior)
                    composer.set_manual_context(manual_query_groups(effective_state, conversation, snapshot["turn_at"]))
                    invalidated.difference_update(composer.historical_evidence())
                    task_state.bind_scope(effective_state.get("trip_context_id", 1), snapshot.get("message_id"))
                    offered_forms.clear()
                    generated_itinerary, handoff_rule = None, None
                    effective, new_party, _, _ = query_conditions(question, effective_state, None, travel_clock())
                else:
                    effective, new_party = memory_query_conditions(query, effective_state, changed)
                    invalidated = set()
                query.clear()
                query.update(effective)
                party.clear()
                party.update(new_party)
                slots = memory.slot_values(effective_state)
                if not scope_changed:
                    previous_evidence = composer.historical_evidence()
                    invalidated.update(composer.refresh_memory(
                        effective_state, lambda row: memory_invalidates(row, changed, slots)))
                    composer.set_manual_context([
                        group for group in manual_query_groups(effective_state, conversation, snapshot["turn_at"])
                        if not memory_invalidates(group, changed, slots)])
                    invalidated.update(previous_evidence - composer.historical_evidence())
                for row in runtime_trace.get("tools", ()):
                    if row.get("observation_evidence_id") and (scope_changed or memory_invalidates(row, changed, slots)):
                        invalidated.add(row["observation_evidence_id"])
                for capability, goal in task_state.goals.items():
                    if not changed & _MEMORY_DEPENDENCIES.get(CAPABILITIES[capability][1], set()):
                        continue
                    for key, value in (("party", new_party), ("route", effective["route"]), ("dates", effective["dates"])):
                        if key in goal.known_slots:
                            goal.known_slots[key] = value
                    if invalidated.intersection(goal.evidence_ids):
                        goal.evidence_ids = [ref for ref in goal.evidence_ids if ref not in invalidated]
                        goal.status, goal.blocked_reason = "pending", None
                        task_state.previously_satisfied.discard(capability)
                quote.quote_versions = effective_state.get("quote_context_versions", {})
                quote.bind_question(tool_question, route=effective["route"], party=new_party,
                                    hotel_fields=effective["hotel_fields"])
                transport = bind_transport()
                return invalidated

            async def check_running():
                if not await run_in_threadpool(agent_storage.is_running, repo, owner, run_id):
                    raise asyncio.CancelledError()

            class LimitedCalls:
                def check_weather_input(self, arguments):
                    transport.weather_input(arguments)

                async def call(self, alias, arguments):
                    if alias not in tools:
                        raise MCPRegistryError("authorization")
                    tool = tools[alias]
                    if tool == saved_trip.TOOL:
                        await check_running()
                        return await run_in_threadpool(saved_trip.read_saved_trip, application, token, arguments)
                    if alias == map_places.NAME:
                        await check_running()
                        return await map_places.search_places(map_key, arguments["query"])
                    if alias == NOTICE_NAME:
                        if not await run_in_threadpool(agent_storage.is_running, repo, owner, run_id):
                            raise asyncio.CancelledError()
                        verifier = NoticeVerifier(catalog, self.call, cache=public_evidence, owner=(owner, conversation),
                                                  official=official,
                                                  evidence_mode=notice_evidence_mode, corpus_status=corpus_status,
                                                  prefer_official=prefer_official)
                        return await verifier.verify(arguments, tool_question)
                    if tool["service_id"] == KB_SERVICE:
                        if not await run_in_threadpool(agent_storage.is_running, repo, owner, run_id):
                            raise asyncio.CancelledError()
                        if alias == PLACE_NAME:
                            return await run_in_threadpool(knowledge.resolve_place, arguments)
                        return await run_in_threadpool(knowledge.search, arguments, tool_question)
                    if tool["service_id"] == QUOTE_SERVICE:
                        if not await run_in_threadpool(agent_storage.is_running, repo, owner, run_id):
                            raise asyncio.CancelledError()
                        return await quote.call(tool, arguments)
                    async with limits[tool["service_id"]]:
                        if not await run_in_threadpool(agent_storage.is_running, repo, owner, run_id):
                            raise asyncio.CancelledError()
                        if "provider_schema" in tool:
                            return await transport.call(tool, arguments, model_route=True)
                        if tool["original_name"] == "search_flights":
                            arguments = transport.flight_arguments(arguments)
                        return await registry.call(alias, arguments)

            preferences = {} if snapshot.get("historical_replay") else (
                await run_in_threadpool(agent_storage.preferences, repo, owner))["preferences"]
            model = self.model
            if (effort := snapshot.get("reasoning_effort")) is not None:
                effective_tokens = getattr(model, "effective_max_tokens", None)
                completion_budget = getattr(model, "completion_budget", None)
                model = SimpleNamespace(turn=partial(model.turn, reasoning_effort=effort),
                                        provider=getattr(model, "provider", None), model_id=getattr(model, "model_id", None),
                                        _reasoning_effort=effort)
                if effective_tokens is not None:
                    model.effective_max_tokens = partial(effective_tokens, reasoning_effort=effort)
                if completion_budget is not None:
                    model.completion_budget = partial(completion_budget, reasoning_effort=effort)
            kb_version = tuple(getattr(knowledge, field, None) for field in ("version", "index_version"))
            session_read_versions = {"weather_forecast": "open-meteo", "route": "osm"}
            if all(isinstance(version, str) and version for version in kb_version):
                session_read_versions[KB_TOOL["original_name"]] = (
                    *kb_version, getattr(getattr(knowledge, "vectors", None), "version", None),
                )

            def session_weather_scope(arguments):
                point, target, label, coverage = transport.weather_input(arguments)
                return (point.id, point.coordinates, target.isoformat(), label, coverage,
                        arguments.get("hourly", False))

            result = await run_agent(tool_question, model, LimitedCalls(), catalog,
                                   run_id=run_id, prior_messages=prior, emit=emit,
                                   memory_state=snapshot["state"], preferences=preferences,
                                   route_origin=transport.route_origin.label if transport.route_origin else None,
                                   local_notice=False, free_chat=True, prepare_form=prepare_form, draft_action=draft_action,
                                   edit_action=edit_action, explicit_draft=snapshot.get("skill") == "itinerary",
                                   parsed_route=query["route"], evidence_mode=evidence_mode,
                                   task_state=task_state, trace=runtime_trace, conversation_id=conversation,
                                   permission_scope=(owner, conversation, run_id), budget=budget,
                                   current_user_text=place_request or original_question, composer=composer,
                                   check_running=check_running, memory_session=memory_session,
                                   on_memory_change=on_memory_change if memory_session is not None else None,
                                   observation_sanitizer=lambda value: public_run_data(value, secrets),
                                   session_reads=None if snapshot.get("force_refresh") or snapshot.get("historical_replay")
                                                      else self.session_reads,
                                   session_read_versions=session_read_versions,
                                   session_weather_scope=session_weather_scope, answer_stream=answer_stream,
                                   no_progress_limit=(self.settings.no_progress_limit if self.settings
                                                      else DEFAULT_NO_PROGRESS_LIMIT))
            if result["result"]["kind"] in {"itinerary", "candidate_choices"}:
                return result
            return task_state.link_choice(displayed_choices(run_id, result, infer_place_choice=False))

        try:
            async with asyncio.timeout(None) as timeout:
                with budget.enforce_deadline(timeout, earlier=deadline):
                    result = await execute()
            state = result.get("state", result.get("status", "failed"))
            if query and query.get("kind"):
                result["_travel_query"] = query
            if task_state is not None and task_state.goals:
                result["_task_state"] = task_state.snapshot()
            if state not in {"completed", "needs_input", "partial", "failed"}:
                raise ValueError("invalid agent terminal state")
            result = composer.compose(result, task_state)
        except asyncio.CancelledError:
            if answer_stream is not None:
                await answer_stream.reset("aborted")
            raise
        except Exception as exc:
            if answer_stream is not None:
                await answer_stream.reset("aborted")
            state, reason = "failed", "deadline" if isinstance(exc, TimeoutError) else "runtime_failure"
            result = {"schema_version": "2.0", "run_id": run_id, "state": state, "assistant_text": "本轮查询未完成。",
                      "trace": runtime_trace or {"model": model_turns, "tools": completed_tools},
                      "result": {"kind": "failure", "code": reason}, "uncertainties": [], "evidence_ids": []}
            if isinstance(exc, TimeoutError):
                from backend.agent.runtime import stopped_result, web_verification_reply
                trace = runtime_trace or {"model": model_turns, "tools": completed_tools}
                result = stopped_result(run_id, trace, task_state, "deadline_exceeded")
                state = result["state"]
                web_result = web_verification_reply(question, run_id, state, trace, [reason])
                if web_result is not None:
                    state = web_result["state"]
                    result.update(web_result)
                result["result"]["code"] = reason
                if task_state is not None and task_state.goals:
                    result["_task_state"] = task_state.snapshot()
            result = composer.compose(result, task_state)
        finally:
            finished = time.monotonic()
            timings.setdefault("queue_ms", round((finished - queued_at) * 1000))
            timings["execution_ms"] = round((finished - execution_started) * 1000) if execution_started is not None else 0
            budget.cancel()
            ACTIVE_BUDGET.reset(budget_token)
            MCP_SCOPE.reset(scope_token)
            PROVIDER_TRACE.reset(provider_token)
            DISCOVERY_TRACE.reset(trace_token)
            NATURAL_CHAT.reset(natural_token)
        # A later model or protocol error has its own status. Keep the actual
        # draft available in chat even when that final narration did not finish.
        if generated_itinerary is not None and result["result"]["kind"] != "itinerary":
            result["result"]["itinerary_draft"] = generated_itinerary
        if search := map_places.chat_map_search(result.get("trace", {}).get("tools", ())):
            result["result"]["map_search"] = search
        if offered_forms:
            result["_offered_forms"] = {"suggestions": offered_forms, "rule": handoff_rule}
        if snapshot.get("suggestion_id"):
            result["result"]["suggestion_id"] = snapshot["suggestion_id"]
        if offered_forms:
            first, *others = offered_forms
            if state == "failed":
                state = result["state"] = "partial"
                result["assistant_text"] = "\n".join(dict.fromkeys(form["reason"] for form in offered_forms))
                result["assistant_text"] += "\n本轮其余内容未完成。"
                result["result"]["kind"] = "answer"
                result["trace"]["reply_composer"]["source"] = "workflow"
            elif result["trace"]["reply_composer"]["source"] not in {"agent", "agent_repaired"}:
                reasons = dict.fromkeys(form["reason"] for form in offered_forms)
                result["assistant_text"] = "\n".join(filter(None, (result["assistant_text"], *reasons)))
            if result["result"]["kind"] == "answer" and all(
                    row.get("name") in {"offer_travel_form", "read_skill"} for row in result["trace"].get("tools", [])):
                result["result"].update(first)
            elif result["result"]["kind"] != "task_suggestion":
                result["result"]["task_suggestion"] = first
            if others:
                result["result"]["task_suggestions"] = others
        result_trace = result.setdefault("trace", {})
        delivery = result_trace.setdefault("answer_delivery", {"repair_count": 0})
        source = result_trace.get("reply_composer", {}).get("source", "workflow")
        delivered = result["assistant_text"] = public_run_data(result["assistant_text"], display_secrets)
        for field in ("accepted_final_text", "model_final_text"):
            if field in delivery:
                delivery[field] = public_run_data(delivery[field], display_secrets)
        delivery.update(delivered_text=delivered, source=source)
        if "rewrite_reason" not in delivery:
            if source == "verified_fallback":
                delivery["rewrite_reason"] = (result_trace.get("answer_guard") or result_trace.get("stop_reason")
                                              or "workflow_retained_verified_result")
            elif delivered == delivery.get("model_final_text"):
                delivery["rewrite_reason"] = "unchanged"
            elif source in {"agent", "agent_repaired"}:
                delivery["rewrite_reason"] = ("source_or_format" if delivered.startswith(
                    delivery.get("accepted_final_text") or delivery.get("model_final_text") or delivered)
                    else "scoped_output_format")
            else:
                delivery["rewrite_reason"] = "structured_workflow"
        self.record_business_calls(provider_log, result.get("trace", {}).get("tools", ()))
        result.setdefault("trace", {}).update(routing=routing, discovery=discoveries, timings=timings, provider_attempts=provider_log,
                                             dispatch_budget=budget.summary())
        finish_trace(result, task_state)
        from backend.agent.url_policy import MAX_SOURCES, UrlSources
        prior_web_sources = snapshot["state"].get("url_provenance", ())
        new_web_sources = result["trace"].get("url_provenance", ())
        if prior_web_sources or new_web_sources:
            unchanged = [row for row in (*prior_web_sources, *new_web_sources)
                         if row == public_run_data(row, secrets)]
            sources = UrlSources("", run_id, conversation, unchanged)
            result["_url_provenance"] = sources.saved_records()[-MAX_SOURCES:]
        if archive := result["trace"].pop("_observation_archive", None):
            result["_observation_archive"] = archive
            from backend.agent.observations import visitor_sources
            references = visitor_sources(
                archive, result.get("evidence_ids", ()), delivered,
                include_knowledge=not delivery.get("accepted_final_text"))
            sources = result.get("sources", [])
            seen = {(item.get("scope"), item.get("url")) for item in sources if item.get("url")}
            sources.extend(item for item in references if (item.get("scope"), item.get("url")) not in seen)
            if sources:
                result["sources"] = sources[:12]
        activity = {}
        for row in completed_tools:
            call_id, name = row.get("id"), row.get("name") or row.get("tool")
            if call_id and name:
                activity[call_id] = {"call_id": call_id, "name": name, "status": row.get("status", "returned"),
                                     **({"elapsed_ms": row["elapsed_ms"]} if "elapsed_ms" in row else {}),
                                     **({"cache_reused": True} if row.get("cache_reuse") else {})}
        if activity:
            result["tool_activity"] = list(activity.values())[:32]
        if answer_stream is not None:
            if state == "failed" or not delivered.startswith(answer_stream.published):
                await answer_stream.reset("invalid")
            else:
                await answer_stream.flush()
            result_trace["answer_stream"] = answer_stream.summary()
        from backend.skills.runtime import record_delivery
        record_delivery(result, task_state.goals if task_state else {})
        for discovered in discoveries:
            await emit("catalog.discovered", discovered)
        elapsed_ms = round((time.monotonic() - queued_at) * 1000)
        stored = public_run_data(result, secrets, prose_secrets=display_secrets)
        if (memory_session is not None and memory_session.payloads and state in {"completed", "partial", "needs_input"}
                and not result_trace.get("memory_patch_rejected")):
            private_patches = list(memory_session.payloads)
            preserve_reply = (result_trace.get("answer_delivery", {}).get("memory_write_required") is False
                              and stored["result"].get("kind") == "answer")
            if private_patches == public_run_data(private_patches, display_secrets):
                stored["_memory_patches"] = private_patches
                stored["_memory_requires_commit"] = not preserve_reply
            else:
                agent_storage._memory_commit_rejected(stored, "memory_source_unavailable", preserve_reply=preserve_reply)
                state = stored["state"]
                if answer_stream is not None and not preserve_reply:
                    await answer_stream.reset("invalid")
                for field in ("_travel_query", "_task_state", "_waiting_choice", "_offered_forms",
                              "_form_gate", "_url_provenance", "_revision_flow"):
                    stored.pop(field, None)
        await run_in_threadpool(agent_storage.finish, self.repo, owner, run_id, state, stored, elapsed_ms=elapsed_ms)
        self.notify_events(run_id)

    async def cancel(self, owner, run_id):
        state = await run_in_threadpool(agent_storage.finish, self.repo, owner, run_id, "cancelled")
        self.notify_events(run_id)
        if state == "cancelled":
            if budget := self.run_budgets.get(run_id):
                budget.cancel()
            if task := self.tasks.get(run_id):
                task.cancel()
        return state
