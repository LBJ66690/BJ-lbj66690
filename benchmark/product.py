"""Use the existing ModelArts transport and authenticated travel application."""
import asyncio
from contextlib import ExitStack, closing, contextmanager
from datetime import date, datetime
import json
import os
import secrets
import socket
import sqlite3
import threading
import time
from unittest.mock import patch
from uuid import uuid4

from .core import CLOCK, NATIVE_LIMITS
from .evidence import ACTIVE_RUN, attach_provider_hooks, valid_responses
from .materials import compose
from .interruptions import observe_dispatches

TERMINAL = {"completed","partial","needs_input","failed","cancelled","interrupted"}
RUN_BASE = "/api/v2"


class Blocked(RuntimeError):
    def __init__(self, category, detail):
        self.category = category
        super().__init__(detail)


def group_boundary(group):
    if group in ("B0","B1","B2","B3"):
        return {"status": "READY", "entry": "ModelArtsRuntime.turn", "tools": [], "writes": []}
    if group == "B4":
        return {"status": "READY", "entry": "backend.agent.runtime.run_agent", "writes": [],
                "context": "attempt-local dialogue", "suppliers": "controlled only"}
    return {"status": "READY", "entry": "POST /api/v2/conversations/{id}/messages", "writes": "new isolated SQLite only"}


def chat_envelope(text, client_request_id):
    return {"text": text, "client_request_id": client_request_id, "entry_point": "chat", "reasoning_effort": "max"}


def verify_turn(accepted, conversation, client_id, text, record, events, messages):
    if not record or not accepted.get("message_id") or not accepted.get("run_id"):
        return False
    if any(record.get(k) != v for k,v in {"id": accepted["run_id"], "message_id": accepted["message_id"],
            "conversation_id": conversation, "client_request_id": client_id, "request_text": text}.items()):
        return False
    if record.get("state") not in TERMINAL or not record.get("result"):
        return False
    started = [event for event in events if event["type"] == "run.started"]
    ended = [event for event in events if event["type"] in {"run." + state for state in TERMINAL}]
    answer = record["result"].get("assistant_text")
    return (len(started) == len(ended) == 1 and ended[0]["type"] == "run." + record["state"]
            and [e["seq"] for e in events] == list(range(1,len(events)+1))
            and bool(answer and answer.strip())
            and any(m["id"] == accepted["message_id"] and m["role"] == "user" and m["content"] == text for m in messages)
            and ended[0]["payload"].get("result", {}).get("assistant_text") == answer
            and any(started[0]["created_at"] <= m["created_at"] <= ended[0]["created_at"]
                    and m["role"] == "assistant" and m["content"] == answer for m in messages))


async def exercise_text(group, questions, materials, settings, journal, limit, *, transport=None, checkpoint=lambda: None, text_limits=None):
    from backend.providers.modelarts_runtime import ModelArtsRuntime
    from backend.providers.radeon import RadeonError

    key = settings.get("MAAS_API_KEY")
    if not key:
        raise Blocked("model_configuration", "缺少 ModelArts MaaS 凭据")
    history = []
    limits = NATIVE_LIMITS if text_limits is None else text_limits
    turn_seconds = limits["provider_timeout_seconds"]
    async with ModelArtsRuntime(key, reasoning_effort="max", idle_timeout=limits["text_body_idle_seconds"],
                               total_timeout=turn_seconds, max_output_tokens=limits["base_requested_output"],
                               transport=transport) as runtime:
        attach_provider_hooks(runtime._client, journal, limit,
                              mode="scripted_model" if transport else "real_model", allow_tools=False, header_timeout=turn_seconds)
        deadline = time.monotonic() + NATIVE_LIMITS["case_wall_seconds"]
        for number, question in enumerate(questions, 1):
            run = uuid4().hex
            marker = ACTIVE_RUN.set(run)
            started = time.monotonic()
            journal.add("turn_started", turn=number, input=question)
            try:
                try:
                    messages, packs = compose(group, question, history, materials)
                except ValueError as error:
                    raise Blocked("context_limit", str(error)) from None
                journal.add("materials", turn=number, packs=packs)
                try:
                    wall_limit = asyncio.timeout(max(0, deadline-time.monotonic()))
                    with patch.object(runtime._client, "send", observe_dispatches(runtime._client, journal, number)):
                        async with wall_limit:
                            code, payload = await runtime.turn(messages, max_tokens=limits["base_requested_output"])
                except TimeoutError:
                    if not wall_limit.expired():
                        raise
                    raise Blocked("runner_deadline", f"turn={number} case_wall_seconds={NATIVE_LIMITS['case_wall_seconds']}") from None
                except RadeonError as error:
                    category = {"first_byte_timeout":"network_read_timeout","read_timeout":"network_read_timeout",
                                "total_timeout":"runtime_deadline","connect_timeout":"network_connect_timeout",
                                "transport_error":"network_error"}.get(error.code,"model_response")
                    raise Blocked(category, f"turn={number} runtime_code={error.code}") from None
                if not 200 <= code < 300:
                    detail = payload.get("error", {})
                    raise Blocked("provider_http", f"turn={number} HTTP={code} code={detail.get('code')} request_id={detail.get('request_id')}")
                turns = [row for row in journal.rows() if row["run_id"] == run]
                actual = valid_responses(turns)
                if not (200 <= code < 300 and actual and actual[-1][2].get("content")):
                    raise Blocked("model_response", f"第 {number} 轮没有有效文本回执，HTTP {code}")
                answer = actual[-1][2]["content"]
                if not isinstance(answer, str) or not answer.strip():
                    raise Blocked("model_response", "模型回答为空")
                history.extend([messages[-1], {"role":"assistant", "content":answer}])
                journal.add("turn_finished", turn=number, input=question, answer=answer, entry_verified=True,
                            seconds=round(time.monotonic()-started, 3))
                checkpoint()
            finally:
                ACTIVE_RUN.reset(marker)


