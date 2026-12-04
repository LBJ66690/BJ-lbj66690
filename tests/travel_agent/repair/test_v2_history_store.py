"""Run-bound source reads and source-validated derived history cache."""
import unittest

from test_v2_history_pages import HistoryPages as _PageFixture
from backend import agent_storage


class HistoryStoreTests(unittest.TestCase):
    setUp = _PageFixture.setUp

    def start_store(self):
        rid, before, snap = agent_storage.start(self.repo, self.owner, self.cid, "request", "hello")
        self.before, self.run, self.snapshot = before, rid, snap
        return agent_storage.RunHistoryStore(self.repo, self.owner, self.cid, rid, snap)

    @staticmethod
    def summary():
        return {"items": [{"kind": "confirmed", "text": "A", "source_ids": ["m2"], "order": 0}]}

    def test_exact_ids_not_subject_to_recent_page(self):
        store = self.start_store()
        rows = store.exact(["m3","m2","foreign","m40",self.before])
        self.assertEqual([r["id"] for r in rows], ["m2","m3"])
        with self.repo.transaction() as db:
            db.execute("UPDATE runs SET state='cancelled' WHERE id=?", (self.run,))
        self.assertEqual(store.exact(["m2"]), [])
        self.assertEqual(store.page(), ([], None))

    def test_cache_requires_unchanged_contiguous_visible_sources(self):
        store = self.start_store()
        block = store.exact(["m2","m3"])
        payload = self.summary()
        self.assertIsNone(store.load_summary(block, "v1"))
        self.assertFalse(store.save_summary(store.exact(["m2","m5"]), "v1", payload))
        self.assertTrue(store.save_summary(block, "v1", payload))
        self.assertEqual(store.load_summary(block, "v1"), payload)
        self.assertIsNone(store.load_summary(block, "v2"))
        with self.repo.transaction() as db:
            db.execute("UPDATE messages SET content='changed' WHERE id='m2'")
        self.assertIsNone(store.load_summary(block, "v1"))
        self.assertFalse(store.save_summary(block, "v1", payload))
        self.assertIsNone(store.load_summary(store.exact(["m2","m3"]), "v1"))

    def test_cache_checks_version_privacy_and_source_references(self):
        store = self.start_store()
        rows = store.exact(["m2","m3"])
        bad = self.summary()
        bad["items"][0]["source_ids"] = ["foreign"]
        self.assertFalse(store.save_summary(rows, "version", bad))
        self.assertTrue(store.save_summary(rows, "version", self.summary()))
        with self.repo.transaction() as db:
            db.execute("INSERT INTO preference_versions VALUES (?,1)", (self.owner,))
        self.assertIsNone(store.load_summary(rows, "version"))
        self.assertFalse(store.save_summary(rows, "version", self.summary()))
        with self.repo.transaction() as db:
            db.execute("DELETE FROM preference_versions WHERE owner_id=?", (self.owner,))
            db.execute("UPDATE conversation_state SET version=version+1 WHERE conversation_id=?", (self.cid,))
        self.assertFalse(store.save_summary(rows, "version", self.summary()))

    def test_regenerate_excludes_later_cache_and_new_history(self):
        store = self.start_store()
        rows = store.exact(["m2","m3"])
        self.assertTrue(store.save_summary(rows, "old", self.summary()))
        agent_storage.finish(self.repo,self.owner,self.run,"completed",{"assistant_text":"ok","trace":{}})
        rid, _, snap = agent_storage.start(self.repo,self.owner,self.cid,"next","next question")
        later = agent_storage.RunHistoryStore(self.repo,self.owner,self.cid,rid,snap)
        self.assertTrue(later.save_summary(rows, "new", self.summary()))
        agent_storage.finish(self.repo,self.owner,rid,"completed",{"assistant_text":"later","trace":{}})
        retry, saved = agent_storage.regenerate(self.repo,self.owner,self.run,"retry")
        replay = agent_storage.RunHistoryStore(self.repo,self.owner,self.cid,retry,saved)
        self.assertFalse(replay.can_generate_summary)
        self.assertIsNone(replay.load_summary(rows,"new"))
        self.assertEqual(replay.load_summary(rows,"old"),self.summary())
        self.assertFalse(replay.save_summary(rows,"unused",self.summary()))
        self.assertEqual(replay.exact([snap["message_id"]]), [])

    def test_empty_summary_reused_and_legacy_snapshot_has_no_new_cache(self):
        store = self.start_store()
        rows = store.exact(["m2", "m3"])
        self.assertTrue(store.summary_sources_visible(rows, "version"))
        self.assertTrue(store.save_summary(rows, "version", {"items": []}))
        self.assertEqual(store.load_summary(rows, "version"), {"items": []})
        legacy = dict(self.snapshot)
        del legacy["history_preference_version"]
        old = agent_storage.RunHistoryStore(self.repo, self.owner, self.cid, self.run, legacy)
        self.assertFalse(old.can_generate_summary)
        self.assertFalse(old.summary_sources_visible(rows, "version"))
        self.assertIsNone(old.load_summary(rows, "version"))
        self.assertEqual(old.exact(["m2", "m3"]), rows)
        with self.repo.transaction() as db:
            db.execute("UPDATE messages SET uses_preferences=1 WHERE id='m3'")
        self.assertFalse(store.summary_sources_visible(rows, "version"))
        self.assertIsNone(store.load_summary(rows, "version"))

    def test_older_snapshot_reconstruction_honors_original_visibility(self):
        with self.repo.transaction() as db:
            db.execute("UPDATE messages SET content='全团总预算7654元' WHERE id='m2'")
            db.execute("UPDATE messages SET content='我们三个人' WHERE id='m40'")
            for run, mid, state, result in (
                    ("cancel","m2","cancelled",None),("old","m74","completed","{}"),
                    ("later_retry","m2","completed","{}")):
                db.execute("""INSERT INTO runs
                    (id,conversation_id,owner_id,message_id,client_request_id,request_text,state,created_at,result_json)
                    VALUES (?,?,?,?,?,'text',?,'2026-12-03',?)""",
                           (run,self.cid,self.owner,mid,run,state,result))
        _, snap = agent_storage.regenerate(self.repo,self.owner,"old","regenerate")
        self.assertNotIn("budget_yuan", snap["state"]["slots"])
        self.assertNotIn("travelers_total", snap["state"]["slots"])

del _PageFixture
