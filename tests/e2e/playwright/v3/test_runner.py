import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from zipfile import ZipFile

from run import load_cases, ledger_rows, model_trace, parse_args, provider_records, same_origin, save_ui_trace


class RunnerTests(unittest.TestCase):
    def test_live_single_case_requires_approval_and_explicit_request_cap(self):
        shared = ["--output-dir", "private", "--server-python", "python"]
        offline = parse_args([*shared, "--mode", "offline", "--case", "P0-01"])
        self.assertEqual(offline.case, "P0-01")
        live_args = [*shared, "--mode", "live", "--credential-file", "local.env",
                     "--authorization-reference", "approval"]
        self.assertIsNone(parse_args(live_args).case)
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parse_args([*live_args, "--case", "P0-01"])
        retest = parse_args([*live_args, "--case", "P0-01", "--max-requests", "12"])
        self.assertEqual((retest.case, retest.max_requests), ("P0-01", 12))
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parse_args([*live_args, "--case", "P0-01", "--max-requests", "91"])

    def test_case_matrix_contains_four_chronological_dialogues(self):
        cases = load_cases()
        self.assertEqual([(case["test_id"], len(case["turns"])) for case in cases],
                         [("P0-01", 4), ("P0-02", 4), ("P0-03", 4), ("P0-04", 6)])
        self.assertEqual(cases[1]["turns"][1], "确认单写西门。")
        self.assertEqual(cases[3]["turns"][-1], "先按天给个能休息的草案，周五下午要回贵阳出发，不用订。")

    def test_loopback_rule_stops_external_and_deceptive_hosts(self):
        origin = "http://127.0.0.1:9999"
        self.assertTrue(same_origin(origin + "/api/v2/runs", origin))
        for url in ("http://127.0.0.1:9998", origin + "@example.test",
                    "https://example.test/" + origin, "https://127.0.0.1:9999"):
            self.assertFalse(same_origin(url, origin))

    def test_wire_ledger_ignores_partial_line_and_trace_preserves_zero_schema_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "model-requests.jsonl"
            row = {"kind": "model_request", "run_id": "r_demo"}
            path.write_text(json.dumps(row) + '\n{"part', encoding="utf-8")
            self.assertEqual(ledger_rows(path), [row])
        events = [{"type": "model.responded", "seq": 9, "payload": {
            "context_window": {"tool_schema_tokens_estimated": 0, "token_estimates": {"prompt": 255}},
            "tool_schema_hashes": {}, "finish_reason": "stop",
        }}]
        step = model_trace(events)[0]
        self.assertEqual((step["schema_count"], step["schema_tokens_estimated"],
                          step["system_tokens_estimated"], step["finish_reason"]), (0, 0, 255, "stop"))

    def test_provider_response_joins_by_request_id_without_run_id(self):
        rows = [
            {"kind": "model_request", "run_id": "r_other", "request_id": "req_other"},
            {"kind": "model_request", "run_id": "r_demo", "request_id": "req_demo"},
            {"kind": "model_response", "request_id": "req_other"},
            {"kind": "model_response", "request_id": "req_demo", "finish_reason": "length"},
            {"kind": "request_blocked", "run_id": "r_demo"},
        ]
        self.assertEqual(provider_records(rows, "r_demo"), [rows[1], rows[3], rows[4]])

    def test_ui_trace_retains_actions_and_images_but_discards_http_records_and_bodies(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / "raw.zip"
            output = Path(tmp) / "sanitized.zip"
            with ZipFile(raw, "w") as source:
                source.writestr("trace.network", '{"headers":[{"name":"Cookie","value":"fixture"}]}')
                source.writestr("resources/body.json", '{"value":"fixture"}')
                source.writestr("trace.trace", "\n".join(json.dumps(row) for row in [
                    {"type": "before", "method": "click"},
                    {"type": "screencast-frame", "sha1": "screen.jpeg"},
                ]))
                source.writestr("resources/screen.jpeg", b"screen")
            save_ui_trace(raw, output)
            with ZipFile(output) as result:
                self.assertEqual(result.read("trace.network"), b"")
                self.assertNotIn("resources/body.json", result.namelist())
                self.assertIn(b'"click"', result.read("trace.trace"))
                self.assertEqual(result.read("resources/screen.jpeg"), b"screen")


if __name__ == "__main__":
    unittest.main()
