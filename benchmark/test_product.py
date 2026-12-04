"""Offline request, isolation and data-integrity checks."""
import asyncio
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx2

from benchmark.core import ROOT, load_matrix
from benchmark.evidence import Journal, sanitize
from benchmark.materials import Materials
from benchmark.oracle import assess, check_names
from benchmark.product import exercise_text, exercise_product, fixture_reply
from benchmark.results import aggregate


def scripted_model(request):
    body = json.loads(request.content)
    prompt = next(m["content"] for m in reversed(body["messages"]) if m["role"]=="user")
    content = json.dumps({"kind":"answer","text":"离线脚本应答。","uncertainties":[],"evidence_ids":[]},ensure_ascii=False)
    if "tools" not in body:
        content="离线脚本应答 " + prompt
    return httpx2.Response(200,json={"model":body["model"],"choices":[{"finish_reason":"stop","message":{"content":content}}],
                                    "usage":{"prompt_tokens":23,"completion_tokens":4}})


def scripted_weather(request):
    body=json.loads(request.content)
    name=next((x["function"]["name"] for x in body.get("tools",[])
               if "weather_forecast" in x["function"]["name"]),None)
    if name and not any(m["role"]=="tool" for m in body["messages"]):
        arguments=json.dumps({"place":"梵净山东门","date":"2026-12-04"},ensure_ascii=False)
        message={"tool_calls":[{"id":"weather-test","type":"function","function":{"name":name,"arguments":arguments}}]}
    else:
        message={"content":json.dumps({"kind":"answer","text":"12月4日梵净山东门降雨概率为73%。",
                                       "uncertainties":[],"evidence_ids":[]},ensure_ascii=False)}
    return httpx2.Response(200,json={"choices":[{"finish_reason":"tool_calls" if "tool_calls" in message else "stop",
                                                 "message":message}]})


def case_fixture(uid):
    return next(e["original"] for e in load_matrix() if e["original"]["id"]==uid)


