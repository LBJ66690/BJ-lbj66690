"""R00 runner preflight acceptance."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from scripts.travel_agent.run_repair_gate import baseline


class BaselineTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.git("init", "-q")
        (self.root / "existing.txt").write_text("original", encoding="utf-8")
        self.git("add", "existing.txt")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                 "commit", "-qm", "fixture baseline")

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.root), *args])

    def test_t00_01_dirty_tree_is_recorded_without_writes(self):
        (self.root / "existing.txt").write_text("work in progress", encoding="utf-8")
        (self.root / "new.txt").write_text("untracked work", encoding="utf-8")
        before = self.git("status", "--porcelain")
        result = baseline(self.root, environ={})
        self.assertEqual(result["head"], self.git("rev-parse", "HEAD").decode().strip())
        self.assertEqual(result["worktree_status"], before.decode().splitlines())
        self.assertEqual(self.git("status", "--porcelain"), before)
        self.assertEqual((self.root / "existing.txt").read_text(encoding="utf-8"), "work in progress")

    def test_t00_02_missing_inputs_and_redacted_presence(self):
        secret = "test-only-do-not-export-value"
        (self.root / ".env").write_text(f"MAAS_API_KEY={secret}\n", encoding="utf-8")
        result = baseline(self.root, environ={})
        self.assertNotIn(secret, repr(result))
        self.assertTrue(result["credentials"]["MAAS_API_KEY"])
        self.assertFalse(result["credentials"]["RADEON_API_KEY"])
        self.assertFalse(result["references"]["DEV_PROGRESS.md"])
        self.assertFalse(result["references"]["word_materials"])
        self.assertFalse(result["mcp"]["present"])



class RunnerIsolationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def run_suite(self, *sources):
        from scripts.travel_agent.run_repair_gate import run_suite
        suites = []
        for index, source in enumerate(sources):
            path = self.root / str(index)
            path.mkdir()
            if source is not None:
                (path / "test_same.py").write_text(source, encoding="utf-8")
            suites.append(run_suite(self.root, path, "test_*.py"))
        return suites

    def test_t00_03_empty_suite_fails(self):
        run, = self.run_suite(None)
        self.assertEqual((run["status"], run["tests_run"]), ("FAIL", 0))

    def test_t00_04_failure_is_not_pass(self):
        run, = self.run_suite("import unittest\nclass T(unittest.TestCase):\n def test_x(self): self.fail('fixture failure')")
        self.assertEqual((run["status"], run["failures"]), ("FAIL", 1))

    def test_t00_05_missing_import_is_blocked(self):
        run, = self.run_suite("import repair_missing_fixture_dependency")
        self.assertEqual(run["status"], "BLOCKED")
        self.assertEqual(run["passed"], 0)
        self.assertIn("repair_missing_fixture_dependency", run["log"])

    def test_t00_06_same_filename_isolated(self):
        template = "import unittest\nclass T(unittest.TestCase):\n def test_{name}(self): pass"
        a, b = self.run_suite(template.format(name="alpha"), template.format(name="beta"))
        self.assertEqual([(run["status"], run["tests_run"]) for run in (a, b)], [("PASS", 1), ("PASS", 1)])
        self.assertIn("test_alpha", a["log"])
        self.assertIn("test_beta", b["log"])

    def test_offline_rejects_external_socket(self):
        code = "import unittest,socket\nclass T(unittest.TestCase):\n def test_x(self):\n  with self.assertRaises(PermissionError): socket.create_connection(('192.0.2.1', 443))"
        run, = self.run_suite(code)
        self.assertEqual(run["status"], "PASS")


class ManifestTests(unittest.TestCase):
    def test_t00_07_required_tests_have_explicit_state(self):
        from scripts.travel_agent.run_repair_gate import load_manifest
        root = Path(__file__).resolve().parents[3]
        manifest = load_manifest(root / "docs/repair/gate_manifest.json")
        self.assertEqual(len(manifest["cases"]), 30)
        self.assertEqual(set(manifest["gates"]), {f"R{i:02}" for i in range(13)})
        self.assertTrue(all(item["status"] == "NOT_RUN" for gate, info in manifest["gates"].items()
                            if gate != "R00" for point in info["checkpoints"].values()
                            for item in point["tests"]))

    def test_t00_08_reject_invalid_cli_values(self):
        from contextlib import redirect_stderr
        from io import StringIO
        from scripts.travel_agent.run_repair_gate import main
        with tempfile.TemporaryDirectory() as tmp, redirect_stderr(StringIO()):
            out = ["--out", tmp]
            for args in (["--gate", "R99", "--mode", "offline"],
                         ["--gate", "R00", "--mode", "undefined"],
                         ["--gate", "R12", "--checkpoint", "R12.9", "--mode", "offline"]):
                self.assertEqual(main([*args, *out]), 3)
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_t00_09_skip_and_block_prevent_pass(self):
        from scripts.travel_agent.run_repair_gate import run_suite, aggregate_status
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "test_skip.py").write_text(
                "import unittest\nclass T(unittest.TestCase):\n @unittest.skip('required fixture unavailable')\n def test_x(self): pass",
                encoding="utf-8")
            run = run_suite(root, root, "test_skip.py")
            self.assertEqual((run["status"], run["skipped"], run["passed"]), ("BLOCKED", 1, 0))
        self.assertEqual(aggregate_status(["PASS", "BLOCKED"]), "BLOCKED")
        self.assertEqual(aggregate_status(["PASS", "SKIPPED"]), "BLOCKED")
