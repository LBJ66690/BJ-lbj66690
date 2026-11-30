"""M22B/C safety: hostile stored timeline must render and export as inert text."""
import json
import os
import re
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
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
RUN = uuid.uuid4().hex[:10]
DATA = ROOT / ".phase2-local" / f"M22BC-security-{RUN}"
DATA.mkdir(parents=True)
EVIDENCE = ROOT / "docs" / "phase2" / "evidence" / "M22"
sys.path.insert(0, str(ROOT))

from backend import repository  # noqa: E402
from travel_state import TripVersion  # noqa: E402
from travel_state_app import TravelApplication  # noqa: E402

PACKET = json.loads((ROOT / ".phase2-local/m20/live-native.json").read_text(encoding="utf-8"))
packet = PACKET["run"]["result"]["result"]["timeline"]
result = packet["result"]
result["data_mode"] = "live"
result["pending"][0] = '<svg onload="window.__m22xss=1">待核实'
result["days"][0]["stops"][0]["label"] = '<script>window.__m22xss=1</script>甲秀楼'
result["days"][0]["stops"][0]["entrance_id"] = "unverified-jiaxiulou"
evidence = packet["evidence"]
evidence[0]["publisher"] = '<script>window.__m22xss=1</script>来源'
evidence[0]["excerpt"] = '<img id="m22-xss-img" src=x onerror="window.__m22xss=1">'
evidence[0]["source_url"] = "javascript:window.__m22xss=1"
evidence[1]["source_url"] = "http://127.0.0.1/secret"
safe = json.loads(json.dumps(evidence[0], ensure_ascii=False))
safe.update(evidence_id="evil-local", source_url="https://evil.local/x", publisher="本地域名")
evidence.append(safe)
safe = json.loads(json.dumps(evidence[0], ensure_ascii=False))
safe.update(evidence_id="safe-source", source_url="https://example.com/source", publisher="安全来源",
            excerpt="<b>安全来源说明</b>")
evidence.append(safe)

app = TravelApplication(str(DATA / "travel.sqlite3"))
repository.migrate(app.repository)
app.create_account("m22securebc", "password-123456")
token = app.login("m22securebc", "password-123456")
with app.repository.connection() as db:
    owner = app._owner(db, token)
trip_id = uuid.uuid4().hex
fields = {"destination": '<img id="m22-title-img" src=x onerror="window.__m22xss=1">贵阳',
          "start_date": "2026-12-04", "end_date": "2026-12-05",
          "adults": 2, "children": 1, "budget_fen": 160000, "budget_scope": "group"}
with app.repository.transaction() as db:
    db.execute("INSERT INTO trips VALUES (?,?)", (trip_id, owner))
    app.repository.insert_version(db, TripVersion(trip_id, owner, 1, "1.0", fields, {}, (), None),
                                  1, timeline=packet, trip_id=trip_id)

with socket.socket() as listener:
    listener.bind(("127.0.0.1", 0))
    port = listener.getsockname()[1]
