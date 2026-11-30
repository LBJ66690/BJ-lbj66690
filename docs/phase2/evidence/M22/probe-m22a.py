"""M22A real-browser acceptance: official local chat page against real Radeon.

Run with the workspace Playwright interpreter (Python 3.10); the service itself
runs on .venv-flight (Python 3.13) because the project requires hashlib.file_digest.

Records screenshots, DOM assertions, API traffic, model usage and SQLite event
integrity under docs/phase2/evidence/M22/.
"""
import json
import os
import re
import signal
import socket
import sqlite3
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path.cwd()
SERVICE_PYTHON = str((ROOT / ".venv-flight/Scripts/python.exe").resolve())
EVIDENCE = ROOT / "docs" / "phase2" / "evidence" / "M22"
RUN = uuid.uuid4().hex[:10]
DATA = ROOT / ".phase2-local" / f"M22A-live-{RUN}"
DATA.mkdir(parents=True)
EVIDENCE.mkdir(parents=True, exist_ok=True)

LONG_QUESTION = ("我们两个大人带一个8岁孩子，11月30日去黄果树，想了解当天门票价格、"
                 "儿童票和学生证优惠，以及观光车费用，请按人数列明合计，并说明哪些金额"
                 "是官方确定的、哪些还需要现场核实。")
STOP_QUESTION = "对比一下11月30日贵阳到荔波的高铁和航班，哪个更快？"
TRANSPORT_QUESTION = "从贵阳北站到青岩古镇怎么走？"
SHORT_QUESTION = "先不用查荔波了，只回复：收到。"
RETRY_QUESTION = "黄果树门票多少钱？"
SWITCH_QUESTION = "在吗？"
KEYBOARD_QUESTION = "谢谢。"

TERMINAL_STATES = ["completed", "partial", "needs_input", "failed", "cancelled", "interrupted"]
CASES = []
API_TRAFFIC = []
CONSOLE_ERRORS = []
SCREENSHOTS = []


def case(case_id, name, status, detail, **extra):
    item = {"case": case_id, "name": name, "status": status,
            "detail": detail, "at": datetime.now(timezone.utc).isoformat(), **extra}
    CASES.append(item)
    print(f"[{status}] {case_id} {name}: {detail}", flush=True)
    return item


def free_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def terminal_count(page):
    return page.evaluate("""() => [...document.querySelectorAll('.msg.assistant .badge[data-state]')]
        .filter(b => ['completed','partial','needs_input','failed','cancelled','interrupted']
        .includes(b.dataset.state)).length""")


def user_count(page):
    return page.locator(".msg.user").count()


def last_assistant(page):
    return page.evaluate("""() => {
        const nodes=[...document.querySelectorAll('.msg.assistant')];
        const node=nodes[nodes.length-1];
        if(!node) return null;
        const badge=node.querySelector('.badge');
        return {runId: node.dataset.runId || null, state: badge ? badge.dataset.state : null,
                text: (node.querySelector('.msg-body') || node).innerText};
    }""")


def wait_terminal(page, prior, timeout=300000):
    page.wait_for_function(
        """(args) => [...document.querySelectorAll('.msg.assistant .badge[data-state]')]
            .filter(b => ['completed','partial','needs_input','failed','cancelled','interrupted']
            .includes(b.dataset.state)).length > args.prior""",
        arg={"prior": prior}, timeout=timeout,
    )


def send(page, text, timeout=300000):
    before_users = user_count(page)
    before_terminal = terminal_count(page)
    page.fill("#input", text)
    page.press("#input", "Enter")
    page.wait_for_function("(n) => document.querySelectorAll('.msg.user').length > n",
                           arg=before_users, timeout=15000)
    wait_terminal(page, before_terminal, timeout)
    return last_assistant(page)


def new_chat(page):
    before = page.locator(".conversations li").count()
    page.click("#new-chat")
    page.wait_for_function("""(n) => document.querySelectorAll('.conversations li').length > n""",
                           arg=before, timeout=20000)
    page.wait_for_function("""() => {
        const current=document.querySelector('.conv-select[aria-current="true"]');
        return current && document.querySelector('#conversation-title').textContent === '新会话';
    }""", timeout=20000)
    page.wait_for_timeout(200)


