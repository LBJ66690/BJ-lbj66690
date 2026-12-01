"""Collect the repair baseline and run registered acceptance checks."""
import hashlib
from importlib.metadata import PackageNotFoundError, version
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.phase2.doctor import parse_config

CREDENTIALS = ("MAAS_API_KEY", "RADEON_API_KEY", "AMAP_KEY", "ROLLINGGO_HOTEL_API_KEY",
               "VARIFLIGHT_API_KEY", "ANYSEARCH_API_KEY")
REFERENCES = ("AGENTS.md", "DEV_PROGRESS.md", "requirements-flight.txt",
              "requirements-search.txt", "requirements-lock-windows-py313.json",
              "scripts/start-demo.ps1", "scripts/start-local.ps1", "backend/app.py",
              "tests/travel_agent/m20", "contracts/travel_agent/v2/reply.schema.json")


def baseline(root, *, environ=None, include_local_config=True):
    """Report worktree and environment facts without emitting configuration values."""
    root = Path(root)
    env = os.environ if environ is None else environ

    def git(*args):
        return subprocess.check_output(["git", "-C", str(root), *args])

    status = git("-c", "core.quotePath=false", "status", "--porcelain", "--untracked-files=all")
    fingerprint = hashlib.sha256(status + git("diff", "--binary", "HEAD", "--"))
    for item in git("ls-files", "-o", "--exclude-standard", "-z").split(b"\0"):
        if not item:
            continue
        path = root / os.fsdecode(item)
        fingerprint.update(item + b"\0")
        if path.is_file() and not path.is_symlink():
            with path.open("rb") as stream:
                fingerprint.update(hashlib.file_digest(stream, "sha256").digest())
    remotes = {}
    for name in git("remote").decode().splitlines():
        address = git("remote", "get-url", name).decode().strip()
        address = re.sub(r"(?<=://)[^/]*@", "", address).split("?", 1)[0].split("#", 1)[0]
        remotes[name] = address
    node = shutil.which("node")
    dependencies = {}
    for name in ("mcp", "httpx2", "starlette", "uvicorn", "jsonschema"):
        try:
            dependencies[name] = version(name)
        except PackageNotFoundError:
            dependencies[name] = None
    values = parse_config(root / ".env")["values"] if include_local_config else {}
    mcp = root / ".mcp.json"
    services = {}
    mcp_status = "missing"
    if include_local_config and mcp.is_file():
        try:
            services = json.loads(mcp.read_text(encoding="utf-8-sig")).get("mcpServers")
            if not isinstance(services, dict):
                raise ValueError("invalid service mapping")
            mcp_status = "configured"
        except (ValueError, AttributeError, OSError):
            services, mcp_status = {}, "invalid"
    references = {path: (root / path).exists() for path in REFERENCES}
    references["word_materials"] = any(
        p.is_dir() and next(p.rglob("*.docx"), None) is not None for p in root.glob("*Word*"))
    return {
        "head": git("rev-parse", "HEAD").decode().strip(),
        "branch": git("branch", "--show-current").decode().strip(),
        "remotes": remotes,
        "worktree_status": status.decode("utf-8").splitlines(),
        "worktree_diff_sha256": fingerprint.hexdigest(),
        "python": {"version": sys.version.split()[0], "executable": sys.executable},
        "node_version": subprocess.check_output([node, "--version"]).decode().strip() if node else None,
        "dependencies": dependencies,
        "credentials": {name: bool((env.get(name, values.get(name)) or "").strip()) for name in CREDENTIALS},
        "model_config": {name: name in env or bool(values.get(name)) for name in
                         ("TRAVEL_MODEL_PROVIDER", "TRAVEL_MODEL_REASONING_EFFORT")},
        "mcp": {"present": mcp.is_file(), "status": mcp_status, "service_names": sorted(services)},
        "references": references,
    }



