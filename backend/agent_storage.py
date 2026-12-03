"""Persistent messages, runs and events in the existing account database."""
from datetime import datetime, timezone
import json
import re
from uuid import uuid4

from travel_state_app import Conflict, NotFound

from . import structured_tasks
from .agent import memory, task_handoff
from .agent.chat_conditions import absolute_dates, quote_changes
from .agent.dates import clock as travel_clock
from .agent.journey import NUMERIC_INPUT_FIELDS, numeric_answer
from .agent.knowledge import NAME as KNOWLEDGE_NAME, PLACE_NAME
from .tools.model_probe import _question_urls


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


class MapSelectionBusy(Conflict):
    pass


def _map_selection(state):
    return state.get("map_selection", {"version": 0, "origin": None, "destination": None,
                                       "active_point_id": None, "updated_at": None})


def _include_confirmed_map_points(state):
    """Expose the saved endpoint labels and addresses in the run's copy of the conversation."""
    selection = state.pop("map_selection", None) or {}
    points = {}
    for side in ("origin", "destination"):
        point = selection.get(side)
        if point and point.get("confirmed_at"):
            points[side] = {"label": point["label"], "address": point["address"]}
    if points:
        state["confirmed_map_points"] = points


def save_map_selection(repo, owner, conversation, expected_version, selection):
    with repo.transaction() as db:
        _check_conversation(db, owner, conversation)
        version, state = _read_state(db, conversation)
        if version != expected_version:
            raise Conflict()
        # Advancing the conversation version must not invalidate finish() for a live run.
        if db.execute("""SELECT 1 FROM runs WHERE owner_id=? AND conversation_id=? AND state='running'""",
                      (owner, conversation)).fetchone():
            raise MapSelectionBusy()
        stamp = now()
        saved = {"version": _map_selection(state)["version"] + 1, "updated_at": stamp,
                 "active_point_id": selection["active_point_id"]}
        for side in ("origin", "destination"):
            point = selection[side]
            saved[side] = {**point, "confirmed_at": stamp} if point is not None else None
        state["map_selection"] = saved
        _persist_state(db, conversation, version, state)
        return {"version": version + 1, "map_selection": saved}


def conversation_snapshot(repo, owner, conversation):
    with repo.connection() as db:
        _check_conversation(db, owner, conversation)
        version, state = _read_state(db, conversation)
        state["candidate_context_refs"] = [row for row in state["candidate_context_refs"] if datetime.fromisoformat(row["expires_at"]) > datetime.now(timezone.utc)]
        if state.get("selected_candidate") not in {row["id"] for row in state["candidate_context_refs"]}:
            state["selected_candidate"] = None
        state.pop("trip_archive", None)
        state.pop("prior_trip", None)
        state.pop("scope_note", None)
        state.pop("task_state", None)
        state.pop("url_provenance", None)
        from backend.agent.form_queries import active_groups, current
        state.pop("selected_query_ref", None)
        selected = state.get("selected_query_candidate")
        if not selected or not any(g.get("query_id") == selected["query_id"] and current(g, travel_clock().isoformat())
                                  and g.get("selected_candidate_id") == selected["candidate_id"]
                                  for g in active_groups(state)):
            state["selected_query_candidate"] = None
        stamp = travel_clock().isoformat()
        waiting = state.get("waiting_choice") or {}
        if waiting.get("status") == "waiting" and datetime.fromisoformat(waiting["expires_at"]) <= datetime.fromisoformat(stamp):
            state["waiting_choice"] = {**waiting, "status": "expired"}
        states = {}
        for key, item in task_handoff.scoped(state).items():
            value = task_handoff.status(item, state, stamp)
            if value == "submitted" and item.get("message_id"):
                latest = db.execute("""SELECT state FROM runs WHERE conversation_id=? AND message_id=?
                                       ORDER BY rowid DESC LIMIT 1""", (conversation, item["message_id"])).fetchone()
                if latest and latest["state"] in {"failed", "interrupted", "cancelled"}:
                    value = "cancelled" if latest["state"] == "cancelled" else "failed"
            states[key] = value
        state["map_selection"] = _map_selection(state)
        state["suggestion_states"] = states
        state.pop("form_suggestions", None)
        state.pop("structured_results", None)
        return {"version": version, **state}


def cancel_suggestion(repo, owner, conversation, sid):
    with repo.transaction() as db:
        _check_conversation(db, owner, conversation)
        version, state = _read_state(db, conversation)
        item = task_handoff.scoped(state).get(sid)
        if not item or item["status"] == "submitted":
            raise Conflict()
        task_handoff.cancel(state, sid)
        db.execute("UPDATE conversation_state SET state_json=? WHERE conversation_id=? AND version=?",
                   (encode(state), conversation, version))
        return {"status": "cancelled"}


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


