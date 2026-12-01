"""A required regression assertion executes the actual suites and preserves failure."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.travel_agent import run_repair_gate as runner


class RequiredRegression(unittest.TestCase):
    def test_regression_assertion_uses_real_suite_result(self):
        manifest = runner.load_manifest(Path("docs/repair/gate_manifest.json"))
        actual = manifest["gates"]["R11"]
        declarations = [test for spec in actual["checkpoints"].values() for test in spec["tests"]]
        test = next(t for t in declarations if t["id"] == "T11-15")
        test["executor"] = "regression"
        scope = "tests/travel_agent/m19"
        regression = [[scope, "test_probe.py"]]
        actual["checkpoints"] = {"R11.3": {"required_layers": ["offline"], "tests": [test]}}
        actual["regression"] = regression

        with TemporaryDirectory() as temp:
            root = Path(temp)
            doc = root / "docs/repair/gate_manifest.json"
            doc.parent.mkdir(parents=True)
            doc.write_text(json.dumps(manifest), encoding="utf-8")
            directory = root / scope
            directory.mkdir(parents=True)
            suite = directory / "test_probe.py"
            output = root / "evidence"
            for line, expected, code in (("pass", "PASS", 0), ("self.fail('mandatory')", "FAIL", 1)):
                with self.subTest(status=expected):
                    suite.write_text(
                        "import unittest\nclass Regression(unittest.TestCase):\n"
                        f" def test_gate(self): {line}\n",
                        encoding="utf-8",
                    )
                    with patch.object(runner, "ROOT", root):
                        rc = runner.main(["--gate", "R11", "--checkpoint", "R11.3", "--mode", "offline",
                                          "--out", str(output / expected)])
                    self.assertEqual(rc, code)
                    path, = (output / expected).glob("*/summary.json")
                    evidence = json.loads(path.read_bytes())
                    self.assertEqual(evidence["regression_assertion"], {
                        "test_id": "T11-15", "status": expected, "suite_count": 1, "tests_run": 1,
                    })
                    self.assertEqual(evidence["suites"][0]["status"], expected)
