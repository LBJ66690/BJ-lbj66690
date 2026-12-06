"""Drive V3 P0 from the React chat and save private acceptance evidence."""

import argparse
import json
import os
import re
import secrets
import socket
import sqlite3
import subprocess
import sys
import time
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import urlopen
from zipfile import ZIP_DEFLATED, ZipFile

from playwright.sync_api import expect, sync_playwright


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
DEFAULT_CHROME = Path(os.environ.get(
    "TRAVEL_TEST_CHROMIUM", "C:/Program Files/Google/Chrome/Application/chrome.exe"
))
TERMINAL = {"completed", "partial", "needs_input", "failed", "cancelled", "interrupted"}
DISCLOSURE = {"capability.discovered", "tool.schema.exposed", "skill.read.started",
              "skill.read.finished", "observation.page.read", "answer.completed"}
TRACE_TYPES = DISCLOSURE | {"model.started", "model.responded", "tool.started", "tool.finished",
                             "run.started", "run.finished", "answer.started", "answer.reset"}
sys.path.insert(0, str(ROOT))
from benchmark.evidence import sanitize


def now():
    return datetime.now(timezone.utc).isoformat()


def write_json(path, value):
    staged = path.with_suffix(".tmp")
    staged.write_text(json.dumps(sanitize(value), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    staged.replace(path)


def load_cases(path=HERE / "cases.json"):
    cases = json.loads(path.read_text(encoding="utf-8"))
    expected = {"P0-01": 4, "P0-02": 4, "P0-03": 4, "P0-04": 6}
    if [case["test_id"] for case in cases] != list(expected):
        raise ValueError("P0 case order or IDs differ from the approved matrix")
    for case in cases:
        turns = case["turns"]
        if len(turns) != expected[case["test_id"]] or any(not isinstance(text, str) or text != text.strip()
                                                          or not text for text in turns):
            raise ValueError("P0 turn count or text is invalid")
    return cases


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("offline", "live"), required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--server-python", type=Path, required=True)
    parser.add_argument("--chrome", type=Path, default=DEFAULT_CHROME)
    parser.add_argument("--credential-file", type=Path)
    parser.add_argument("--authorization-reference")
    parser.add_argument("--case", choices=("P0-01", "P0-02", "P0-03", "P0-04"))
    parser.add_argument("--max-requests", type=int, help="Physical HTTP cap for an explicitly approved live run")
    parser.add_argument("--turn-timeout", type=int, default=300, help="Seconds to wait for each browser reply")
    args = parser.parse_args(argv)
    if args.mode == "live" and (not args.credential_file or not args.authorization_reference):
        parser.error("live mode requires a credential file and an authorization reference")
    if args.mode == "live" and args.case and args.max_requests is None:
        parser.error("live single-case retests require an explicit request cap")
    if args.max_requests is not None and not 1 <= args.max_requests <= 90:
        parser.error("--max-requests must be in 1..90")
    if args.mode == "offline" and (args.credential_file or args.authorization_reference or args.max_requests is not None):
        parser.error("offline mode does not accept live authorization options")
    if args.turn_timeout < 1:
        parser.error("--turn-timeout must be positive")
    return args


def server_command(args, port):
    command = [str(args.server_python.resolve()), "-X", "utf8", "-B", str(HERE / "serve.py"),
               "--port", str(port), "--output-dir", str(args.output_dir.resolve()), "--mode", args.mode]
    if args.mode == "live":
        command.extend(["--credential-file", str(args.credential_file.resolve()),
                        "--authorization-reference", args.authorization_reference])
        if args.max_requests is not None:
            command.extend(["--max-requests", str(args.max_requests)])
    return command


@contextmanager
def launch_server(args):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    origin = f"http://127.0.0.1:{port}"
    with (args.output_dir / "server.log").open("wb") as log:
        process = subprocess.Popen(server_command(args, port), cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline and process.poll() is None:
                try:
                    with urlopen(origin + "/chat/react", timeout=1) as response:
                        if response.status == 200:
                            break
                except HTTPError as error:
                    if error.code == 503:
                        raise RuntimeError("V3 React build is missing") from None
                except (URLError, TimeoutError):
                    pass
                time.sleep(.15)
            else:
                raise RuntimeError("V3 loopback server did not start. See server.log.")
            yield origin
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)


def same_origin(url, origin):
    parsed = urlsplit(url)
    return f"{parsed.scheme}://{parsed.netloc}" == origin


@contextmanager
def read_db(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        yield db


def trip_counts(db_path):
    with read_db(db_path) as db:
        return {table: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                for table in ("trips", "trip_versions")}


def model_trace(events):
    steps = []
    for event in events:
        if event["type"] != "model.responded":
            continue
        payload = event["payload"]
        estimate = payload.get("context_window") or {}
        schemas = payload.get("tool_schema_hashes")
        steps.append({
            "seq": event["seq"], "step": payload.get("step"), "attempt": payload.get("attempt"),
            "schema_count": len(schemas) if isinstance(schemas, dict) else None,
            "schema_tokens_estimated": estimate.get("tool_schema_tokens_estimated"),
            "system_tokens_estimated": (estimate.get("token_estimates") or {}).get("prompt"),
            "finish_reason": payload.get("finish_reason"), "error": payload.get("error"),
            "reasoning_effort": payload.get("reasoning_effort"), "max_tokens": payload.get("max_tokens"),
            "tool_choice": payload.get("tool_choice"),
        })
    return steps


def run_evidence(db_path, turn):
    with read_db(db_path) as db:
        row = db.execute("""SELECT r.state, r.result_json, r.request_text, r.created_at, r.conversation_id,
                                   r.message_id, m.content AS user_text
                            FROM runs r JOIN messages m ON m.id = r.message_id AND m.role = 'user'
                            WHERE r.id = ?""", (turn["run_id"],)).fetchone()
        if not row or any(row[key] != turn[key] for key in ("conversation_id", "message_id", "user_text")):
            raise RuntimeError("Browser submission IDs and stored turn differ")
        if row["request_text"] != turn["user_text"] or row["state"] not in TERMINAL:
            raise RuntimeError("Stored original question or terminal state differ")
        result = json.loads(row["result_json"] or "{}")
        events = [{"seq": event["seq"], "type": event["type"], "created_at": event["created_at"],
                   "payload": json.loads(event["payload"])}
                  for event in db.execute("""SELECT seq, type, created_at, payload FROM run_events
                                             WHERE run_id = ? ORDER BY seq""", (turn["run_id"],))]
        terminal = [event for event in events if event["type"] in {"run." + state for state in TERMINAL}]
        if len(terminal) != 1 or terminal[0]["type"] != "run." + row["state"]:
            raise RuntimeError("Persisted terminal event differs from the stored run")
        memory = db.execute("SELECT version, state_json FROM conversation_state WHERE conversation_id = ?",
                            (turn["conversation_id"],)).fetchone()
    trace = result.get("trace") or {}
    visible = result.get("assistant_text")
    terminal_answer = (terminal[0]["payload"].get("result") or {}).get("assistant_text")
    if terminal_answer != visible:
        raise RuntimeError("Terminal event and stored reply differ")
    return {"state": row["state"], "answer": visible, "stored_started_at": row["created_at"],
            "stored_finished_at": terminal[0]["created_at"], "terminal_event": terminal[0]["type"],
            "trace": {key: trace[key] for key in ("stop_reason", "answer_guard", "answer_delivery",
                                                  "dispatch_budget", "memory_commit", "memory_patch_rejected",
                                                  "knowledge", "observation_pages", "history_retrieval",
                                                  "skill_reads", "skill_read_metrics", "exposed_tools", "tools")
                      if key in trace},
            "model_steps": model_trace(events),
            "events": [event for event in events if event["type"] in TRACE_TYPES],
            "conversation_memory": {"version": memory["version"], "state": json.loads(memory["state_json"])}
            if memory else None}


def login(page, origin):
    page.goto(origin + "/chat/react", wait_until="networkidle")
    page.get_by_role("button", name="注册账号", exact=True).click()
    page.get_by_label("账号", exact=True).fill("v3-p0-" + secrets.token_hex(6))
    page.get_by_label("密码", exact=True).fill(secrets.token_urlsafe(24))
    page.get_by_role("button", name="注册并登录", exact=True).click()
    expect(page.get_by_role("textbox", name="输入旅行问题")).to_be_visible(timeout=15_000)


def new_conversation(page):
    with page.expect_response(lambda response: response.request.method == "POST"
                              and urlsplit(response.url).path == "/api/v2/conversations") as created:
        page.get_by_role("button", name="新建对话", exact=True).click()
    response = created.value
    if not response.ok:
        raise RuntimeError(f"React conversation creation returned HTTP {response.status}")
    conversation = response.json()["id"]
    expect(page).to_have_url(re.compile(r"/chat/react/c/" + re.escape(conversation) + r"$"))
    return conversation


def record_sse(packets, message):
    try:
        packet = json.loads(message["data"])
    except (KeyError, TypeError, ValueError):
        return
    if isinstance(packet, dict) and isinstance(packet.get("run_id"), str):
        packets.setdefault(packet["run_id"], []).append({"received_at": now(), "event": packet})


def send_turn(page, turn, timeout_ms):
    target = "/api/v2/conversations/" + turn["conversation_id"] + "/messages"
    page.get_by_role("textbox", name="输入旅行问题").fill(turn["user_text"])
    start = time.monotonic()
    turn["submitted_at"] = now()
    with page.expect_response(lambda response: response.request.method == "POST"
                              and urlsplit(response.url).path == target, timeout=15_000) as posted:
        page.get_by_role("button", name="发送", exact=True).click()
    response = posted.value
    turn["submission_status"] = response.status
    if not response.ok:
        raise RuntimeError(f"React turn submission returned HTTP {response.status}")
    body = response.request.post_data_json
    if body.get("text") != turn["user_text"] or body.get("reasoning_effort") != "max":
        raise RuntimeError("React POST text or selected reasoning differs from the approved case")
    accepted = response.json()
    turn.update(run_id=accepted["run_id"], message_id=accepted["message_id"])
    bubble = page.locator(f'[data-run-id="{turn["run_id"]}"]')
    first = bubble.locator(".react-chat__candidate, .react-chat__markdown")
    expect(first).to_be_visible(timeout=timeout_ms)
    turn["first_visible_text_ms"] = round((time.monotonic() - start) * 1000)
    rendered = bubble.locator(".react-chat__markdown")
    expect(rendered).to_be_visible(timeout=max(1, timeout_ms - turn["first_visible_text_ms"]))
    expect(page.get_by_role("button", name="发送", exact=True)).to_be_visible()
    turn.update(visible_answer=rendered.inner_text(), terminal_visible_at=now(),
                elapsed_ms=round((time.monotonic() - start) * 1000))
    return bubble


def ledger_rows(path):
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines(keepends=True):
        if line.endswith("\n") and line.strip():
            rows.append(json.loads(line))
    return rows


def provider_records(rows, run_id):
    request_ids = {row["request_id"] for row in rows
                   if row.get("kind") == "model_request" and row.get("run_id") == run_id and row.get("request_id")}
    return [row for row in rows if row.get("run_id") == run_id or row.get("request_id") in request_ids]


def save_ui_trace(raw, output):
    """Keep Playwright UI actions and screenshots, with no HTTP records or payloads."""
    with ZipFile(raw) as source, ZipFile(output, "w", compression=ZIP_DEFLATED) as target:
        names = set(source.namelist())
        for name in sorted(names):
            if name.endswith(".trace"):
                actions = [json.loads(line) for line in source.read(name).splitlines()]
                safe_actions = [sanitize(row) for row in actions if row.get("type") != "frame-snapshot"]
                target.writestr(name, "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in safe_actions))
                screens = {"resources/" + row["sha1"] for row in safe_actions if row.get("type") == "screencast-frame"}
                for resource in sorted(screens & names):
                    target.writestr(resource, source.read(resource))
            elif name.endswith(".network"):
                target.writestr(name, b"")
            elif name.endswith(".stacks"):
                target.writestr(name, source.read(name))


@contextmanager
def ui_trace(context, output):
    context.tracing.start(screenshots=True, snapshots=False, sources=False)
    try:
        yield
    finally:
        with TemporaryDirectory() as tmp:
            raw = Path(tmp) / "trace.zip"
            context.tracing.stop(path=raw)
            save_ui_trace(raw, output)


def await_server_run(page, path, run_id):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if path.exists():
            summary = json.loads(path.read_text(encoding="utf-8"))
            if summary.get("last_run_id") == run_id:
                return summary
        # Pump Playwright events while the native run wrapper flushes its ledger.
        page.wait_for_timeout(40)
    raise RuntimeError("Server did not confirm the browser run was fully recorded")


def execute_case(page, context, case, args, packets, db_path, baseline):
    folder = args.output_dir / case["test_id"]
    folder.mkdir()
    record = {"test_id": case["test_id"], "title": case["title"], "mode": args.mode,
              "acceptance": case["acceptance"], "started_at": now(), "turns": [],
              "live_acceptance": "NEEDS_REVIEW" if args.mode == "live" else "NOT_RUN"}
    try:
        with ui_trace(context, folder / "trace.zip"):
            record["conversation_id"] = new_conversation(page)
            page.screenshot(path=folder / "initial.png", animations="disabled")
            for number, text in enumerate(case["turns"], 1):
                turn = {"number": number, "test_id": case["test_id"], "user_text": text,
                        "conversation_id": record["conversation_id"]}
                record["turns"].append(turn)
                try:
                    bubble = send_turn(page, turn, args.turn_timeout * 1000)
                    turn.update(run_evidence(db_path, turn))
                    await_server_run(page, args.output_dir / "server-summary.json", turn["run_id"])
                    turn["sse"] = packets.pop(turn["run_id"], [])
                    turn["provider_records"] = provider_records(
                        ledger_rows(args.output_dir / "model-requests.jsonl"), turn["run_id"]
                    )
                    if any(row.get("http_status") in (401, 403) for row in turn["provider_records"]):
                        record["live_acceptance"] = "BLOCKED"
                        raise RuntimeError("ModelArts rejected authorization. Further submissions stopped.")
                    turn["trip_counts"] = trip_counts(db_path)
                    if turn["trip_counts"] != baseline:
                        raise RuntimeError("An unexpected formal itinerary write was observed")
                    screenshot = f"turn-{number:02}.png"
                    bubble.scroll_into_view_if_needed()
                    page.screenshot(path=folder / screenshot, animations="disabled")
                    turn["screenshot"] = screenshot
                finally:
                    write_json(folder / "run.json", record)
        record["browser_execution"] = "PASS"
    except Exception as error:
        record.update(browser_execution="FAIL", error=str(error))
        if args.mode == "live" and record["live_acceptance"] != "BLOCKED":
            record["live_acceptance"] = "NEEDS_REVIEW" if record["turns"] else "NOT_RUN"
        page.screenshot(path=folder / "failure.png", animations="disabled", timeout=5_000)
    finally:
        record["finished_at"] = now()
        write_json(folder / "run.json", record)
    return record


def exercise(args, origin, summary):
    db_path = args.output_dir / "data" / "travel.sqlite3"
    baseline = trip_counts(db_path)
    summary["initial_formal_trip_counts"] = baseline
    cases = [case for case in load_cases() if args.case is None or case["test_id"] == args.case]
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, executable_path=str(args.chrome))
        context = browser.new_context(locale="zh-CN", timezone_id="Asia/Shanghai",
                                      viewport={"width": 1440, "height": 900}, service_workers="block")
        try:
            context.route("**/*", lambda route: route.continue_()
                          if same_origin(route.request.url, origin) else route.abort())
            page = context.new_page()
            packets = {}
            session = context.new_cdp_session(page)
            session.send("Network.enable")
            session.on("Network.eventSourceMessageReceived", lambda message: record_sse(packets, message))
            login(page, origin)
            for case in cases:
                result = execute_case(page, context, case, args, packets, db_path, baseline)
                summary["cases"].append({key: result.get(key) for key in
                                         ("test_id", "conversation_id", "browser_execution", "live_acceptance")})
                summary["cases"][-1]["turns"] = len(result["turns"])
                write_json(args.output_dir / "browser-summary.json", summary)
                if (result["browser_execution"] != "PASS" or
                        len({item["conversation_id"] for item in summary["cases"]}) != len(summary["cases"])):
                    raise RuntimeError(f'{case["test_id"]}: browser or conversation-isolation check failed')
            summary["final_formal_trip_counts"] = trip_counts(db_path)
        finally:
            context.close()
            browser.close()


def main(argv=None):
    args = parse_args(argv)
    output = args.output_dir.resolve()
    if output.exists() and any(output.iterdir()):
        raise SystemExit("Use an empty output directory to preserve existing evidence")
    if output.is_relative_to(ROOT) and not output.is_relative_to(ROOT / ".phase2-local"):
        raise SystemExit("Put private evidence under the ignored .phase2-local folder or outside the checkout")
    output.mkdir(parents=True, exist_ok=True)
    args.output_dir = output
    summary = {"mode": args.mode, "started_at": now(), "cases": []}
    try:
        with launch_server(args) as origin:
            exercise(args, origin, summary)
        summary["browser_execution"] = "PASS"
    except Exception as error:
        summary.update(browser_execution="FAIL", error=str(error))
    finally:
        summary["finished_at"] = now()
        write_json(output / "browser-summary.json", summary)
    print(f'V3 {args.mode} browser execution: {summary["browser_execution"]}. Evidence: {output}')
    return int(summary["browser_execution"] != "PASS")


if __name__ == "__main__":
    raise SystemExit(main())
