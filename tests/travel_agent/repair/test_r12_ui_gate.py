"""The UI gate preserves evidence layers and authorizes live startup before dispatch."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from scripts.travel_agent import repair_ui_gate as ui


class UIRepairGate(unittest.TestCase):
    root = Path(__file__).resolve().parents[3]

    def run_gate(self, directory, *, mode, budget=None, authorization=None):
        args = SimpleNamespace(out=Path(directory)/"out", mode="ui", ui_mode=mode, case_set="ui-smoke",
                               checkpoint="R12.3", budget_file=budget, authorization_record=authorization)
        code = ui.run_ui_gate(self.root, args)
        summary, = args.out.glob("*/summary.json")
        return code, json.loads(summary.read_bytes())

    def test_no_live_authorization_gates_all_eight_cases(self):
        with TemporaryDirectory() as tmp, patch.object(ui, "run_live") as live:
            code, result = self.run_gate(tmp, mode="live")
        live.assert_not_called()
        self.assertEqual((code, result["status"], result["layer"]), (2, "BLOCKED", "ui+live"))
        self.assertEqual((result["planned"], result["executed"], result["blocked"]), (8, 0, 8))
        self.assertEqual((result["model_http_requests"], result["observable_external_requests"]), (0,0))
        self.assertEqual(result["reason"], "live_authorization_required")

    def test_business_budget_is_not_live_ui_authorization(self):
        with TemporaryDirectory() as tmp, patch.object(ui, "run_live") as live:
            root = Path(tmp)
            auth = root/"auth.json"
            budget = root/"budget.json"
            auth.write_text(json.dumps({"gate":"R12", "mode":"business_live", "case_set":"smoke",
                                        "source":"fixture test"}), encoding="utf-8")
            budget.write_text("{}", encoding="utf-8")
            code, result = self.run_gate(root, mode="live", budget=budget, authorization=auth)
        live.assert_not_called()
        self.assertEqual((code,result["reason"]), (2,"authorization_scope_mismatch"))

    def test_fixture_results_keep_real_browser_evidence_separate(self):
        def execution(_root, output, _plan):
            child = output/"browser"
            child.mkdir()
            evidence = child/"summary.json"
            evidence.write_text("{}", encoding="utf-8")
            cases = {name: {"status":"PASS","inputs":[{"text":"游客输入"}],"turns":[]}
                     for name in ui.UI_CASES}
            return {"status":"PASS","cases":cases,"browser_summary":"browser/summary.json",
                    "model_http_requests":0,"observable_external_requests":0}
        with TemporaryDirectory() as tmp, patch.object(ui, "run_fixture", side_effect=execution), \
                patch.object(ui, "run_live") as live:
            code, result = self.run_gate(tmp, mode="fixture")
        live.assert_not_called()
        self.assertEqual((code,result["status"],result["layer"]), (0,"PASS","ui+fixture"))
        self.assertEqual((result["planned"],result["executed"],result["passed"]), (8,8,8))
        self.assertEqual([row["id"] for row in result["results"]], [f"UI{i:02}" for i in range(1,9)])
        self.assertTrue(all(row["model_mode"]=="fixture" for row in result["results"]))

    def test_fixture_refuses_live_budget_flags(self):
        with TemporaryDirectory() as directory, patch("scripts.travel_agent.repair_ui_gate.run_fixture") as worker:
            args = SimpleNamespace(out=Path(directory)/"out", mode="ui", ui_mode="fixture", case_set="ui-smoke",
                                   checkpoint="R12.3", budget_file=Path(directory)/"budget.json",
                                   authorization_record=None)
            self.assertEqual(ui.run_ui_gate(self.root, args), 2)
            result, = args.out.glob("*/summary.json")
            self.assertEqual(json.loads(result.read_bytes())["reason"], "live_budget_invalid_for_fixture")
            worker.assert_not_called()

    def test_batch_budget_reaches_browser_service_thread(self):
        from threading import Event
        from backend.dispatch_budget import ACTIVE_BATCH_BUDGET, DispatchLimit, dispatch, use_batch_budget

        received = []
        finished = Event()

        def serve(*, sockets):
            received.append(ACTIVE_BATCH_BUDGET.get())
            with dispatch("model", tokens=5):
                received.append("model_sent")
            try:
                with dispatch("weather"):
                    received.append("unexpected_dispatch")
            except DispatchLimit as error:
                received.append(error.code)
            finished.set()

        limits = {"max_model_requests":1,"max_external_requests":0,"max_output_token_allowance":5,"max_seconds":10}
        with use_batch_budget(limits) as budget, patch("uvicorn.Server", return_value=SimpleNamespace(run=serve)):
            _, thread = ui._start(None, None)
            self.assertTrue(finished.wait(5))
            thread.join(5)
            self.assertEqual(received, [budget, "model_sent", "budget_exhausted"])
            self.assertEqual((budget.summary()["model_requests"],budget.summary()["external_requests"]),(1,0))

    def test_sqlite_guard_accepts_temporary_uri_and_denies_other_database(self):
        from unittest.mock import Mock

        with TemporaryDirectory() as path, TemporaryDirectory() as outside:
            temp = Path(path).resolve()
            original = Mock()
            connect = ui._scoped_connection(original, temp)
            local = temp/"isolated.sqlite"
            connect(str(local))
            connect(local.as_uri()+"?mode=ro", uri=True)
            with self.assertRaises(PermissionError):
                connect(str(Path(outside)/"real.sqlite"))
            self.assertEqual(original.call_count,2)

    def test_valid_ui_scope_reserves_and_accounts_usage_without_contacting_service(self):
        from datetime import datetime, timedelta, timezone
        limits = {"max_model_requests":2,"max_external_requests":1,"max_output_token_allowance":20,"max_seconds":30}
        request = {"gate":"R12","mode":"ui","ui_mode":"live","case_set":"ui-smoke","source":"unit fixture",
                   "expires_at":(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat(),"limits":limits}
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            auth, budget = folder/"auth.json", folder/"budget.json"
            auth.write_text(json.dumps(request),encoding="utf8")
            budget.write_text(json.dumps(limits),encoding="utf8")
            record = {"reason":"live_supplier_missing","cases":{},"model_http_requests":1,
                      "observable_external_requests":1,"usage":{"reserved_output_tokens":12},"elapsed_ms":1000}
            with patch.object(ui,"run_live",return_value=record) as live:
                code, result = self.run_gate(folder,mode="live",budget=budget,authorization=auth)
            live.assert_called_once()
            self.assertEqual((code,result["reason"]),(2,"live_supplier_missing"))
            journal = json.loads((folder/"auth.json.usage.json").read_bytes())
            self.assertEqual(journal["runs"][0]["consumed"], {
                "max_model_requests":1,"max_external_requests":1,"max_output_token_allowance":12,"max_seconds":1,
            })

    def test_secret_is_not_copied_to_browser_evidence(self):
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            out = directory/"out"
            out.mkdir()
            secret = "fixture@example.com/a"
            (directory/"browser-cases.json").write_text('{"visible":"fixture%40example.com%2Fa"}',encoding="utf8")
            result = ui._live_browser_result(out, directory, (secret,))
            self.assertEqual(result["reason"],"credential_visible_in_browser")
            self.assertEqual(list(out.iterdir()),[])
