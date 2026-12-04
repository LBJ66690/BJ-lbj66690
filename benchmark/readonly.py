"""B4 runs the product decision loop with a case-local read-only capability set."""
import asyncio
from contextlib import closing, contextmanager
import os
import secrets
import sqlite3
import time
from unittest.mock import patch
from uuid import uuid4

from backend.agent.knowledge import PLACE_TOOL, TOOL as KB_TOOL
from backend.agent import saved_trip
from backend.agent.observations import READ_OBSERVATION
from backend.agent.runtime import run_agent
from backend.agent.transport import TransportCalls
from backend.app import create_service, DATABASE_NAME
from backend.tools.registry import MCPRegistryError
from .core import NATIVE_LIMITS
from .evidence import ACTIVE_RUN, valid_responses
from .product import Blocked, historical_corpus, instrument, seed_saved_history


PROVIDERS = {"osm":"route", "open-meteo":"weather_forecast"}


@contextmanager
def locked_business_database(path, journal):
    tables = ("trips","trip_versions","planning_drafts","save_keys","preferences","conversation_state")
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=rw",uri=True)) as guard:
        guard.execute("BEGIN IMMEDIATE")
        def counts():
            return {table:guard.execute(f"SELECT count(*) FROM {table}").fetchone()[0] for table in tables}
        journal.add("readonly_db_before",counts=counts())
        try:
            yield
        finally:
            journal.add("readonly_db_after",counts=counts())


class ReadonlyCalls:
    def __init__(self, catalog, transport, knowledge, question, application, token):
        self.entries = {entry["alias"]:entry for entry in catalog}
        self.transport = transport
        self.knowledge = knowledge
        self.question = question
        self.application = application
        self.token = token

    async def call(self, alias, arguments):
        entry = self.entries.get(alias)
        if entry is not None:
            if entry == saved_trip.TOOL:
                return await asyncio.to_thread(saved_trip.read_saved_trip,self.application,self.token,arguments)
            if entry == PLACE_TOOL:
                return await asyncio.to_thread(self.knowledge.resolve_place, arguments)
            if entry == KB_TOOL:
                return await asyncio.to_thread(self.knowledge.search, arguments, self.question)
            if PROVIDERS.get(entry["service_id"]) == entry["original_name"]:
                return await self.transport.call(entry, arguments, model_route=True)
        raise MCPRegistryError("authorization")


async def exercise_readonly(case, directory, journal, limit, materials, *, transport=None, checkpoint=lambda: None):
    if case["layer"]=="C":
        raise Blocked("isolation","B4 不执行工作台业务操作")
    directory.mkdir(exist_ok=False)
    variant = case["fixtures"].get("variant")
    corpus = historical_corpus(directory) if variant=="historical_note" else None
    environment = {"TRAVEL_MODEL_PROVIDER":"modelarts","TRAVEL_MODEL_REASONING_EFFORT":"max",
                   "GUIZHOU_KB_VECTOR_DIR":"off"}
    with patch.dict(os.environ,environment), instrument(journal,limit,variant=variant,transport=transport,corpus=corpus):
        service = create_service(directory,0)
        # Use the actual configured registry and model without opening an HTTP listener.
        async with service.router.lifespan_context(service), asyncio.timeout(NATIVE_LIMITS["case_wall_seconds"]):
            chat = service.state.chat
            if chat.model is None:
                raise Blocked("model_configuration","缺少 ModelArts MaaS 凭据")
            catalog = [e for e in await chat.catalog(set(PROVIDERS))
                       if PROVIDERS.get(e["service_id"])==e["original_name"]]
            if chat.knowledge is not None:
                catalog.extend((KB_TOOL,PLACE_TOOL))
            application = service.state.application
            username,password = "bench-"+uuid4().hex,secrets.token_urlsafe(24)
            owner = application.create_account(username,password)
            token = application.login(username,password)
            journal.add("test_account",owner_id=owner)
            seed_saved_history(application.repository,owner,case["fixtures"],journal)
            catalog.append(saved_trip.TOOL)
            allowed = frozenset(e["alias"] for e in catalog) | {READ_OBSERVATION}
            history = []
            conversation = uuid4().hex
            # This private connection holds the only SQLite writer slot for every turn.
            # No business handler or model tool receives the lock-holding connection.
            with locked_business_database(directory/DATABASE_NAME,journal):
                journal.add("readonly_boundary",conversation=conversation,aliases=sorted(allowed),db_write_lock=True)
                for number, message in enumerate(case["conversation"],1):
                    question = message["content"]
                    run_id = uuid4().hex
                    started = time.monotonic()
                    marker = ACTIVE_RUN.set(run_id)
                    try:
                        journal.add("turn_started",turn=number,conversation=conversation,input=question)
                        packs = {k:materials.pack(k,question) for k in ("knowledge","skills")}
                        journal.add("materials",turn=number,packs=packs)
                        questions = [m["content"] for m in history if m["role"]=="user"]+[question]
                        routes = TransportCalls(chat.registry,questions,catalog)
                        packet = await run_agent(question,chat.model,ReadonlyCalls(catalog,routes,chat.knowledge,question,
                            application,token),
                            catalog,run_id=run_id,conversation_id=conversation,prior_messages=history,
                            free_chat=True,route_origin=routes.route_origin.label if routes.route_origin else None,
                            allowed_tool_aliases=allowed,reference_documents=[p["text"] for p in packs.values()])
                        if not any(sent["run_id"]==run_id for sent,_,_ in valid_responses(journal.rows())):
                            raise Blocked("model_response","本轮没有有效模型响应")
                        packet["_observation_archive"] = packet["trace"].pop("_observation_archive",[])
                        answer = packet["assistant_text"]
                        journal.add("turn_finished",entry="readonly_runtime",entry_verified=True,
                                    turn=number,conversation=conversation,input=question,answer=answer,
                                    record={"result":packet},seconds=round(time.monotonic()-started,3))
                        history.extend(({"role":"user","content":question},{"role":"assistant","content":answer}))
                        checkpoint()
                    finally:
                        ACTIVE_RUN.reset(marker)