SUITE_WORKER = """
import json
from pathlib import Path
import sys
import unittest
from contextvars import ContextVar
import socket

socketpair_in_progress = ContextVar("socketpair_in_progress", default=False)
original_socketpair = socket.socketpair

def local_socketpair(*args, **kwargs):
    token = socketpair_in_progress.set(True)
    try:
        return original_socketpair(*args, **kwargs)
    finally:
        socketpair_in_progress.reset(token)

socket.socketpair = local_socketpair

def reject_network(event, args):
    # Windows implements the interpreter's internal wake-up socketpair over loopback.
    if (socketpair_in_progress.get() and event == "socket.connect"
            and isinstance(args[1], tuple) and args[1][0] in {"127.0.0.1", "::1"}):
        return
    if event in {"socket.connect", "socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr", "socket.sendto"}:
        raise PermissionError("network disabled by offline repair runner")

directory, pattern, result_file, support, root, prefixes = sys.argv[1:]
sys.path[:0] = [directory, support, root]
# An active fixture guard should report its own denial before the runner fallback.
if (Path(support) / "support" / "guards.py").is_file():
    from support.guards import install_guard_audit
    install_guard_audit()
sys.addaudithook(reject_network)
loader = unittest.defaultTestLoader
if prefixes:
    loader.testNamePatterns = [f"*.{prefix}*" for prefix in prefixes.split(",")]
suite = loader.discover(directory, pattern=pattern)
result = unittest.TextTestRunner(verbosity=2).run(suite)
missing = sum("ModuleNotFoundError:" in trace for _, trace in result.errors)
Path(result_file).write_text(json.dumps({
    "tests_run": result.testsRun, "failures": len(result.failures),
    "errors": len(result.errors), "skipped": len(result.skipped),
    "expected_failures": len(result.expectedFailures),
    "unexpected_successes": len(result.unexpectedSuccesses), "missing_dependencies": missing,
}), encoding="utf-8")
sys.exit(0 if result.wasSuccessful() else 1)
"""