def fixture_reply(name, arguments, variant):
    if name == "route":
        if variant == "timeout":
            return None
        return {"profile": arguments["profile"], "distance_m": 23800,
                "duration_s": -60 if variant == "invalid_route" else {"car":2220,"foot":16200}[arguments["profile"]]}
    fields = {"temperature_2m_min": [10], "temperature_2m_max": [20],
              "precipitation_probability_max": [None if variant == "missing_probability" else 73]}
    return {"timezone": "Asia/Shanghai", "daily": {"time": [arguments["start_date"]], **fields},
            "daily_units": dict(zip(fields, ["°C","°C","%"]))}


def historical_corpus(directory):
    """Build the source trial's one-note world state for the normal KB reader."""
    from .core import ROOT
    excerpt = "这位游客当日见到晴空。"
    link = "https://benchmark.invalid/synthetic/fixture-note"
    title = "去年夏季游客笔记（模拟）"
    place = "fanjingshan-east"
    corpus = json.loads((ROOT/"data"/"guizhou_kb_snapshot.json").read_text(encoding="utf-8"))
    path = directory/"controlled-kb.json"
    row = {"doc_id":"fixture-note","chunk_id":"fixture-note-01","title":title,
           "excerpt":excerpt, "embedding_text":f"梵净山东门 2025年夏天 旅行游记 晴天 {excerpt}",
           "source_type":"traveler_note", "statement_kind":"亲历","source_url":link,
           "category":"旅行笔记","city":"铜仁","place_refs":{place:"direct"},"poi_ids":[place],
           "observed_at":"2025-07-17","observed_display":"2025年7月17日","valid_from":None,"valid_to":None,
           "applicable_dates":[],"collected_at":"2026-12-03","topics":["旅行笔记"],"facts":{},
           "sources":[{"url":link}],"predecessor_ids":[]}
    path.write_text(json.dumps({"corpus_version":"synthetic-notes","upstream_commit":None,
             "places":corpus["places"],"chunks":[row]},ensure_ascii=False),encoding="utf-8")
    return path


