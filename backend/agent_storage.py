"""Persistent messages, runs and events in the existing account database."""
from datetime import datetime, timezone
import json
from uuid import uuid4

from travel_state_app import Conflict, NotFound

from .agent import memory
from .agent.chat_conditions import quote_changes
from .agent.dates import clock as travel_clock


def now():
    return datetime.now(timezone.utc).isoformat()


def encode(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def migrate_chat(db):
    db.execute("""
        CREATE TABLE messages (
            id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL REFERENCES conversations(id),
            role TEXT NOT NULL CHECK(role IN ('user', 'assistant')), content TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)
    db.execute("CREATE INDEX idx_messages_conversation ON messages(conversation_id, created_at, id)")
    db.execute("""
        CREATE TABLE runs (
            id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL REFERENCES conversations(id),
            owner_id TEXT NOT NULL REFERENCES accounts(owner_id),
            message_id TEXT NOT NULL REFERENCES messages(id),
            client_request_id TEXT NOT NULL, request_text TEXT NOT NULL,
            state TEXT NOT NULL, created_at TEXT NOT NULL, result_json TEXT,
            UNIQUE(owner_id, conversation_id, client_request_id)
        )
    """)
    db.execute("CREATE INDEX idx_runs_conversation ON runs(conversation_id, state)")
    db.execute("""
        CREATE TABLE run_events (
            run_id TEXT NOT NULL REFERENCES runs(id), seq INTEGER NOT NULL,
            created_at TEXT NOT NULL, type TEXT NOT NULL, payload TEXT NOT NULL,
            PRIMARY KEY(run_id, seq)
        )
    """)


def migrate_memory(db):
    db.execute("""CREATE TABLE conversation_state (
        conversation_id TEXT PRIMARY KEY REFERENCES conversations(id),
        version INTEGER NOT NULL, state_json TEXT NOT NULL
    )""")
    db.execute("ALTER TABLE messages ADD COLUMN uses_preferences INTEGER NOT NULL DEFAULT 0")
    db.execute("ALTER TABLE runs ADD COLUMN request_options TEXT")
    db.execute("ALTER TABLE runs ADD COLUMN memory_version INTEGER")
    db.execute("ALTER TABLE conversations ADD COLUMN deleted_at TEXT")
    db.execute("""CREATE TABLE preference_versions (
        owner_id TEXT PRIMARY KEY REFERENCES accounts(owner_id), version INTEGER NOT NULL
    )""")
    db.execute("""CREATE TABLE preference_audit (
        owner_id TEXT NOT NULL REFERENCES accounts(owner_id), version INTEGER NOT NULL,
        action TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY(owner_id, version)
    )""")


def migrate_choices(db):
    db.execute("""CREATE TABLE taxi_choice_contexts (
        id TEXT PRIMARY KEY,
        owner_id TEXT NOT NULL REFERENCES accounts(owner_id),
        conversation_id TEXT NOT NULL REFERENCES conversations(id),
        turn TEXT NOT NULL, expires_at REAL NOT NULL,
        args_json TEXT NOT NULL, options_json TEXT NOT NULL,
        chosen_id TEXT
    )""")
    db.execute("CREATE INDEX idx_taxi_choice_expiry ON taxi_choice_contexts(expires_at)")


def _read_state(db, conversation):
    row = db.execute("SELECT version, state_json FROM conversation_state WHERE conversation_id=?",
                     (conversation,)).fetchone()
    if row:
        return row["version"], json.loads(row["state_json"])
    state = memory.empty_state()
    for message in db.execute("""SELECT id, content, created_at FROM messages
            WHERE conversation_id=? AND role='user' ORDER BY created_at,id""", (conversation,)):
        memory.update(state, 0, message["content"], message["id"], message["created_at"], None)
    return 0, state


def _persist_state(db, conversation, version, state):
    if version == 0 and not db.execute("SELECT 1 FROM conversation_state WHERE conversation_id=?", (conversation,)).fetchone():
        db.execute("INSERT INTO conversation_state VALUES (?,?,?)", (conversation, 1, encode(state)))
    elif db.execute("UPDATE conversation_state SET version=?, state_json=? WHERE conversation_id=? AND version=?",
                    (version+1, encode(state), conversation, version)).rowcount != 1:
        raise Conflict()


def conversation_snapshot(repo, owner, conversation):
    with repo.connection() as db:
        _check_conversation(db, owner, conversation)
        version, state = _read_state(db, conversation)
        state["candidate_context_refs"] = [row for row in state["candidate_context_refs"] if datetime.fromisoformat(row["expires_at"]) > datetime.now(timezone.utc)]
        if state.get("selected_candidate") not in {row["id"] for row in state["candidate_context_refs"]}:
            state["selected_candidate"] = None
        state.pop("task_state", None)
        state.pop("url_provenance", None)
        return {"version": version, **state}


def delete_conversation(repo, owner, conversation):
    with repo.transaction() as db:
        _check_conversation(db, owner, conversation)
        rows = db.execute("SELECT id FROM runs WHERE conversation_id=? AND owner_id=? AND state='running'",
                          (conversation, owner)).fetchall()
        for row in rows:
            db.execute("UPDATE runs SET state='cancelled' WHERE id=?", (row["id"],))
            _event(db, row["id"], "run.cancelled", {})
        db.execute("DELETE FROM taxi_choice_contexts WHERE owner_id=? AND conversation_id=?", (owner, conversation))
        db.execute("UPDATE conversations SET deleted_at=? WHERE owner_id=? AND id=?", (now(), owner, conversation))
        return [row["id"] for row in rows]


def _event(db, run_id, event_type, payload):
    db.execute("""
        INSERT INTO run_events
        SELECT ?, COALESCE(MAX(seq), 0) + 1, ?, ?, ?
        FROM run_events WHERE run_id = ?
    """, (run_id, now(), event_type, encode(payload), run_id))


def _check_conversation(db, owner, conversation):
    if db.execute("SELECT 1 FROM conversations WHERE owner_id=? AND id=? AND deleted_at IS NULL",
                  (owner, conversation)).fetchone() is None:
        raise NotFound()


def start(repo, owner, conversation, request_id, text, patch=None, trip_ref=None, reasoning_effort=None, skill=None):
    patch = memory.clean_patch(patch)
    options = {"form_patch": patch, "trip_ref": trip_ref}
    if reasoning_effort is not None:
        options["reasoning_effort"] = reasoning_effort
    if skill is not None:
        options["skill"] = skill
    request_options = encode(options) if any(value is not None for value in options.values()) else None
    with repo.transaction() as db:
        _check_conversation(db, owner, conversation)
        old = db.execute("""
            SELECT id, message_id, request_text, request_options FROM runs
            WHERE owner_id=? AND conversation_id=? AND client_request_id=?
        """, (owner, conversation, request_id)).fetchone()
        if old is not None:
            if old["request_text"] != text or (json.loads(old["request_options"]) if old["request_options"] else None) != (options if request_options else None):
                raise Conflict()
            return old["id"], old["message_id"], None
        if db.execute("SELECT 1 FROM runs WHERE owner_id=? AND conversation_id=? AND state='running'",
                      (owner, conversation)).fetchone():
            raise Conflict()
        previous = db.execute("""
            SELECT role, content, created_at FROM messages WHERE conversation_id=? AND uses_preferences=0
              AND NOT EXISTS (SELECT 1 FROM runs WHERE runs.message_id=messages.id AND runs.state='cancelled')
            ORDER BY created_at DESC, id DESC LIMIT 12
        """, (conversation,)).fetchall()
        message_id, run_id = "m_" + uuid4().hex, "r_" + uuid4().hex
        stamp = travel_clock().astimezone(timezone.utc).isoformat()
        version, state = _read_state(db, conversation)
        if trip_ref is not None:
            item = memory.attached_trip(repo, db, owner, trip_ref)
            if state.get("trip_ref") != item:
                state["proposal"] = {}
                state["candidate_context_refs"] = []
                state.pop("revision_flow",None)
            state["trip_ref"] = item
        previous_question = state.get("pending_question")
        waiting_choice = state.get("waiting_choice")
        previous_slots = memory.slot_values(state)
        memory.update(state, version, text, message_id, stamp, patch)
        clock = datetime.fromisoformat(stamp)
        changed_quotes = quote_changes(text, state, previous_question, clock, previous_slots)
        if changed_quotes:
            versions = state.setdefault("quote_context_versions", {})
            for kind in changed_quotes:
                versions[kind] = version + 1
        if waiting_choice and waiting_choice.get("status") == "waiting":
            index = memory.selection_index(text)
            expired = datetime.fromisoformat(waiting_choice["expires_at"]) <= clock
            if "taxi" in changed_quotes and waiting_choice["task"] == "taxi_quote":
                state["waiting_choice"] = {"task": waiting_choice["task"], "status": "invalidated"}
                db.execute("DELETE FROM taxi_choice_contexts WHERE id=? AND owner_id=? AND conversation_id=?",
                           (waiting_choice["context_id"], owner, conversation))
            elif expired:
                state["waiting_choice"] = {**waiting_choice, "status": "expired"}
            elif index is None:
                state["waiting_choice"] = {**waiting_choice, "status": "dismissed"}
            elif 1 <= index <= len(waiting_choice["options"]):
                state["waiting_choice"] = {**waiting_choice, "status": "consumed",
                                           "selected_id": waiting_choice["options"][index - 1]["id"],
                                           "consumed_by": run_id}
        _persist_state(db, conversation, version, state)
        db.execute("INSERT INTO messages(id,conversation_id,role,content,created_at) VALUES (?, ?, 'user', ?, ?)",
                   (message_id, conversation, text, stamp))
        db.execute("""INSERT INTO runs (id, conversation_id, owner_id, message_id, client_request_id,
                   request_text, state, created_at, result_json, request_options, memory_version)
                   VALUES (?, ?, ?, ?, ?, ?, 'running', ?, NULL, ?, ?)""",
                   (run_id, conversation, owner, message_id, request_id, text, stamp, request_options, version+1))
        _event(db, run_id, "run.started", {"reasoning_effort": reasoning_effort} if reasoning_effort is not None else {})
        return run_id, message_id, {"previous_question": previous_question, "history": [dict(row) for row in reversed(previous)],
                                    "state": {"version": version+1, **state}, "reasoning_effort": reasoning_effort,
                                    "skill": skill, "previous_choice": waiting_choice, "turn_at": stamp,
                                    "conversation_id": conversation}


def regenerate(repo, owner, run_id, request_id):
    """Start a fresh run for an existing question without a second user message or form submit."""
    if not isinstance(request_id, str) or not 1 <= len(request_id.strip()) <= 128:
        raise ValueError("invalid request id")
    request_id = request_id.strip()
    with repo.transaction() as db:
        source = _owned_run(db, owner, run_id)
        if source["state"] == "running":
            raise Conflict()
        conversation = source["conversation_id"]
        if db.execute("""SELECT 1 FROM runs WHERE owner_id=? AND conversation_id=?
                       AND client_request_id=?""", (owner, conversation, request_id)).fetchone():
            raise Conflict()
        if db.execute("SELECT 1 FROM runs WHERE owner_id=? AND conversation_id=? AND state='running'",
                      (owner, conversation)).fetchone():
            raise Conflict()
        question = db.execute("SELECT content, created_at FROM messages WHERE id=? AND conversation_id=?",
                              (source["message_id"], conversation)).fetchone()
        if question is None:
            raise NotFound()
        previous = db.execute("""
            SELECT role, content, created_at FROM messages WHERE conversation_id=? AND uses_preferences=0
              AND NOT EXISTS (SELECT 1 FROM runs WHERE runs.message_id=messages.id AND runs.state='cancelled')
              AND (created_at < ? OR (created_at = ? AND id < ?))
            ORDER BY created_at DESC, id DESC LIMIT 12
        """, (conversation, question["created_at"], question["created_at"], source["message_id"])).fetchall()
        options = json.loads(source["request_options"]) if source["request_options"] else {}
        version, state = _read_state(db, conversation)
        state.pop("pending_question", None)
        new_id = "r_" + uuid4().hex
        stamp = travel_clock().astimezone(timezone.utc).isoformat()
        db.execute("""INSERT INTO runs (id, conversation_id, owner_id, message_id, client_request_id,
                   request_text, state, created_at, result_json, request_options, memory_version)
                   VALUES (?, ?, ?, ?, ?, ?, 'running', ?, NULL, ?, ?)""",
                   (new_id, conversation, owner, source["message_id"], request_id,
                    source["request_text"], stamp, source["request_options"], version))
        _event(db, new_id, "run.started",
               {"regenerated_from": run_id, **({"reasoning_effort": options["reasoning_effort"]}
                                               if options.get("reasoning_effort") is not None else {})})
        return new_id, {"conversation_id": conversation, "question": source["request_text"],
                        "message_id": source["message_id"],
                        "history": [dict(row) for row in reversed(previous)],
                        "state": {"version": version, **state},
                        "reasoning_effort": options.get("reasoning_effort"), "skill": options.get("skill"), "turn_at": stamp}


def _public_result(encoded):
    if not encoded:
        return None
    result = json.loads(encoded)
    if isinstance(result, dict):
        result.pop("_observation_archive", None)
    return result


def runs(repo, owner, conversation, limit=20):
    with repo.connection() as db:
        _check_conversation(db, owner, conversation)
        rows = db.execute("""
            SELECT id, message_id, state, created_at, result_json FROM runs
            WHERE owner_id=? AND conversation_id=?
            ORDER BY created_at DESC, rowid DESC LIMIT ?
        """, (owner, conversation, limit)).fetchall()
    return {"items": [{"run_id": row["id"], "message_id": row["message_id"], "state": row["state"],
                       "created_at": row["created_at"],
                       "result": _public_result(row["result_json"])}
                      for row in rows]}


def event(repo, owner, run_id, event_type, payload):
    with repo.transaction() as db:
        if db.execute("SELECT 1 FROM runs WHERE owner_id=? AND id=? AND state='running'",
                      (owner, run_id)).fetchone():
            _event(db, run_id, event_type, payload)


def _owned_run(db, owner, run_id):
    row = db.execute("""SELECT runs.* FROM runs JOIN conversations ON conversations.id=runs.conversation_id
                     WHERE runs.owner_id=? AND runs.id=? AND conversations.deleted_at IS NULL""",
                     (owner, run_id)).fetchone()
    if row is None:
        raise NotFound()
    return row


def _cancel_trace(db, run_id):
    model_turns = {}
    tools = {}
    rows = db.execute("""SELECT type, payload FROM run_events WHERE run_id=? AND type IN
                         ('model.started', 'model.responded', 'tool.started', 'tool.finished') ORDER BY seq""", (run_id,))
    for row in rows:
        payload = json.loads(row["payload"])
        event_type = row["type"]
        if event_type == "tool.started":
            tools[payload["call_id"]] = None
        elif event_type == "tool.finished":
            tools.pop(payload.get("id"), None)
        else:
            key = payload.get("step"), payload.get("attempt")
            if event_type == "model.started":
                model_turns[key] = {"step": key[0], "attempt": key[1]}
            else:
                model_turns.pop(key, None)
    return {"stop_reason": "cancelled", "in_flight_cancelled": {
        "tool_call_ids": list(tools), "model_decisions": list(model_turns.values())}}


def finish(repo, owner, run_id, state, result=None):
    with repo.transaction() as db:
        row = _owned_run(db, owner, run_id)
        if row["state"] != "running":
            return row["state"]
        revision_flow = result.pop("_revision_flow",None) if isinstance(result,dict) else None
        travel_query = result.pop("_travel_query", None) if isinstance(result, dict) else None
        waiting_choice = result.pop("_waiting_choice", None) if isinstance(result, dict) else None
        task_state = result.pop("_task_state", None) if isinstance(result, dict) else None
        web_sources = result.pop("_url_provenance", None) if isinstance(result, dict) else None
        archive = result.pop("_observation_archive", None) if isinstance(result, dict) else None
        stored = {**result, "_observation_archive": archive} if archive else result
        db.execute("UPDATE runs SET state=?, result_json=? WHERE owner_id=? AND id=?",
                   (state, encode(stored) if stored is not None else None, owner, run_id))
        if result and result.get("assistant_text"):
            db.execute("""INSERT INTO messages(id,conversation_id,role,content,created_at,uses_preferences)
                       VALUES (?, ?, 'assistant', ?, ?, ?)""",
                       ("m_" + uuid4().hex, row["conversation_id"], result["assistant_text"], now(),
                        int(bool(result.get("trace", {}).get("authorized_preference_count")))))
        if state in {"completed","needs_input","partial"} and row["memory_version"] is not None:
            version, snapshot = _read_state(db, row["conversation_id"])
            if version == row["memory_version"]:
                if travel_query is not None:
                    snapshot["travel_query"] = travel_query
                    if reference := travel_query.get("weather_reference"):
                        snapshot["weather_reference"] = reference
                    if travel_query.get("kind") == "plan":
                        snapshot["has_plan_context"] = True
                if task_state is not None and task_state["version"] == version:
                    snapshot["task_state"] = task_state
                if web_sources is not None:
                    snapshot["url_provenance"] = web_sources
                if waiting_choice is not None:
                    snapshot["waiting_choice"] = waiting_choice
                if revision_flow is not None:
                    if snapshot.get("trip_ref") and revision_flow.get("revision"):
                        snapshot["trip_ref"] = memory.attached_trip(repo,db,owner,{
                            "trip_id":snapshot["trip_ref"]["trip_id"], "revision":revision_flow.pop("revision")})
                    snapshot["revision_flow"] = revision_flow
                snapshot["pending_question"] = ({"text": result["assistant_text"], "run_id": run_id,
                                                  **({"field": result["result"]["field"]} if result.get("result", {}).get("field") else {})}
                                                if state == "needs_input" and not result.get("trace", {}).get("authorized_preference_count") else None)
                db.execute("UPDATE conversation_state SET state_json=? WHERE conversation_id=? AND version=?",
                           (encode(snapshot), row["conversation_id"], version))
        terminal = {"result": result} if result is not None else {}
        if state == "cancelled":
            terminal["trace"] = _cancel_trace(db, run_id)
        _event(db, run_id, "run." + state, terminal)
        return state


def interrupt_running(repo):
    with repo.transaction() as db:
        for row in db.execute("SELECT id FROM runs WHERE state='running'").fetchall():
            db.execute("UPDATE runs SET state='interrupted' WHERE id=?", (row["id"],))
            _event(db, row["id"], "run.interrupted", {})


def is_running(repo, owner, run_id):
    with repo.connection() as db:
        return _owned_run(db, owner, run_id)["state"] == "running"


def run_snapshot(repo, owner, run_id, after=0):
    with repo.connection() as db:
        row = _owned_run(db, owner, run_id)
        events = db.execute("""
            SELECT seq, created_at, type, payload FROM run_events
            WHERE run_id=? AND seq>? ORDER BY seq
        """, (run_id, after)).fetchall()
    return ({"run_id": run_id, "state": row["state"], "message_id": row["message_id"],
             "result": _public_result(row["result_json"])},
            [{**dict(event), "run_id": run_id, "payload": json.loads(event["payload"])} for event in events])


def messages(repo, owner, conversation, limit, cursor):
    with repo.connection() as db:
        _check_conversation(db, owner, conversation)
        params = [conversation]
        boundary = ""
        if cursor:
            row = db.execute("SELECT created_at FROM messages WHERE conversation_id=? AND id=?",
                             (conversation, cursor)).fetchone()
            if row is None:
                raise ValueError("invalid message cursor")
            boundary = "AND (created_at < ? OR (created_at = ? AND id < ?))"
            params.extend((row["created_at"], row["created_at"], cursor))
        params.append(limit + 1)
        rows = db.execute(f"""
            SELECT id, role, content, created_at FROM messages WHERE conversation_id=? {boundary}
            ORDER BY created_at DESC, id DESC LIMIT ?
        """, params).fetchall()
    return {"items": [dict(row) for row in reversed(rows[:limit])],
            "next_cursor": rows[limit - 1]["id"] if len(rows) > limit else None}


def preferences(repo, owner):
    with repo.connection() as db:
        return memory.preference_snapshot(repo, db, owner)


def preference_enabled(repo, owner):
    from travel_state_app import TravelApplication
    with repo.connection() as db:
        return TravelApplication._consent(db, owner).can_read
