"""R14-02A contract acceptance against the Windows launcher and a real Chrome."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
from threading import Barrier
import time
from urllib.error import URLError
from urllib.request import urlopen
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[3]
RECEIPT = "任务条件已确认并保存，尚未执行查询。"
CHROME = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")


def launch_args(script, data, port):
    return [shutil.which("pwsh") or "powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
            "-File", str(ROOT / "scripts" / script), "-DataDir", str(data), "-Port", str(port)]


def ready(base, service):
    deadline = time.monotonic() + 25
    while service.poll() is None and time.monotonic() < deadline:
        try:
            with urlopen(base + "/api/v2/health/ready", timeout=2) as response:
                if response.status == 200:
                    return
        except (URLError, TimeoutError):
            time.sleep(.15)
    raise RuntimeError("Isolated local service did not become ready")


def new_context(browser, base):
    context = browser.new_context(service_workers="block", viewport={"width": 1280, "height": 840})
    context.set_default_timeout(9000)
    context.route("**/*", lambda route: route.continue_()
                  if route.request.url.startswith(base + "/") else route.abort())
    return context


def register(page, base):
    page.goto(base + "/chat")
    username, password = "r14-" + uuid4().hex[:10], uuid4().hex
    page.locator("#auth-username").fill(username)
    page.locator("#auth-password").fill(password)
    page.locator("#auth-register").click()
    expect(page.locator("#app")).to_be_visible()
    page.locator("#logout").click()
    expect(page.locator("#auth-login")).to_be_visible()
    page.locator("#auth-username").fill(username)
    page.locator("#auth-password").fill(password)
    page.locator("#auth-login").click()
    expect(page.locator("#app")).to_be_visible()
    me = page.request.get(base + "/api/v2/auth/me")
    assert me.ok
    return {"Origin": base, "X-CSRF-Token": me.json()["csrf_token"]}


def open_form(page, name):
    switcher = page.locator(".task-switcher")
    expect(page.locator("#app")).to_be_visible()
    selector = '[data-task="' + name + '"]'
    home = page.locator(".task-card" + selector)
    summary = switcher.locator("summary")
    expect(home.filter(visible=True).or_(summary.filter(visible=True)).first).to_be_visible()
    if home.is_visible():
        home.click()
    else:
        if not switcher.evaluate("(element) => element.open"):
            summary.click()
        switcher.locator(selector).click()
    form = page.locator("dialog[open] form")
    expect(form).to_be_visible()
    return form


def fill(form, name, value):
    field = form.locator('[name="' + name + '"]')
    if field.evaluate("(node) => node.tagName") == "SELECT":
        field.select_option(str(value))
    else:
        field.fill(str(value))


def form_values(form, values):
    for name, value in values.items():
        fill(form, name, value)


def submit_form(page, form, *, duplicate_click=False):
    control = form.locator("button[value=compose]")
    with page.expect_response(lambda resp: resp.url.endswith("/messages") and resp.request.method == "POST") as event:
        expect(control).to_be_enabled()
        if duplicate_click:
            control.evaluate("(node) => { node.click(); node.click(); }")
        else:
            control.click()
    response = event.value
    request = response.request
    return response, request.post_data_json, {
        name: request.headers[name] for name in ("x-task-form", "if-match", "x-csrf-token")
    }


def post(request, url, body, headers, status):
    response = request.post(url, data=body, headers=headers)
    assert response.status == status, (response.status, response.text()[:400])
    return response


def current_grant(request, route, kind, headers, suggestion_id=None):
    query = {"form_type": kind}
    if suggestion_id:
        query["suggestion_id"] = suggestion_id
    response = request.get(route + "/state", params=query)
    assert response.ok, response.status
    data = response.json()["form_context"]
    assert isinstance(data["version"], int)
    return {**headers, "X-Task-Form": data["token"], "If-Match": '"%d"' % data["version"]}, data["version"]


def inspect_run(request, api, accepted, params):
    assert set(accepted) == {"run_id", "message_id", "events_url"}
    run_id = accepted["run_id"]
    run = request.get(api + "/runs/" + run_id).json()
    assert run["state"] == "completed" and run["submission_only"]
    assert run["message_id"] == accepted["message_id"]
    task = run["task_snapshot"]
    assert task["parameters"] == params and task["entry_point"] == "frontend_form"
    assert task["schema_version"] == 1 and task["confirmation"]["confirmed"] is True
    assert task["confirmation"]["source"] == "frontend_form"
    assert abs((datetime.now(timezone.utc) - datetime.fromisoformat(task["confirmation"]["confirmed_at"])).total_seconds()) < 120
    assert run["result"]["result"]["submission_status"] == "recorded"
    events = request.get(api.removesuffix("/api/v2") + accepted["events_url"]).text()
    assert [line for line in events.splitlines() if line.startswith("event:")] == [
        "event: run.started", "event: run.completed"]
    assert "tool.started" not in events and "model.started" not in events
    return task


def race(base, route, state, first, second):
    barrier = Barrier(2)
    def send(cookie_state, case):
        from urllib.error import HTTPError
        from urllib.request import Request
        cookies = "; ".join(f"{item['name']}={item['value']}" for item in cookie_state["cookies"])
        body, headers = case
        request = Request(route + "/messages", method="POST", data=json.dumps(body).encode(),
                          headers={**headers, "Cookie": cookies, "Content-Type": "application/json"})
        barrier.wait(timeout=10)
        try:
            with urlopen(request, timeout=10) as response:
                return response.status, json.load(response)
        except HTTPError as error:
            return error.code, {}
    with ThreadPoolExecutor(max_workers=2) as pool:
        pending = [pool.submit(send, state, case) for case in (first, second)]
        responses = [future.result() for future in pending]
    assert sorted(code for code, _ in responses) == [202, 409], responses
    return next(packet for code, packet in responses if code == 202)


def acceptance(browser, base, data):
    day = (datetime.now(timezone(timedelta(hours=8))).date() + timedelta(days=2)).isoformat()
    api = base + "/api/v2"
    ctx = new_context(browser, base)
    page = ctx.new_page()
    js_errors, browser_posts, checks = [], [], {}
    page.on("pageerror", lambda error: js_errors.append(str(error)))
    page.on("request", lambda req: browser_posts.append(req.url) if req.method == "POST"
            and req.url.endswith("/messages") else None)
    headers = register(page, base)
    with page.expect_response(lambda resp: resp.url.endswith("/conversations") and resp.request.method == "POST") as event:
        page.locator("#new-chat").click()
    cid = event.value.json()["id"]
    route = api + "/conversations/" + cid
    page.locator("#reasoning-effort").select_option("max")
    form = open_form(page, "flight")
    form_values(form, {"origin": "上海", "destination": "贵阳", "depart_date": day, "adults": 2})
    page.reload()
    page.wait_for_function("(cid) => window.currentConversationId?.() === cid", arg=cid)
    form = open_form(page, "flight")
    expect(form.locator('[name="origin"]')).to_have_value("上海")
    expect(form.locator('[name="adults"]')).to_have_value("2")
    page.locator("dialog").get_by_role("button", name="返回聊天").click()
    page.locator("#reasoning-effort").select_option("max")
    form = open_form(page, "flight")
    response, flight, proof_headers = submit_form(page, form, duplicate_click=True)
    assert response.status == 202, response.text()
    completed = response.json()
    expect(page.locator("#log")).to_contain_text(RECEIPT)
    assert len(browser_posts) == 1 and flight["reasoning_effort"] == "max"
    snap = inspect_run(page.request, api, completed, flight["task_request"]["parameters"])
    assert snap["reference_version"] == int(proof_headers["if-match"].strip('"'))
    checks["browser_flight_and_double_click"] = 1

    equivalent_headers = {**proof_headers, "Origin": base}
    replay = post(page.request, route + "/messages", flight, equivalent_headers, 202)
    assert replay.json() == completed
    edited = {**flight, "task_request": {"task_type": "flight_search",
              "parameters": {**flight["task_request"]["parameters"], "depart_date": "2027-01-02"}}}
    post(page.request, route + "/messages", edited, equivalent_headers, 409)
    checks.update(exact_replay=1, id_conflict=1)

    for mutation in (
        {"depart_date": "2026-02-31"}, {"adults": -1}, {"cabin": "unsupported"},
        {"arbitrary_tool": "search_flights"}, {"destination": "上海"},
    ):
        attempt = {**flight, "client_request_id": uuid4().hex,
                   "task_request": {"task_type": "flight_search",
                                    "parameters": {**flight["task_request"]["parameters"], **mutation}}}
        post(page.request, route + "/messages", attempt, equivalent_headers, 422)
    invalid = ({"task_request": {**flight["task_request"], "task_type": "unknown"}},
               {"entry_point": "wrong"}, {"entry_point": "chat"},
               {"confirmation": {"confirmed_at": "2026-01-01T00:00:00Z"}},
               {"schema_version": 5}, {"reference_version": 123},
               {"task_request": {**flight["task_request"], "schema_version": 5}})
    for mutation in invalid:
        post(page.request, route + "/messages", {**flight, "client_request_id": uuid4().hex, **mutation},
             equivalent_headers, 422)
    without_proof = {**flight, "client_request_id": uuid4().hex}
    post(page.request, route + "/messages", without_proof, headers, 403)
    without_proof.pop("entry_point")
    post(page.request, route + "/messages", without_proof, headers, 403)
    post(page.request, route + "/messages", {"client_request_id": uuid4().hex, "text": "查航班",
                                           "entry_point": "frontend_form"}, headers, 422)
    checks.update(invalid_requests=12, forged_requests=3)

    page.close()
    reopened = ctx.new_page()
    reopened.on("request", lambda req: browser_posts.append(req.url) if req.method == "POST"
                and req.url.endswith("/messages") else None)
    reopened.on("pageerror", lambda error: js_errors.append(str(error)))
    reopened.goto(base + "/chat")
    expect(reopened.locator("#log")).to_contain_text(RECEIPT)
    form = open_form(reopened, "flight")
    expect(form.locator('[name="depart_date"]')).to_have_value(day)
    expect(form.locator('[name="adults"]')).to_have_value("2")
    expect(form.get_by_role("button", name="已提交")).to_be_disabled()
    form.get_by_role("button", name="已提交").evaluate("(node) => node.click()")
    assert len(browser_posts) == 1
    reopened.locator("dialog").get_by_role("button", name="返回聊天").click()
    checks["reopen_authoritative_receipt"] = 1

    form = open_form(reopened, "rail")
    form_values(form, {"date": day, "origin_city": "上海", "origin": "shanghai-hongqiao",
                       "destination_city": "贵阳", "destination": "guiyang-north", "adults": 2})
    response, rail, _ = submit_form(reopened, form)
    assert response.status == 202
    rail_run = response.json()
    inspect_run(reopened.request, api, rail_run, rail["task_request"]["parameters"])
    expect(reopened.locator("dialog")).not_to_be_visible()
    checks["browser_rail"] = 1
    expect(reopened.locator("#stop")).not_to_be_visible()

    form = open_form(reopened, "hotel")
    form_values(form, {"place_id": "jiaxiulou", "check_in": day, "nights": 2,
                       "children": 1, "child_ages": "8"})
    failed_posts = []

    def disconnect(post_route):
        failed_posts.append(post_route.request.post_data_json)
        post_route.abort("failed")

    reopened.route("**/conversations/*/messages", disconnect, times=1)
    form.locator("button[value=compose]").click()
    expect(form.locator(".task-status")).to_contain_text("网络连接中断")
    expect(form.locator('[name="child_ages"]')).to_have_value("8")
    response, hotel, _ = submit_form(reopened, form)
    assert response.status == 202 and failed_posts == [hotel]
    checks["network_failure_form_retry"] = 1
    hotel_run = response.json()
    inspect_run(reopened.request, api, hotel_run, hotel["task_request"]["parameters"])
    expect(reopened.locator("dialog")).not_to_be_visible()
    expect(reopened.locator("#stop")).not_to_be_visible()
    checks["browser_hotel"] = 1

    tab2 = ctx.new_page()
    tab2.goto(base + "/chat")
    expect(tab2.locator("#log")).to_contain_text(RECEIPT)
    other_form = open_form(tab2, "flight")
    fill(other_form, "adults", 3)
    expect(other_form.locator("button[value=compose]")).to_be_enabled()
    first_grant, v1 = current_grant(reopened.request, route, "flight_search", headers)
    second_grant, v2 = current_grant(tab2.request, route, "flight_search", headers)
    assert v1 == v2
    bodies = [{**flight, "client_request_id": uuid4().hex,
               "task_request": {"task_type": "flight_search",
                                "parameters": {**flight["task_request"]["parameters"], "adults": adults}}}
              for adults in (4, 5)]
    winner = race(base, route, ctx.storage_state(), (bodies[0], first_grant), (bodies[1], second_grant))
    response, _, _ = submit_form(tab2, other_form)
    assert response.status == 409
    expect(other_form.locator('[name="adults"]')).to_have_value("3")
    expect(other_form.locator(".task-status")).to_contain_text("已保留输入")
    checks["parallel_and_stale_tabs"] = 1

    # A normal chat can produce a suggestion without model or tool calls.
    plain = {"client_request_id": uuid4().hex, "text": "帮我查明天上海到贵阳的航班。", "entry_point": "chat"}
    chat_run = post(reopened.request, route + "/messages", plain, headers, 202).json()
    events = reopened.request.get(base + chat_run["events_url"]).text()
    assert "tool.started" not in events and "model.started" not in events and "run.completed" in events
    chat_detail = reopened.request.get(api + "/runs/" + chat_run["run_id"]).json()
    assert "task_snapshot" not in chat_detail and chat_detail["result"]["result"]["kind"] == "task_suggestion"
    checks["ordinary_chat"] = 1

    other = new_context(browser, base)
    stranger = other.new_page()
    other_headers = register(stranger, base)
    assert stranger.request.get(api + "/runs/" + completed["run_id"]).status == 404
    assert stranger.request.get(route + "/runs").status == 404
    assert stranger.request.get(route + "/state", params={"form_type": "flight_search"}).status == 404
    post(stranger.request, route + "/messages", flight,
         {**other_headers, "X-Task-Form": proof_headers["x-task-form"]}, 403)
    post(reopened.request, api + "/runs/" + completed["run_id"] + "/regenerate",
         {"client_request_id": uuid4().hex}, headers, 409)
    checks.update(cross_user=4, no_regeneration_dispatch=1)

    with closing(sqlite3.connect((data / "travel.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        assert db.execute("PRAGMA user_version").fetchone()[0] == 4
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        rows = db.execute("SELECT * FROM runs WHERE conversation_id=?", (cid,)).fetchall()
        assert len(rows) == 5 and {row["id"] for row in rows} == {
            completed["run_id"], rail_run["run_id"], hotel_run["run_id"], winner["run_id"], chat_run["run_id"]}
        assert db.execute("SELECT COUNT(*) FROM messages WHERE conversation_id=? AND role='user'", (cid,)).fetchone()[0] == 5
        assert db.execute("SELECT COUNT(*) FROM run_events WHERE type LIKE 'tool.%' OR type LIKE 'model.%'").fetchone()[0] == 0
        row = next(row for row in rows if row["id"] == completed["run_id"])
        option = json.loads(row["request_options"])
        assert option["task_snapshot"] == snap and option["task_request"] == flight["task_request"]
        assert option["reasoning_effort"] == "max" and proof_headers["x-task-form"] not in row["request_options"]
        assert all(row["state"] == "completed" for row in rows)
    checks["sqlite_v4_integrity_counts_and_snapshot"] = 1
    assert not js_errors, js_errors
    other.close()
    ctx.close()
    return checks


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--chrome", type=Path, default=CHROME)
    args = parser.parse_args()
    started = time.monotonic()
    env = {**os.environ, **dict.fromkeys((
        "MAAS_API_KEY", "RADEON_API_KEY", "VARIFLIGHT_API_KEY", "ANYSEARCH_API_KEY", "AMAP_KEY",
        "ROLLINGGO_HOTEL_API_KEY", "AMAP_JSAPI_KEY", "AMAP_JSAPI_SECRET",
        "TRAVEL_M07_RAIL_ENTRY", "TRAVEL_12306_MCP_ENTRY"), " "),
        "TRAVEL_MODEL_PROVIDER": "modelarts", "TRAVEL_M07_FLIGHTS": "0",
        "TRAVEL_M08_HOTEL": "0", "TRAVEL_M08_AMAP": "0", "TRAVEL_M08_FOOD": "0"}
    with TemporaryDirectory(prefix="guizhou-r14-02a-") as directory:
        data = Path(directory)
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        base = "http://127.0.0.1:" + str(port)
        with (data / "service.log").open("w+b") as log:
            service = subprocess.Popen(launch_args("start-local.ps1", data, port), cwd=ROOT, env=env,
                                       stdout=log, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                ready(base, service)
                with sync_playwright() as playwright:
                    browser = playwright.chromium.launch(executable_path=str(args.chrome))
                    print("Chrome", browser.version, flush=True)
                    checks = acceptance(browser, base, data)
                    browser.close()
            finally:
                stop = subprocess.run(launch_args("stop-local.ps1", data, port), cwd=ROOT, env=env,
                                      capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
                service.wait(timeout=25)
                print("start-local", service.returncode, "stop-local", stop.returncode, flush=True)
                assert stop.returncode == 0, stop.stderr
                assert service.returncode == 0
    print(json.dumps({"status": "PASS", "assertion_groups": checks,
                      "checks": sum(checks.values()), "elapsed_s": round(time.monotonic() - started, 3),
                      "model_and_provider_business_calls": 0}, ensure_ascii=False))


if __name__ == "__main__":
    main()
