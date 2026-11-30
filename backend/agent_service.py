"""The authenticated app's single chat runtime and bounded background jobs."""
import asyncio
import time
from contextvars import ContextVar
from contextlib import AsyncExitStack
from datetime import datetime
from functools import partial
import json
import os
import re
from pathlib import Path
from types import SimpleNamespace

from starlette.concurrency import run_in_threadpool

from backend import agent_storage
from backend.agent import memory
from backend.agent.chat_choices import choice_prompt, displayed_choices
from backend.agent.chat_conditions import missing_party, query_conditions
from backend.agent.journey import location, route_point, selection_index
from travel_catalog import public_catalog
from travel_candidate_context import ToolContextStore
from travel_evidence import EvidenceCache
from travel_state import BEIJING
from backend.agent.knowledge import KnowledgeBase, PLACE_NAME, PLACE_TOOL, SERVICE as KB_SERVICE, TOOL as KB_TOOL
from backend.agent.notice_verification import NAME as NOTICE_NAME, TOOL as NOTICE_TOOL, NoticeVerifier, discovery_services, local_notice_intent
from backend.agent.official_corpus import OfficialCorpus
from backend.agent.quotes import CANDIDATE_PROVIDERS, QUOTE_SERVICE, QuoteCalls, build_quote_tools, quote_intent, quote_services
from backend.agent.transport import PROVIDERS, RAIL_SERVICE, RAIL_STATION_CODES, RAIL_TICKETS, TransportCalls, adapt_catalog, flight_only_intent, public_transport_intent, rail_intent, rail_only_intent, transport_comparison_intent
from backend.providers.modelarts_runtime import ModelArtsRuntime
from backend.providers.radeon_runtime import DEFAULT_REASONING_EFFORT, RadeonRuntime
from backend.tools.model_probe import _ALLOWED
from backend.tools.registry import MCPRegistry, MCPRegistryError, PROVIDER_TRACE
from scripts.phase2.doctor import parse_config


DISCOVERY_TRACE = ContextVar("travel_discovery_trace", default=None)

MANUAL_SKILLS = ("weather", "itinerary", "export")