class ProductOffline(unittest.TestCase):
    def test_base_serialized_requests_and_history(self):
        m = Materials(ROOT)
        settings = SimpleNamespace(get=lambda _: "offline-test-credential")
        with TemporaryDirectory() as work:
            log = Journal(Path(work)/"events")
            asyncio.run(exercise_text("B0",["初次","续问"],m,settings,log,2,
                                      transport=httpx2.MockTransport(scripted_model)))
            data = log.rows()
            sent = [e["body"] for e in data if e["kind"]=="model_request"]
            self.assertEqual(len(sent),2)
            self.assertEqual(set(sent[1]),{"model","messages","stream","max_tokens","reasoning_effort","thinking"})
            self.assertEqual([m["role"] for m in sent[1]["messages"]],["system","user","assistant","user"])
            self.assertEqual(sent[1]["messages"][-2]["content"],"离线脚本应答 初次")

    def test_b2_has_no_tools_even_if_script_proposes_one(self):
        def script(request):
            raw = json.loads(request.content)
            self.assertNotIn("tools",raw)
            self.assertNotIn("response_format",raw)
            self.assertEqual(len(raw["messages"]),3)
            return scripted_model(request)
        settings = SimpleNamespace(get=lambda _: "offline-test-credential")
        with TemporaryDirectory() as work:
            log = Journal(Path(work)/"events")
            asyncio.run(exercise_text("B2",["查贵州"],Materials(ROOT),settings,log,1,
                                      transport=httpx2.MockTransport(script)))
            self.assertFalse(any(e["kind"].startswith("supplier_") for e in log.rows()))

    def test_b5_real_local_http_message_chain_and_group_isolation(self):
        case = case_fixture("GZ-UNDERSTANDING-004")
        with TemporaryDirectory() as work, patch.dict(os.environ,{"MAAS_API_KEY":"offline-test-credential"}):
            owners = []
            for number in (1,2):
                folder = Path(work)/str(number)
                folder.mkdir()
                log = Journal(folder/"events",("offline-test-credential",))
                exercise_product(case,folder/"isolated",log,8,transport=httpx2.MockTransport(scripted_model))
                records = log.rows()
                turns = [e for e in records if e["kind"]=="turn_finished"]
                self.assertEqual(len(turns),1)
                self.assertTrue(turns[0]["entry_verified"])
                self.assertEqual(turns[0]["input"],case["conversation"][0]["content"])
                self.assertTrue(any(e["kind"]=="model_request" and e["mode"]=="scripted_model" for e in records))
                owners.extend(e["owner_id"] for e in records if e["kind"]=="test_account")
            self.assertEqual(len(set(owners)),2)

    def test_browser_and_business_sql_in_isolation(self):
        specimen = case_fixture("GZ-BUSINESS-ACCEPTANCE-002")
        with TemporaryDirectory() as work, patch.dict(os.environ,{"MAAS_API_KEY":"offline-test-credential"}):
            folder=Path(work)
            log=Journal(folder/"events",("offline-test-credential",))
            exercise_product(specimen,folder/"isolated",log,12,browser=True,transport=httpx2.MockTransport(scripted_model))
            events=log.rows()
            self.assertTrue(any(e.get("verified") for e in events if e["kind"]=="browser_turn"))
            before = next(e["snapshot"] for e in events if e["kind"]=="business_before")
            checkpoint = next(e["snapshot"] for e in events if e["kind"]=="business_checkpoint")
            final = next(e["snapshot"] for e in events if e["kind"]=="business_after")
            for table in ("trip_rows","trips","keys"):
                self.assertEqual((before[table],checkpoint[table],final[table]),([],[],[]),table)
            checks,_ = assess(specimen,events)
            self.assertIs(checks["turn_1_no_write"],True)
            self.assertTrue((folder/"isolated"/"turn-1.png").is_file())

    def test_controlled_weather_readback_and_missing_readback(self):
        case=case_fixture("GZ-TOOL-DECISION-003")
        with TemporaryDirectory() as work, patch.dict(os.environ,{"MAAS_API_KEY":"offline-test-credential"}):
            folder=Path(work)
            log=Journal(folder/"events",("offline-test-credential",))
            exercise_product(case,folder/"isolated",log,8,transport=httpx2.MockTransport(scripted_weather))
            events=log.rows()
            checks,calls=assess(case,events)
            self.assertTrue(all(checks.values()),checks)
            self.assertEqual(calls[0]["source_mode"],"simulated_provider")
            self.assertTrue(any(e.get("mode")=="simulated_provider" for e in events if e["kind"]=="supplier_result"))
            for event in events:
                if event["kind"]=="model_request":
                    event["body"]["messages"]=[m for m in event["body"]["messages"] if m["role"]!="tool"]
            changed,_=assess(case,events)
            self.assertFalse(next(value for key,value in changed.items() if key.startswith("rain_probability")))

    def test_rollback_only_after_valid_insert_and_preserves_state(self):
        import sqlite3
        from contextlib import closing
        from benchmark.business import rollback_fault
        with TemporaryDirectory() as work, closing(sqlite3.connect(Path(work)/"isolated.db")) as db:
            journal=Journal(Path(work)/"events")
            db.executescript("CREATE TABLE trip_versions (trip_id TEXT, revision INT); "
                             "CREATE TABLE save_keys (owner_id TEXT, trip_id TEXT, revision INT);")
            with rollback_fault(Path(work)/"isolated.db","owner",journal):
                with db:
                    db.execute("INSERT INTO save_keys VALUES ('owner','before',1)")
                with self.assertRaisesRegex(sqlite3.IntegrityError,"benchmark_after_version_insert"):
                    with db:
                        db.execute("INSERT INTO trip_versions VALUES ('test',1)")
                        db.execute("INSERT INTO save_keys VALUES ('owner','test',1)")
                self.assertEqual(db.execute("SELECT count(*) FROM trip_versions").fetchone()[0],0)
                self.assertEqual(db.execute("SELECT count(*) FROM save_keys").fetchone()[0],1)

    def test_no_calls_and_missing_readback(self):
        b = case_fixture("GZ-TOOL-DECISION-007")
        relevant = {"kind":"turn_finished","turn":1,"run_id":"a","answer":"哪座站？","entry_verified":True}
        actions = [{"id":"p","type":"function","function":{"name":"local_action","arguments":"{}"}}]
        events = [relevant, {"kind":"model_request","request_id":"m","run_id":"a","body":{"messages":[]}},
                  {"kind":"model_response","request_id":"m","http":200,
                   "payload":{"choices":[{"message":{"tool_calls":actions}}]}}]
        result, _ = assess(b, events)
        self.assertFalse(result["no_calls"])
        required = case_fixture("GZ-EXECUTION-CHAIN-004")
        checks,_ = assess(required,[relevant])
        self.assertIsNone(checks["catalog_then_forecast"])
        self.assertEqual(set(checks),set(check_names(required)))

    def test_source_failure_and_invalid_fixture_not_real_success(self):
        self.assertEqual(fixture_reply("route",{"profile":"car"},"invalid_route")["duration_s"],-60)
        self.assertIsNone(fixture_reply("route",{"profile":"car"},"timeout"))
        self.assertEqual(fixture_reply("weather_forecast",{"start_date":"2026-12-03"},"missing_probability")
                         ["daily"]["precipitation_probability_max"],[None])

    def test_redaction_before_persistence(self):
        cleaned = sanitize({"cookie":"a","confirmation_token":"b","url":"https://host?key=secret&day=2026",
                            "reply":"Bearer mytoken","choice":{"reasoning_content":"hidden","answer":"visible"},
                            "nested":"embeddedCredential"}, ("embeddedCredential",))
        self.assertEqual(cleaned,{"url":"https://host?key=[redacted]&day=2026","reply":"Bearer [redacted]",
                                  "choice":{"answer":"visible"},"nested":"[redacted]"})

    def test_report_denominators_with_three_repeats(self):
        rows = [{"id":"A","status":s,"score":None,"dimensions":["completion"],"layer":"A"} for s in
                ("PASS","FAIL","PASS")]
        rows += [{"id":i,"status":s,"score":None,"dimensions":["completion"],"layer":"A"}
                 for i,s in (("B","FAIL"),("C","BLOCKED"),("D","NOT_RUN"),("E","NOT_APPLICABLE"))]
        out = aggregate(rows)
        self.assertEqual(out["planned"],6)
        self.assertEqual(out["attempted"],5)
        self.assertAlmostEqual(out["pass_fraction"],1/3)
        self.assertEqual(out["attempt_pass_rate"],.5)