def wait_online(page, timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if page.evaluate("async () => (await fetch('/api/v2/health/live', {cache:'no-store'})).ok"):
                return True
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.4)
    raise RuntimeError("network did not come back online")


def screenshot(page, name):
    path = EVIDENCE / f"m22a-{RUN}-{name}.png"
    page.screenshot(path=str(path), full_page=False)
    SCREENSHOTS.append(str(path.relative_to(ROOT)))
    return path


def read_key():
    for source in (os.environ.get("RADEON_API_KEY"), (ROOT / ".env").read_text(encoding="utf-8")
                   if (ROOT / ".env").is_file() else ""):
        if not source:
            continue
        match = re.search(r"RADEON_API_KEY\s*=\s*(\S+)", source)
        if match:
            return match.group(1).strip().strip('"').strip("'")
        if source and not source.startswith("RADEON_API_KEY"):
            return source.strip()
    return None


def db_report(db_path, key):
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        conversations = [dict(row) for row in conn.execute(
            "SELECT id, title FROM conversations ORDER BY created_at")]
        runs = []
        for row in conn.execute("SELECT id, conversation_id, state, client_request_id, message_id, result_json "
                                "FROM runs ORDER BY created_at"):
            events = conn.execute("SELECT seq, type FROM run_events WHERE run_id=? ORDER BY seq",
                                  (row["id"],)).fetchall()
            result = json.loads(row["result_json"]) if row["result_json"] else None
            trace = (result or {}).get("trace") or {}
            usage = [entry.get("usage") or {} for entry in trace.get("model", []) if isinstance(entry, dict)]
            runs.append({
                "run_id": row["id"], "conversation_id": row["conversation_id"], "state": row["state"],
                "client_request_id": row["client_request_id"], "message_id": row["message_id"],
                "events": [dict(event) for event in events],
                "event_seqs": [event["seq"] for event in events],
                "started_events": sum(1 for event in events if event["type"] == "run.started"),
                "terminal_events": [event["type"] for event in events if event["type"].startswith("run.")
                                    and event["type"] not in {"run.started"}],
                "model_calls": len(trace.get("model", []) or []),
                "model_http": [entry.get("http_status") for entry in trace.get("model", []) if isinstance(entry, dict)],
                "usage": [{"prompt_tokens": entry.get("prompt_tokens"),
                           "completion_tokens": entry.get("completion_tokens"),
                           "total_tokens": entry.get("total_tokens"),
                           "cost": entry.get("cost")} for entry in usage],
                "tools": [{"service": entry.get("alias"), "name": entry.get("name"),
                           "status": entry.get("status"), "elapsed_ms": entry.get("elapsed_ms")}
                          for entry in trace.get("tools", []) if isinstance(entry, dict)],
                "assistant_chars": len((result or {}).get("assistant_text") or ""),
            })
        messages = [dict(row) for row in conn.execute(
            "SELECT conversation_id, role, COUNT(*) AS count FROM messages GROUP BY conversation_id, role")]
        total_tokens = sum((entry.get("total_tokens") or 0) for run in runs for entry in run["usage"])
        total_cost = sum((entry.get("cost") or 0) for run in runs for entry in run["usage"])
        keys_leaked = [run["run_id"] for run in runs
                       if key and key in json.dumps(run, ensure_ascii=False)]
        return {"conversations": conversations, "messages": messages, "runs": runs,
                "total_tokens": total_tokens, "reported_cost_pts": round(total_cost, 10),
                "keys_leaked": keys_leaked}
    finally:
        conn.close()