class ChatService:
    def __init__(self, repo, project: Path, application=None):
        self.repo = repo
        self.project = project
        self.application = application
        self.exports = None
        self.stack = AsyncExitStack()
        self.tasks = {}
        self.model = None
        self.registry = None
        self.knowledge = None
        self.official_corpus = None
        self.public_evidence = EvidenceCache()
        self.limits = {}
        self.catalog_cache = {}
        self.discovery_failures = {}
        self.discovery_locks = {}
        self.run_slots = asyncio.Semaphore(2)
        self.candidate_store = ToolContextStore(lambda: datetime.now(BEIJING), repo)
        self.cost_ledger = {}

    async def __aenter__(self):
        await run_in_threadpool(agent_storage.interrupt_running, self.repo)
        config = parse_config(self.project / ".env")["values"]

        def setting(name):
            return os.environ.get(name) or config.get(name)

        provider = setting("TRAVEL_MODEL_PROVIDER") or "modelarts"
        providers = {
            "modelarts": (ModelArtsRuntime, "MAAS_API_KEY", 75, 85),
            "radeon": (RadeonRuntime, "RADEON_API_KEY", 55, 65),
        }
        if provider not in providers:
            raise ValueError("TRAVEL_MODEL_PROVIDER must be modelarts or radeon")
        runtime, key_name, idle_timeout, total_timeout = providers[provider]
        key = setting(key_name)
        if key:
            self.model = await self.stack.enter_async_context(
                runtime(key, max_concurrency=2, idle_timeout=idle_timeout, total_timeout=total_timeout,
                        reasoning_effort=setting("TRAVEL_MODEL_REASONING_EFFORT")
                        or setting("TRAVEL_RADEON_REASONING_EFFORT") or DEFAULT_REASONING_EFFORT)
            )
        try:
            services = json.loads((self.project / ".mcp.json").read_text(encoding="utf-8-sig"))["mcpServers"]
        except (OSError, ValueError, TypeError, KeyError):
            services = {}
        if not isinstance(services, dict):
            services = {}
        if rail_entry := os.environ.get("TRAVEL_12306_MCP_ENTRY"):
            services[RAIL_SERVICE] = {"command": "node", "args": [rail_entry]}
        for name, config in quote_services().items():
            services.setdefault(name, config)
        allowed = {}
        candidate_pairs = {(service, name) for service, names in CANDIDATE_PROVIDERS.items() for name in names}
        for service, name in _ALLOWED | set(PROVIDERS.items()) | candidate_pairs | {(RAIL_SERVICE, RAIL_STATION_CODES)}:
            if isinstance(services, dict) and isinstance(services.get(service), dict):
                allowed.setdefault(service, set()).add(name)
        if "travel-search" in allowed:
            config = services["travel-search"]
            services["travel-search"] = {
                **config, "env": {**config.get("env", {}), "ANYSEARCH_AUTH_MODE": "anonymous"}
            }
        self.registry = MCPRegistry(services if isinstance(services, dict) else {}, allowed, timeout=45)
        self.limits = {name: asyncio.Semaphore(1) for name in allowed}
        corpus = self.project / "data" / "guizhou_kb_snapshot.json"
        if corpus.is_file():
            self.knowledge = await run_in_threadpool(KnowledgeBase, corpus)
        corpus_path = os.environ.get("TRAVEL_OFFICIAL_CORPUS")
        if corpus_path != "off":
            default = self.project / ".phase2-local" / "m18c-official-corpus.json"
            if not default.is_file():
                default = default.with_name("m18c-official-corpus-pilot.json")
            source = Path(corpus_path) if corpus_path else default if default.is_file() else None
            self.official_corpus = await run_in_threadpool(OfficialCorpus, source)
        return self

    async def __aexit__(self, *_exc):
        tasks = tuple(self.tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await run_in_threadpool(agent_storage.interrupt_running, self.repo)
        await self.stack.aclose()

    async def catalog(self, service_ids=None):
        names = sorted(self.limits if service_ids is None else service_ids)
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
                        row["status"] = "cached"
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
                row["elapsed_ms"] = round((time.monotonic() - started) * 1000)
                if DISCOVERY_TRACE.get() is not None:
                    DISCOVERY_TRACE.get().append(row)
        groups = await asyncio.gather(*(discover(name) for name in names))
        return list(adapt_catalog([item for group in groups for item in group]))

    def launch(self, owner, run_id, question, prior, conversation, token=None):
        task = asyncio.create_task(self._run(owner, run_id, question, prior, conversation, token))
        self.tasks[run_id] = task
        task.add_done_callback(lambda _task: self.tasks.pop(run_id, None))

    async def _run(self, owner, run_id, question, snapshot, conversation, token=None):
        started = time.monotonic()
        timings = {}
        discoveries = []
        provider_log = []
        completed_tools = []
        model_turns = []
        provider_token = PROVIDER_TRACE.set(provider_log)
        trace_token = DISCOVERY_TRACE.set(discoveries)
        prior = snapshot["history"]


        async def emit(kind, payload):
            if kind == "tool.finished":
                completed_tools.append(payload)
            elif kind == "model.started":
                model_turns.append(payload)
            if kind not in {"run.started", "run.completed", "run.partial", "run.failed",
                            "run.needs_input", "run.cancelled", "run.interrupted"}:
                await run_in_threadpool(agent_storage.event, self.repo, owner, run_id, kind, payload)

        query = None

        async def execute():
            nonlocal query
            from backend.agent.runtime import partial_from_observations
            from backend.agent.planning import PlanInput, TripPlanner, plan_intent, plan_reply
            from backend.agent.protocol import reply
            from backend.agent.revisions import revision_intent, run_revision

            async with self.run_slots:
                timings["queue_ms"] = round((time.monotonic() - started) * 1000)
                skill = snapshot.get("skill")
                state = snapshot["state"]
                previous_question = snapshot.get("previous_question")
                trace = {"model": [], "tools": []}

                def clarify(text, field):
                    packet = reply(run_id, "needs_input", text, "clarification", trace)
                    packet["result"]["field"] = field
                    return packet

                index = selection_index(question)
                previous_choice = snapshot.get("previous_choice")
                if index is not None and previous_choice and previous_choice.get("status") == "waiting":
                    current = state.get("waiting_choice") or {}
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
                    catalog = await self.catalog({"amap-taxi"})
                    quote = QuoteCalls(self.registry, catalog, owner=owner, conversation=conversation,
                                       store=self.candidate_store, limits=self.limits, ledger_state=self.cost_ledger)
                    params = {"context_id": previous_choice["context_id"], "choice_id": selected["id"]}
                    entry = {"name": "taxi_quote", "parameters": params}
                    trace["tools"].append(entry)
                    try:
                        observed = await quote.taxi_quote(params)
                    except MCPRegistryError as error:
                        entry.update(status="FAIL", error=error.code, provider_calls=quote.provider_calls)
                        return reply(run_id, "partial", "所选点位暂未取得整车报价。请重新查找候选点再试。", "answer", trace)
                    entry.update(status="PASS", observed=observed, provider_calls=quote.provider_calls)
                    if observed["kind"] == "taxi_points":
                        return choice_prompt(run_id, trace, "taxi_quote", observed["options"],
                                             observed["expires_at"], observed["context_id"])
                    text = partial_from_observations(trace["tools"], ending="")
                    packet = reply(run_id, "completed", text.strip(), "taxi_quote", trace)
                    packet["result"].update(observed, selected_id=selected["id"])
                    return packet
                pending_field = (previous_question or {}).get("field")
                if index is not None and pending_field not in {"adults", "children", "travelers_total", "days", "child_ages"}:
                    return clarify("当前没有等待选择的选项。请告诉我这个数字指什么，或重新查询候选。", "choice")

                if skill == "weather":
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
                    low, high = data["temperature_c"]
                    text = f"{place} {date} 预报约 {low}–{high}℃，降雨概率 {data['rain_probability_pct']}%。来源 Open-Meteo，覆盖{data['coverage']}。"
                    return reply(run_id, "completed", text, "answer", trace, ["具体降雨时段待核实。"])
                formats = [fmt for fmt in ("html", "pdf") if re.search(rf"\b{fmt}\b", question, re.I | re.ASCII)]
                if self.exports is not None and token and (skill == "export" or (skill is None and formats and "导出" in question)):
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
                if skill is None and self.application is not None and token and (action := revision_intent(question,snapshot["state"].get("trip_ref"))):
                    return await run_revision(self,owner,run_id,question,snapshot,token,action)
                previous_kind = (state.get("travel_query") or {}).get("kind")
                plan_fields = memory.EDITABLE - {"origin"}
                if previous_kind != "plan":
                    plan_fields -= {"adults", "children", "child_ages", "travelers_total"}
                edits_plan = state.get("has_plan_context") and re.search(r"^(?:改|调整|延到|推迟)", question) and bool(
                    memory.values_from(question, datetime.now(BEIJING)).keys() & plan_fields)
                if self.application is not None and token and (
                    skill == "itinerary" or skill is None and (plan_intent(question, previous_question) or edits_plan)
                ):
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
                query, party, effective_question, simple_map = query_conditions(
                    question, state, previous_question, datetime.now(BEIJING))
                if skill is None and (missing := missing_party(query, party)):
                    return clarify(missing[1], missing[0])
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

        async def query_tools(question, query, party, map_parameters):
            from backend.agent.protocol import reply
            from backend.agent.runtime import partial_from_observations, run_agent

            services = discovery_services(question)
            wants_public = public_transport_intent(question)
            comparison = transport_comparison_intent(question)
            flights_only = flight_only_intent(question)
            quotes = not flights_only and quote_intent(question)
            focused = wants_public or comparison or quotes or flights_only
            wants_rail = rail_intent(question)
            official = (self.official_corpus if self.official_corpus is not None
                        and local_notice_intent(question) else None)
            if map_parameters:
                services = {"osm"}
            elif not (quotes or wants_public or comparison or flights_only or wants_rail) and re.search(
                    r"天气|气温|下雨|降雨|预报", question) and not re.search(r"路线|怎么走|怎么去|公告|开放|地图|交通|查网页", question):
                services = {"open-meteo"}
            elif wants_rail and rail_only_intent(question) and not re.search(r"住宿|机票|航班|餐厅|门票", question):
                services = {RAIL_SERVICE}
            elif comparison:
                services = set(self.limits) & {RAIL_SERVICE, "osm", "flights"}
            elif wants_public:
                services = set(self.limits) & {RAIL_SERVICE, "osm"}
            elif flights_only:
                services = {"flights"}
            elif quotes:
                services = set(self.limits) & {"amap-taxi", "rollinggo", "osm", "travel-search"}
            elif wants_rail and rail_only_intent(question):
                services = {RAIL_SERVICE}
            elif wants_rail:
                services = (set(self.limits) if services is None else services) | {RAIL_SERVICE}
            elif services is None:
                services = set(self.limits) - {RAIL_SERVICE}
            if quotes and wants_rail:
                services.add(RAIL_SERVICE)
            if quotes and re.search(r"机票|航班|飞机|直飞", question):
                services.add("flights")
            catalog = await self.catalog(services) if focused or official is None else []
            if quotes:
                catalog.extend(build_quote_tools(
                    catalog, food=os.environ.get("TRAVEL_M19_FOOD") == "1"))
            if comparison:
                catalog = [entry for entry in catalog
                           if entry["service_id"] != "flights" or entry["original_name"] == "search_flights"]
                catalog = [{**entry, "provider_schema": entry["input_schema"],
                            "description": "同日同方向航班查询。origin/destination 使用城市或实际机场代码，adults 必须与用户人数一致；返回实际航段、人数口径、税费未知和门到门未知字段。"}
                           if (entry["service_id"], entry["original_name"]) == ("flights", "search_flights")
                           else entry for entry in catalog]
            limits = self.limits
            registry, repo = self.registry, self.repo
            user_messages = [row["content"] for row in prior if row["role"] == "user"] + [question]
            transport = TransportCalls(registry, user_messages, catalog, route=query["route"],
                                       party=party, dates=query["dates"] or None)
            if transport.route_origin is None and not quotes:
                catalog = [entry for entry in catalog if entry["service_id"] != "osm"]
            knowledge = self.knowledge
            public_evidence = self.public_evidence
            if knowledge is not None and not focused:
                catalog.extend((KB_TOOL, PLACE_TOOL))
            if not (comparison or flights_only) and (not quotes or local_notice_intent(question)):
                catalog.append(NOTICE_TOOL)
            quote = QuoteCalls(registry, catalog, owner=owner, conversation=conversation,
                               store=self.candidate_store, limits=limits,
                               food=os.environ.get("TRAVEL_M19_FOOD") == "1",
                               ledger_state=self.cost_ledger)
            quote.bind_question(question, route=query["route"], party=party, hotel_fields=query["hotel_fields"])
            # A quote can only be triggered by consuming the displayed choice through the message endpoint.
            catalog = [entry for entry in catalog if entry["original_name"] != "taxi_quote"]
            if quotes and transport.route_origin is None:
                # OSM stays available to the hotel/dining adapters but is not offered as a standalone route.
                catalog = [entry for entry in catalog
                           if not (entry["service_id"] == "osm" and entry["original_name"] == "route")]
            tools = {entry["alias"]: entry for entry in catalog}

            class LimitedCalls:
                async def call(self, alias, arguments):
                    if alias not in tools:
                        raise MCPRegistryError("authorization")
                    tool = tools[alias]
                    if alias == NOTICE_NAME:
                        if not await run_in_threadpool(agent_storage.is_running, repo, owner, run_id):
                            raise asyncio.CancelledError()
                        verifier = NoticeVerifier(catalog, self.call, cache=public_evidence, owner=owner, official=official)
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
                model = SimpleNamespace(turn=partial(model.turn, reasoning_effort=effort),
                                        provider=getattr(model, "provider", None))
            bound = {}
            if map_parameters:
                bound["route"] = map_parameters
            if query["kind"] in {"rail", "flight", "hotel", "fare"}:
                bound["party"] = party
            if query["kind"] == "rail":
                bound["rail"] = {**query["route"], "dates": query["dates"], "seat": query.get("seat")}
            if query["kind"] == "flight":
                bound["search_flights"] = {**query["route"], "dates": query["dates"]}
            if query["kind"] == "taxi" and not re.search(r"酒店|住宿|机票|航班|高铁|门票|合计|天气", question):
                bound["required_tool"] = "taxi_points"
                bound["taxi_points"] = query["route"]
            if query["kind"] == "hotel":
                bound["hotel_search"] = query["hotel_fields"]
                if not re.search(r"航班|机票|高铁|门票|打车|费用合计|餐饮", question):
                    bound["required_tool"] = "hotel_search"
            result = await run_agent(question, model, LimitedCalls(), catalog,
                                   run_id=run_id, prior_messages=prior, emit=emit,
                                   memory_state=snapshot["state"], preferences=preferences["preferences"],
                                   route_origin=transport.route_origin.label if transport.route_origin else None,
                                   local_notice=official is not None, bound=bound, parsed_route=query["route"])
            result = displayed_choices(run_id, result)
            trace = result.get("trace", {})
            tools = trace.get("tools", [])
            if quotes and re.search(r"航班|机票", question) and re.search(r"住宿|酒店", question):
                missing = []
                for name, service, label in (("search_flights", "flights", "航班"), ("hotel_search", "rollinggo", "酒店")):
                    if any(row.get("name") == name and row.get("status") == "PASS" for row in tools):
                        continue
                    attempts = [row for row in provider_log if row["service"] == service]
                    failures = [row for row in tools if row.get("name") == name]
                    discovery = next((row for row in discoveries if row["service"] == service), {})
                    codes = {row.get("error") for row in [*attempts, *failures, discovery]}
                    if "timeout" in codes:
                        missing.append(label + "服务超时")
                    elif name not in trace.get("exposed_tools", {}).values():
                        missing.append(label + "查询工具暂不可用")
                    else:
                        missing.append(label + "尚未取得可用结果")
                if missing and (result["state"] != "needs_input" or any(row.get("status") == "FAIL" for row in tools)):
                    return reply(run_id, "partial", partial_from_observations(tools, ending="；".join(missing) + "。"),
                                 "answer", trace, missing, result["evidence_ids"])
            if bound.get("required_tool") == "hotel_search":
                hit = next((item for item in tools if item.get("name") == "hotel_search" and item.get("status") == "PASS"), None)
                if hit:
                    text = partial_from_observations([hit], ending="").strip()
                    packet = reply(run_id, "partial", text, "hotel_candidates", trace,
                                   evidence_ids=[hit["observation_evidence_id"]] if hit.get("observation_evidence_id") else [])
                    packet["result"].update(hit["observed"])
                    return packet
                if result["state"] != "needs_input":
                    return reply(run_id, "partial", "本轮未查到符合入住条件的酒店房型或价格。请核对入住日期和房间要求后再试。",
                                 "answer", trace)
            if map_parameters or query["kind"] == "rail" and rail_only_intent(question):
                name = "route" if map_parameters else RAIL_TICKETS
                hit = [item for item in tools if item.get("name") == name and item.get("status") == "PASS"]
                if hit:
                    text = partial_from_observations(hit, ending="").strip()
                    return reply(run_id, "completed", text, "answer", trace,
                                 evidence_ids=[item["observation_evidence_id"] for item in hit
                                               if item.get("observation_evidence_id")])
                if map_parameters or (
                    result["state"] != "needs_input" and not any(item.get("error") == "out_of_window" for item in tools)
                ):
                    label = "该路线的耗时" if map_parameters else "可用的车次或二等座报价"
                    route = map_parameters or bound.get("rail", {})
                    params = next((row["parameters"] for row in reversed(tools)
                                   if row.get("name") == name and row.get("parameters")), {})
                    points = [params.get(key) or route.get(key) for key in ("origin", "destination")]
                    context_label = " → ".join(value for value in points if isinstance(value, str))
                    day = params.get("date", "")
                    failed = next((row.get("error") for row in reversed(tools) if row.get("name") == name), None)
                    reason = {"timeout": "供应商查询超时", "empty": "该条件下没有匹配结果",
                              "authorization": "工具未获授权"}.get(failed, "请核对条件后再试")
                    return reply(run_id, "partial", f"{day} {context_label}：本轮未查到{label}，{reason}。".strip(), "answer", trace)
            return result

        try:
            result = await asyncio.wait_for(execute(), timeout=240 if quote_intent(question) else 180)
            state = result.get("state", result.get("status", "failed"))
            if query is not None:
                result["_travel_query"] = query
            if state not in {"completed", "needs_input", "partial", "failed"}:
                raise ValueError("invalid agent terminal state")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            import traceback
            traceback.print_exc()
            state, reason = "failed", "deadline" if isinstance(exc, TimeoutError) else "runtime_failure"
            result = {"schema_version": "2.0", "run_id": run_id, "assistant_text": "本轮查询未完成。",
                      "result": {"kind": "failure", "code": reason}, "uncertainties": [], "evidence_ids": []}
            if isinstance(exc, TimeoutError) and completed_tools:
                from backend.agent.runtime import partial_from_observations
                state = "partial" if any(row.get("status") == "PASS" for row in completed_tools) else "failed"
                result.update(assistant_text=partial_from_observations(completed_tools, ending="其余查询已超时。"),
                              trace={"model": model_turns, "tools": completed_tools}, state=state,
                              result={"kind": "answer" if state == "partial" else "failure", "code": reason})
        finally:
            PROVIDER_TRACE.reset(provider_token)
            DISCOVERY_TRACE.reset(trace_token)
        result.setdefault("trace", {}).update(discovery=discoveries, timings=timings, provider_attempts=provider_log)
        await run_in_threadpool(agent_storage.finish, self.repo, owner, run_id, state, result)

    async def cancel(self, owner, run_id):
        state = await run_in_threadpool(agent_storage.finish, self.repo, owner, run_id, "cancelled")
        if state == "cancelled" and (task := self.tasks.get(run_id)):
            task.cancel()
        return state
