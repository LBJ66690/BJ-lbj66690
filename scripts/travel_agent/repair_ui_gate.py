"""Run R12 browser checks through the formal local service with isolated evidence."""
from contextvars import copy_context
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
from unittest.mock import patch
from urllib.parse import quote, urlsplit
from urllib.request import url2pathname
from uuid import uuid4

from scripts.travel_agent.repair_batch_plan import PlanError, build_batch_plan, load_live_limits
from scripts.travel_agent.run_repair_ui_fixture import BROWSER_CHECKS, DRIVER, ORIGIN_HOST, UI_CASES

BROWSER = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")
UI_SERVICES = {"open-meteo", "rollinggo", "amap-taxi", "osm"}
STATUS_CODE = {"PASS": 0, "FAIL": 1, "BLOCKED": 2}


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf8")


def blocked(reason):
    return {"status": "BLOCKED", "reason": reason, "cases": {}, "model_http_requests": 0,
            "observable_external_requests": 0, "elapsed_ms": 0, "usage": {}}


def run_fixture(root, output, _plan):
    target = output / "browser"
    command = [sys.executable, "-B", "-X", "utf8", str(root/"scripts/travel_agent/run_repair_ui_fixture.py"),
               "--out", str(target)]
    try:
        proc = subprocess.run(command, cwd=root, capture_output=True, timeout=190, encoding="utf8",
                              errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        return blocked("fixture_browser_runner_unavailable")
    records = sorted(target.glob("*/summary.json"))
    if len(records) != 1:
        return blocked("fixture_browser_evidence_missing")
    result = json.loads(records[0].read_bytes())
    if proc.returncode != STATUS_CODE.get(result.get("status")):
        return {**blocked("fixture_browser_exit_mismatch"), "status": "FAIL"}
    result["browser_summary"] = records[0].relative_to(output).as_posix()
    result["observable_external_requests"] = result.get("external_requests", 0)
    return result


def _start(app, listener):
    # The ASGI server and its lifespan start inside the same batch context.
    from uvicorn import Config, Server

    config = Config(app, lifespan="on", log_config=None, access_log=False, loop="asyncio", log_level="critical",
                    timeout_graceful_shutdown=3)
    server = Server(config)
    thread = Thread(target=copy_context().run, args=(server.run,), kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    return server, thread


def _run_browser_worker(root, driver, browser, temp_output, base, plan, budget, services):
    command = [str(driver), "-B", str(BROWSER_CHECKS), base, str(browser), str(temp_output),
               "--mode", "live", "--reference-time", plan["reference_time"], "--services", ",".join(sorted(services))]
    seconds = budget.remaining()
    if seconds <= 0:
        return None, "deadline_exceeded"
    try:
        completed = subprocess.run(command, executable=str(driver), cwd=root, capture_output=True,
                                   encoding="utf8", errors="replace", timeout=seconds)
    except subprocess.TimeoutExpired:
        return None, "deadline_exceeded"
    return completed, None


def _scoped_connection(original, workspace):
    def connect(database, *args, **kwargs):
        raw = os.fsdecode(database)
        path = Path(url2pathname(urlsplit(raw).path) if raw.startswith("file:") else raw)
        if not path.resolve().is_relative_to(workspace):
            raise PermissionError("UI batch database outside temporary directory")
        return original(database, *args, **kwargs)
    return connect


def _live_browser_result(output, temp, credentials):
    forms = {form for value in credentials for form in (value, quote(value, safe="")) if form}
    files = ("browser-cases.json", "browser-network.json")
    for name in files:
        p = temp/name
        if not p.is_file():
            continue
        exported = p.read_text(encoding="utf8")
        if any(secret in exported for secret in forms):
            return {"status": "FAIL", "reason": "credential_visible_in_browser", "cases": {}}
        (output/name).write_text(exported, encoding="utf8")
    cases_path = output/"browser-cases.json"
    network = output/"browser-network.json"
    try:
        cases = json.loads(cases_path.read_bytes()) if cases_path.exists() else {}
        blocked_hosts = json.loads(network.read_bytes()).get("blocked_hosts", []) if network.exists() else []
    except (OSError, ValueError, AttributeError):
        return {"status": "FAIL", "reason": "invalid_browser_evidence", "cases": {}}
    result = {"cases": cases, "browser_external_requests_blocked": len(blocked_hosts)}
    if blocked_hosts:
        result.update(status="FAIL", reason="unexpected_browser_external_request")
    return result


def _existing_config(config):
    if not isinstance(config, dict):
        return False
    if "url" in config:
        return urlsplit(config["url"]).scheme == "https"
    command = config.get("command")
    # The configured services use local Node/Python entry points. Refuse installers and shells.
    return bool(command and Path(command).stem.casefold() in {"node", "python", "python3"})


def run_live(root, output, plan, limits, *, browser=BROWSER, driver=DRIVER):
    if not browser.is_file() or not driver.is_file():
        return blocked("local_browser_or_driver_missing")
    from backend.dispatch_budget import use_batch_budget

    started = monotonic()
    tabs = {}
    with use_batch_budget(limits) as budget, TemporaryDirectory(prefix="travel-r12-ui-live-") as temp, \
            socket.socket() as listener:
        from backend.agent_service import ChatService, quote_services
        from backend.app import create_service

        configured = ChatService.load_mcp_config

        def configured_scope(chat):
            return {name: entry for name, entry in configured(chat).items()
                    if name in UI_SERVICES and _existing_config(entry)}

        def quote_scope(settings):
            return {name: entry for name, entry in quote_services(settings).items() if name in UI_SERVICES}

        workspace = Path(temp).resolve()
        db = workspace/"data"
        db.mkdir()
        listener.bind((ORIGIN_HOST, 0))
        listener.listen()
        _, port = listener.getsockname()
        with patch.object(sqlite3, "connect", _scoped_connection(sqlite3.connect, db)), \
                patch.object(ChatService, "load_mcp_config", configured_scope), \
                patch("backend.agent_service.quote_services", quote_scope):
            app = create_service(db, port)
            server, thread = _start(app, listener)
            credentials = ()
            reason = None
            worker = None
            services = set()
            try:
                deadline = monotonic() + min(15, budget.remaining())
                while not server.started and thread.is_alive() and monotonic() < deadline:
                    sleep(.04)
                chat = getattr(app.state, "chat", None)
                if not server.started or chat is None:
                    reason = "ui_live_service_not_ready"
                elif chat.model is None or getattr(chat.model, "provider", None) != "modelarts":
                    reason = "modelarts_unavailable"
                    credentials = chat.settings.credential_values()
                else:
                    credentials = chat.settings.credential_values()
                    services = set(chat.limits) & UI_SERVICES
                    worker, reason = _run_browser_worker(root, driver, browser, workspace,
                                                         f"http://{ORIGIN_HOST}:{port}", plan, budget, services)
            finally:
                server.should_exit = True
                if not budget.remaining():
                    budget.cancel()
                thread.join(8)
                if thread.is_alive():
                    budget.cancel()
                    server.force_exit = True
                    thread.join(4)
                usage = budget.summary()
            tabs = _live_browser_result(output, workspace, credentials)
            if thread.is_alive():
                tabs.update(status="FAIL", reason="ui_service_shutdown_incomplete")
            elif reason:
                tabs.update(reason=reason)
            elif worker is None or worker.returncode not in (0, 1, 2):
                tabs.update(status="FAIL", reason="ui_browser_worker_failed")
            elif worker.returncode == 1:
                tabs["status"] = "FAIL"
            elif worker.returncode == 2:
                tabs.setdefault("status", "BLOCKED")
            tabs["service_stopped"] = not thread.is_alive()
            tabs["configured_services"] = sorted(services)
    return {**tabs, "temporary_data_removed": not workspace.exists(), "usage": usage,
            "model_http_requests": usage["model_requests"], "observable_external_requests": usage["external_requests"],
            "elapsed_ms": round((monotonic() - started) * 1000), "cost_amount": None}


def _decorate(plan, evidence):
    cases = evidence.get("cases", {})
    rows = []
    for spec, name in zip(plan["scenarios"], UI_CASES, strict=True):
        if name in cases:
            check = cases[name]
            rows.append({**spec, "executed": bool(check.get("inputs") or check.get("turns")
                                                 or check["status"] == "PASS"), **check})
        else:
            rows.append({**spec, "executed": False, "status": "BLOCKED",
                         "reason": evidence.get("reason") or "browser_case_not_executed"})
    counts = {label.lower(): sum(row["status"] == label for row in rows)
              for label in ("PASS", "FAIL", "SKIPPED", "BLOCKED")}
    failed = counts["fail"] or evidence.get("status") == "FAIL"
    passed = counts["pass"] == plan["planned"] and evidence.get("status") != "BLOCKED" and not evidence.get("reason")
    return {**evidence, "status": "FAIL" if failed else "PASS" if passed else "BLOCKED",
            "planned": plan["planned"], "executed": sum(row["executed"] for row in rows),
            "passed": counts["pass"], "failed": counts["fail"], "skipped": counts["skipped"],
            "blocked": counts["blocked"], "results": rows}


def run_ui_gate(root, args):
    output = args.out.resolve() / uuid4().hex
    output.mkdir(parents=True)
    mode = getattr(args, "ui_mode", "fixture")
    now = datetime.now(timezone.utc)
    try:
        plan = build_batch_plan(root, mode="ui", case_set=args.case_set or "ui-smoke", ui_mode=mode, now=now)
    except PlanError as error:
        result = blocked(error.code)
    else:
        write_json(output/"plan.json", plan)
        if mode == "fixture":
            result = (blocked("live_budget_invalid_for_fixture")
                      if args.budget_file is not None or args.authorization_record is not None
                      else run_fixture(root, output, plan))
        else:
            try:
                limits = load_live_limits(args.budget_file, args.authorization_record, plan=plan, now=now)
                from scripts.travel_agent.repair_authorization_usage import reserve_authorized_run

                with reserve_authorized_run(args.authorization_record, limits, output) as receipt:
                    result = run_live(root, output, plan, limits)
                    try:
                        receipt.finish(result)
                    except PlanError as error:
                        # Preserve actual counters. The reservation remains spent until reconciled.
                        result.update(status="FAIL", reason=result.get("reason") or error.code,
                                      accounting_status=error.code)
            except PlanError as error:
                result = blocked(error.code)
        result = _decorate(plan, result)
    code = STATUS_CODE[result["status"]]
    result.update(gate="R12", checkpoint=getattr(args, "checkpoint", None), mode="ui", ui_mode=mode,
                  layer="ui+"+mode, case_set=args.case_set or "ui-smoke",
                  run_id=output.name, runner_exit_code=code, plan="plan.json" if (output/"plan.json").is_file() else None)
    write_json(output/"summary.json", result)
    print(result["status"], output)
    return code
