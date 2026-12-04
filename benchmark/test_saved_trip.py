import asyncio
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx2

from benchmark.core import ROOT
from benchmark.evidence import Journal
from benchmark.materials import Materials
from benchmark.oracle import assess
from benchmark.product import exercise_product, seed_saved_history
from benchmark.readonly import exercise_readonly
from benchmark.test_product import case_fixture


def saved_trip_model(request):
    messages = json.loads(request.content)["messages"]
    replies = [json.loads(m["content"]) for m in messages if m["role"]=="tool"]
    if not replies:
        name,args = "read_saved_trip",{}
    elif len(replies)==1:
        name,args = "resolve_guizhou_place",{"query":replies[0]["data"]["poi_ids"][0]}
    else:
        label = replies[-1]["data"]["matches"][0]["label"]
        message = {"content":json.dumps({"kind":"answer","text":label,"uncertainties":[],
                                         "evidence_ids":[replies[-1]["evidence_id"]]},ensure_ascii=False)}
        return httpx2.Response(200,json={"choices":[{"finish_reason":"stop","message":message}]})
    action = {"id":f"step-{len(replies)+1}","type":"function",
              "function":{"name":name,"arguments":json.dumps(args,ensure_ascii=False)}}
    return httpx2.Response(200,json={"choices":[{"finish_reason":"tool_calls","message":{"tool_calls":[action]}}]})


class SavedTripAcceptance(unittest.TestCase):
    def test_formal_tool_chain(self):
        case = case_fixture("GZ-TOOL-DECISION-012")
        for group in ("B4","B5"):
            with self.subTest(group=group), TemporaryDirectory() as work, patch.dict(
                    os.environ,{"MAAS_API_KEY":"offline-test-credential"}):
                folder = Path(work)
                journal = Journal(folder/"events")
                args = case,folder/"instance",journal,8
                transport = httpx2.MockTransport(saved_trip_model)
                if group=="B4":
                    asyncio.run(exercise_readonly(*args,Materials(ROOT),transport=transport))
                else:
                    exercise_product(*args,transport=transport)
                checks,calls = assess(case,journal.rows())
                self.assertTrue(all(v is True for v in checks.values()),checks)
                self.assertEqual([c["tool"] for c in calls],["saved_trip","catalog"])
                events = journal.rows()
                downstream = calls[1]["proposal_request"]
                request = next(e for e in events if e["kind"]=="model_request" and e["request_id"]==downstream)
                request["body"]["messages"] = [m for m in request["body"]["messages"] if m["role"]!="tool"]
                self.assertIs(assess(case,events)[0]["saved_trip_then_catalog"],False)

    def test_other_account_cannot_read_or_override_owner(self):
        from travel_state_app import TravelApplication
        from uuid import uuid4
        case = case_fixture("GZ-TOOL-DECISION-012")
        for group in ("B4","B5"):
            with self.subTest(group=group), TemporaryDirectory() as work, patch.dict(
                    os.environ,{"MAAS_API_KEY":"offline-test-credential"}):
                folder = Path(work)
                journal = Journal(folder/"events")
                foreign = {}
                def seed(repo,owner,fixture,log):
                    seed_saved_history(repo,owner,fixture,log)
                    other = TravelApplication(repo.path).create_account("other-user",uuid4().hex)
                    other_log = Journal(folder/"other-events")
                    seed_saved_history(repo,other,{**fixture,"target_pois":["qingyan"]},other_log)
                    foreign.update(owner_id=other,trip_id=other_log.rows()[0]["trip_id"])

                def probe(request):
                    body = json.loads(request.content)
                    receipts = [json.loads(m["content"]) for m in body["messages"] if m["role"]=="tool"]
                    seq = len(receipts)
                    if seq<3:
                        args = [{},{"trip_id":foreign["trip_id"]},{"owner_id":foreign["owner_id"]}][seq]
                        call = {"id":f"probe-{seq}","type":"function","function":{
                            "name":"read_saved_trip","arguments":json.dumps(args)}}
                        return httpx2.Response(200,json={"choices":[{"finish_reason":"tool_calls",
                                               "message":{"tool_calls":[call]}}]})
                    return httpx2.Response(200,json={"choices":[{"finish_reason":"stop","message":{"content":
                        json.dumps({"kind":"answer","text":"已核查。","uncertainties":[],"evidence_ids":[]})}}]})

                entry = "benchmark.readonly" if group=="B4" else "benchmark.product"
                with patch(entry+".seed_saved_history",seed):
                    args = case,folder/"instance",journal,12
                    transport = httpx2.MockTransport(probe)
                    if group=="B4":
                        asyncio.run(exercise_readonly(*args,Materials(ROOT),transport=transport))
                    else:
                        exercise_product(*args,transport=transport)
                events = journal.rows()
                _,calls = assess(case,events)
                self.assertEqual(calls[0]["raw"]["poi_ids"],["osm-way-511605339"])
                self.assertEqual(calls[1]["raw"],{"status":"not_found","poi_ids":[]})
                self.assertEqual(calls[2]["execution"]["status"],"FAIL")
                self.assertTrue(all("qingyan" not in json.dumps(c["raw"]) for c in calls))
