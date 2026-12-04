"""Storage contract for run-scoped, backwards model history pages."""
import tempfile
import unittest
from pathlib import Path

from backend import agent_storage, repository
from travel_state_app import NotFound, TravelApplication


class HistoryPages(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        app = TravelApplication(str(Path(folder.name) / "history.db"))
        self.repo = app.repository
        repository.migrate(self.repo)
        app.create_account("reader", "test-password-123")
        token = app.login("reader", "test-password-123")
        with self.repo.connection() as db:
            self.owner = app._owner(db, token)
        self.cid = repository.create_conversation(self.repo, self.owner, "history")["id"]
        self.other = repository.create_conversation(self.repo, self.owner, "other")["id"]
        with self.repo.transaction() as db:
            for i in range(76):
                db.execute("INSERT INTO messages VALUES (?,?,?,?,?,?)",
                           (f"m{i}", self.cid, "user" if i % 2 == 0 else "assistant",
                            f"text{i}", "2026-12-03", int(i == 40)))
            db.execute("INSERT INTO messages VALUES ('foreign',?,'user','foreign','2026-12-03',0)", (self.other,))

    def page(self, cursor=None, **overrides):
        args = dict(owner=self.owner, conversation=self.cid, anchor="m8", before="m74", cursor=cursor)
        return agent_storage.read_history_page(self.repo, **(args | overrides))

    def test_pages_preserve_order_trip_anchor_and_original_run_boundary(self):
        ids = []
        cursor = None
        while True:
            rows, cursor = self.page(cursor)
            self.assertLessEqual(len(rows), 30)
            ids[:0] = [row["id"] for row in rows]
            if cursor is None:
                break
        self.assertEqual(ids, [f"m{i}" for i in range(8, 74) if i != 40])

    def test_later_retry_cannot_unhide_a_cancelled_turn_during_replay(self):
        with self.repo.transaction() as db:
            for run, message, state, result in (
                    ("cancel", "m66", "cancelled", None),
                    ("history-only", "m68", "completed", '{"_history_only_message_id":"m69"}'),
                    ("original", "m74", "completed", "{}"),
                    ("retry", "m66", "completed", "{}")):
                db.execute("""INSERT INTO runs
                    (id,conversation_id,owner_id,message_id,client_request_id,request_text,state,created_at,result_json)
                    VALUES (?,?,?,?,?,'text',?,'2026-12-03',?)""",
                           (run, self.cid, self.owner, message, run, state, result))
        rows, _ = self.page()
        ids = {row["id"] for row in rows}
        self.assertNotIn("m66", ids)
        self.assertNotIn("m69", ids)
        self.assertIn("m68", ids)

    def test_invalid_scope_never_reveals_messages(self):
        with self.assertRaises(NotFound):
            self.page(owner="someone-else")
        for overrides in ({"cursor": "foreign"}, {"cursor": "m75"}, {"anchor": "foreign"},
                          {"before": "foreign"}, {"limit": 31}, {"limit": True}):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                self.page(**overrides)
