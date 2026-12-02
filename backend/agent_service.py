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
from backend.agent import task_handoff
from backend.agent.form_queries import current as query_current
from backend.agent.chat_choices import choice_prompt
from backend.agent.chat_conditions import (PRICE_CHALLENGE, WEATHER, goal_conditions, hotel_intent, query_conditions,
                                          knowledge_requested, public_search_requested, task_requests,
                                          suggestion_inputs, weather_reference)
from backend.agent.context import text_only_intent
from backend.agent.reply_composer import ReplyComposer
from backend.agent.dates import clock as travel_clock, use_time
from backend.agent.task_state import TaskState
from backend.agent.run_completion import DEFAULT_NO_PROGRESS_LIMIT, finish_trace
from backend.tools.capabilities import CapabilityDirectory, valid_tool
from backend.agent.journey import location, route_point, selection_index
from travel_catalog import public_catalog
from travel_candidate_context import ToolContextStore
from travel_evidence import EvidenceCache
from travel_state import BEIJING
from backend.agent.knowledge import KnowledgeBase, PLACE_NAME, PLACE_TOOL, SERVICE as KB_SERVICE, TOOL as KB_TOOL
from backend.agent.notice_verification import (
    NAME as NOTICE_NAME, TOOL as NOTICE_TOOL, NoticeVerifier, discovery_services, local_notice_intent, notice_intent,
)
from backend.agent.official_corpus import OfficialCorpus
from backend.agent.quotes import CANDIDATE_PROVIDERS, QUOTE_ENDPOINTS, QUOTE_SERVICE, QuoteCalls, build_quote_tools, quote_intent, quote_services
from backend.agent.transport import PROVIDERS, RAIL_SERVICE, RAIL_STATION_CODES, RAIL_TICKETS, TransportCalls, adapt_catalog, flight_only_intent, public_transport_intent, rail_intent, rail_only_intent, transport_comparison_intent
from backend.providers.modelarts_runtime import MODELARTS_REASONING_TOKEN_RESERVE, ModelArtsRuntime
from backend.providers.radeon_runtime import RadeonRuntime
from backend.tools.model_probe import _ALLOWED
from backend.tools.registry import MCPRegistry, MCPRegistryError, MCP_SCOPE, PROVIDER_TRACE
from backend.config import RuntimeSettings
from backend.dispatch_budget import ACTIVE_BUDGET, DispatchBudget


_SECRET_FIELD = re.compile(r"^(?:authorization|cookie|set-cookie|api[_-]?key|access[_-]?token|"
                           r"password|secret|businessdata|reasoning_content)$", re.I)
_QUERY_SECRET = re.compile(r"(?i)([?&](?:key|token|api[_-]?key|sig|signature|auth)\s*=)[^&\s\"'#]+")
_BEARER = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9_./+\-=]+")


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


def planning_requested(question, state, pending, skill):
    from backend.agent.planning import plan_intent

    if skill is not None:
        return skill == "itinerary"
    if memory.records_only(question):
        return False
    previous_kind = (state.get("travel_query") or {}).get("kind")
    plan_fields = memory.EDITABLE - {"origin"}
    if previous_kind != "plan":
        plan_fields -= {"adults", "children", "child_ages", "travelers_total"}
    edits_plan = state.get("has_plan_context") and re.search(r"^(?:改|调整|延到|推迟)", question) and bool(
        memory.values_from(question, travel_clock()).keys() & plan_fields)
    intent = text_only_intent(question)
    if intent == "advice" or (not pending and intent):
        return False
    return plan_intent(question, pending) or edits_plan


def budget_for_turn(question, snapshot, *, queued_at, deadline=None):
    from backend.agent.revisions import replacement_question, revision_intent

    state = snapshot["state"]
    pending = snapshot.get("previous_question")
    skill = snapshot.get("skill")
    planning = planning_requested(question, state, pending, skill)
    revision_text = replacement_question(question, state, pending)
    if planning or (skill is None and not text_only_intent(question) and revision_intent(revision_text, state.get("trip_ref"))):
        profile, seconds, model, actions, external = "planner", (240 if quote_intent(question) else 180), None, None, 64
    else:
        query, party, effective, _ = query_conditions(question, state, pending, travel_clock())
        goals = len(list(goal_conditions(effective, query, party)))
        if public_transport_intent(effective) or transport_comparison_intent(effective) or goals > 3:
            profile, seconds, model, actions, external = "dependent", 240, 16, 12, 24
        elif goals > 1:
            profile, seconds, model, actions, external = "composite", 180, 12, 8, 16
        else:
            profile, seconds, model, actions, external = "simple", 120, 6, 4, 6
        # Existing quote chains can make several 20-second supplier requests and retry them.
        if quote_intent(effective):
            seconds = max(seconds, 240)
    max_serialized = 1600 + MODELARTS_REASONING_TOKEN_RESERVE
    limit = queued_at + seconds
    return DispatchBudget(deadline=limit if deadline is None else min(limit, deadline),
                          max_external_requests=external, max_model_requests=model,
                          max_logical_tool_calls=actions, max_output_tokens=model * max_serialized if model else None,
                          final_output_tokens=max_serialized if model else 0, profile=profile)


