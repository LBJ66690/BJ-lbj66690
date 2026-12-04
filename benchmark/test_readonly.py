import asyncio
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx2

from benchmark.core import ROOT
from benchmark.evidence import Journal
from benchmark.materials import Materials
from benchmark.oracle import assess
from benchmark.readonly import DATABASE_NAME, exercise_readonly
from benchmark.results import evidence_stats
from benchmark.test_product import case_fixture, scripted_model, scripted_weather


class ReadonlyAcceptance(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        credentials = patch.dict(os.environ,{"MAAS_API_KEY":"offline-test-credential"})
        credentials.start()
        self.addCleanup(credentials.stop)
        self.base = Path(self.temp.name)
        self.materials = Materials(ROOT)

    def exercise(self, case, folder, script):
        journal = Journal(self.base/(folder+".jsonl"))
        asyncio.run(exercise_readonly(case,self.base/folder,journal,20,self.materials,
                                      transport=httpx2.MockTransport(script)))
        return journal.rows()

    def test_weather_proposal_readback_and_frozen_materials(self):
        case = case_fixture("GZ-TOOL-DECISION-003")
        events = self.exercise(case,"weather",scripted_weather)
        checks,calls = assess(case,events)
        self.assertTrue(all(v is True for v in checks.values()),checks)
        self.assertEqual(calls[0]["source_mode"],"simulated_provider")
        self.assertTrue(any(r["matches_observation"] for r in calls[0]["readbacks"]))
        stats = evidence_stats(events)
        self.assertEqual(stats["db_verified"],0)
        self.assertEqual(stats["requests"],{"scripted_model":2})
        body = next(e["body"] for e in events if e["kind"]=="model_request")
        for k in ("knowledge","skills"):
            pack = self.materials.pack(k,case["conversation"][0]["content"])
            self.assertIn(pack["text"],[m["content"] for m in body["messages"]])

    def test_unoffered_write_rejected_and_database_locked(self):
        calls = []
        def provider(request):
            body = json.loads(request.content)
            offered = {x["function"]["name"] for x in body.get("tools",[])}
            self.assertLessEqual(offered,{"resolve_guizhou_place","search_guizhou_knowledge","read_observation","read_saved_trip"})
            calls.append(offered)
            if len(calls)>1:
                return scripted_model(request)
            self.assertIn("resolve_guizhou_place",offered)
            with closing(sqlite3.connect(self.base/"deny"/DATABASE_NAME, timeout=0)) as db:
                with self.assertRaisesRegex(sqlite3.OperationalError,"locked"):
                    db.execute("INSERT INTO trips(trip_id) VALUES ('unauthorized')")
            tool = {"id":"deny-test","type":"function","function":{"name":"propose_trip_draft","arguments":"{}"}}
            return httpx2.Response(200,json={"choices":[{"finish_reason":"tool_calls","message":{"tool_calls":[tool]}}]})
        events = self.exercise(case_fixture("GZ-UNDERSTANDING-004"),"deny",provider)
        result = next(e["record"]["result"] for e in events if e["kind"]=="turn_finished")
        self.assertTrue(any(t.get("status")=="FAIL" for t in result["trace"]["tools"]))
        self.assertFalse(any(e["kind"]=="supplier_result" for e in events))
        with closing(sqlite3.connect(self.base/"deny"/DATABASE_NAME)) as db:
            for table in ("trips","trip_versions","planning_drafts","save_keys","preferences","conversation_state"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0],0,table)

    def test_history_visible_only_within_attempt(self):
        case = case_fixture("GZ-MULTI-TURN-001")
        one = self.exercise(case,"first",scripted_model)
        two = self.exercise(case_fixture("GZ-UNDERSTANDING-004"),"second",scripted_model)
        def requests(events):
            return [e["body"]["messages"] for e in events if e["kind"]=="model_request"]
        first_question = case["conversation"][0]["content"]
        self.assertIn(first_question,[m["content"] for m in requests(one)[-1] if m["role"]=="user"])
        self.assertFalse(any(first_question in m["content"] for messages in requests(two) for m in messages))
        conversations = [next(e["conversation"] for e in events if e["kind"]=="readonly_boundary")
                         for events in (one,two)]
        self.assertNotEqual(*conversations)
