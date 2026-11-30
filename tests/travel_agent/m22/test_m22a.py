"""M22A storage and contract tests for rename, regeneration and SSE replay."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend import agent_storage, repository  # noqa: E402
from travel_state_app import Conflict, NotFound, TravelApplication  # noqa: E402

PASSWORD = "password-123456"


class M22AStorageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.path = Path(self.folder.name) / "travel.sqlite3"
        self.app = TravelApplication(str(self.path))
        repository.migrate(self.app.repository)
        self.app.create_account("owner_a", PASSWORD)
        self.app.create_account("owner_b", PASSWORD)
        self.token_a = self.app.login("owner_a", PASSWORD)
        self.token_b = self.app.login("owner_b", PASSWORD)
        with self.app.repository.connection() as db:
            self.owner_a = self.app._owner(db, self.token_a)
            self.owner_b = self.app._owner(db, self.token_b)
        self.repo = self.app.repository
        self.conversation = repository.create_conversation(self.repo, self.owner_a, "原会话")

    def tearDown(self):
        self.folder.cleanup()

    def count(self, table, where="1=1", params=()):
        with self.repo.connection() as db:
            return db.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}", params).fetchone()[0]

    def finish_first(self, text="贵阳两天怎么安排？", patch=None):
        run_id, message_id, prior = agent_storage.start(
            self.repo, self.owner_a, self.conversation["id"], "req-1", text, patch,
        )
        self.assertIsNotNone(prior)
        agent_storage.finish(self.repo, self.owner_a, run_id, "completed", {
            "assistant_text": "第一版答复。",
            "result": {"kind": "answer"},
            "uncertainties": [],
            "evidence_ids": [],
            "trace": {},
        })
        return run_id, message_id

    def test_rename_is_scoped_to_owner(self):
        changed = repository.rename_conversation(self.repo, self.owner_a, self.conversation["id"], "新标题")
        self.assertEqual(changed["title"], "新标题")
        self.assertIsNone(repository.rename_conversation(self.repo, self.owner_b, self.conversation["id"], "越权"))
        with self.repo.connection() as db:
            title = db.execute("SELECT title FROM conversations WHERE id=?", (self.conversation["id"],)).fetchone()["title"]
        self.assertEqual(title, "新标题")
        self.assertIsNone(repository.rename_conversation(self.repo, self.owner_a, "missing", "无"))
        deleted = repository.create_conversation(self.repo, self.owner_a, "待删")
        with self.repo.transaction() as db:
            db.execute("UPDATE conversations SET deleted_at='2026-01-01T00:00:00+00:00' WHERE id=?", (deleted["id"],))
        self.assertIsNone(repository.rename_conversation(self.repo, self.owner_a, deleted["id"], "已删"))

    def test_regenerate_creates_new_run_without_duplicate_message_or_patch(self):
        patch = {"form_version": 0, "changes": {"days": 2}}
        run_id, message_id = self.finish_first(patch=patch)
        before = agent_storage.conversation_snapshot(self.repo, self.owner_a, self.conversation["id"])
        user_messages = self.count("messages", "conversation_id=? AND role='user'", (self.conversation["id"],))
        assistant_messages = self.count("messages", "conversation_id=? AND role='assistant'", (self.conversation["id"],))
        self.assertEqual((user_messages, assistant_messages), (1, 1))
        self.assertEqual(before["slots"]["days"]["value"], 2)

        new_run, snapshot = agent_storage.regenerate(self.repo, self.owner_a, run_id, "req-regen")
        self.assertNotEqual(new_run, run_id)
        self.assertEqual(snapshot["question"], "贵阳两天怎么安排？")
        self.assertEqual(snapshot["message_id"], message_id)
        self.assertEqual(snapshot["history"], [])
        after = agent_storage.conversation_snapshot(self.repo, self.owner_a, self.conversation["id"])
        self.assertEqual(before, after, "regeneration must not reapply the form patch or memory")
        self.assertEqual(self.count("messages", "conversation_id=? AND role='user'", (self.conversation["id"],)), 1)
        self.assertEqual(self.count("runs", "conversation_id=?", (self.conversation["id"],)), 2)
        with self.repo.connection() as db:
            row = db.execute("SELECT state, message_id FROM runs WHERE id=?", (new_run,)).fetchone()
            event = db.execute(
                "SELECT type, payload FROM run_events WHERE run_id=? ORDER BY seq", (new_run,)
            ).fetchall()
        self.assertEqual(row["state"], "running")
        self.assertEqual(row["message_id"], message_id)
        self.assertEqual([item["type"] for item in event], ["run.started"])
        self.assertEqual(json.loads(event[0]["payload"])["regenerated_from"], run_id)

        agent_storage.finish(self.repo, self.owner_a, new_run, "completed", {
            "assistant_text": "第二版答复。", "result": {"kind": "answer"},
            "uncertainties": [], "evidence_ids": [], "trace": {},
        })
        self.assertEqual(self.count("messages", "conversation_id=? AND role='assistant'", (self.conversation["id"],)), 2)
        self.assertEqual(self.count("messages", "conversation_id=? AND role='user'", (self.conversation["id"],)), 1)

    def test_regenerate_rejects_running_foreign_and_duplicate_requests(self):
        run_id, _ = self.finish_first()
        with self.assertRaises(NotFound):
            agent_storage.regenerate(self.repo, self.owner_b, run_id, "req-x")
        second, _ = agent_storage.regenerate(self.repo, self.owner_a, run_id, "req-y")
        with self.assertRaises(Conflict):
            agent_storage.regenerate(self.repo, self.owner_a, run_id, "req-y")
        with self.assertRaises(Conflict):
            agent_storage.regenerate(self.repo, self.owner_a, second, "req-z")
        agent_storage.finish(self.repo, self.owner_a, second, "cancelled")
        with self.assertRaises(Conflict):
            agent_storage.regenerate(self.repo, self.owner_a, second, "req-y")

    def test_run_list_and_event_replay_are_ordered_by_seq(self):
        run_id, message_id = self.finish_first()
        agent_storage.event(self.repo, self.owner_a, run_id, "tool.started",
                            {"tool": "weather_forecast", "call_id": "c1"})
        listed = agent_storage.runs(self.repo, self.owner_a, self.conversation["id"])
        self.assertEqual(listed["items"][0]["run_id"], run_id)
        self.assertEqual(listed["items"][0]["message_id"], message_id)
        self.assertEqual(listed["items"][0]["result"]["assistant_text"], "第一版答复。")
        with self.assertRaises(NotFound):
            agent_storage.runs(self.repo, self.owner_b, self.conversation["id"])
        snapshot, events = agent_storage.run_snapshot(self.repo, self.owner_a, run_id)
        self.assertEqual(snapshot["state"], "completed")
        seqs = [item["seq"] for item in events]
        self.assertEqual(seqs, sorted(seqs))
        self.assertEqual([item["type"] for item in events], ["run.started", "run.completed"])
        _, later = agent_storage.run_snapshot(self.repo, self.owner_a, run_id, after=1)
        self.assertEqual([item["type"] for item in later], ["run.completed"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