def public_run_data(value, secrets):
    if isinstance(value, dict):
        return {public_run_data(key, secrets): public_run_data(item, secrets) for key, item in value.items()
                if not _SECRET_FIELD.fullmatch(key) }
    if isinstance(value, (tuple, list)):
        return [public_run_data(item, secrets) for item in value]
    if isinstance(value, str):
        text = _QUERY_SECRET.sub(r"\1[redacted]", _BEARER.sub("Bearer [redacted]", value))
        for secret in secrets:
            text = text.replace(secret, "[redacted]")
        return text
    return value


DISCOVERY_TRACE = ContextVar("travel_discovery_trace", default=None)
# Shared by all nested discovery in one conversational run, including planners.
NATURAL_CHAT = ContextVar("travel_natural_chat", default=False)
FORM_PROVIDERS = frozenset({RAIL_SERVICE, "flights", "rollinggo"})
FORM_TOOLS = frozenset({RAIL_TICKETS, RAIL_STATION_CODES, "searchTrainTickets", "search_flights",
                        "resolve_airports", "searchHotels", "getHotelDetail", "hotel_search"})

MANUAL_SKILLS = ("weather", "itinerary", "export")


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
        self.model = None
        self.registry = None
        self.knowledge = None
        self.official_corpus = None
        self.corpus_status = "not_configured"
        self.public_evidence = EvidenceCache()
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
        elif deadline is not None:
            budget.deadline = min(budget.deadline, deadline)
        budget_token = ACTIVE_BUDGET.set(budget)
        timings = {}
        execution_started = None
        discoveries = []
        provider_log = []
        completed_tools = []
        model_turns = []
        runtime_trace = {}
        routing = {"route_type": "chat"}
        related_suggestion = None
        additional_suggestions = []
        offered_forms = []
        handoff_rule = task_handoff.arrival_dependency(question)
        natural_token = NATURAL_CHAT.set(True)
        scope_token = MCP_SCOPE.set((owner, conversation))
        provider_token = PROVIDER_TRACE.set(provider_log)
        trace_token = DISCOVERY_TRACE.set(discoveries)
        prior = snapshot["history"]
        composer = ReplyComposer(question, prior, snapshot["state"])
        credentials = self.settings.credential_values() if self.settings else ()
        credentials = (*credentials, *getattr(self, "child_credentials", {}).values())
        secrets = sorted({form for value in credentials if len(value) >= 8
                          for form in (value, quote(value, safe=""))}, key=len, reverse=True)


        async def emit(kind, payload):
            payload = public_run_data(payload, secrets)
            payload = {"run_id": run_id, "observed_at": datetime.now(BEIJING).isoformat(), **payload}
            if kind in {"tool.started", "tool.finished"} and payload.get("tool"):
                key = "call_id" if kind == "tool.started" else "id"
                payload.setdefault(key, f"{run_id}-{payload['tool']}")
            if kind == "tool.finished":
                completed_tools.append(payload)
            elif kind == "model.started":
                model_turns.append(payload)
            if kind not in {"run.started", "run.completed", "run.partial", "run.failed",
                            "run.needs_input", "run.cancelled", "run.interrupted"}:
                await run_in_threadpool(agent_storage.event, self.repo, owner, run_id, kind, payload)

        query = task_state = None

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
            nonlocal query, task_state, execution_started, question, related_suggestion
            from backend.agent.runtime import partial_from_observations
            from backend.agent.planning import PlanInput, TripPlanner, plan_reply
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

                from backend.agent.form_queries import CANDIDATE_REFERENCE, ROUTE_REFERENCE, active_groups, flight_guidance, resolve_action, selected_result
                if skill is None and (state.get("structured_results") or snapshot.get("result_action") or CANDIDATE_REFERENCE.match(question)):
                    action = snapshot.get("result_action") or {}
                    if action:
                        group, selected = resolve_action(state, action, conversation, snapshot["turn_at"])
                        if not selected:
                            return clarify("候选已失效，请重新查询。", "candidate")
                    else:
                        selected, hint = selected_result(state, question, snapshot["turn_at"], conversation=conversation)
                        if hint:
                            return clarify(hint, "candidate")
                        group = next((g for g in active_groups(state) if selected in g["cards"]), None)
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
                        if action.get("action") == "requery" or re.fullmatch(
                                r"(?:请|帮我)?(?:重新查(?:询)?|再查一次|刷新)(?:一下)?[。！!？?]*", question):
                            if (not group.get("parameters") or not group.get("query_id")
                                    or group.get("conversation_id") != conversation):
                                return clarify("请打开旅行工具重新填写查询条件。", "candidate")
                            request = {"task_type": group["task_type"], "parameters": group["parameters"]}
                            dates = [request["parameters"][key] for key in ("date", "depart_date", "check_in")
                                     if key in request["parameters"]]
                            if any(day < travel_clock().date().isoformat() for day in dates):
                                return offer_form(suggest(group["task_type"], ""))
                            return await structured(request, refresh=True)
                        if group["task_type"] == "flight_search" and (guidance := flight_guidance(
                                question, selected, state, group, snapshot["turn_at"])):
                            text, additional_evidence = guidance
                            trace.update(selected_query_ref=selected["reference"], selected_query_candidate=identifier)
                            return reply(run_id, "completed", text, "answer", trace,
                                         evidence_ids=[*group["evidence_ids"], *additional_evidence])
                        route_data = selected.get("map_route")
                        if route_data and ROUTE_REFERENCE.fullmatch(question) and "打车" in question and re.search(r"报价|多少钱|费用", question):
                            taxi_text = "查询从" + route_data["origin"]["label"] + "到" + route_data["destination"]["label"] + "的打车报价"
                            query, party, _, _ = query_conditions(taxi_text, state, previous_question, travel_clock())
                            query["route"] = {side: {"ids": [route_data[side]["id"]],
                                                     "text": public_catalog().get(route_data[side]["id"]).label}
                                              for side in ("origin", "destination")}
                            task_state = TaskState(conversation, run_id, state["version"], goal_conditions(taxi_text, query, party))
                            return await query_tools(taxi_text, query, party, None)
                        if route_data and re.fullmatch(r"(?:从这里过去|从这儿过去)(?:大约|大概)?(?:要|需要)?多久[，。？?！! ]*|(?:那|如果)?打车呢[。？?！! ]*", question):
                            minutes = (route_data["duration_s"] + 59) // 60
                            mode = "驾车" if route_data["mode"] == "car" else "步行"
                            sentence = f"{selected['title']}，刚才查到的{mode}估时约 {minutes} 分钟。"
                            if "打车" in question:
                                sentence += "实际乘车还要考虑等车、上车点和路况，车费需要单独询价。"
                            packet = reply(run_id, "completed", sentence, "answer", trace, evidence_ids=group.get("evidence_ids", []))
                            packet["trace"].update(selected_query_ref=selected["reference"], selected_query_candidate=identifier)
                            return packet
                        composer.state = {**state, "selected_query_result": selected}
                        query, party, _, _ = query_conditions(question, state, previous_question, travel_clock())
                        task_state = TaskState(conversation, run_id, state["version"], ())
                        result = await query_tools(question, query, party, None, text_only=True)
                        result["trace"].update(selected_query_ref=selected["reference"], selected_query_candidate=identifier)
                        query = None
                        return result

                if snapshot.get("trip_scope_unclear"):
                    return clarify(snapshot["trip_scope_unclear"] if isinstance(snapshot["trip_scope_unclear"], str) else "你指的是哪一趟？", "trip_scope")
                review = memory.candidate_opinion(question, state, previous_question, snapshot["turn_at"]) if skill is None else None
                if review is not None:
                    trace["candidate_review"] = True
                    if review.options:
                        trace["review_options"] = list(review.options)
                        return clarify(review.text, "review_candidate")
                    if review.selected:
                        trace["candidate_source"] = {key: review.selected[key] for key in ("source_run_id", "observation_id", "id")}
                    return reply(run_id, "completed" if review.selected else "partial", review.text, "answer", trace)
                previous_choice = snapshot.get("previous_choice")
                index = selection_index(question, previous_choice)
                current = state.get("waiting_choice") or {}
                pending_field = (previous_question or {}).get("field")
                numeric_fields = {"adults", "children", "travelers_total", "days", "child_ages"}
                if index is not None and pending_field not in numeric_fields and current.get("status") == "invalidated":
                    return clarify("查询条件已变更。请重新查询候选后再选。", "choice")
                if index is not None and previous_choice and previous_choice.get("status") == "waiting":
                    if current.get("status") == "expired":
                        return clarify("这组候选已过期。请重新查询后再选择。", "choice")
                    if not 1 <= index <= len(previous_choice["options"]):
                        return clarify(f"这组候选共有 {len(previous_choice['options'])} 项。请选择其中一个序号。", "choice")
                    if current.get("consumed_by") != run_id:
                        return clarify("这组候选当前不可选。请重新查询。", "choice")
                    selected = previous_choice["options"][index - 1]
                    if previous_choice["task"] == PLACE_NAME:
                        packet = reply(run_id, "completed", f"已选中 {selected['label']}。", "place_selection", trace)
                        packet["result"]["place"] = selected
                        return packet
                    if previous_choice.get("goal_id"):
                        task_state = TaskState.for_choice(conversation, run_id, state["version"],
                                                          state.get("task_state"), previous_choice)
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
                    await composer.quote_draft(self.model, packet, snapshot.get("reasoning_effort"), budget, emit)
                    return packet
                if index is not None and pending_field not in numeric_fields:
                    return clarify("当前没有等待选择的选项。请告诉我这个数字指什么，或重新查询候选。", "choice")

                if skill == "weather":
                    routing.update(route_type="natural_readonly")
                    from backend.agent.notice_verification import question_dates
                    trace = {"model": [], "tools": [], "manual_skill": skill}
                    dates = question_dates(question)
                    transport = TransportCalls(self.registry, [question])
                    places = {point.id: point.label for point in transport.directory.entities.values()
                              if point.kind == "poi" and any(name in question for name in (point.label, *point.aliases))}
                    place = next(iter(places.values())) if len(places) == 1 else (
                        "贵阳" if not places and re.search(r"贵阳(?:市)?(?!北站|东站|站|机场|龙洞堡)", question) else None)
                    if not place or len(dates) != 1:
                        return reply(run_id, "needs_input", "请填写一个景点或贵阳，以及一个查询日期。", "clarification", trace)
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
                if self.exports is not None and token and (skill == "export" or (skill is None and formats and "导出" in question)):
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
                if skill is None and not record_only and self.application is not None and token and not text_only_intent(question):
                    revision_text = replacement_question(question, state, previous_question)
                    if action := revision_intent(revision_text, state.get("trip_ref")):
                        routing.update(route_type="confirmed_action" if action == "confirm" else "revision_preview",
                                       confirmation_required=action != "confirm")
                        return await run_revision(self, owner, run_id, revision_text, snapshot, token, action)
                if skill is None and not record_only:
                    requests, related_question = task_requests(question)
                    if requests:
                        if handoff_rule and handoff_rule["condition"] != "manual" and all(kind != "flight_search" for kind, _ in requests):
                            # Offer a prerequisite only when there is no live flight to choose.
                            available = any(g["task_type"] == "flight_search" and g.get("evidence_ids")
                                            and query_current(g, snapshot["turn_at"]) for g in active_groups(state))
                            if not available:
                                requests = [("flight_search", ""), *requests]
                        for kind, form_text in requests:
                            form = suggest(kind, form_text, separate=len(requests) > 1)
                            form.update(suggestion_id=f"{run_id}.{kind}", availability="ready")
                            if handoff_rule and kind == handoff_rule.get("task_type", "hotel_search"):
                                reason = ("请先核实你提出的前置条件。条件确定后，可以重新提出这项查询。"
                                          if handoff_rule["condition"] == "manual" else
                                          "选定航班并核对到达条件后，再确认酒店查询。")
                                form.update(availability="waiting", reason=reason)
                            offered_forms.append(form)
                        # A follow-up condition can refer to a flight the visitor already selected.
                        if (handoff_rule and handoff_rule["condition"] != "manual"
                                and [f["task_type"] for f in offered_forms] == ["hotel_search"]):
                            group, card = task_handoff.selected_flight(state, conversation, snapshot["turn_at"])
                            if group and not related_question:
                                form = offered_forms[0]
                                packet = offer_form(form)
                                release_hotel(packet, form["suggestion_id"], {"rule": handoff_rule, "suggestion": form}, group, card)
                                enabled = packet["result"].pop("task_suggestion", None)
                                if enabled:
                                    packet["result"].update(enabled)
                                packet["result"]["reason"] = packet["assistant_text"]
                                return packet
                        suggestion, *extra = offered_forms
                        additional_suggestions.extend(extra)
                        if not related_question:
                            return offer_form(suggestion)
                        related_suggestion = suggestion
                        routing.update(suggested_task_type=suggestion["task_type"])
                    if related_question:
                        question = related_question
                if self.application is not None and token and planning_requested(question, state, previous_question, skill):
                    routing.update(route_type="planning")
                    query = {"kind": "plan"}
                    trace = {"model": [], "tools": []}
                    if skill:
                        trace["manual_skill"] = skill
                    try:
                        draft = await TripPlanner(self, self.application).draft(
                            token, owner, question, prior, memory.planner_form(state), trace, snapshot.get("reasoning_effort"))
                    except PlanInput as error:
                        if error.field == "planner":
                            return reply(run_id, "partial", str(error), "answer", trace)
                        result = reply(run_id, "needs_input", str(error), "clarification", trace)
                        result["result"]["field"] = error.field
                        return result
                    return plan_reply(run_id, draft, trace)
                text_mode = text_only_intent(question) if skill is None and not record_only else None
                query, party, effective_question, simple_map = query_conditions(
                    question, state, previous_question, travel_clock())
                if not (record_only or text_mode) and query["kind"] in {"route", "weather", "notice", "taxi", "fare"}:
                    routing.update(route_type="natural_readonly")
                if previous_question and effective_question != question and query["kind"] == "hotel":
                    text_mode = None
                if query["kind"] in {"hotel", "rail", "flight"} and skill is None and not record_only:
                    # A discussion or a negated request must not revive a legacy
                    # quote task or its missing-parameter prompts.
                    text_mode = text_mode or "advice"
                recheck_price = PRICE_CHALLENGE.fullmatch(question.strip())
                if recheck_price:
                    candidates = [o for o in state.get("candidate_context_refs", []) if o.get("category")]
                    priced = {"hotel.search", "rail.tickets", "flight.search", "taxi.quote", "fare.family"}
                    goals = (state.get("task_state") or {}).get("goals", [])
                    if (effective_question == question or len(candidates) > 1 or
                            sum(bool(priced.intersection(g.get("capability_ids", []))) for g in goals) > 1):
                        return clarify("你想核对哪一项报价？", "quote_item")
                previous_task = state.get("task_state") if effective_question != question and not recheck_price else None
                task_state = TaskState(conversation, run_id, state["version"],
                                       () if record_only or text_mode else goal_conditions(effective_question, query, party),
                                       previous_task)
                if text_mode:
                    result = await query_tools(question, query, party, None, text_only=True)
                    query = None
                    return result
                if record_only:
                    return await query_tools(question, query, party, None)
                if skill is None and (missing := task_state.clarification()) and not any(
                        task_state.ready(goal) for goal in task_state.goals.values()):
                    if (task_state.goals.keys() == {"taxi.quote"} or
                            task_state.goals.keys() == {"hotel.search"} and "rollinggo" not in self.limits):
                        return await query_tools(effective_question, query, party, None)
                    prompt = missing[1]
                    if query["kind"] == "hotel" and "贵阳" in question and re.search(r"住哪|哪里住", question):
                        prompt = "想在贵阳市区连住，可以先看甲秀楼附近。" + prompt
                    return clarify(prompt, missing[0])
                route = query["route"]
                map_parameters = None
                if simple_map:
                    directory = public_catalog()
                    points = [location(directory, route, side) for side in ("origin", "destination")]
                    for side, label, point in zip(("origin", "destination"), ("起点", "终点"), points):
                        if point is None:
                            return clarify(f"请告诉我具体{label}名称？", f"route_{side}")
                    unmapped = [(side, label, point) for side, label, point in
                                zip(("origin", "destination"), ("起点", "终点"), points)
                                if route_point(directory, point) is None]
                    if unmapped:
                        side, label, point = unmapped[0]
                        names = "、".join(item.label for _, _, item in unmapped)
                        return clarify(f"目录没有{names}的已核实坐标。可以提供附近的具体{label}吗？",
                                       f"route_{side}")
                    map_parameters = {"origin": points[0].label, "destination": points[1].label,
                                      "mode": route.get("mode", "car")}
                return await query_tools(effective_question, query, party, map_parameters)

        async def query_tools(question, query, party, map_parameters, *, text_only=False):
            from backend.agent.protocol import reply
            from backend.agent.runtime import run_agent

            services = discovery_services(question)
            wants_public = public_transport_intent(question)
            comparison = transport_comparison_intent(question)
            flights_only = flight_only_intent(question) and not hotel_intent(question)
            taxi_followup = (query["kind"] is None and not task_state.goals and
                            (snapshot["state"].get("travel_query") or {}).get("kind") == "taxi")
            quotes = not flights_only and (query["kind"] == "taxi" or quote_intent(question) or taxi_followup)
            route_weather_service = None
            if (query["kind"] == "route" and task_state.goals.keys() == {"map.route", "weather.forecast"}
                    and not (wants_public or comparison or re.search(
                        r"公交|地铁|接驳|末班|班次|攻略|游记|网页|网站|链接|搜索", question))):
                route_goal = task_state.goals["map.route"]
                if task_state.previously_satisfied == {"weather.forecast"} and task_state.ready(route_goal):
                    route_weather_service = "osm"
                elif route_goal.missing_slots == ["route_origin"]:
                    directory = public_catalog()
                    if route_point(directory, location(directory, query["route"], "destination")) is not None:
                        route_weather_service = "open-meteo"
            focused = wants_public or comparison or quotes or flights_only or route_weather_service is not None
            wants_rail = rail_intent(question)
            notice_requested = local_notice_intent(question)
            from backend.agent.url_policy import web_read_declined
            evidence_mode = self.settings.evidence_mode if self.settings else "live"
            if notice_requested and web_read_declined(original_question):
                evidence_mode = "offline"
            official = self.official_corpus
            corpus_status = self.corpus_status
            if map_parameters:
                services = {"osm"}
            elif route_weather_service:
                services = {route_weather_service}
            elif (not (quotes or wants_public or comparison or flights_only or wants_rail) and WEATHER.search(question)
                  and not re.search(r"路线|怎么走|怎么去|公告|开放|地图|交通|查网页", question)):
                today = travel_clock().date()
                days = query["dates"]
                outside = days and all(not 0 <= (date.fromisoformat(day) - today).days < 16 for day in days)
                services = set() if outside else {"open-meteo"}
            elif wants_rail and rail_only_intent(question) and not re.search(r"住宿|机票|航班|餐厅|门票", question):
                services = {RAIL_SERVICE}
            elif comparison:
                services = set(self.limits) & {RAIL_SERVICE, "osm", "flights"}
            elif wants_public:
                services = set(self.limits) & {RAIL_SERVICE, "osm"}
            elif flights_only:
                services = {"flights"}
            elif taxi_followup or (quotes and set(task_state.goals) == {"taxi.quote"}):
                services = set(self.limits) & {"amap-taxi"}
            elif quotes:
                services = set(self.limits) & {"amap-taxi", "rollinggo", "osm", "travel-search"}
            elif wants_rail and rail_only_intent(question):
                services = {RAIL_SERVICE}
            elif wants_rail:
                services = (set(self.limits) if services is None else services) | {RAIL_SERVICE}
            elif services is None:
                # General travel guidance can use the local knowledge directory.
                # No unrelated remote services need discovery for that conversation.
                services = set()
                if knowledge_requested(question):
                    routing.update(route_type="natural_readonly")
            if not notice_requested and public_search_requested(question):
                services.update(set(self.limits) & {"travel-search", "parallel-search"})
                if not text_only:
                    routing.update(route_type="natural_readonly")
            if quotes and wants_rail:
                services.add(RAIL_SERVICE)
            if quotes and re.search(r"机票|航班|飞机|直飞", question):
                services.add("flights")
            if task_state.composite:
                service_for_goal = {
                    "weather.forecast": {"open-meteo"}, "map.route": {"osm"}, "rail.tickets": {RAIL_SERVICE},
                    "flight.search": {"flights"}, "hotel.search": {"rollinggo", "osm", "travel-search"},
                    "dining.search": {"travel-search"},
                    "taxi.quote": {"amap-taxi"}, "notice.verify": discovery_services(question) or set(),
                }
                for capability, goal in task_state.goals.items():
                    if task_state.ready(goal):
                        services.update(service_for_goal.get(capability, ()))
            if notice_requested:
                if evidence_mode == "offline":
                    services.discard("parallel-search")
                    if not (quotes and re.search(r"餐馆|餐厅|餐饮", question)):
                        services.discard("travel-search")
                elif not re.search(r"https?://", question):
                    services.update(discovery_services(question) or {"travel-search"})
            record_only = snapshot.get("skill") is None and memory.records_only(original_question)
            use_tripmatch = wants_rail and bool(re.search(r"tripmatch|飞常准.{0,5}(?:铁路|火车|高铁)", question, re.I))
            rail_provider = "flights" if use_tripmatch else RAIL_SERVICE
            if use_tripmatch and not (record_only or text_only):
                services.discard(RAIL_SERVICE)
                services.add("flights")
            catalog = [] if record_only or text_only else await self.catalog(services)
            catalog = [entry for entry in catalog if entry["original_name"] != RAIL_TICKETS or entry["service_id"] == rail_provider]
            business_goals = {"hotel.search": ("rollinggo", "hotel_search"), "rail.tickets": (rail_provider, RAIL_TICKETS),
                              "flight.search": ("flights", "search_flights"), "map.route": ("osm", "route")}
            diagnostics = {}
            for goal in task_state.goals:
                if goal in business_goals:
                    service, tool = business_goals[goal]
                    observed = next((row for row in reversed(discoveries) if row.get("service") == service), {})
                    diagnostics[tool] = self.discovery_state(service, observed)
                    if goal == "rail.tickets" and use_tripmatch and diagnostics[tool] == "ready" and "searchTrainTickets" not in observed.get("tools", ()):
                        diagnostics[tool] = "no_allowed_tools"
            query_goal = {"hotel": "hotel.search", "rail": "rail.tickets", "flight": "flight.search", "route": "map.route"}.get(query.get("kind"))
            if (len(task_state.goals) == 1 and query_goal in task_state.goals
                    and not (record_only or text_only or notice_requested)):
                reason = next(iter(diagnostics.values()), None)
                if reason in {"disabled", "credential_missing", "not_configured", "schema_invalid", "no_allowed_tools", "discovery_failed", "entry_missing", "invalid_endpoint", "configuration_conflict"}:
                    packet = reply(run_id, "partial", "", "answer", {"model": [], "tools": [], "business_readiness": diagnostics})
                    return composer.query_delivery(packet, task_state, question=question, query=query, map_parameters=map_parameters,
                                                   bound={}, quotes=quotes, provider_log=provider_log, discoveries=discoveries)
            dining = bool(self.settings and self.settings.enabled("dining") and self.settings.get("AMAP_KEY"))
            if quotes and not (record_only or text_only):
                catalog.extend(build_quote_tools(catalog, food=dining))
            if comparison:
                catalog = [entry for entry in catalog
                           if entry["service_id"] != "flights" or entry["original_name"] in {"search_flights", RAIL_TICKETS}]
                catalog = [{**entry, "provider_schema": entry["input_schema"],
                            "description": "同日同方向航班查询。origin/destination 使用城市或实际机场代码，adults 必须与用户人数一致；返回实际航段、人数口径、税费未知和门到门未知字段。"}
                           if (entry["service_id"], entry["original_name"]) == ("flights", "search_flights")
                           else entry for entry in catalog]
            limits = self.limits
            registry, repo = self.registry, self.repo
            user_messages = [row["content"] for row in prior if row["role"] == "user"] + [question]
            transport = TransportCalls(registry, user_messages, catalog, route=query["route"],
                                       party=party, dates=query["dates"] or None,
                                       weather_reference=weather_reference(snapshot["state"], prior))
            knowledge = self.knowledge
            public_evidence = self.public_evidence
            if knowledge is not None and not focused and not text_only:
                catalog.extend((KB_TOOL, PLACE_TOOL))
            if not text_only and (
                (not (comparison or flights_only) and (not quotes or notice_requested))
                or (task_state.composite and notice_intent(question))
            ):
                catalog.append(NOTICE_TOOL)
            quote = QuoteCalls(registry, catalog, owner=owner, conversation=conversation,
                               store=self.candidate_store, limits=limits,
                               food=dining, settings=self.settings,
                               ledger_state=self.cost_ledger,
                               quote_versions=snapshot["state"].get("quote_context_versions"))
            quote.bind_question(question, route=query["route"], party=party, hotel_fields=query["hotel_fields"])
            # A quote can only be triggered by consuming the displayed choice through the message endpoint.
            catalog = [entry for entry in catalog if entry["original_name"] != "taxi_quote"]
            if transport.route_origin is None:
                # OSM stays available to the hotel/dining adapters but is not offered as a standalone route.
                catalog = [entry for entry in catalog
                           if not (entry["service_id"] == "osm" and entry["original_name"] == "route")]
            catalog = [entry for entry in catalog if valid_tool(entry) and task_state.permits(entry["original_name"])
                       and entry["service_id"] not in FORM_PROVIDERS and entry["original_name"] not in FORM_TOOLS]
            if task_state.composite:
                task_state.reconcile(CapabilityDirectory(catalog).goal_entries)
            tools = {entry["alias"]: entry for entry in catalog}

            async def check_running():
                if not await run_in_threadpool(agent_storage.is_running, repo, owner, run_id):
                    raise asyncio.CancelledError()

            class LimitedCalls:
                async def call(self, alias, arguments):
                    if alias not in tools:
                        raise MCPRegistryError("authorization")
                    tool = tools[alias]
                    if alias == NOTICE_NAME:
                        if not await run_in_threadpool(agent_storage.is_running, repo, owner, run_id):
                            raise asyncio.CancelledError()
                        verifier = NoticeVerifier(catalog, self.call, cache=public_evidence, owner=(owner, conversation),
                                                  official=official,
                                                  evidence_mode=evidence_mode, corpus_status=corpus_status)
                        return await verifier.verify(arguments, question)
                    if tool["service_id"] == KB_SERVICE:
                        if not await run_in_threadpool(agent_storage.is_running, repo, owner, run_id):
                            raise asyncio.CancelledError()
                        if alias == PLACE_NAME:
                            return await run_in_threadpool(knowledge.resolve_place, arguments)
                        return await run_in_threadpool(knowledge.search, arguments, question)
                    if tool["service_id"] == QUOTE_SERVICE:
                        if not await run_in_threadpool(agent_storage.is_running, repo, owner, run_id):
                            raise asyncio.CancelledError()
                        return await quote.call(tool, arguments)
                    async with limits[tool["service_id"]]:
                        if not await run_in_threadpool(agent_storage.is_running, repo, owner, run_id):
                            raise asyncio.CancelledError()
                        if "provider_schema" in tool:
                            return await transport.call(tool, arguments)
                        if tool["original_name"] == "search_flights":
                            arguments = transport.flight_arguments(arguments)
                        return await registry.call(alias, arguments)

            preferences = await run_in_threadpool(agent_storage.preferences, repo, owner)
            model = self.model
            if (effort := snapshot.get("reasoning_effort")) is not None:
                effective_tokens = getattr(model, "effective_max_tokens", None)
                model = SimpleNamespace(turn=partial(model.turn, reasoning_effort=effort),
                                        provider=getattr(model, "provider", None), model_id=getattr(model, "model_id", None),
                                        _reasoning_effort=effort)
                if effective_tokens is not None:
                    model.effective_max_tokens = partial(effective_tokens, reasoning_effort=effort)
            bound = {}
            if query.get("corrected_dates"):
                bound["corrected_dates"] = query["corrected_dates"]
            if map_parameters:
                bound["route"] = map_parameters
            elif route_weather_service == "osm" and transport.route_origin and transport.destination:
                bound["route"] = {"origin": transport.route_origin.label, "destination": transport.destination.label,
                                  "mode": query["route"].get("mode", "car")}
            if query["kind"] in {"rail", "flight", "hotel", "fare"}:
                bound["party"] = party
            if query["kind"] == "rail":
                bound["rail"] = {**query["route"], "dates": query["dates"], "seat": query.get("seat")}
            if query["kind"] == "flight":
                bound["search_flights"] = {**query["route"], "dates": query["dates"]}
            if query["kind"] == "hotel":
                bound["hotel_search"] = query["hotel_fields"]
                if not re.search(r"航班|机票|高铁|门票|打车|费用合计|餐饮", question):
                    bound["required_tool"] = "hotel_search"
            if task_state.composite:
                bound.pop("required_tool", None)
            result = await run_agent(question, model, LimitedCalls(), catalog,
                                   run_id=run_id, prior_messages=prior, emit=emit,
                                   memory_state=snapshot["state"], preferences=preferences["preferences"],
                                   route_origin=transport.route_origin.label if transport.route_origin else None,
                                   local_notice=notice_requested, bound={} if text_only else bound,
                                   parsed_route=query["route"], text_only=text_only, evidence_mode=evidence_mode,
                                   task_state=task_state, trace=runtime_trace, conversation_id=conversation,
                                   permission_scope=(owner, conversation, run_id), budget=budget,
                                   current_user_text=original_question, composer=composer,
                                   check_running=check_running,
                                   observation_sanitizer=lambda value: public_run_data(value, secrets),
                                   no_progress_limit=(self.settings.no_progress_limit if self.settings
                                                      else DEFAULT_NO_PROGRESS_LIMIT))
            if text_only:
                return result
            rows = result.get("trace", {}).get("tools", [])
            for service, tool in (("rollinggo", "hotel_search"), (rail_provider, RAIL_TICKETS),
                                  ("flights", "search_flights"), ("osm", "route")):
                observed = next((d for d in reversed(discoveries) if d.get("service") == service), {})
                calls = [r for r in rows if r.get("name") == tool]
                if not observed and not calls and tool not in diagnostics:
                    continue
                outcome = self.discovery_state(service, observed)
                if any(r.get("status") == "PASS" and r.get("observation_evidence_id") for r in calls):
                    outcome = "available_with_data"
                elif calls:
                    errors = {r.get("error") for r in calls}
                    errors.update(r.get("error") for r in provider_log if r.get("service") == service)
                    outcome = business_failure(errors)
                diagnostics[tool] = outcome
            result["trace"]["business_readiness"] = diagnostics
            return composer.query_delivery(result, task_state, question=question, query=query,
                                           map_parameters=map_parameters, bound=bound, quotes=quotes,
                                           provider_log=provider_log, discoveries=discoveries)

        try:
            result = await asyncio.wait_for(execute(), timeout=budget.remaining())
            state = result.get("state", result.get("status", "failed"))
            if query and query.get("kind"):
                result["_travel_query"] = query
            if task_state is not None and task_state.goals:
                result["_task_state"] = task_state.snapshot()
            if state not in {"completed", "needs_input", "partial", "failed"}:
                raise ValueError("invalid agent terminal state")
            result = composer.compose(result, task_state)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            state, reason = "failed", "deadline" if isinstance(exc, TimeoutError) else "runtime_failure"
            result = {"schema_version": "2.0", "run_id": run_id, "state": state, "assistant_text": "本轮查询未完成。",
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
        if offered_forms:
            result["_offered_forms"] = {"suggestions": offered_forms, "rule": handoff_rule}
        if snapshot.get("suggestion_id"):
            result["result"]["suggestion_id"] = snapshot["suggestion_id"]
        if related_suggestion:
            result["result"]["task_suggestion"] = related_suggestion
        if additional_suggestions:
            result["result"]["task_suggestions"] = additional_suggestions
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
        from backend.skills.runtime import record_delivery
        record_delivery(result, task_state.goals if task_state else {})
        for discovered in discoveries:
            await emit("catalog.discovered", discovered)
        await emit("run.finished", {"status": state, "elapsed_ms": round((time.monotonic() - queued_at) * 1000)})
        await run_in_threadpool(agent_storage.finish, self.repo, owner, run_id, state, public_run_data(result, secrets))

    async def cancel(self, owner, run_id):
        state = await run_in_threadpool(agent_storage.finish, self.repo, owner, run_id, "cancelled")
        if state == "cancelled":
            if budget := self.run_budgets.get(run_id):
                budget.cancel()
            if task := self.tasks.get(run_id):
                task.cancel()
        return state