def _turn_history(db, conversation, anchor, before=None):
    rows = db.execute("""
        SELECT id, role, content, created_at FROM messages
        WHERE conversation_id=? AND uses_preferences=0
          AND rowid >= COALESCE((SELECT rowid FROM messages WHERE id=?), 0)
          AND (? IS NULL OR rowid < (SELECT rowid FROM messages WHERE id=?))
          AND NOT EXISTS (
              SELECT 1 FROM runs AS cancelled
              WHERE cancelled.conversation_id=messages.conversation_id
                AND cancelled.message_id=messages.id AND cancelled.state='cancelled'
                AND NOT EXISTS (
                    SELECT 1 FROM runs AS successful
                    WHERE successful.conversation_id=messages.conversation_id AND successful.message_id=messages.id
                      AND successful.state IN ('completed','needs_input','partial')
                      AND successful.result_json IS NOT NULL))
          AND NOT EXISTS (
              SELECT 1 FROM runs WHERE runs.conversation_id=messages.conversation_id
                AND messages.role='assistant'
                AND json_extract(runs.result_json, '$._history_only_message_id')=messages.id)
        ORDER BY rowid DESC LIMIT 12
    """, (conversation, anchor, before, before)).fetchall()
    return [dict(row) for row in reversed(rows)]


def _notes_from_last_turn(db, owner, conversation, history):
    if not history or history[-1]["role"] != "assistant":
        return []
    last_user = next((row.get("id") for row in reversed(history) if row["role"] == "user"), None)
    if not last_user:
        return []
    previous = db.execute("""SELECT result_json FROM runs WHERE owner_id=? AND conversation_id=?
                             AND message_id=? AND state IN ('completed','needs_input','partial')
                             AND result_json IS NOT NULL ORDER BY rowid DESC LIMIT 1""",
                          (owner, conversation, last_user)).fetchone()
    if previous is None:
        return []
    result = json.loads(previous["result_json"])
    text = history[-1]["content"]
    if text != result.get("assistant_text"):
        return []
    citations = set(result.get("evidence_ids", ()))
    urls = set(_question_urls(text))
    if not citations or not urls:
        return []

    # A follow-up can cite a receipt from an earlier visible turn without calling the tool again.
    source_ids = {ref.rpartition("-e")[0] for ref in citations}
    placeholders = ",".join("?" for _ in source_ids)
    sources = db.execute(f"""SELECT message_id, result_json FROM runs
                             WHERE owner_id=? AND conversation_id=? AND id IN ({placeholders})
                               AND state IN ('completed','needs_input','partial') AND result_json IS NOT NULL
                             ORDER BY rowid DESC""", (owner, conversation, *sorted(source_ids)))
    visible_users = {row["id"] for row in history if row["role"] == "user"}
    visible_replies = {row["content"] for row in history if row["role"] == "assistant"}
    notes = {}
    for row in sources:
        source = json.loads(row["result_json"])
        source_text = source.get("assistant_text")
        if row["message_id"] not in visible_users or source_text not in visible_replies:
            continue
        source_citations = citations.intersection(source.get("evidence_ids", ()))
        source_urls = urls.intersection(_question_urls(source_text))
        for tool in source.get("trace", {}).get("tools", ()):
            ref = tool.get("observation_evidence_id")
            if tool.get("name") != KNOWLEDGE_NAME or tool.get("status") != "PASS" or ref not in source_citations:
                continue
            for hit in tool.get("observed", {}).get("hits", ()):
                url = hit.get("source_url")
                if hit.get("source_type") == "traveler_note" and url in source_urls:
                    notes.setdefault(url, {"source_url": url, "title": hit["title"], "excerpt": hit["excerpt"],
                                           "evidence_id": ref})
    return list(notes.values())[:4]