def run_suite(root, directory, pattern, prefixes=()):
    from tempfile import TemporaryDirectory
    from time import monotonic

    root, directory = Path(root).resolve(), Path(directory).resolve()
    with TemporaryDirectory(prefix="travel-repair-suite-") as temp:
        result_path = Path(temp) / "result.json"
        args = [sys.executable, "-B", "-X", "utf8", "-c", SUITE_WORKER, str(directory), pattern,
                str(result_path), str(root / "tests/travel_agent"), str(root), ",".join(prefixes)]
        started = monotonic()
        proc = subprocess.run(args, cwd=root, text=True, encoding="utf-8",
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        report = {"argv": args, "process_exit_code": proc.returncode, "log": proc.stdout,
                  "elapsed_ms": round((monotonic() - started) * 1000)}
        if not result_path.is_file():
            return {**report, "status": "ERROR", "passed": 0}
        counts = json.loads(result_path.read_text(encoding="utf-8"))
    passed = counts["tests_run"] - sum(counts[name] for name in
                                     ("failures", "errors", "skipped", "expected_failures", "unexpected_successes"))
    if not counts["tests_run"] or counts["failures"] or counts["unexpected_successes"] or (
        counts["errors"] > counts["missing_dependencies"]
    ):
        status = "FAIL"
    elif counts["skipped"] or counts["missing_dependencies"] or counts["expected_failures"]:
        status = "BLOCKED"
    else:
        status = "PASS" if not proc.returncode else "ERROR"
    return {**report, **counts, "passed": passed, "status": status}


def load_manifest(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if set(data["gates"]) != {f"R{i:02}" for i in range(13)} or data["cases"] != [f"A{i:02}" for i in range(1, 31)]:
        raise ValueError("invalid repair gate or case inventory")
    seen = set()
    for gate, declaration in data["gates"].items():
        required_regression = False
        for point, spec in declaration["checkpoints"].items():
            if not point.startswith(gate + ".") or not spec["required_layers"]:
                raise ValueError("invalid checkpoint")
            for test in spec["tests"]:
                if test["id"] in seen or not test["assertion"]:
                    raise ValueError("duplicate or empty test")
                seen.add(test["id"])
                if test.get("executor") == "regression":
                    suites = declaration.get("regression", ())
                    if (required_regression or test["layer"] != "offline" or test.get("method_prefix")
                            or not suites or len(suites) != len({tuple(suite) for suite in suites})):
                        raise ValueError("invalid required regression")
                    required_regression = True
                    continue
                if test.get("executor"):
                    raise ValueError("unknown required executor")
                if (not test.get("method_prefix") and test["status"] != "NOT_RUN"
                        or test.get("method_prefix") and not test.get("directory")):
                    raise ValueError("unmapped required test")
    if not {f"T00-{i:02}" for i in range(1, 10)} <= seen:
        raise ValueError("incomplete R00 inventory")
    return data


def aggregate_status(statuses):
    statuses = set(statuses)
    if "ERROR" in statuses:
        return "ERROR"
    if "FAIL" in statuses or not statuses:
        return "FAIL"
    return "PASS" if statuses == {"PASS"} else "BLOCKED"


def run_r12_offline(root, args, inherited):
    from concurrent.futures import ThreadPoolExecutor
    from uuid import uuid4

    output = args.out / uuid4().hex
    output.mkdir(parents=True)
    modules = [pair for pair in inherited if pair[0] != "tests/travel_agent/repair"]
    repairs = [("tests/travel_agent/repair", f"test_r{i:02d}*.py") for i in range(13)]
    suites = [*modules, *repairs]

    def run(index, directory, pattern):
        row = run_suite(root, root / directory, pattern)
        (output / f"suite-{index}.log").write_text(row.pop("log"), encoding="utf8")
        print(directory, pattern, row["status"], row.get("tests_run", 0), flush=True)
        return row

    with ThreadPoolExecutor(max_workers=3) as workers:
        pending = [workers.submit(run, index, directory, pattern)
                   for index, (directory, pattern) in enumerate(suites)]
        rows = [item.result() for item in pending]
    status = aggregate_status(row["status"] for row in rows)
    code = {"PASS": 0, "FAIL": 1, "BLOCKED": 2, "ERROR": 3}[status]
    summary = {"run_id": output.name, "gate": "R12", "checkpoint": args.checkpoint, "mode": "offline",
               "status": "FAIL" if status == "ERROR" else status, "runner_exit_code": code,
               "model_http_requests": 0, "external_business_requests": 0,
               "tests_run": sum(row.get("tests_run", 0) for row in rows), "suites": rows}
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    print(f"{summary['status']} {output}")
    return code


def main(argv=None):
    import argparse
    from uuid import uuid4

    parser = argparse.ArgumentParser()
    parser.add_argument("--gate", required=True, choices=[f"R{i:02}" for i in range(13)])
    parser.add_argument("--checkpoint")
    parser.add_argument("--mode", required=True, choices=("offline", "fake_mcp", "protocol_live", "business_live", "ui"))
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--case-set", choices=("all", "smoke", "development", "holdout", "ui-smoke"))
    parser.add_argument("--include-regression", action="store_true")
    parser.add_argument("--budget-file", type=Path)
    parser.add_argument("--authorization-record", type=Path)
    parser.add_argument("--resume-pilot-from", type=Path)
    parser.add_argument("--continue-batch-from", type=Path)
    parser.add_argument("--max-trials", type=int)
    parser.add_argument("--trial-ids", help="Comma-separated R12 expansion trial IDs for one subbatch.")
    parser.add_argument("--ui-mode", choices=("fixture", "live"), default="fixture")
    try:
        args = parser.parse_args(argv)
    except SystemExit as error:
        return 3 if error.code else 0
    if ((args.continue_batch_from is not None or args.max_trials is not None)
            and ((args.gate, args.mode, args.case_set) != ("R12", "business_live", "all")
                 or not args.resume_pilot_from or args.max_trials not in range(1, 7))):
        return 3
    if args.resume_pilot_from and ((args.gate, args.mode) != ("R12", "business_live")
                                   or args.case_set not in {"smoke", "all"}):
        return 3
    if args.trial_ids and (args.gate, args.mode, args.case_set) != ("R12", "business_live", "all"):
        return 3
    if args.ui_mode == "live" and (args.gate, args.mode) != ("R12", "ui"):
        return 3
    root = ROOT
    try:
        manifest = load_manifest(root / "docs/repair/gate_manifest.json")["gates"]
        gate = manifest[args.gate]
    except (OSError, KeyError, TypeError, ValueError) as error:
        print(f"repair manifest: {type(error).__name__}", file=sys.stderr)
        return 3
    points = gate["checkpoints"]
    if args.checkpoint:
        if args.checkpoint not in points:
            parser.print_usage(sys.stderr)
            return 3
        points = {args.checkpoint: points[args.checkpoint]}
    if (args.gate == "R12" and args.mode == "offline" and args.case_set is None
            and args.checkpoint in (None, "R12.4")):
        return run_r12_offline(root, args, manifest["R11"]["regression"])
    if args.gate == "R12" and args.mode == "ui" and args.checkpoint in (None, "R12.3"):
        from scripts.travel_agent.repair_ui_gate import run_ui_gate
        return run_ui_gate(root, args)
    if args.gate == "R12" and args.mode == "business_live" and args.checkpoint in (None, "R12.2"):
        from scripts.travel_agent.repair_batch_runner import run_business_gate
        return run_business_gate(root, args)
    if args.gate == "R02" and args.mode == "protocol_live" and args.checkpoint in (None, "R02.3"):
        if args.budget_file is not None and args.authorization_record is not None:
            from scripts.travel_agent.probe_repair_protocol import main as protocol_main
            return protocol_main(["--out", str(args.out), "--budget-file", str(args.budget_file),
                                  "--authorization-record", str(args.authorization_record)])
    run_id = uuid4().hex
    output = args.out / run_id
    output.mkdir(parents=True)
    required = [test for spec in points.values() for test in spec["tests"] if test["layer"] == args.mode]
    mapped = [test for test in required if test.get("method_prefix")]
    required_regression = next((test for test in required if test.get("executor") == "regression"), None)
    planned = bool(required) and len(required) == len(mapped) + bool(required_regression) and args.case_set is None
    regression_assertion = None
    if planned:
        reports = [run_suite(root, root / test["directory"], test["pattern"], (test["method_prefix"],))
                   for test in mapped]
        for test, report in zip(mapped, reports, strict=True):
            report["test_id"] = test["id"]
        if args.include_regression or required_regression:
            regressions = [run_suite(root, root / directory, pattern)
                           for directory, pattern in gate.get("regression", [])]
            reports.extend(regressions)
            if required_regression:
                regression_assertion = {
                    "test_id": required_regression["id"],
                    "status": aggregate_status(row["status"] for row in regressions),
                    "suite_count": len(regressions),
                    "tests_run": sum(row.get("tests_run", 0) for row in regressions),
                }
        for index, row in enumerate(reports):
            (output / f"suite-{index}.log").write_text(row.pop("log"), encoding="utf-8")
        status = aggregate_status(row["status"] for row in reports)
    else:
        reports, status = [], "BLOCKED"
    code = {"PASS": 0, "FAIL": 1, "BLOCKED": 2, "ERROR": 3}[status]
    summary = {"run_id": run_id, "gate": args.gate, "checkpoint": args.checkpoint, "mode": args.mode,
               "status": "FAIL" if status == "ERROR" else status, "runner_exit_code": code,
               "reason": None if planned else "requested layer has no registered executor",
               "suites": reports}
    if regression_assertion is not None:
        summary["regression_assertion"] = regression_assertion
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{summary['status']} {output}")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
