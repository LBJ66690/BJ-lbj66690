"""03B travel scope transitions through the authorized run and history store."""
import unittest

from backend import agent_storage
from backend.agent.memory_patch import MemoryPatch, MemoryPatchError
from test_v2_history_pages import HistoryPages as _PageFixture


class TripScopeStorage(unittest.TestCase):
    setUp = _PageFixture.setUp

    def start(self, req, text):
        return agent_storage.start(self.repo, self.owner, self.cid, req, text, model_memory=True)

    def session(self, snapshot, text):
        return MemoryPatch(snapshot["state"], source_message_id=snapshot["message_id"], source_text=text,
                           created_at=snapshot["turn_at"], scope_context=snapshot["memory_scope"])

    @staticmethod
    def scope_patch(snapshot, quote, *, ref=None, facts=()):
        op = {"op": "start_trip", "source_message_id": snapshot["message_id"],
              "quote": quote, "semantic_status": "explicit_statement"}
        if ref is not None:
            op.update(op="select_trip", trip_ref=ref)
        return {"base_version": snapshot["state"]["version"], "operations": [op, *facts]}

    def finish(self, run, patches=(), *, terminal="completed", trace=None):
        return agent_storage.finish(self.repo, self.owner, run, terminal, {
            "state": terminal, "assistant_text": "收到。", "trace": trace or {}, "result": {"kind": "answer"},
            "_memory_patches": list(patches),
        })

    def test_new_trip_and_return_keep_only_authorized_history(self):
        with self.repo.transaction() as db:
            db.execute("UPDATE messages SET content='old-scope-note' WHERE id='m2'")
        launch = "另开一次旅行。"
        first, old_bound, snap1 = self.start("new", launch)
        one = self.session(snap1, launch)
        history = agent_storage.RunHistoryStore(self.repo, self.owner, self.cid, first, snap1)
        self.assertEqual(history.exact(["m2"])[0]["content"], "old-scope-note")
        change = self.scope_patch(snap1, launch)
        with self.assertRaises(MemoryPatchError):
            one.apply(change)
        self.assertTrue(one.apply(change, allow_trip_scope=True)["scope_changed"])
        history.stage_scope(one.state)
        self.assertEqual(history.page(), ([], None))
        self.assertEqual(history.exact(["m2"]), [])
        self.assertEqual(self.finish(first, one.payloads), "completed")

        chatter = "另一次旅行的私有备忘。"
        middle, foreign, _ = self.start("extra", chatter)
        self.finish(middle)
        choose = "回到原来的旅行。"
        last, _, snap3 = self.start("previous", choose)
        three = self.session(snap3, choose)
        old, = three.trip_options
        change = self.scope_patch(snap3, choose, ref=old["trip_ref"])
        self.assertTrue(three.apply(change, allow_trip_scope=True)["scope_changed"])
        self.assertTrue(three.apply(change, allow_trip_scope=True)["duplicate"])
        scoped = agent_storage.RunHistoryStore(self.repo, self.owner, self.cid, last, snap3)
        scoped.stage_scope(three.state)
        self.assertEqual([r["id"] for r in scoped.exact(["m2", old_bound, foreign])], ["m2"])
        self.assertEqual(self.finish(last, three.payloads), "completed")
        later, _, s = self.start("after", "接着讨论。")
        store = agent_storage.RunHistoryStore(self.repo, self.owner, self.cid, later, s)
        self.assertEqual(s["state"]["trip_context_id"], 1)
        self.assertEqual([r["id"] for r in store.exact(["m2", old_bound, foreign])], ["m2"])

    def test_opaque_reference_and_scope_operation_are_strict(self):
        text = "选择另外一趟，预算5000。"
        run, mid, snap = self.start("select-unowned", text)
        session = self.session(snap, text)
        bad = self.scope_patch(snap, text, ref="travel-for-another-conversation")
        with self.assertRaises(MemoryPatchError):
            session.apply(bad, allow_trip_scope=True)
        with self.assertRaises(MemoryPatchError):
            session.apply(self.scope_patch(snap, "伪造来源"), allow_trip_scope=True)
        self.assertEqual(session.state["trip_context_id"], 1)
        self.assertEqual(self.finish(run, [self.scope_patch(snap, text)]), "partial")
        self.assertEqual(agent_storage.conversation_snapshot(self.repo, self.owner, self.cid)["trip_context_id"], 1)

    def test_stopped_scope_does_not_publish_new_scope_candidates_or_goals(self):
        text = "另开旅行。"
        rid, _, snap = self.start("stopped-scope", text)
        session = self.session(snap, text)
        session.apply(self.scope_patch(snap, text), allow_trip_scope=True)
        result = {
            "state": "partial", "assistant_text": "已经切换。", "result": {"kind": "answer"},
            "trace": {"stop_reason": "budget_exhausted"},
            "_memory_patches": list(session.payloads),
            "_travel_query": {"kind": "weather"},
            "_waiting_choice": {"task": "test-staged", "status": "waiting"},
            "_task_state": {"version": snap["state"]["version"], "goals": []},
        }
        self.assertEqual(agent_storage.finish(self.repo, self.owner, rid, "partial", result), "partial")
        with self.repo.connection() as db:
            _, stored = agent_storage._read_state(db, self.cid)
        self.assertEqual(stored["trip_context_id"], 1)
        self.assertNotIn("waiting_choice", stored)
        self.assertNotIn("travel_query", stored)
        self.assertNotIn("task_state", stored)
        reply = agent_storage.runs(self.repo, self.owner, self.cid)["items"][0]["result"]
        self.assertIn("未更新", reply["assistant_text"])

    def test_crossing_replay_keeps_original_selected_scope_and_no_new_patch_permission(self):
        text = "另开旅行。"
        rid, mid, snap = self.start("cross", text)
        session = self.session(snap, text)
        session.apply(self.scope_patch(snap, text), allow_trip_scope=True)
        self.assertEqual(self.finish(rid, session.payloads), "completed")
        with self.repo.connection() as db:
            from json import loads
            saved = loads(db.execute("SELECT request_options FROM runs WHERE id=?", (rid,)).fetchone()[0])["_turn_input"]
        self.assertNotIn("memory_scope", saved)
        self.assertEqual(saved["state"]["trip_context_id"], 2)
        replay, frozen = agent_storage.regenerate(self.repo, self.owner, rid, "after-cross")
        self.assertFalse(frozen["memory_patch_allowed"])
        self.assertEqual(frozen["state"]["trip_context_id"], 2)
        replay_store = agent_storage.RunHistoryStore(self.repo, self.owner, self.cid, replay, frozen)
        self.assertEqual(replay_store.page(), ([], None))
        self.assertEqual(replay_store.exact(["m2"]), [])

    def test_start_applies_fields_in_new_scope_but_does_not_publish_on_cancel(self):
        text = "另开旅行，全团预算5000元。"
        rid, mid, snap = self.start("scope-cancelled", text)
        fact = {"op": "set", "field": "budget_yuan", "value": 5000, "source_message_id": mid,
                "quote": "全团预算5000元", "semantic_status": "explicit_statement"}
        change = self.scope_patch(snap, text, facts=[fact])
        session = self.session(snap, text)
        self.assertTrue(session.apply(change, allow_trip_scope=True)["scope_changed"])
        self.assertEqual(session.state["slots"]["budget_yuan"]["value"], 5000)
        self.assertEqual(self.finish(rid, session.payloads, terminal="cancelled"), "cancelled")
        committed = agent_storage.conversation_snapshot(self.repo, self.owner, self.cid)
        self.assertEqual(committed["trip_context_id"], 1)
        self.assertNotIn("budget_yuan", committed["slots"])


del _PageFixture