def _insert_run(db, owner, conversation, request_id, text, state, version, stamp,
                run_id, message_id, options, reasoning_effort, receipt=None, message_text=None):
    _persist_state(db, conversation, version, state)
    db.execute("INSERT INTO messages(id,conversation_id,role,content,created_at) VALUES (?, ?, 'user', ?, ?)",
               (message_id, conversation, text if message_text is None else message_text, stamp))
    db.execute("""INSERT INTO runs (id, conversation_id, owner_id, message_id, client_request_id,
               request_text, state, created_at, result_json, request_options, memory_version)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
               (run_id, conversation, owner, message_id, request_id, text,
                "completed" if receipt else "running", stamp, encode(receipt) if receipt else None,
                encode(options) if any(value is not None for value in options.values()) else None, version+1))
    _event(db, run_id, "run.started", {"reasoning_effort": reasoning_effort} if reasoning_effort is not None else {})
    if receipt:
        db.execute("INSERT INTO messages(id,conversation_id,role,content,created_at) VALUES (?, ?, 'assistant', ?, ?)",
                   ("m_" + uuid4().hex, conversation, receipt["assistant_text"], now()))
        _event(db, run_id, "run.completed", {"result": receipt})


def start(repo, owner, conversation, request_id, text, patch=None, trip_ref=None, reasoning_effort=None, skill=None,
          task_request=None, result_action=None, expected_version=None, suggestion_id=None, *,
          verified_form=False, capture_only=False, choice_action=None):
    patch = memory.clean_patch(patch)
    options = {"form_patch": patch, "trip_ref": trip_ref}
    if suggestion_id:
        options["suggestion_id"] = suggestion_id
    if task_request is not None:
        options["task_request"] = task_request
    if result_action is not None:
        options["result_action"] = result_action
    if choice_action is not None:
        options["choice_action"] = choice_action
    if reasoning_effort is not None:
        options["reasoning_effort"] = reasoning_effort
    if skill is not None:
        options["skill"] = skill
    with repo.transaction() as db:
        _check_conversation(db, owner, conversation)
        old = db.execute("""
            SELECT id, message_id, request_text, request_options FROM runs
            WHERE owner_id=? AND conversation_id=? AND client_request_id=?
        """, (owner, conversation, request_id)).fetchone()
        if old is not None:
            previous_options = json.loads(old["request_options"] or "{}")
            previous_options.pop("task_snapshot", None)
            previous_options.pop("submission_only", None)
            previous_options.pop("_turn_input", None)
            incoming = {key: value for key, value in options.items() if value is not None}
            prior_request = {key: value for key, value in previous_options.items() if value is not None}
            if old["request_text"] != text or prior_request != incoming:
                raise Conflict()
            return old["id"], old["message_id"], None
        if db.execute("SELECT 1 FROM runs WHERE owner_id=? AND conversation_id=? AND state='running'",
                      (owner, conversation)).fetchone():
            raise Conflict()
        message_id, run_id = "m_" + uuid4().hex, "r_" + uuid4().hex
        stamp = travel_clock().astimezone(timezone.utc).isoformat()
        version, state = _read_state(db, conversation)
        if expected_version is not None and version != expected_version:
            raise Conflict()
        clicked = None
        clicked_index = None
        if choice_action:
            waiting = state.get("waiting_choice") or {}
            if (expected_version is None or waiting.get("status") != "waiting"
                    or waiting.get("run_id") != choice_action["run_id"]
                    or datetime.fromisoformat(waiting["expires_at"]) <= datetime.fromisoformat(stamp)):
                raise Conflict()
            clicked_index, clicked = next(((i, item) for i, item in enumerate(waiting["options"], 1)
                                           if item["id"] == choice_action["candidate_id"]), (None, None))
            if clicked is None:
                raise ValueError("candidate does not belong to the waiting choice")
        input_text = "" if clicked else text
        attached = memory.attached_trip(repo, db, owner, trip_ref) if trip_ref is not None else None
        if expected_version is not None and attached:
            current_ref = state.get("trip_ref") or {}
            if (current_ref or suggestion_id) and any(
                    attached[key] != current_ref.get(key) for key in ("trip_id", "revision")):
                raise Conflict()
        if verified_form:
            task_snapshot = structured_tasks.build_task_snapshot(task_request, version, now(), state.get("trip_context_id", 1))
            options["task_snapshot"] = task_snapshot
        if capture_only:
            if suggestion_id:
                item = task_handoff.scoped(state).get(suggestion_id)
                if (not item or item["task_type"] != task_request["task_type"]
                        or task_handoff.status(item, state, stamp) != "ready"):
                    raise Conflict()
                item.update(status="submitted", message_id=message_id, query_id=run_id)
            options["submission_only"] = True
            receipt = {"assistant_text": "任务条件已确认并保存，尚未执行查询。",
                       "result": {"kind": "task_submission", "task_type": task_request["task_type"],
                                  "submission_status": "recorded"}}
            if suggestion_id:
                receipt["result"]["suggestion_id"] = suggestion_id
            _insert_run(db, owner, conversation, request_id, text, state, version, stamp,
                        run_id, message_id, options, reasoning_effort, receipt)
            return run_id, message_id, None
        old_ref = state.get("trip_ref") or {}
        old_trip = old_ref.get("trip_id")
        archive = state.pop("trip_archive", {})
        legacy = state.pop("prior_trip", None)
        if legacy:
            archive["1"] = legacy
        active = state.setdefault("trip_context_id", 2 if legacy else 1)
        current = {"slots": state["slots"], "updated_at": state.get("trip_updated_at"),
                   "trip_ref": {k: old_ref[k] for k in ("trip_id", "revision")} if old_trip else None}
        entries = {int(k): v for k, v in archive.items()}
        entries[active] = current
        previous_id = state.get("previous_trip_id", 1 if legacy else None)
        previous_scope = (state.get("pending_question") or {}).get("field") == "trip_scope"
        note = state.pop("scope_note", None) if previous_scope else None
        matches = memory.trip_reference(input_text, entries, active, previous_id)
        new_trip = memory.starts_trip(input_text) and not matches
        if not current["slots"] and not old_trip and (not version or (
                "map_selection" in state and not db.execute(
                    "SELECT 1 FROM messages WHERE conversation_id=? AND role='user' LIMIT 1",
                    (conversation,)).fetchone())):
            new_trip = False  # The first declaration already belongs to the initial context.
            if matches == [] and memory.starts_trip(input_text):
                matches = None
        clarification = matches is not None and len(matches) != 1 and not new_trip
        scope_question = None
        if clarification:
            labels = []
            for i in sorted(matches):
                slots = entries[i]["slots"]
                hints = [str(slots[k]["value"]) for k in ("旅行时段", "同行关系", "同行需求") if k in slots]
                labels.append(f"第{i}趟" + ("·" + "、".join(hints) if hints else ""))
            scope_question = ("你指的是哪一趟（" + "；".join(labels) + "）？" if labels else
                              "这段聊天里没有找到对应的旅行，你指的是哪一趟？")
        target = matches[0] if matches and len(matches) == 1 else active
        effective = f"{note}。{input_text}" if note and matches == [target] else input_text
        switching = new_trip or target != active or (old_trip and attached and attached["trip_id"] != old_trip)
        if switching:
            old_slots = state["slots"]
            archive[str(active)] = current
            map_selection = state.get("map_selection")
            state = memory.empty_state()
            if map_selection is not None:
                state["map_selection"] = map_selection
            state["previous_trip_id"] = active
            if target != active:
                restored = archive.pop(str(target))
                state["trip_context_id"] = target
                state["slots"] = restored["slots"]
                attached = memory.attached_trip(repo, db, owner, restored["trip_ref"]) if restored.get("trip_ref") else None
            else:
                state["trip_context_id"] = max(entries) + 1
                for label, fields in (("预算", ("budget_yuan", "budget_scope")), ("人数", ("travelers_total", "adults", "children", "child_ages")),
                                      ("天数", ("days",)), ("日期", ("start_date",))):
                    if re.search(rf"(?:沿用|照旧用)(?:上次的|之前的|原来的)?{label}|{label}(?:照旧|不变|沿用上次的)", text):
                        state["slots"].update({key: old_slots[key] for key in fields if key in old_slots})
            state["trip_start_message"] = message_id
            state["quote_context_versions"] = dict.fromkeys(("hotel", "taxi", "fare", "dining"), version + 1)
            db.execute("DELETE FROM taxi_choice_contexts WHERE owner_id=? AND conversation_id=?", (owner, conversation))
            if new_trip:
                attached = None
        if attached:
            if state.get("trip_ref") != attached:
                state["proposal"] = {}
                state["candidate_context_refs"] = []
                state.pop("revision_flow", None)
            if (old_ref.get("trip_id"), old_ref.get("revision")) != (attached["trip_id"], attached["revision"]):
                state.pop("structured_results", None)
                state.pop("selected_query_ref", None)
            state["trip_ref"] = attached
        if result_action is not None:
            from backend.agent.form_queries import resolve_action
            group, card = resolve_action(state, result_action, conversation, stamp)
            if not card or clarification:
                raise ValueError("expired or unavailable result")
        threshold = None if (task_request or result_action or clicked) else task_handoff.threshold_reply(state, text)
        if threshold:
            sid, minutes = threshold
            task_handoff.scoped(state)[sid]["rule"]["cutoff"] = minutes
        elif suggestion_id:
            item = task_handoff.scoped(state).get(suggestion_id)
            if (not item or not task_request or item["task_type"] != task_request["task_type"]
                    or task_handoff.status(item, state, stamp) != "ready" or expected_version is None):
                raise Conflict()
            item.update(status="submitted", message_id=message_id)
        elif not clicked and task_handoff.scoped(state) and not (result_action and result_action["action"] == "select"):
            if (skill or task_request or patch or clarification or
                    not task_handoff.discusses_selected_flight(state, conversation, stamp, text, result_action)):
                state.pop("form_suggestions", None)
        previous = [] if switching else _turn_history(db, conversation, state.get("trip_start_message"))
        if switching and note and matches == [target]:
            previous = [{"role": "user", "content": note, "created_at": stamp}]
        previous_question = state.get("pending_question")
        waiting_choice = state.get("waiting_choice")
        previous_slots = memory.slot_values(state)
        if clarification:
            state["scope_note"] = note or text
        elif task_request is None and not clicked:
            memory.update(state, version, effective, message_id, stamp, patch)
        clock = datetime.fromisoformat(stamp)
        changed_quotes = set() if clarification or task_request or clicked else quote_changes(effective, state, previous_question, clock, previous_slots)
        if changed_quotes:
            versions = state.setdefault("quote_context_versions", {})
            for kind in changed_quotes:
                versions[kind] = version + 1
        if changed_quotes or re.search(r"查.*(?:航班|高铁|车次|酒店)|(?:航班|车次|酒店).*重新查", input_text):
            state["candidate_context_refs"] = [o for o in state["candidate_context_refs"] if not o.get("category")]
            state.pop("review_options", None)
        pending_field = (previous_question or {}).get("field")
        ordinary_number = pending_field in NUMERIC_INPUT_FIELDS and numeric_answer(input_text) is not None
        index = clicked_index
        if not (clicked or ordinary_number):
            index = memory.selection_index(input_text, waiting_choice)
        if waiting_choice and waiting_choice.get("status") == "waiting":
            expired = datetime.fromisoformat(waiting_choice["expires_at"]) <= clock
            if clicked:
                state["waiting_choice"] = {**waiting_choice, "status": "consumed",
                                           "selected_id": clicked["id"], "consumed_by": run_id}
            elif "taxi" in changed_quotes and waiting_choice["task"] == "taxi_quote":
                state["waiting_choice"] = {"task": waiting_choice["task"], "status": "invalidated"}
                db.execute("DELETE FROM taxi_choice_contexts WHERE id=? AND owner_id=? AND conversation_id=?",
                           (waiting_choice["context_id"], owner, conversation))
            elif expired:
                state["waiting_choice"] = {**waiting_choice, "status": "expired"}
            elif (previous_question or {}).get("field") == "review_candidate" or (
                skill is None and memory.candidate_opinion(text, state, previous_question, stamp) is not None
            ):
                pass  # A read-only offer reference does not consume a taxi or POI selection.
            elif index is not None and 1 <= index <= len(waiting_choice["options"]):
                state["waiting_choice"] = {**waiting_choice, "status": "consumed",
                                           "selected_id": waiting_choice["options"][index - 1]["id"],
                                           "consumed_by": run_id}
        state["trip_archive"] = archive
        if not clarification:
            state["trip_updated_at"] = stamp
        model_state = {key: value for key, value in state.items()
                       if key not in {"trip_archive", "prior_trip", "scope_note"}}
        _include_confirmed_map_points(model_state)
        if notes := _notes_from_last_turn(db, owner, conversation, previous):
            model_state["previous_traveler_notes"] = notes
        snapshot = {"trip_scope_unclear": scope_question, "previous_question": previous_question, "history": previous,
                    "state": {"version": version+1, **model_state}, "reasoning_effort": reasoning_effort,
                    "skill": skill, "previous_choice": waiting_choice, "choice_index": index, "turn_at": stamp,
                    "conversation_id": conversation, "message_id": message_id,
                    "task_request": task_request, "result_action": result_action,
                    "suggestion_id": suggestion_id, "arrival_threshold": threshold}
        if clicked:
            display = f"选择{clicked['label']}" + (f"（{clicked['region']}）" if clicked.get("region") else "")
            snapshot.update(choice_action=choice_action, question=display)
        options["_turn_input"] = snapshot
        _insert_run(db, owner, conversation, request_id, text, state, version, stamp,
                    run_id, message_id, options, reasoning_effort, message_text=snapshot.get("question"))
        return run_id, message_id, snapshot


def _local_answer_available(db, conversation, text, options):
    if options.get("skill"):
        return False
    action = options.get("result_action")
    if options.get("task_request") or options.get("choice_action") or (action and action["action"] in ("select", "requery")):
        return True

    from .agent.chat_conditions import structured_parts
    from .agent.form_queries import flight_guidance, resolve_action, selected_result
    kind, _, companion = structured_parts(text)
    if kind and not companion and not action:
        return True
    _, state = _read_state(db, conversation)
    stamp = travel_clock().isoformat()
    if action:
        _, candidate = resolve_action(state, action, conversation, stamp)
    else:
        if response := task_handoff.threshold_reply(state, text):
            group, card = task_handoff.selected_flight(state, conversation, stamp)
            pending = task_handoff.scoped(state).get(response[0], {})
            if (group and pending.get("source_query") == group["query_id"]
                    and pending.get("candidate_id") == card["candidate_id"]):
                return True
        candidate, clarification = selected_result(state, text, stamp, conversation=conversation)
        if clarification:
            return True
    return bool(candidate and flight_guidance(text, candidate, state))


def can_send_without_model(repo, owner, conversation, text, options):
    with repo.connection() as db:
        _check_conversation(db, owner, conversation)
        return _local_answer_available(db, conversation, text, options)


def can_regenerate_without_model(repo, owner, run_id):
    with repo.connection() as db:
        source = _owned_run(db, owner, run_id)
        options = json.loads(source["request_options"] or "{}")
        return _local_answer_available(db, source["conversation_id"], source["request_text"], options)


def _legacy_turn_input(db, source, anchor, options, current_state):
    """Recover only data with a recorded source before the question on older runs."""
    conversation, message = source["conversation_id"], source["message_id"]
    state = memory.empty_state()
    state.update(trip_context_id=current_state.get("trip_context_id", 1), trip_start_message=anchor)
    for row in db.execute("""
        SELECT messages.id, messages.content, messages.created_at,
               original.request_options AS options, original.memory_version
        FROM messages LEFT JOIN runs AS original ON original.rowid=(
            SELECT rowid FROM runs WHERE message_id=messages.id ORDER BY rowid LIMIT 1)
        WHERE messages.conversation_id=? AND messages.role='user'
          AND messages.rowid BETWEEN COALESCE((SELECT rowid FROM messages WHERE id=?), 0)
                                 AND (SELECT rowid FROM messages WHERE id=?)
          AND (messages.id=? OR original.state IS NULL OR original.state!='cancelled'
               OR EXISTS (SELECT 1 FROM runs WHERE message_id=messages.id
                           AND state IN ('completed','needs_input','partial') AND result_json IS NOT NULL))
        ORDER BY messages.rowid
    """, (conversation, anchor, message, message)):
        saved = json.loads(row["options"] or "{}")
        if not (saved.get("task_request") or saved.get("choice_action")):
            version = row["memory_version"]
            form = saved.get("form_patch") if version is not None else None
            memory.update(state, version - 1 if version is not None else 0,
                          row["content"], row["id"], row["created_at"], form)
    if options.get("trip_ref") and all(
            (current_state.get("trip_ref") or {}).get(key) == value for key, value in options["trip_ref"].items()):
        state["trip_ref"] = current_state["trip_ref"]
    return {"state": {"version": source["memory_version"] or 0, **state},
            "history": _turn_history(db, conversation, anchor, before=message),
            "turn_at": db.execute("SELECT created_at FROM messages WHERE id=?", (message,)).fetchone()[0],
            "reasoning_effort": options.get("reasoning_effort"), "skill": options.get("skill"),
            "task_request": options.get("task_request"), "result_action": options.get("result_action"),
            "suggestion_id": options.get("suggestion_id")}


def regenerate(repo, owner, run_id, request_id, *, execute_structured_fixtures=False):
    """Start a fresh run for an existing question without a second user message or form submit."""
    if not isinstance(request_id, str) or not 1 <= len(request_id.strip()) <= 128:
        raise ValueError("invalid request id")
    request_id = request_id.strip()
    with repo.transaction() as db:
        source = _owned_run(db, owner, run_id)
        options = json.loads(source["request_options"] or "{}")
        task = options.get("task_request") or {}
        if (source["state"] == "running" or options.get("submission_only") or options.get("choice_action")
                or (task.get("task_type") in structured_tasks.CONFIRMED_QUERY_TASKS
                    and not execute_structured_fixtures)):
            raise Conflict()
        conversation = source["conversation_id"]
        duplicate = db.execute("""SELECT id, message_id, request_options FROM runs
                                  WHERE owner_id=? AND conversation_id=? AND client_request_id=?""",
                               (owner, conversation, request_id)).fetchone()
        if duplicate:
            saved = json.loads(duplicate["request_options"] or "{}")
            if saved.get("_regenerated_from") != run_id:
                raise Conflict()
            return duplicate["id"], {"message_id": duplicate["message_id"], "already_started": True}
        if db.execute("SELECT 1 FROM runs WHERE owner_id=? AND conversation_id=? AND state='running'",
                      (owner, conversation)).fetchone():
            raise Conflict()
        version, state = _read_state(db, conversation)
        anchor = state.get("trip_start_message")
        if anchor and db.execute("SELECT 1 FROM messages WHERE id=? AND rowid < (SELECT rowid FROM messages WHERE id=?)",
                                 (source["message_id"], anchor)).fetchone():
            raise Conflict()
        latest = db.execute("""SELECT id FROM messages WHERE conversation_id=? AND role='user'
                               ORDER BY rowid DESC LIMIT 1""", (conversation,)).fetchone()
        saved_input = options.get("_turn_input") or _legacy_turn_input(db, source, anchor, options, state)
        if saved_input["state"].get("trip_context_id", 1) != state.get("trip_context_id", 1):
            raise Conflict()
        from backend.agent.form_queries import resolve_action, trip_scope
        active = bool(latest and latest["id"] == source["message_id"]
                      and saved_input["state"]["version"] == version
                      and trip_scope(saved_input["state"]) == trip_scope(state))
        stamp = travel_clock().astimezone(timezone.utc).isoformat()
        if action := options.get("result_action"):
            if (action["action"] == "requery" and not active
                    or resolve_action(state, action, conversation, stamp)[1] is None):
                raise Conflict()
        suggestion_id = options.get("suggestion_id")
        if suggestion_id:
            item = task_handoff.scoped(state).get(suggestion_id)
            if (not active or not item or item["status"] != "submitted" or
                    task_handoff.status({**item, "status": "ready"}, state, travel_clock().isoformat()) != "ready"):
                raise Conflict()
        historical = (json.loads(source["result_json"] or "{}").get("result") or {})
        if historical.get("kind") == "structured_task" and historical.get("query_id"):
            if (historical.get("trip_ref") != trip_scope(state)
                    or historical.get("trip_context_id", 1) != state.get("trip_context_id", 1)):
                raise Conflict()
        new_id = "r_" + uuid4().hex
        options.update(_regenerated_from=run_id, _turn_input=saved_input)
        db.execute("""INSERT INTO runs (id, conversation_id, owner_id, message_id, client_request_id,
                   request_text, state, created_at, result_json, request_options, memory_version)
                   VALUES (?, ?, ?, ?, ?, ?, 'running', ?, NULL, ?, ?)""",
                   (new_id, conversation, owner, source["message_id"], request_id,
                    source["request_text"], stamp, encode(options), version if active else None))
        _event(db, new_id, "run.started",
               {"regenerated_from": run_id, **({"reasoning_effort": options["reasoning_effort"]}
                                               if options.get("reasoning_effort") is not None else {})})
        source_time = datetime.fromisoformat(saved_input.get("turn_at") or source["created_at"])
        question = source["request_text"]
        replay_state = dict(saved_input["state"])
        refs = [item for item in replay_state.get("candidate_context_refs", ())
                if datetime.fromisoformat(item["expires_at"]) > datetime.fromisoformat(stamp)]
        replay_state["candidate_context_refs"] = refs
        if replay_state.get("selected_candidate") not in {item["id"] for item in refs}:
            replay_state["selected_candidate"] = None
        return new_id, {**saved_input, "conversation_id": conversation, "question": question,
                        "execution_question": absolute_dates(question, source_time),
                        "state": replay_state,
                        "message_id": source["message_id"], "turn_at": stamp, "force_refresh": True,
                        "historical_replay": not active}


def _public_result(encoded):
    if not encoded:
        return None
    result = json.loads(encoded)
    if isinstance(result, dict):
        result.pop("_observation_archive", None)
        result.pop("_history_only_message_id", None)
        result.pop("_choice_task", None)
    return result


def completed_query(repo, owner, conversation, query_id):
    """Load the original completed reply for a current structured_results reference."""
    with repo.connection() as db:
        row = db.execute("""SELECT result_json FROM runs WHERE id=? AND owner_id=? AND conversation_id=?
                         AND state='completed'""", (query_id, owner, conversation)).fetchone()
    return _public_result(row["result_json"]) if row else None


def place_choice_context(repo, owner, conversation, source_id, active_task, at):
    """Read the choice-producing turn and the receipts retained by its task."""
    from .agent.observations import bounded_details, expired

    with repo.connection() as db:
        source = db.execute("""SELECT runs.id, runs.result_json, messages.content, messages.created_at FROM runs
                               JOIN messages ON messages.id=runs.message_id
                               WHERE runs.owner_id=? AND runs.conversation_id=? AND runs.id=?
                                 AND runs.state='needs_input'""", (owner, conversation, source_id)).fetchone()
        if source is None:
            return {"request": "", "receipts": []}, None
        origin = json.loads(source["result_json"] or "{}")
        previous = origin.get("_choice_task") or active_task
        if not (previous and previous["conversation"] == conversation and previous["run_id"] == source_id):
            previous = None
        retained_ids = {ref for goal in (previous or {}).get("goals", ()) if goal["status"] == "satisfied"
                        for ref in goal["evidence_ids"]}
        prior_runs = {ref.rsplit("-e", 1)[0] for ref in retained_ids} - {source_id}
        rows = [source]
        if prior_runs:
            placeholders = ",".join("?" for _ in prior_runs)
            rows.extend(db.execute(f"""SELECT id, result_json FROM runs
                                      WHERE owner_id=? AND conversation_id=? AND id IN ({placeholders})
                                        AND state IN ('completed', 'partial', 'needs_input')""",
                                   (owner, conversation, *sorted(prior_runs))).fetchall())
    receipts = {}
    for row in rows:
        packet = origin if row["id"] == source_id else json.loads(row["result_json"] or "{}")
        raw = {item.get("evidence_id"): item["data"] for item in packet.get("_observation_archive", ())}
        for tool in packet.get("trace", {}).get("tools", ()):
            ref = tool.get("observation_evidence_id")
            data = tool.get("observed")
            if (ref and tool.get("status") == "PASS" and data and not expired(data, at)
                    and not expired(raw.get(ref, {}).get("result", raw.get(ref, {})), at)
                    and (row["id"] == source_id or ref in retained_ids)):
                receipts[ref] = {"evidence_id": ref, "tool": tool["name"],
                                 "data": bounded_details(data, set())}
    return {"request": absolute_dates(source["content"], datetime.fromisoformat(source["created_at"])),
            "receipts": list(receipts.values())}, previous


def _run_task_fields(row):
    options = json.loads(row["request_options"] or "{}")
    fields = {}
    if options.get("choice_action") or (options.get("task_request") or {}).get("task_type") in structured_tasks.CONFIRMED_QUERY_TASKS:
        fields["can_regenerate"] = False
    if sid := options.get("suggestion_id"):
        fields["suggestion_id"] = sid
    if snapshot := options.get("task_snapshot"):
        fields["task_snapshot"] = snapshot
        fields["client_request_id"] = row["client_request_id"]
        fields["submission_only"] = bool(options.get("submission_only"))
    return fields


def runs(repo, owner, conversation, limit=20):
    with repo.connection() as db:
        _check_conversation(db, owner, conversation)
        rows = db.execute("""
            SELECT id, message_id, state, created_at, result_json, request_options, client_request_id FROM runs
            WHERE owner_id=? AND conversation_id=?
            ORDER BY created_at DESC, rowid DESC LIMIT ?
        """, (owner, conversation, limit)).fetchall()
    return {"items": [{**_run_task_fields(row), "run_id": row["id"], "message_id": row["message_id"], "state": row["state"],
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
        options = json.loads(row["request_options"] or "{}")
        revision_flow = result.pop("_revision_flow",None) if isinstance(result,dict) else None
        travel_query = result.pop("_travel_query", None) if isinstance(result, dict) else None
        waiting_choice = result.pop("_waiting_choice", None) if isinstance(result, dict) else None
        task_state = result.pop("_task_state", None) if isinstance(result, dict) else None
        web_sources = result.pop("_url_provenance", None) if isinstance(result, dict) else None
        archive = result.pop("_observation_archive", None) if isinstance(result, dict) else None
        offered = result.pop("_offered_forms", None) if result else None
        gate = result.pop("_form_gate", None) if result else None
        stored = {**result, "_observation_archive": archive} if archive else result
        if task_state and waiting_choice and waiting_choice["task"] == PLACE_NAME:
            stored = {**stored, "_choice_task": task_state}
        assistant_id = "m_" + uuid4().hex if result and result.get("assistant_text") else None
        if assistant_id and row["memory_version"] is None and options.get("_regenerated_from"):
            stored = {**stored, "_history_only_message_id": assistant_id}
        db.execute("UPDATE runs SET state=?, result_json=? WHERE owner_id=? AND id=?",
                   (state, encode(stored) if stored is not None else None, owner, run_id))
        if assistant_id:
            db.execute("""INSERT INTO messages(id,conversation_id,role,content,created_at,uses_preferences)
                       VALUES (?, ?, 'assistant', ?, ?, ?)""",
                       (assistant_id, row["conversation_id"], result["assistant_text"], now(),
                        int(bool(result.get("trace", {}).get("authorized_preference_count")))))
        if state in {"completed","needs_input","partial"} and row["memory_version"] is not None:
            version, snapshot = _read_state(db, row["conversation_id"])
            if version == row["memory_version"]:
                offers = (memory.displayed_offers(result, row["created_at"])
                          if not result.get("trace", {}).get("authorized_preference_count") else [])
                typed = result.get("result") or {}
                if offered:
                    task_handoff.remember_batch(snapshot, offered["suggestions"], offered["rule"])
                batch = task_handoff.scoped(snapshot)
                if gate and (item := batch.get(gate["id"])) and item["status"] != "cancelled":
                    item.update(source_query=gate["query_id"], candidate_id=gate["candidate_id"],
                                status="ready" if gate["ready"] else "waiting")
                if typed.get("suggestion_id") in batch and typed.get("query_id"):
                    batch[typed["suggestion_id"]]["query_id"] = typed["query_id"]

                if typed.get("kind") == "structured_task" and typed.get("query_id", run_id) == run_id:
                    existing = snapshot.get("structured_results", {})
                    recent = [g for g in existing.values()
                              if datetime.fromisoformat(g["expires_at"]) > datetime.fromisoformat(row["created_at"])
                              and (g.get("task_type"), g.get("parameters")) != (typed["task_type"], typed["parameters"])]
                    snapshot["structured_results"] = {g["source_run"]: g for g in recent[-7:]}
                    chosen = snapshot.get("selected_query_candidate") or {}
                    if chosen.get("query_id") not in snapshot["structured_results"]:
                        snapshot.pop("selected_query_ref", None)
                        snapshot.pop("selected_query_candidate", None)
                    snapshot["structured_results"][run_id] = {**typed, "source_run": run_id,
                        "trip_context_id": snapshot.get("trip_context_id", 1)}
                if selected := result.get("trace", {}).get("selected_query_ref"):
                    snapshot["selected_query_ref"] = selected
                    identifier = result["trace"].get("selected_query_candidate") or {}
                    if identifier.get("query_id") and identifier.get("candidate_id"):
                        snapshot["selected_query_candidate"] = identifier
                    for key, group in snapshot.get("structured_results", {}).items():
                        group["selected_candidate_id"] = identifier.get("candidate_id") if key == identifier.get("query_id") else None
                refreshed = {r.get("name") for r in result.get("trace", {}).get("tools", [])}
                if refreshed & {"search_flights", "hotel_search", "get-tickets"}:
                    snapshot["candidate_context_refs"] = offers or [
                        o for o in snapshot["candidate_context_refs"] if not o.get("category")]
                    snapshot.pop("review_options", None)
                review = result.get("result", {}).get("field") == "review_candidate"
                if review:
                    snapshot["review_options"] = result["trace"].get("review_options", [])
                elif result.get("trace", {}).get("candidate_review"):
                    snapshot.pop("review_options", None)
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
        elif state == "cancelled":
            sid = options.get("suggestion_id")
            if sid:
                version, snapshot = _read_state(db, row["conversation_id"])
                if version == row["memory_version"] and sid in task_handoff.scoped(snapshot):
                    task_handoff.cancel(snapshot, sid)
                    db.execute("UPDATE conversation_state SET state_json=? WHERE conversation_id=? AND version=?",
                               (encode(snapshot), row["conversation_id"], version))
        elif state == "failed" and offered:
            version, snapshot = _read_state(db, row["conversation_id"])
            if version == row["memory_version"]:
                task_handoff.remember_batch(snapshot, offered["suggestions"], offered["rule"])
                db.execute("UPDATE conversation_state SET state_json=? WHERE conversation_id=? AND version=?",
                           (encode(snapshot), row["conversation_id"], version))
        terminal = {"result": result} if result is not None else {}
        if options.get("choice_action") or (options.get("task_request") or {}).get("task_type") in structured_tasks.CONFIRMED_QUERY_TASKS:
            terminal["can_regenerate"] = False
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
    return ({**_run_task_fields(row), "run_id": run_id, "state": row["state"], "message_id": row["message_id"],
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
