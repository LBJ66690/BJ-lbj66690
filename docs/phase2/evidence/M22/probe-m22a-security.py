"""M22A frontend safety: hostile stored text must render literally, never execute.

Seeds the real SQLite schema (account, conversation, messages, run result) and
loads the official chat page. No model call.
"""
import json
import os
import signal
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path
from urllib.request import urlopen

from playwright.sync_api import sync_playwright

ROOT = Path.cwd()
SERVICE_PYTHON = str((ROOT / ".venv-flight/Scripts/python.exe").resolve())
EVIDENCE = ROOT / "docs" / "phase2" / "evidence" / "M22"
RUN = uuid.uuid4().hex[:10]
DATA = ROOT / ".phase2-local" / f"M22A-security-{RUN}"
DATA.mkdir(parents=True)
sys.path.insert(0, str(ROOT))

from backend import agent_storage, repository  # noqa: E402
from travel_state_app import TravelApplication  # noqa: E402

PAYLOAD = ('<img id="m22-xss-img" src=x onerror="window.__m22xss=1">'
           '<script>window.__m22xss=1</script>'
           '<a id="m22-danger" href="javascript:window.__m22xss=1">危险链接</a>')
TITLE = '<svg onload="window.__m22xss=1">恶意标题</svg>'

app = TravelApplication(str(DATA / "travel.sqlite3"))
repository.migrate(app.repository)
app.create_account("m22secure", "password-123456")
token = app.login("m22secure", "password-123456")
with app.repository.connection() as db:
    owner = app._owner(db, token)
conversation = repository.create_conversation(app.repository, owner, TITLE)
run_id, message_id, _ = agent_storage.start(
    app.repository, owner, conversation["id"], "security-1", "显示安全测试 " + PAYLOAD,
)
agent_storage.finish(app.repository, owner, run_id, "completed", {
    "assistant_text": "答复里的恶意内容：" + PAYLOAD,
    "result": {"kind": "answer"},
    "uncertainties": ["待核实：" + PAYLOAD],
    "evidence_ids": [],
    "trace": {},
})

with socket.socket() as listener:
    listener.bind(("127.0.0.1", 0))
    port = listener.getsockname()[1]
base = f"http://127.0.0.1:{port}"
log = (DATA / "server.log").open("wb")
proc = subprocess.Popen([SERVICE_PYTHON, "-B", "-m", "backend.app", "--data-dir", str(DATA), "--port", str(port)],
                        cwd=ROOT, env={**os.environ, "PYTHONUTF8": "1"}, stdout=log, stderr=subprocess.STDOUT,
                        creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
result = {"gate": "M22A", "case": "22-05-html-safety", "identity": "m22secure"}
try:
    for _ in range(150):
        try:
            with urlopen(base + "/api/v2/health/live", timeout=1) as response:
                if response.status == 200:
                    break
        except Exception:  # noqa: BLE001
            time.sleep(0.2)
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        console = []
        page.on("console", lambda msg: console.append({"type": msg.type, "text": msg.text}))
        page.on("pageerror", lambda error: console.append({"type": "pageerror", "text": str(error)}))
        page.goto(base + "/")
        page.fill("#auth-username", "m22secure")
        page.fill("#auth-password", "password-123456")
        page.click("#auth-login")
        page.wait_for_selector("#app", state="visible")
        page.wait_for_timeout(1500)
        checks = page.evaluate("""() => ({
            xss: window.__m22xss === 1,
            injected_img: document.querySelectorAll('#m22-xss-img, img').length,
            injected_link: document.querySelectorAll('#m22-danger').length,
            scripts: [...document.querySelectorAll('script')].map(s => s.src || 'inline'),
            assistant_text: [...document.querySelectorAll('.msg.assistant .msg-body')].map(n => n.innerText),
            user_text: [...document.querySelectorAll('.msg.user')].map(n => n.innerText),
            title: document.querySelector('#conversation-title').textContent,
            sidebar: [...document.querySelectorAll('.conv-title')].map(n => n.textContent),
            uncertainties: [...document.querySelectorAll('.msg-section li')].map(n => n.innerText),
        })""")
        result["checks"] = checks
        result["console"] = console
        result["pass"] = (
            checks["xss"] is False
            and checks["injected_img"] == 0
            and checks["injected_link"] == 0
            and len(checks["scripts"]) == 1 and checks["scripts"][0].endswith("/static/chat.js")
            and "onerror" in checks["assistant_text"][0]
            and "onerror" in checks["user_text"][0]
            and "onload" in checks["title"]
            and any("onerror" in row for row in checks["uncertainties"])
        )
        page.screenshot(path=str(EVIDENCE / f"m22a-{RUN}-html-safety.png"))
        result["screenshot"] = f"docs/phase2/evidence/M22/m22a-{RUN}-html-safety.png"
        browser.close()
finally:
    if proc.poll() is None:
        try:
            proc.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGINT)
            proc.wait(timeout=20)
        except (OSError, subprocess.TimeoutExpired):
            proc.terminate()
            proc.wait(timeout=20)
    log.close()

out = EVIDENCE / f"m22a-security-{RUN}.json"
out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(json.dumps({"pass": result["pass"], "xss": result["checks"]["xss"],
                  "scripts": result["checks"]["scripts"]}, ensure_ascii=False))
print(out)
raise SystemExit(0 if result["pass"] else 1)