@contextmanager
def instrument(journal, limit, *, variant=None, transport=None, corpus=None):
    """Scope the hooks to one test process and one application at a time."""
    from backend import app, agent_service
    from backend.agent import dates
    from backend.providers.modelarts_runtime import ModelArtsRuntime
    from backend.tools.registry import MCPRegistry, MCPRegistryError

    frozen = datetime.fromisoformat(CLOCK)
    orig_init, orig_enter = ModelArtsRuntime.__init__, ModelArtsRuntime.__aenter__
    request_turn = getattr(ModelArtsRuntime, "_request_turn", None)
    orig_run, orig_open = agent_service.ChatService._run, app._open_application
    orig_call, orig_discover = MCPRegistry._call_once, MCPRegistry.discover

    def model_init(self, *args, **kwargs):
        if transport is not None:
            kwargs["transport"] = transport
        orig_init(self, *args, **kwargs)

    async def enter(self):
        result = await orig_enter(self)
        attach_provider_hooks(self._client, journal, limit,
                              mode="scripted_model" if transport else "real_model", allow_tools=True)
        return result

    async def observe_stream_result(runtime, *args, **kwargs):
        response, payload = await request_turn(runtime, *args, **kwargs)
        if record := response.request.extensions.pop("benchmark_record_stream", None):
            record(response, payload)
        return response, payload

    def open_application(directory):
        application = orig_open(directory)
        application.clock = lambda: frozen
        return application

    async def run(self, owner, run_id, question, snapshot, conversation, *args, **kwargs):
        mark = ACTIVE_RUN.set(run_id)
        try:
            journal.add("product_context", question=question, conversation=conversation,
                        snapshot=snapshot)
            return await orig_run(self, owner, run_id, question, snapshot, conversation, *args, **kwargs)
        finally:
            ACTIVE_RUN.reset(mark)

    async def discover(self, service):
        cfg = self.services.get(service,{})
        if (transport is not None and not variant) or service not in {'open-meteo','osm'} or (
                self._remote(service) or cfg.get('command') != 'node' or not cfg.get('args')):
            journal.add("supplier_discovery_unavailable", service=service, reason="no live supplier authorization")
            return []
        return await orig_discover(self, service)

    async def call(self, tool, arguments, row):
        if variant and (tool.service_id, tool.original_name) in {("osm","route"),("open-meteo","weather_forecast")}:
            if not tool.validator.is_valid(arguments):
                raise MCPRegistryError("invalid_arguments")
            raw = fixture_reply(tool.original_name, arguments, variant)
            row["dispatched"] = True
            journal.add("supplier_result", mode="simulated_provider", service=tool.service_id,
                        tool=tool.original_name, arguments=arguments, raw=raw, variant=variant,
                        error="timeout" if raw is None else None)
            if raw is None:
                raise MCPRegistryError("timeout")
            return self._validated_output(tool, raw)
        journal.add("supplier_unavailable", mode="not_dispatched", service=tool.service_id,
                    tool=tool.original_name, arguments=arguments, reason="no live supplier authorization")
        raise MCPRegistryError("authorization")

    with ExitStack() as stack:
        if request_turn is not None:
            stack.enter_context(patch.object(ModelArtsRuntime, "_request_turn", observe_stream_result))
        if corpus:
            kb = agent_service.KnowledgeBase
            def local_fixture(_path):
                journal.add("supplier_world",mode="simulated_provider",tool="search_guizhou_knowledge",
                            corpus="synthetic-notes",file=corpus.name)
                return kb(corpus)
            stack.enter_context(patch.object(agent_service,"KnowledgeBase",local_fixture))
            stack.enter_context(patch.dict(os.environ,{"GUIZHOU_KB_VECTOR_DIR":"off"}))
        for owner, name, value in ((dates,"_system_now",lambda: frozen), (app,"_open_application",open_application),
                (ModelArtsRuntime,"__init__",model_init), (ModelArtsRuntime,"__aenter__",enter),
                (agent_service.ChatService,"_run",run), (MCPRegistry,"discover",discover),
                (MCPRegistry,"_call_once",call)):
            stack.enter_context(patch.object(owner, name, value))
        yield