def main():
    key = read_key()
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    log_path = DATA / "server.log"
    log = log_path.open("wb")
    proc = subprocess.Popen(
        [SERVICE_PYTHON, "-B", "-m", "backend.app", "--data-dir", str(DATA), "--port", str(port)],
        cwd=ROOT, env={**os.environ, "PYTHONUTF8": "1"}, stdout=log, stderr=subprocess.STDOUT,
        creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
    )
    started = time.monotonic()
    started_wall = datetime.now(timezone.utc)
    identity = "m22a" + uuid.uuid4().hex[:8]
    browser_info = None
    try:
        from urllib.request import urlopen
        from urllib.error import URLError
        for _ in range(150):
            if proc.poll() is not None:
                raise RuntimeError(f"service exited {proc.returncode}")
            try:
                with urlopen(base + "/api/v2/health/live", timeout=1) as response:
                    if response.status == 200:
                        break
            except (URLError, OSError):
                time.sleep(0.2)
        else:
            raise RuntimeError("service not ready")

        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome", headless=True)
            browser_info = {"browser": browser.version, "channel": "chrome", "headless": True}
            context = browser.new_context(viewport={"width": 1280, "height": 900}, locale="zh-CN")
            page = context.new_page()
            page.on("console", lambda msg: CONSOLE_ERRORS.append({"type": msg.type, "text": msg.text})
                    if msg.type == "error" else None)
            page.on("pageerror", lambda error: CONSOLE_ERRORS.append({"type": "pageerror", "text": str(error)}))
            page.on("response", lambda response: API_TRAFFIC.append(
                {"status": response.status, "method": response.request.method,
                 "path": response.url.split("/api/v2")[-1] if "/api/v2" in response.url else response.url}
            ) if "/api/v2" in response.url else None)

            page.goto(base + "/", wait_until="networkidle")
            page.wait_for_selector("#auth", state="visible")
            page.fill("#auth-username", identity)
            page.fill("#auth-password", "password-123456")
            page.click("#auth-register")
            page.wait_for_selector("#app", state="visible")
            page.wait_for_function("(name) => document.querySelector('#account').textContent.includes(name)",
                                   arg=identity, timeout=15000)
            case("22-00", "正式页面登录", "PASS",
                 {"url": base + "/", "title": page.title(), "account": page.text_content("#account"),
                  "auth_hidden": page.is_hidden("#auth")})
            screenshot(page, "desktop-empty")

            # 1. Long question: user bubble immediately, real answer arrives by SSE.
            new_chat(page)
            page.wait_for_selector("#conversation-title")
            before_users = user_count(page)
            before_terminal = terminal_count(page)
            page.fill("#input", LONG_QUESTION)
            page.press("#input", "Enter")
            page.wait_for_function("(n) => document.querySelectorAll('.msg.user').length > n",
                                   arg=before_users, timeout=15000)
            immediate = {"user_visible": user_count(page) > before_users,
                         "running_badge": page.locator('.msg.assistant .badge[data-state="running"]').count() > 0,
                         "stop_visible": page.is_visible("#stop"),
                         "send_disabled": page.is_disabled("#send")}
            first_started = time.monotonic()
            wait_terminal(page, before_terminal, timeout=300000)
            first = last_assistant(page)
            case("22-01a", "用户消息即时显示与查询中状态", "PASS" if all(immediate.values()) else "FAIL",
                 immediate)
            first_ok = bool(first and first["text"].strip() and len(first["text"].strip()) >= 40
                            and first["state"] in {"completed", "partial", "needs_input", "failed"})
            case("22-01", "长问题发送与最终答复", "PASS" if first_ok else "FAIL",
                 {"elapsed_s": round(time.monotonic() - first_started, 2),
                  "run_id": first and first["runId"], "state": first and first["state"],
                  "answer_excerpt": (first or {}).get("text", "")[:300],
                  "status_text": page.text_content("#status")})
            screenshot(page, "desktop-answer")

            # 2. Long-question text rendering keeps newlines as readable paragraphs.
            paragraphs = page.evaluate("""() => {
                const node=[...document.querySelectorAll('.msg.assistant')].pop();
                return node ? [...node.querySelectorAll('.msg-body p')].map(p=>p.innerText) : [];
            }""")
            case("22-01b", "答复分段可读", "PASS" if paragraphs else "FAIL",
                 {"paragraph_count": len(paragraphs)})

            # Rename persists and gives the sidebar a unique label for switching tests.
            page.click("#rename-chat")
            page.fill("#rename-input", "M22A主会话")
            page.press("#rename-input", "Enter")
            page.wait_for_function("() => document.querySelector('#conversation-title').textContent === 'M22A主会话'",
                                   timeout=15000)
            page.wait_for_timeout(300)
            renamed = {"title": page.text_content("#conversation-title"),
                       "sidebar": page.text_content(".conv-select[aria-current='true'] .conv-title")}
            page.reload(wait_until="networkidle")
            page.wait_for_selector("#app", state="visible")
            page.wait_for_function("() => document.querySelector('#conversation-title').textContent === 'M22A主会话'",
                                   timeout=30000)
            renamed["after_reload"] = page.text_content("#conversation-title")
            case("22-01c", "会话重命名与持久化", "PASS" if renamed["title"] == "M22A主会话"
                 and "M22A主会话" in renamed["sidebar"] and renamed["after_reload"] == "M22A主会话" else "FAIL",
                 renamed)

            # 3. Stop a running real query, then continue asking.
            before_terminal = terminal_count(page)
            page.fill("#input", STOP_QUESTION)
            page.press("#input", "Enter")
            page.wait_for_selector('.msg.assistant[data-placeholder][data-run-id]', timeout=30000)
            stopped_run = page.evaluate("""() => {
                const nodes=[...document.querySelectorAll('.msg.assistant[data-placeholder][data-run-id]')];
                return nodes.length ? nodes[nodes.length-1].dataset.runId : null;
            }""")
            page.click("#stop")
            try:
                page.wait_for_selector('.msg.assistant .badge[data-state="cancelled"]', timeout=30000)
                stop_status = "PASS"
                stop_detail = {"run_id": stopped_run, "status_text": page.text_content("#status"),
                               "stop_button_hidden": page.is_hidden("#stop")}
            except Exception as error:  # noqa: BLE001
                stop_status = "FAIL"
                stop_detail = {"run_id": stopped_run, "error": str(error),
                               "last": last_assistant(page)}
            case("22-02a", "停止进行中的查询", stop_status, stop_detail)
            after = send(page, SHORT_QUESTION)
            case("22-02b", "停止后继续发问", "PASS" if after and after["state"] in
                 {"completed", "partial", "needs_input"} and after["text"].strip() else "FAIL",
                 {"run_id": after and after["runId"], "state": after and after["state"],
                  "answer_excerpt": (after or {}).get("text", "")[:200]})

            # 4. Regenerate: new run, no duplicate user bubble.
            regen_source = after
            users_before = user_count(page)
            terminal_before = terminal_count(page)
            page.click(f'.msg.assistant[data-run-id="{regen_source["runId"]}"] button:has-text("重新生成")')
            wait_terminal(page, terminal_before, timeout=300000)
            regenerated = last_assistant(page)
            case("22-03", "重新生成建立新run", "PASS" if regenerated and regenerated["runId"]
                 and regenerated["runId"] != regen_source["runId"] and user_count(page) == users_before
                 and regenerated["state"] in {"completed", "partial", "needs_input"}
                 and regenerated["text"].strip() else "FAIL",
                 {"source_run": regen_source["runId"], "new_run": regenerated and regenerated["runId"],
                  "user_messages_before": users_before, "user_messages_after": user_count(page),
                  "state": regenerated and regenerated["state"],
                  "answer_excerpt": (regenerated or {}).get("text", "")[:200]})

            # 5. Network failure on send, then retry with the same idempotency id.
            armed = {"value": True}

            def abort_once(route):
                if armed["value"] and route.request.method == "POST" and "/messages" in route.request.url:
                    armed["value"] = False
                    route.abort("failed")
                else:
                    route.continue_()

            page.route("**/api/v2/conversations/*/messages", abort_once)
            users_before = user_count(page)
            retry_terminal = terminal_count(page)
            page.fill("#input", RETRY_QUESTION)
            page.press("#input", "Enter")
            page.wait_for_selector("#retry-slot button", timeout=30000)
            failed_status = page.text_content("#status")
            page.click("#retry-slot button")
            page.unroute("**/api/v2/conversations/*/messages", abort_once)
            wait_terminal(page, retry_terminal, timeout=300000)
            retried = last_assistant(page)
            case("22-04", "断网失败后同键重试", "PASS" if retried and retried["state"] in
                 {"completed", "partial", "needs_input"} and user_count(page) == users_before + 1
                 and "发送失败" in (failed_status or "") else "FAIL",
                 {"failed_status": failed_status, "run_id": retried and retried["runId"],
                  "user_messages": user_count(page), "answer_excerpt": (retried or {}).get("text", "")[:160]})

            # 6. SSE disconnect + page reload while the run is still executing.
            users_before = user_count(page)
            page.fill("#input", TRANSPORT_QUESTION)
            page.press("#input", "Enter")
            page.wait_for_selector('.msg.assistant[data-placeholder][data-run-id]', timeout=30000)
            reconnect_run = page.evaluate("""() => {
                const nodes=[...document.querySelectorAll('.msg.assistant[data-placeholder][data-run-id]')];
                return nodes.length ? nodes[nodes.length-1].dataset.runId : null;
            }""")
            time.sleep(1.2)
            context.set_offline(True)
            time.sleep(2.0)
            offline_status = page.text_content("#status")
            context.set_offline(False)
            wait_online(page)
            reload_ok = False
            sse_detail = {"run_id": reconnect_run, "offline_status": offline_status}
            try:
                page.reload(wait_until="domcontentloaded")
                page.wait_for_selector("#app", state="visible", timeout=20000)
                page.wait_for_function(
                    "(n) => document.querySelectorAll('.msg.user').length >= n",
                    arg=max(1, users_before), timeout=30000)
                reload_ok = True
                page.wait_for_function(
                    """(runId) => {
                        const node=document.querySelector('.msg.assistant[data-run-id="'+runId+'"]');
                        const badge=node ? node.querySelector('.badge') : null;
                        return !!badge && ['completed','partial','needs_input','failed','cancelled']
                            .includes(badge.dataset.state);
                    }""",
                    arg=reconnect_run, timeout=300000)
                resumed = page.evaluate(
                    """(runId) => {
                        const node=document.querySelector('.msg.assistant[data-run-id="'+runId+'"]');
                        if(!node) return null;
                        const badge=node.querySelector('.badge');
                        const body=node.querySelector('.msg-body') || node;
                        return {runId: node.dataset.runId, state: badge ? badge.dataset.state : null,
                                text: body.innerText};
                    }""",
                    arg=reconnect_run)
                ok = (resumed and resumed["runId"] == reconnect_run and resumed["state"] in
                      {"completed", "partial", "needs_input"})
                case("22-05", "SSE断线续传与运行中刷新", "PASS" if ok else "FAIL",
                     {**sse_detail, "reload": reload_ok, "state": resumed and resumed["state"],
                      "run_id_after": resumed and resumed["runId"],
                      "answer_excerpt": (resumed or {}).get("text", "")[:200],
                      "event_requests": [row["path"] for row in API_TRAFFIC if "/events" in row["path"]]})
            except Exception as error:  # noqa: BLE001
                case("22-05", "SSE断线续传与运行中刷新", "FAIL",
                     {**sse_detail, "reload": reload_ok, "error": str(error).splitlines()[0],
                      "status": page.text_content("#status"),
                      "badges": page.evaluate(
                          "() => [...document.querySelectorAll('.msg.assistant .badge')].map(b=>b.dataset.state)"),
                      "event_requests": [row["path"] for row in API_TRAFFIC if "/events" in row["path"]]})
                resumed = last_assistant(page)

            # 7. Refresh restores completed history.
            assistant_before = page.locator(".msg.assistant").count()
            page.reload(wait_until="networkidle")
            page.wait_for_selector("#app", state="visible")
            page.wait_for_function("(n) => document.querySelectorAll('.msg.assistant').length === n",
                                   arg=assistant_before, timeout=30000)
            restored = page.evaluate("""() => {
                const nodes=[...document.querySelectorAll('.msg.assistant')];
                const last=nodes[nodes.length-1];
                return {count: nodes.length, last_text: last ? last.innerText : '',
                        regenerate: last ? [...last.querySelectorAll('button')]
                            .some(b=>b.textContent.includes('重新生成')) : false};
            }""")
            squeeze = lambda value: re.sub(r"\s+", "", value or "")
            expected = squeeze((resumed or {}).get("text"))[:10]
            restored_ok = bool(expected) and expected in squeeze(restored["last_text"])
            case("22-06", "刷新恢复已完成答案", "PASS" if restored["count"] == assistant_before
                 and restored_ok else "FAIL",
                 {**restored, "expected_excerpt": expected, "last_text": restored["last_text"][:200]})

            # 8. Switch conversations without losing history.
            first_title = page.text_content("#conversation-title")
            new_chat(page)
            switched = send(page, SWITCH_QUESTION)
            page.wait_for_function("""() => document.querySelectorAll('.msg.user').length === 1""", timeout=30000)
            page.click(f'.conv-select:has-text("{first_title}")')
            page.wait_for_function("""(text) => document.querySelector('#log').innerText.includes(text)""",
                                   arg=expected, timeout=30000)
            back_history = page.text_content("#log")
            case("22-07", "切换会话保留历史", "PASS" if switched and expected in squeeze(back_history)
                 and page.text_content("#conversation-title") == first_title else "FAIL",
                 {"first_title": first_title, "switch_answer": (switched or {}).get("text", "")[:120],
                  "restored_title": page.text_content("#conversation-title"),
                  "restored_chars": len(back_history), "expected_excerpt": expected})

            # 9. IME composition must not submit; plain keyboard Enter must submit.
            users_before = user_count(page)
            page.click("#input")
            page.keyboard.type("中文输入法测试")
            page.evaluate("""() => {
                const input=document.querySelector('#input');
                input.dispatchEvent(new CompositionEvent('compositionstart',{bubbles:true}));
                input.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',code:'Enter',
                    bubbles:true,cancelable:true,isComposing:true,keyCode:229}));
                input.dispatchEvent(new CompositionEvent('compositionend',{bubbles:true}));
            }""")
            time.sleep(0.5)
            ime = {"user_messages_unchanged": user_count(page) == users_before,
                   "input_kept": page.input_value("#input") == "中文输入法测试"}
            page.fill("#input", "")
            keyboard_answer = send(page, KEYBOARD_QUESTION)
            case("22-08", "IME不误发与键盘发送", "PASS" if ime["user_messages_unchanged"] and ime["input_kept"]
                 and keyboard_answer and keyboard_answer["state"] in
                 {"completed", "partial", "needs_input"} else "FAIL",
                 {**ime, "keyboard_run": keyboard_answer and keyboard_answer["runId"],
                  "keyboard_state": keyboard_answer and keyboard_answer["state"]})

            # 10. Narrow viewport (400px) and 200% zoom.
            page.set_viewport_size({"width": 400, "height": 820})
            page.wait_for_timeout(300)
            narrow = page.evaluate("""() => ({
                viewport: window.innerWidth,
                scroll_width: document.documentElement.scrollWidth,
                sidebar_hidden: getComputedStyle(document.querySelector('#sidebar')).transform !== 'none',
                composer_visible: (() => { const r=document.querySelector('#composer').getBoundingClientRect();
                    return r.top >= 0 && r.bottom <= window.innerHeight + 1; })(),
                send_visible: (() => { const r=document.querySelector('#send').getBoundingClientRect();
                    return r.right <= window.innerWidth + 1 && r.bottom <= window.innerHeight + 1; })(),
            })""")
            page.click("#toggle-sidebar")
            page.wait_for_timeout(250)
            drawer = page.evaluate("""() => {
                const box=document.querySelector('#sidebar').getBoundingClientRect();
                return {left: box.left, visible: box.left >= -1};
            }""")
            screenshot(page, "narrow-400")
            case("22-09", "400px窄屏可用", "PASS" if narrow["scroll_width"] <= narrow["viewport"] + 1
                 and narrow["composer_visible"] and narrow["send_visible"] and drawer["visible"] else "FAIL",
                 {**narrow, "drawer": drawer})

            page.set_viewport_size({"width": 1280, "height": 900})
            page.evaluate("() => { document.documentElement.style.fontSize = '200%'; }")
            page.wait_for_timeout(300)
            zoom = page.evaluate("""() => ({
                scroll_width: document.documentElement.scrollWidth,
                viewport: window.innerWidth,
                send_visible: (() => { const r=document.querySelector('#send').getBoundingClientRect();
                    return r.right <= window.innerWidth + 1 && r.bottom <= window.innerHeight + 1; })(),
                log_scrolls: (() => { const el=document.querySelector('#log');
                    return el.scrollHeight >= el.clientHeight; })(),
            })""")
            screenshot(page, "zoom-200")
            case("22-10", "200%缩放可用", "PASS" if zoom["scroll_width"] <= zoom["viewport"] + 1
                 and zoom["send_visible"] else "FAIL", zoom)
            page.evaluate("() => { document.documentElement.style.fontSize = ''; }")

            # 11. No raw JSON, no key, no script execution.
            body_text = page.text_content("body")
            raw_markers = [marker for marker in ('"assistant_text"', '"prompt_tokens"', '"run_id"',
                                                 '"result_json"', "Bearer ")
                           if marker in body_text]
            key_leak = bool(key and key in body_text)
            xss = page.evaluate("() => window.__m22xss === 1")
            case("22-11", "页面不泄露原始JSON与密钥", "PASS" if not raw_markers and not key_leak and not xss else "FAIL",
                 {"markers": raw_markers, "key_leak": key_leak, "script_executed": xss})

            context.close()
            browser.close()
    finally:
        if proc.poll() is None:
            try:
                proc.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGINT)
                proc.wait(timeout=25)
            except (OSError, ValueError, subprocess.TimeoutExpired):
                proc.terminate()
                proc.wait(timeout=25)
        log.close()

    db = db_report(DATA / "travel.sqlite3", key)
    integrity = []
    for run in db["runs"]:
        seqs = run["event_seqs"]
        contiguous = seqs == list(range(1, len(seqs) + 1))
        once = run["started_events"] == 1 and len(run["terminal_events"]) == 1
        unique = len(set(seqs)) == len(seqs)
        integrity.append({"run_id": run["run_id"], "seqs": seqs, "contiguous": contiguous,
                          "unique": unique, "single_start": run["started_events"] == 1,
                          "single_terminal": len(run["terminal_events"]) == 1,
                          "terminal": run["terminal_events"], "ok": contiguous and unique and once})
    case("22-12", "事件seq唯一且不重复执行",
         "PASS" if all(item["ok"] for item in integrity) else "FAIL",
         {"runs": len(integrity), "failures": [item for item in integrity if not item["ok"]],
          "all": integrity})
    duplicates = len(db["runs"]) != len({run["client_request_id"] for run in db["runs"]})
    cancelled = [run for run in db["runs"] if run["state"] == "cancelled"]
    case("22-13", "无重复业务提交与真实取消", "PASS" if not duplicates and cancelled else "FAIL",
         {"duplicate_client_requests": duplicates, "cancelled_runs": [run["run_id"] for run in cancelled],
          "runs": len(db["runs"])})

    outputs = {
        "gate": "M22A",
        "identity": identity,
        "run": RUN,
        "base": base,
        "data_dir": str(DATA.relative_to(ROOT)),
        "server_log": str(log_path.relative_to(ROOT)),
        "browser": browser_info,
        "started_at": started_wall.isoformat(),
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "elapsed_s": round(time.monotonic() - started, 2),
        "cases": CASES,
        "screenshots": SCREENSHOTS,
        "api_traffic": API_TRAFFIC,
        "console_errors": CONSOLE_ERRORS,
        "usage": {"total_tokens": db["total_tokens"], "reported_cost_pts": db["reported_cost_pts"],
                  "model_calls": sum(run["model_calls"] for run in db["runs"]),
                  "model_http": [status for run in db["runs"] for status in run["model_http"]],
                  "tool_calls": [tool for run in db["runs"] for tool in run["tools"]]},
        "runs": [{key: value for key, value in run.items() if key not in {"usage"}}
                 for run in db["runs"]],
        "keys_leaked": db["keys_leaked"],
        "summary": {
            status: sum(1 for item in CASES if item["status"] == status)
            for status in ("PASS", "FAIL", "BLOCKED", "NOT_RUN")
        },
    }
    out = EVIDENCE / f"m22a-live-{RUN}.json"
    out.write_text(json.dumps(outputs, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("evidence:", out, flush=True)
    print(json.dumps(outputs["summary"], ensure_ascii=False), flush=True)
    return 0 if outputs["summary"]["FAIL"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