base = f"http://127.0.0.1:{port}"
log = (DATA / "server.log").open("wb")
proc = subprocess.Popen([SERVICE_PYTHON, "-B", "-m", "backend.app", "--data-dir", str(DATA), "--port", str(port)],
                        cwd=ROOT, env={**os.environ, "PYTHONUTF8": "1", "TRAVEL_M11_PDF_BROWSER": CHROME},
                        stdout=log, stderr=subprocess.STDOUT,
                        creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
result_out = {"gate": "M22B/M22C", "case": "security", "run": RUN}
try:
    for _ in range(150):
        try:
            with urlopen(base + "/api/v2/health/live", timeout=1) as response:
                if response.status == 200:
                    break
        except Exception:  # noqa: BLE001
            time.sleep(0.2)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome", headless=True)
        context = browser.new_context(viewport={"width": 1280, "height": 900})
        page = context.new_page()
        console = []
        page.on("console", lambda msg: console.append({"type": msg.type, "text": msg.text}))
        page.on("pageerror", lambda error: console.append({"type": "pageerror", "text": str(error)}))
        page.goto(base + "/")
        page.fill("#auth-username", "m22securebc")
        page.fill("#auth-password", "password-123456")
        page.click("#auth-login")
        page.wait_for_selector("#app", state="visible")
        page.wait_for_timeout(1200)
        page.click("#trips .trip-select")
        page.wait_for_selector("#trip-view .result[data-kind='itinerary']", timeout=20000)
        checks = page.evaluate("""() => ({
            xss: window.__m22xss === 1,
            injected_img: document.querySelectorAll('#m22-xss-img, #m22-title-img, .result img').length,
            inline_scripts: [...document.querySelectorAll('script')].filter(s=>!s.src).length,
            text: document.querySelector('#trip-view').innerText,
            links: [...document.querySelectorAll('#trip-view a')].map(a=>a.getAttribute('href')),
        })""")
        cdp = context.new_cdp_session(page)
        cdp.send("Accessibility.enable")
        tree = cdp.send("Accessibility.getFullAXTree")
        nodes = tree.get("nodes", [])
        roles = {}
        for node in nodes:
            role = (node.get("role") or {}).get("value")
            if role:
                roles[role] = roles.get(role, 0) + 1
        names = " | ".join((node.get("name") or {}).get("value") or "" for node in nodes)
        live = []
        for node in nodes:
            props = {row.get("name"): (row.get("value") or {}).get("value")
                     for row in node.get("properties", []) if isinstance(row, dict)}
            if props.get("live"):
                live.append({"role": (node.get("role") or {}).get("value"),
                             "live": props.get("live"),
                             "name": (node.get("name") or {}).get("value")})
        ax = {
            "status_role": roles.get("status", 0),
            "log_role": roles.get("log", 0),
            "heading_role": roles.get("heading", 0),
            "button_role": roles.get("button", 0),
            "live_regions": live,
            "has_export_html": "导出 HTML" in names,
            "has_export_pdf": "导出 PDF" in names,
            "has_itinerary_heading": "按天行程" in names,
        }
        ax["ok"] = (ax["status_role"] >= 1 and ax["log_role"] >= 1 and ax["heading_role"] >= 1
                    and ax["has_export_html"] and ax["has_export_pdf"] and ax["has_itinerary_heading"]
                    and len(live) >= 1)
        result_out["ax"] = ax
        result_out["page"] = checks
        export = page.evaluate("""async (args) => {
            const me=await (await fetch('/api/v2/auth/me')).json();
            const response=await fetch('/api/v2/trips/'+encodeURIComponent(args.trip)+'/exports',
                {method:'POST', headers:{'Content-Type':'application/json','X-CSRF-Token':me.csrf_token},
                 body:JSON.stringify({revision:1, format:'html'})});
            const body=await response.json();
            const href=body.download_url;
            const file=await (await fetch(href)).text();
            return {status:response.status, href, html:file};
        }""", {"trip": trip_id})
        html = export["html"]
        result_out["export"] = {"status": export["status"], "href": export["href"],
                                "size": len(html)}
        (EVIDENCE / f"m22b-{RUN}-hostile-export.html").write_text(html, encoding="utf-8")
        hrefs = re.findall(r'href="([^"]*)"', html)
        result_out["html"] = {
            "has_raw_script": "<script" in html,
            "has_raw_img": "<img" in html,
            "has_escaped_script": "&lt;script&gt;" in html,
            "hrefs": hrefs,
            "has_safe_link": any("https://example.com/source" in href for href in hrefs),
            "has_javascript_href": any(href.lower().startswith("javascript:") for href in hrefs),
            "has_local_or_http_href": any(href.startswith("http://") or "127.0.0.1" in href
                                          or ".local" in href for href in hrefs),
        }
        passed = (
            checks["xss"] is False
            and checks["injected_img"] == 0
            and checks["inline_scripts"] == 0
            and "<script>" in checks["text"]
            and ax["ok"]
            and not result_out["html"]["has_raw_script"]
            and not result_out["html"]["has_raw_img"]
            and result_out["html"]["has_escaped_script"]
            and result_out["html"]["has_safe_link"]
            and not result_out["html"]["has_javascript_href"]
            and not result_out["html"]["has_local_or_http_href"]
        )
        result_out["console"] = console
        result_out["pass"] = passed
        browser.close()
finally:
    proc.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGINT)
    try:
        proc.wait(timeout=20)
    except subprocess.TimeoutExpired:
        proc.terminate()
        proc.wait(timeout=20)
    log.close()

out = EVIDENCE / f"m22bc-security-{RUN}.json"
out.write_text(json.dumps(result_out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(json.dumps({"pass": result_out.get("pass"), "xss": result_out["page"]["xss"],
                  "html": result_out["html"]}, ensure_ascii=False))
print(out)
raise SystemExit(0 if result_out.get("pass") else 1)