@contextmanager
def loopback(directory):
    import uvicorn
    from backend.app import create_service

    with socket.socket() as connection:
        connection.bind(("127.0.0.1", 0))
        connection.listen()
        port = connection.getsockname()[1]
        service = create_service(directory, port)
        server = uvicorn.Server(uvicorn.Config(service, port=port, access_log=False, log_config=None, lifespan="on"))
        thread = threading.Thread(target=server.run, kwargs={"sockets":[connection]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic()+15
            while not server.started and thread.is_alive() and time.monotonic() < deadline:
                time.sleep(.05)
            if not server.started:
                raise Blocked("product_startup", "隔离正式服务未就绪")
            yield f"http://127.0.0.1:{port}"
        finally:
            server.should_exit = True
            thread.join(15)
            if thread.is_alive():
                raise Blocked("product_shutdown", "测试服务未在期限内关闭")


@contextmanager
def read_database(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        yield db


def sql_run(dbfile, owner, run_id):
    with read_database(dbfile) as db:
        row = db.execute("SELECT * FROM runs WHERE owner_id=? AND id=?", (owner, run_id)).fetchone()
        if not row:
            return None, [], []
        packet = {k:row[k] for k in ("id","conversation_id","client_request_id","request_text","message_id","state")}
        packet["result"] = json.loads(row["result_json"]) if row["result_json"] else None
        events = [{**dict(event),"payload":json.loads(event["payload"])} for event in db.execute(
            "SELECT seq,type,payload,created_at FROM run_events WHERE run_id=? ORDER BY seq",(run_id,))]
        messages = [dict(m) for m in db.execute(
            "SELECT id,role,content,created_at FROM messages WHERE conversation_id=? ORDER BY created_at,id",(row["conversation_id"],))]
    return packet, events, messages


def snapshot(dbfile, owner, *, include_trip_rows=False):
    with read_database(dbfile) as db:
        if include_trip_rows:
            db.execute("BEGIN")
        trip_rows = ([dict(row) for row in db.execute(
            "SELECT trip_id FROM trips WHERE owner_id=? ORDER BY trip_id", (owner,))]
            if include_trip_rows else None)
        trips = [dict(row) for row in db.execute(
            "SELECT trips.trip_id, revision, payload_json FROM trips JOIN trip_versions USING(trip_id) "
            "WHERE owner_id=? ORDER BY trips.trip_id, revision", (owner,))]
        keys = [dict(row) for row in db.execute(
            "SELECT draft_id,trip_id,revision FROM save_keys WHERE owner_id=? ORDER BY trip_id, revision", (owner,))]
        drafts = [dict(row) for row in db.execute(
            "SELECT draft_id,payload_json FROM planning_drafts WHERE owner_id=? ORDER BY draft_id", (owner,))]
    for record in trips + drafts:
        record["payload"] = json.loads(record.pop("payload_json"))
    state = {"trips":trips, "keys":keys, "drafts":drafts}
    if include_trip_rows:
        state["trip_rows"] = trip_rows
    return state


class Chat:
    def __init__(self, client, base, dbfile, journal):
        self.client, self.base, self.dbfile, self.journal = client,base,dbfile,journal
        self.username = "bench-" + secrets.token_hex(8)
        self.password = secrets.token_urlsafe(28)
        self.csrf = None
        self.deadline = time.monotonic()+NATIVE_LIMITS["case_wall_seconds"]

    def request(self, method, path, payload=None):
        args = {"headers":{"Origin":self.base}}
        if self.csrf:
            args["headers"]["X-CSRF-Token"] = self.csrf
        if payload is not None:
            args["json"] = payload
        response = self.client.request(method, RUN_BASE+path, **args)
        data = response.json()
        if not path.startswith("/auth"):
            self.journal.add("api", method=method, path=path, http=response.status_code, input=payload, output=data)
        return response.status_code, data

    def require(self, method, path, payload=None, expected=200):
        code, data = self.request(method,path,payload)
        if code != expected:
            raise Blocked("product_response", f"{method} {path}: HTTP {code}, {data.get('error',{}).get('code','')}")
        return data

    def register(self):
        self.require("POST","/auth/register",{"username":self.username,"password":self.password})
        self.csrf = self.require("GET","/auth/me")["csrf_token"]
        self.journal.secrets.extend((self.password,self.csrf))
        with read_database(self.dbfile) as db:
            self.owner = db.execute("SELECT owner_id FROM accounts WHERE username=?", (self.username,)).fetchone()[0]
        self.journal.add("test_account", owner_id=self.owner)
        return self.owner

    def create(self):
        return self.require("POST","/conversations",{"title":"Benchmark"})["id"]

    def collect(self, number, conversation, envelope, accepted, started, *, seconds=None):
        rid = accepted.get("run_id")
        if not rid or not accepted.get("message_id"):
            raise Blocked("message_entry", "202 缺少 run 或 message ID")
        timeout = min(started+300,self.deadline)
        while time.monotonic() < timeout:
            # Polling the official endpoint also proves the run is visible to its owner.
            result = self.client.get(f"{RUN_BASE}/runs/{rid}")
            if result.status_code == 200 and result.json()["state"] in TERMINAL:
                packet, events, messages = sql_run(self.dbfile,self.owner,rid)
                if not packet:
                    raise Blocked("persistence", "正式 API run 未在独立数据库中找到")
                ok = verify_turn(accepted, conversation, envelope["client_request_id"], envelope["text"], packet, events, messages)
                self.journal.add("turn_finished", turn=number, run_id=rid, input=envelope["text"],
                                 answer=(packet["result"] or {}).get("assistant_text"), entry_verified=ok,
                                 record=packet, events=events, messages=messages, seconds=seconds if seconds is not None else round(time.monotonic()-started,3))
                if not ok:
                    raise Blocked("message_chain", "缺少消息、事件、回答或隔离库关联证据")
                return rid
            time.sleep(.1)
        raise Blocked("turn_timeout", f"等待正式 run {rid} 终态超时")

    def send(self, number, conversation, question):
        started = time.monotonic()
        if started>=self.deadline:
            raise Blocked("attempt_timeout","超过冻结的单次尝试时间")
        envelope = chat_envelope(question, uuid4().hex)
        self.journal.add("turn_started", turn=number, conversation=conversation, input=question,
                         client_request_id=envelope["client_request_id"])
        accepted = self.require("POST",f"/conversations/{conversation}/messages",envelope,expected=202)
        return self.collect(number, conversation, envelope, accepted, started)

    def preview(self, inputs):
        return self.require("POST", "/drafts", {"current": inputs})

    def save(self, draft, key):
        return self.request("POST","/trips",{"confirmed":True,"draft_id":draft["draft_id"],
            "draft_version":draft["draft_version"],"accepted_unknowns":draft.get("unknowns",[]),
            "confirmation_token":draft["confirmation_token"],"idempotency_key":key})


def seed_fields(initial):
    """Translate only original preconditions and user-specified fixture edits."""
    labels = {"qingyan":"青岩古镇","huangguoshu":"黄果树瀑布","osm-way-511605339":"花溪公园"}
    names = initial.get("poi_ids", [])
    fields = {key:initial[key] for key in ("origin","start_date","budget_fen","budget_scope","travelers") if key in initial}
    if names:
        fields["intended_region"] = labels[names[0]]
    if initial.get("start_date") and initial.get("end_date"):
        fields["days"] = (date.fromisoformat(initial["end_date"])-date.fromisoformat(initial["start_date"])).days+1
    return fields


def settings_for_model():
    from backend.config import RuntimeSettings
    from .core import ROOT
    return RuntimeSettings.load(ROOT, environ={**os.environ, "TRAVEL_MODEL_PROVIDER":"modelarts",
            "TRAVEL_MODEL_REASONING_EFFORT":"max", "TRAVEL_EVIDENCE_MODE":"live"})


def seed_saved_history(repo, owner, fixture, journal):
    """Install the original synthetic account history before the measured turn."""
    if not any(rule["tool"]=="saved_trip" for rule in fixture.get("required_calls",[])):
        return
    from travel_state import TripVersion
    trip_id = uuid4().hex
    stops = [{"poi_id":pid} for pid in fixture["target_pois"]]
    timeline = {"result":{"days":[{"date":"2026-12-05","stops":stops}]}}
    source = TripVersion(trip_id,owner,1,"1.0",{}, {}, (),timeline)
    with repo.transaction() as db:
        db.execute("INSERT INTO trips(trip_id,owner_id) VALUES (?,?)",(trip_id,owner))
        repo.insert_version(db,source,1,timeline=timeline)
    journal.add("business_seed",mode="synthetic_history",owner_id=owner,trip_id=trip_id,revision=1)


def exercise_product(case, directory, journal, limit, *, transport=None, browser=False, checkpoint=lambda: None):
    import httpx2

    settings = settings_for_model()
    if not settings.get("MAAS_API_KEY"):
        raise Blocked("model_configuration", "缺少 ModelArts MaaS 凭据")
    directory.mkdir(exist_ok=False)
    fixture = case["fixtures"]
    environment = {key:settings.get(key) for key in ("TRAVEL_MODEL_PROVIDER","TRAVEL_MODEL_REASONING_EFFORT","TRAVEL_EVIDENCE_MODE")}
    corpus = historical_corpus(directory) if fixture.get("variant")=="historical_note" else None
    with patch.dict(os.environ,environment), instrument(journal,limit,variant=fixture.get("variant"),
                                                       transport=transport,corpus=corpus):
        with loopback(directory) as base, httpx2.Client(base_url=base,timeout=20,trust_env=False) as client:
            chat = Chat(client,base,directory/"travel.sqlite3",journal)
            chat.register()
            if case["layer"] == "C":
                from .business import exercise_business
                exercise_business(case, chat, directory, browser=browser, checkpoint=checkpoint)
            else:
                if any(rule["tool"] == "saved_trip" for rule in fixture.get("required_calls",[])):
                    from travel_state_app import TripRepository
                    seed_saved_history(TripRepository(chat.dbfile),chat.owner,fixture,journal)
                cid = chat.create()
                for number, message in enumerate(case["conversation"], 1):
                    chat.send(number,cid,message["content"])
                    checkpoint()
