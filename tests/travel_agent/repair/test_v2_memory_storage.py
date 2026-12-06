"""Transactional 03A protection through the existing conversation run lifecycle."""
from datetime import datetime, timezone
import unittest

from backend import agent_storage
from backend.agent.knowledge import PLACE_NAME
from test_v2_history_pages import HistoryPages as _PageFixture


class GroundedMemoryStorage(unittest.TestCase):
    setUp = _PageFixture.setUp

    def start(self, request, text):
        return agent_storage.start(self.repo, self.owner, self.cid, request, text, model_memory=True)

    def snapshot(self):
        return agent_storage.conversation_snapshot(self.repo, self.owner, self.cid)

    def patch(self, version, mid, quote, value=5000):
        return {"base_version": version, "operations": [{
            "op": "set", "field": "budget_yuan", "value": value, "source_message_id": mid,
            "quote": quote, "semantic_status": "explicit_statement",
        }]}

    def finish_with(self, rid, patch, *, terminal="completed"):
        return agent_storage.finish(self.repo, self.owner, rid, terminal, {
            "state": terminal, "assistant_text": "已记住全团预算。",
            "result": {"kind": "answer"}, "trace": {}, "_memory_patches": [patch],
        })

    def test_natural_chat_waits_for_grounded_patch_then_keeps_source(self):
        text = "预算改为全家5000元。"
        rid, mid, snap = self.start("new-budget", text)
        self.assertTrue(snap["memory_patch_allowed"])
        self.assertNotIn("budget_yuan", snap["state"]["slots"])
        self.assertNotIn("budget_yuan", self.snapshot()["slots"])
        patch = self.patch(snap["state"]["version"], mid, text)
        self.assertEqual(self.finish_with(rid, patch), "completed")
        budget = self.snapshot()["slots"]["budget_yuan"]
        self.assertEqual((budget["value"], budget["message_id"], budget["quote"]), (5000, mid, text))
        packet = agent_storage.runs(self.repo, self.owner, self.cid)["items"][0]["result"]
        self.assertNotIn("_memory_patches", packet)
        self.assertEqual(packet["trace"]["memory_commit"]["status"], "committed")

    def test_conditional_without_patch_and_trip_keywords_leave_state_intact(self):
        rid, mid, snap = self.start("initial", "全团预算5000元。")
        self.finish_with(rid, self.patch(snap["state"]["version"], mid, "全团预算5000元。"))
        rid, _, following = self.start("conditional", "如果下次重新开始一趟新旅行，预算加到7000元会怎样？")
        self.assertEqual(following["state"]["trip_context_id"], snap["state"]["trip_context_id"])
        self.assertEqual(following["state"]["slots"]["budget_yuan"]["value"], 5000)
        self.assertTrue(following["history"])

    def test_spoofed_source_or_stale_cas_do_not_claim_saved(self):
        rid, mid, snap = self.start("wrong-source", "全团预算5000元。")
        self.assertEqual(agent_storage.finish(self.repo, self.owner, rid, "completed", {
            "state": "completed", "assistant_text": "已记住全团预算。",
            "result": {"kind": "answer"}, "trace": {},
            "_memory_patches": [self.patch(snap["state"]["version"], "foreign", "foreign")],
        }, elapsed_ms=20), "partial")
        _, events = agent_storage.run_snapshot(self.repo, self.owner, rid)
        self.assertEqual([(event["type"], event["payload"].get("status")) for event in events[-2:]],
                         [("run.finished", "partial"), ("run.partial", None)])
        self.assertNotIn("budget_yuan", self.snapshot()["slots"])
        packet = agent_storage.runs(self.repo, self.owner, self.cid)["items"][0]["result"]
        self.assertIn("未更新", packet["assistant_text"])
        self.assertNotIn("_memory_patches", packet)
        rid, mid, snap = self.start("stale", "全团预算5000元。")
        with self.repo.transaction() as db:
            db.execute("UPDATE conversation_state SET version=version+1 WHERE conversation_id=?", (self.cid,))
        self.assertEqual(self.finish_with(rid, self.patch(snap["state"]["version"], mid, "全团预算5000元。")), "partial")
        self.assertNotIn("budget_yuan", self.snapshot()["slots"])
        packet = agent_storage.runs(self.repo, self.owner, self.cid)["items"][0]["result"]
        self.assertIn("未更新", packet["assistant_text"])

    def test_stale_optional_write_keeps_independent_reply(self):
        text = "全团预算5000元。"
        rid, mid, snapshot = self.start("stale-plain", text)
        version = snapshot["state"]["version"]
        with self.repo.transaction() as db:
            db.execute("UPDATE conversation_state SET version=version+1 WHERE conversation_id=?", (self.cid,))
        self.assertEqual(agent_storage.finish(self.repo, self.owner, rid, "completed", {
            "state": "completed", "assistant_text": "先比较往返和住宿两笔开销。",
            "result": {"kind": "answer"}, "trace": {}, "_memory_requires_commit": False,
            "_memory_patches": [self.patch(version, mid, text)],
        }), "completed")
        packet = agent_storage.runs(self.repo, self.owner, self.cid)["items"][0]["result"]
        self.assertTrue(packet["assistant_text"].startswith("先比较往返和住宿两笔开销。"))
        self.assertIn("未更新", packet["assistant_text"])
        self.assertNotIn("_memory_requires_commit", packet)
        self.assertNotIn("budget_yuan", self.snapshot()["slots"])

    def test_confirmed_form_edit_does_not_commit_interpretation_of_chat_text(self):
        form = {"form_version": 0, "changes": {"budget_yuan": 3500}}
        rid, _, snap = agent_storage.start(self.repo, self.owner, self.cid, "edited-form",
                                           "全团预算5000元。", patch=form, model_memory=True)
        self.assertFalse(snap["memory_patch_allowed"])
        slot = self.snapshot()["slots"]["budget_yuan"]
        self.assertEqual((slot["value"], slot["source"], slot["confirmed_input"]), (3500, "form_patch", True))
        self.assertEqual(agent_storage.finish(self.repo, self.owner, rid, "cancelled"), "cancelled")

    def test_two_patches_are_committed_all_or_nothing(self):
        text = "全团预算5000元。"
        rid, mid, snap = self.start("invalid-second-patch", text)
        version = snap["state"]["version"]
        patch = self.patch(version, mid, text)
        bad = self.patch(version, "foreign", "foreign")
        self.assertEqual(agent_storage.finish(self.repo, self.owner, rid, "completed", {
            "state": "completed", "assistant_text": "已记住。", "result": {"kind": "answer"}, "trace": {},
            "_memory_patches": [patch, bad],
        }), "partial")
        self.assertNotIn("budget_yuan", self.snapshot()["slots"])

    def test_budget_stopped_partial_run_rejects_staged_conditions(self):
        text = "全团预算5000元。"
        rid, mid, snap = self.start("budget", text)
        version = snap["state"]["version"]
        self.assertEqual(agent_storage.finish(self.repo, self.owner, rid, "partial", {
            "state": "partial", "assistant_text": "已记住。", "result": {"kind": "answer"},
            "trace": {"stop_reason": "budget_exhausted"}, "_memory_patches": [self.patch(version, mid, text)],
        }), "partial")
        self.assertNotIn("budget_yuan", self.snapshot()["slots"])
        packet = agent_storage.runs(self.repo, self.owner, self.cid)["items"][0]["result"]
        self.assertEqual(packet["trace"]["memory_commit"]["code"], "memory_run_stopped")

    def test_location_correction_invalidates_only_dependent_taxi_context(self):
        rid, _, _ = self.start("initial-taxi", "请显示选点。")
        waiting = {"task": "taxi_quote", "context_id": "old-taxi", "status": "waiting",
                   "expires_at": "2099-01-01T00:00:00+00:00", "options": [{"id": "old", "label": "旧入口"}]}
        agent_storage.finish(self.repo, self.owner, rid, "needs_input", {
            "state": "needs_input", "assistant_text": "请选择入口。", "result": {"kind": "candidate_choices"},
            "trace": {}, "_waiting_choice": waiting,
        })
        with self.repo.transaction() as db:
            db.executemany("""INSERT INTO taxi_choice_contexts
                (id,owner_id,conversation_id,turn,expires_at,args_json,options_json) VALUES (?,?,?,'old',0,'{}','[]')""",
                           [(cid, self.owner, self.cid) for cid in ("old-taxi", "other-taxi")])
        text = "确认单上的入口是梵净山西门。"
        rid, mid, snap = self.start("correct-destination", text)
        self.assertEqual(snap["state"]["waiting_choice"]["status"], "waiting")
        patch = self.patch(snap["state"]["version"], mid, text)
        patch["operations"][0].update(field="destination", value="梵净山西门", semantic_status="explicit_correction")
        self.assertEqual(self.finish_with(rid, patch), "completed")
        self.assertEqual(self.snapshot()["waiting_choice"]["status"], "invalidated")
        with self.repo.connection() as db:
            active = {row["id"] for row in db.execute("SELECT id FROM taxi_choice_contexts")}
        self.assertEqual(active, {"other-taxi"})

    def test_cancelled_run_and_reanswer_cannot_write_memory(self):
        text = "全团预算5000元。"
        rid, mid, snap = self.start("cancel", text)
        self.assertEqual(agent_storage.finish(self.repo, self.owner, rid, "cancelled"), "cancelled")
        self.assertEqual(self.finish_with(rid, self.patch(snap["state"]["version"], mid, text)), "cancelled")
        self.assertNotIn("budget_yuan", self.snapshot()["slots"])
        rid, mid, snap = self.start("for-replay", text)
        agent_storage.finish(self.repo, self.owner, rid, "completed", {
            "state": "completed", "assistant_text": "收到。", "trace": {}, "result": {"kind": "answer"},
        })
        retry, replay = agent_storage.regenerate(self.repo, self.owner, rid, "retry")
        self.assertFalse(replay["memory_patch_allowed"])
        self.assertEqual(self.finish_with(retry, self.patch(snap["state"]["version"], mid, text)), "partial")
        self.assertNotIn("budget_yuan", self.snapshot()["slots"])

    def test_place_choice_replay_omits_revoked_receipts_from_both_stored_runs(self):
        def observations(run_id):
            stale, valid = f"{run_id}-e1", f"{run_id}-e2"
            data = {"duration_s": 720}
            return {"trace": {"tools": [
                {"name": "route", "status": "PASS", "observed": data,
                 "observation_evidence_id": stale, "memory_scope_stale": True},
                {"name": "route", "status": "PASS", "observed": data, "observation_evidence_id": valid},
            ]}, "_observation_archive": [{"evidence_id": ref, "data": data} for ref in (stale, valid)]}

        previous_id, _, _ = self.start("first-route", "看看步行路线。")
        self.assertEqual(agent_storage.finish(self.repo, self.owner, previous_id, "completed",
                                              {"assistant_text": "已查路线。", **observations(previous_id)}), "completed")
        question = "帮我选择步行入口。"
        source_id, _, snapshot = self.start("choice", question)
        task = {"conversation": self.cid, "run_id": source_id, "version": snapshot["state"]["version"],
                "goals": [{"status": "satisfied", "evidence_ids": [f"{previous_id}-e1", f"{previous_id}-e2"]}]}
        result = {"assistant_text": "请选择入口。", "_task_state": task,
                  "_waiting_choice": {"task": PLACE_NAME}, **observations(source_id)}
        self.assertEqual(agent_storage.finish(self.repo, self.owner, source_id, "needs_input", result), "needs_input")

        context, replayed = agent_storage.place_choice_context(
            self.repo, self.owner, self.cid, source_id, None, datetime.now(timezone.utc))
        self.assertEqual(replayed, task)
        self.assertEqual(context["request"], question)
        self.assertEqual([row["evidence_id"] for row in context["receipts"]], [f"{source_id}-e2", f"{previous_id}-e2"])


del _PageFixture
