"""M22A storage and contract tests for rename, regeneration and SSE replay."""
import json
from datetime import datetime, timezone
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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

    def test_regenerate_replays_same_request_and_rejects_running_foreign_or_conflicting_source(self):
        run_id, _ = self.finish_first()
        with self.assertRaises(NotFound):
            agent_storage.regenerate(self.repo, self.owner_b, run_id, "req-x")
        second, _ = agent_storage.regenerate(self.repo, self.owner_a, run_id, "req-y")
        self.assertEqual(agent_storage.regenerate(self.repo, self.owner_a, run_id, "req-y")[0], second)
        with self.assertRaises(Conflict):
            agent_storage.regenerate(self.repo, self.owner_a, second, "req-z")
        agent_storage.finish(self.repo, self.owner_a, second, "cancelled")
        with self.assertRaises(Conflict):
            agent_storage.regenerate(self.repo, self.owner_a, second, "req-y")

    def test_historical_regeneration_uses_original_conditions_without_changing_active_state(self):
        cid = self.conversation["id"]
        old, message = self.finish_first("我们两个人，总预算3000元。")
        new, _, live = agent_storage.start(self.repo, self.owner_a, cid, "newer", "这次三个人，预算改成6000元。")
        agent_storage.finish(self.repo, self.owner_a, new, "needs_input", {
            "assistant_text": "从哪里出发？", "result": {"kind": "clarification", "field": "origin"}})
        before = agent_storage.conversation_snapshot(self.repo, self.owner_a, cid)
        self.assertEqual(before["slots"]["budget_yuan"]["value"], 6000)

        replay, context = agent_storage.regenerate(self.repo, self.owner_a, old, "historical")
        self.assertEqual(context["message_id"], message)
        self.assertEqual(context["state"]["slots"]["budget_yuan"]["value"], 3000)
        self.assertEqual(context["state"]["slots"]["travelers_total"]["value"], 2)
        self.assertNotIn("6000", str(context))
        self.assertLess(context["state"]["version"], live["state"]["version"])
        agent_storage.finish(self.repo, self.owner_a, replay, "needs_input", {
            "assistant_text": "这是旧问题的重答，请重新选择日期？",
            "result": {"kind": "clarification", "field": "start_date"},
            "_waiting_choice": {"status": "waiting", "run_id": replay}})
        self.assertEqual(agent_storage.conversation_snapshot(self.repo, self.owner_a, cid), before)
        _, _, followup = agent_storage.start(self.repo, self.owner_a, cid, "follow", "继续。")
        self.assertEqual(followup["previous_question"]["run_id"], new)
        self.assertNotIn("这是旧问题的重答", str(followup["history"]))

    def test_legacy_historical_regeneration_never_reads_later_slots(self):
        cid = self.conversation["id"]
        old, _ = self.finish_first("我们两个人，总预算3000元。", {"form_version": 0, "changes": {"days": 2}})
        with self.repo.transaction() as db:
            encoded = db.execute("SELECT request_options FROM runs WHERE id=?", (old,)).fetchone()[0]
            options = json.loads(encoded)
            options.pop("_turn_input", None)
            db.execute("UPDATE runs SET request_options=? WHERE id=?", (json.dumps(options), old))
        newer, _, _ = agent_storage.start(self.repo, self.owner_a, cid, "new", "这次三个人，预算改成6000元。")
        agent_storage.finish(self.repo, self.owner_a, newer, "completed", {"assistant_text": "已记下。"})
        _, context = agent_storage.regenerate(self.repo, self.owner_a, old, "legacy-replay")
        slots = context["state"]["slots"]
        self.assertEqual([slots[key]["value"] for key in ("travelers_total", "budget_yuan", "days")], [2, 3000, 2])

    def test_legacy_replay_does_not_accept_a_form_rejected_at_original_version(self):
        run, _ = self.finish_first("查询以前的条件。", {"form_version": 123, "changes": {"days": 7}})
        with self.repo.transaction() as db:
            options = json.loads(db.execute("SELECT request_options FROM runs WHERE id=?", (run,)).fetchone()[0])
            options.pop("_turn_input", None)
            db.execute("UPDATE runs SET request_options=? WHERE id=?", (json.dumps(options), run))
        _, context = agent_storage.regenerate(self.repo, self.owner_a, run, "legacy-stale")
        self.assertNotIn("days", context["state"]["slots"])
        self.assertEqual(context["state"]["discarded_form_version"], 123)

    def test_successful_regeneration_restores_one_cancelled_user_message(self):
        cid = self.conversation["id"]
        text = "这次想去镇远古城。"
        original, message, _ = agent_storage.start(self.repo, self.owner_a, cid, "cancel-me", text)
        agent_storage.finish(self.repo, self.owner_a, original, "cancelled")
        replay, context = agent_storage.regenerate(self.repo, self.owner_a, original, "retry")
        self.assertEqual(context["message_id"], message)
        self.assertEqual(self.count("messages", "role='user'"), 1)
        agent_storage.finish(self.repo, self.owner_a, replay, "completed", {
            "assistant_text": "镇远可以作为行程一站。", "result": {"kind": "answer"}})
        self.assertEqual(agent_storage.regenerate(self.repo, self.owner_a, original, "retry")[0], replay)
        _, _, next_turn = agent_storage.start(self.repo, self.owner_a, cid, "follow-up", "怎么安排？")
        self.assertEqual([(item["role"], item["content"]) for item in next_turn["history"]],
                         [("user", text), ("assistant", "镇远可以作为行程一站。")])

    def test_regeneration_keeps_original_relative_date_and_fresh_validation_time(self):
        old_day = datetime(2026, 12, 3, 1, tzinfo=timezone.utc)
        replay_day = datetime(2026, 12, 4, 1, tzinfo=timezone.utc)
        with patch.object(agent_storage, "travel_clock", return_value=old_day):
            old, _ = self.finish_first("明天查贵阳天气。")
        with patch.object(agent_storage, "travel_clock", return_value=replay_day):
            _, context = agent_storage.regenerate(self.repo, self.owner_a, old, "next-day")
        self.assertEqual(context["question"], "明天查贵阳天气。")
        self.assertEqual(context["execution_question"], "2026-12-04查贵阳天气。")
        self.assertEqual(datetime.fromisoformat(context["turn_at"]), replay_day)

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
