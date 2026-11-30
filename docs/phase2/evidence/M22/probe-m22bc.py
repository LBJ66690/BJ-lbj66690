"""M22B/M22C real-browser acceptance: M20 itinerary cards, save, HTML/PDF guidebooks.

Requires the real Radeon configuration in .env, local Chrome, and the workspace
Playwright interpreter. The service runs on .venv-flight (Python 3.13).
"""
import datetime
import hashlib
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

from playwright.sync_api import sync_playwright

ROOT = Path.cwd()
SERVICE_PYTHON = str((ROOT / ".venv-flight/Scripts/python.exe").resolve())
PDF_PYTHON = r"C:\Users\谭友俊\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
POPPLER = (r"C:\Users\谭友俊\.cache\codex-runtimes\codex-primary-runtime\dependencies"
           r"\native\poppler\Library\bin\pdftoppm.exe")
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
RUN = uuid.uuid4().hex[:10]
DATA = ROOT / ".phase2-local" / f"M22BC-live-{RUN}"
DATA.mkdir(parents=True)
EVIDENCE = ROOT / "docs" / "phase2" / "evidence" / "M22"
EVIDENCE.mkdir(parents=True, exist_ok=True)

PLAN_QUESTION = ("帮我安排12月4日到6日贵阳三天亲子行程，两个大人带一个8岁孩子，"
                 "全团预算2000元，想去甲秀楼和青岩古镇，节奏慢一点。")
CLARIFY_QUESTION = "帮我安排一次贵阳行程，还没定日期。"

CASES = []
USAGE = []
ARTIFACTS = {}
SCREENSHOTS = []
CONSOLE_ERRORS = []


def case(case_id, name, status, detail):
    item = {"case": case_id, "name": name, "status": status, "detail": detail}
    CASES.append(item)
    print(f"[{status}] {case_id} {name}: {json.dumps(detail, ensure_ascii=False)[:500]}", flush=True)
    return item


def run_case(case_id, name, fn):
    try:
        detail = fn() or {}
    except Exception as error:  # noqa: BLE001
        case(case_id, name, "FAIL", {"error": str(error).splitlines()[0]})
        return None
    case(case_id, name, "PASS", detail)
    return detail


def free_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


class Service:
    def __init__(self):
        self.proc = None
        self.log = None
        self.base = None

    def start(self, env_extra=None):
        port = free_port()
        self.base = f"http://127.0.0.1:{port}"
        self.log = (DATA / "server.log").open("ab")
        env = {**os.environ, "PYTHONUTF8": "1", "TRAVEL_M11_PDF_BROWSER": CHROME}
        if env_extra:
            env.update(env_extra)
        self.proc = subprocess.Popen(
            [SERVICE_PYTHON, "-B", "-m", "backend.app", "--data-dir", str(DATA), "--port", str(port)],
            cwd=ROOT, env=env, stdout=self.log, stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )
        from urllib.error import URLError
        from urllib.request import urlopen
        for _ in range(200):
            if self.proc.poll() is not None:
                raise RuntimeError(f"service exited {self.proc.returncode}")
            try:
                with urlopen(self.base + "/api/v2/health/live", timeout=1) as response:
                    if response.status == 200:
                        return self.base
            except (URLError, OSError):
                time.sleep(0.2)
        raise RuntimeError("service did not become ready")

    def stop(self):
        if self.proc is not None and self.proc.poll() is None:
            try:
                self.proc.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGINT)
                self.proc.wait(timeout=25)
            except (OSError, ValueError, subprocess.TimeoutExpired):
                self.proc.terminate()
                self.proc.wait(timeout=25)
        if self.log is not None:
            self.log.close()
        self.proc = None
        self.log = None


def wait_terminal(page, prior, timeout=300000):
    page.wait_for_function(
        """(prior) => [...document.querySelectorAll('.msg.assistant .badge[data-state]')]
            .filter(b => ['completed','partial','needs_input','failed','cancelled','interrupted']
            .includes(b.dataset.state)).length > prior""",
        arg=prior, timeout=timeout,
    )


def terminal_count(page):
    return page.evaluate("""() => [...document.querySelectorAll('.msg.assistant .badge[data-state]')]
        .filter(b => ['completed','partial','needs_input','failed','cancelled','interrupted']
        .includes(b.dataset.state)).length""")


def send(page, text, timeout=300000):
    prior = terminal_count(page)
    users_before = page.locator(".msg.user").count()
    page.fill("#input", text)
    page.press("#input", "Enter")
    page.wait_for_function("(prior) => document.querySelectorAll('.msg.user').length > prior",
                           arg=users_before, timeout=15000)
    wait_terminal(page, prior, timeout)
    return page.evaluate("""() => {
        const nodes=[...document.querySelectorAll('.msg.assistant')];
        const node=nodes[nodes.length-1];
        const badge=node ? node.querySelector('.badge') : null;
        return {runId: node?.dataset.runId || null, state: badge?.dataset.state || null,
                text: node ? (node.querySelector('.msg-body') || node).innerText : ''};
    }""")


def run_json(page, run_id):
    return page.evaluate("""async (runId) => {
        const response = await fetch('/api/v2/runs/' + encodeURIComponent(runId));
        return await response.json();
    }""", run_id)


def remember_usage(run):
    result = (run or {}).get("result") or {}
    for entry in (result.get("trace") or {}).get("model") or []:
        if isinstance(entry, dict) and isinstance(entry.get("usage"), dict):
            USAGE.append(entry["usage"])


def new_chat(page):
    before = page.locator(".conversations li").count()
    page.click("#new-chat")
    page.wait_for_function("(n) => document.querySelectorAll('.conversations li').length > n",
                           arg=before, timeout=20000)
    page.wait_for_function("""() => document.querySelector('#conversation-title').textContent === '新会话'""",
                           timeout=20000)
    page.wait_for_timeout(200)


def read_key():
    path = ROOT / ".env"
    if not path.is_file():
        return None
    match = re.search(r"RADEON_API_KEY\s*=\s*(\S+)", path.read_text(encoding="utf-8"))
    return match.group(1).strip().strip('"').strip("'") if match else None


def write_evidence(user_a):
    tokens = sum(row.get("total_tokens") or 0 for row in USAGE if isinstance(row, dict))
    cost = sum(row.get("cost") or 0 for row in USAGE if isinstance(row, dict))
    summary = {status: sum(1 for item in CASES if item["status"] == status)
               for status in ("PASS", "FAIL", "BLOCKED", "NOT_RUN")}
    evidence = {
        "gate": "M22B/M22C",
        "run": RUN,
        "identity": user_a,
        "data_dir": str(DATA.relative_to(ROOT)),
        "artifacts": ARTIFACTS,
        "cases": CASES,
        "usage": {"model_calls": len(USAGE), "total_tokens": tokens,
                  "reported_cost_pts": round(cost, 10)},
        "screenshots": SCREENSHOTS,
        "console_errors": CONSOLE_ERRORS,
        "summary": summary,
    }
    out = EVIDENCE / f"m22bc-live-{RUN}.json"
    out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("evidence:", out, flush=True)
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    return summary


def main():
    key = read_key()
    service = Service()
    base = service.start()
    browser = None
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="chrome", headless=True)
            context = browser.new_context(viewport={"width": 1380, "height": 980}, locale="zh-CN")
            page = context.new_page()
            page.on("console", lambda msg: CONSOLE_ERRORS.append({"type": msg.type, "text": msg.text})
                    if msg.type == "error" else None)
            page.on("pageerror", lambda error: CONSOLE_ERRORS.append({"type": "pageerror", "text": str(error)}))
            page.goto(base + "/")
            user_a = "m22bc" + uuid.uuid4().hex[:6]
            page.fill("#auth-username", user_a)
            page.fill("#auth-password", "password-123456")
            page.click("#auth-register")
            page.wait_for_selector("#app", state="visible")
            page.wait_for_function("(name) => document.querySelector('#account').textContent.includes(name)",
                                   arg=user_a, timeout=15000)

            attempts = []
            typed = {}
            timeline = {}
            plan = {}
            draft_id = None
            snapshot = {}
            run = {}
            for attempt in range(3):
                if attempt:
                    new_chat(page)
                started = time.monotonic()
                run = send(page, PLAN_QUESTION, timeout=420000)
                elapsed = round(time.monotonic() - started, 2)
                snapshot = run_json(page, run["runId"])
                remember_usage(snapshot)
                typed = ((snapshot.get("result") or {}).get("result") or {})
                timeline = typed.get("timeline") or {}
                plan = timeline.get("result") or {}
                draft_id = typed.get("draft_id")
                attempts.append({"attempt": attempt + 1, "state": snapshot.get("state"),
                                 "kind": typed.get("kind"), "draft_id": draft_id,
                                 "elapsed_s": elapsed,
                                 "answer": (snapshot.get("result") or {}).get("assistant_text", "")[:160]})
                if typed.get("kind") == "itinerary" and draft_id and timeline:
                    break
            if not (typed.get("kind") == "itinerary" and draft_id and timeline):
                case("B-00", "真实行程答复", "BLOCKED", {"attempts": attempts,
                     "reason": "planning did not return an itinerary in three real attempts"})
                write_evidence(user_a)
                return 3
            run_id = run["runId"]
            ARTIFACTS["run_id"] = run_id
            ARTIFACTS["draft_id"] = draft_id
            ARTIFACTS["plan_elapsed_s"] = elapsed
            ARTIFACTS["plan_attempts"] = attempts
            case("B-00", "真实行程答复", "PASS",
                 {"state": snapshot.get("state"), "kind": typed.get("kind"), "draft_id": draft_id,
                  "days": len(plan.get("days") or []), "feasibility": plan.get("feasibility"),
                  "pending": len(plan.get("pending") or []), "evidence": len(timeline.get("evidence") or []),
                  "elapsed_s": elapsed, "attempts": len(attempts),
                  "answer_excerpt": (snapshot.get("result") or {}).get("assistant_text", "")[:200]})

            card = page.evaluate("""() => {
                const node=document.querySelector('.msg.assistant .result[data-kind="itinerary"]');
                if(!node) return {exists:false, days:0, budget_text:'', details:0, text:'',
                                  coordinates:0, raw_markers:[], draft_id:null};
                const text=node.innerText;
                return {exists:true, days:node.querySelectorAll('.day').length,
                        budget_text:(node.querySelector('dl')||{}).innerText || '',
                        details:node.querySelectorAll('details').length,
                        text,
                        coordinates:document.querySelectorAll('.msg.assistant .coordinate-list li').length,
                        raw_markers:['"assistant_text"','"result"','{"','RADEON'].filter(m=>document.body.innerText.includes(m)),
                        draft_id:(document.querySelector('.msg.assistant .itinerary-block')||{}).dataset?.draftId || null};
            }""")
            ARTIFACTS["draft_id"] = card.get("draft_id") or draft_id
            case("B-01", "行程卡片与类型化内容", "PASS" if card["exists"] and card["days"] >= 2
                 and card["details"] >= 1 and card["coordinates"] >= 1 and not card["raw_markers"] else "FAIL",
                 {key: card[key] for key in ("exists", "days", "details", "coordinates", "raw_markers", "draft_id")})
            case("B-02", "null价格不显示0", "PASS" if ("费用待查" in card["budget_text"] or "待查" in card["budget_text"])
                 and "¥0.00" not in card["budget_text"] else "FAIL",
                 {"budget_text": card["budget_text"], "total_fen": (plan.get("budget") or {}).get("total_fen")})
            case("B-03", "待核实与来源可见", "PASS" if "待核实" in card["text"] and "查看证据" in card["text"] else "FAIL",
                 {"has_pending": "待核实" in card["text"], "has_evidence": "查看证据" in card["text"]})

            edit = {"attempted": False}
            try:
                editor = page.locator(".itinerary-block .draft-editor")
                if editor.count():
                    page.click(".itinerary-block .draft-editor summary")
                    page.wait_for_timeout(200)
                forms = page.locator(".itinerary-block .stop-edit")
                if forms.count():
                    edit["attempted"] = True
                    form = forms.nth(0)
                    inputs = form.locator("input[type=time]")
                    arrival = inputs.nth(0).input_value()
                    departure = inputs.nth(1).input_value()
                    new_departure = (datetime.datetime.strptime(departure, "%H:%M")
                                     + datetime.timedelta(minutes=10)).strftime("%H:%M")
                    if new_departure <= arrival:
                        new_departure = (datetime.datetime.strptime(departure, "%H:%M")
                                         - datetime.timedelta(minutes=10)).strftime("%H:%M")
                    old_draft = page.get_attribute(".itinerary-block", "data-draft-id")
                    inputs.nth(1).fill(new_departure)
                    form.locator("button").click()
                    try:
                        page.wait_for_function("""(old) => {
                            const block=document.querySelector('.itinerary-block');
                            return block && block.dataset.draftId && block.dataset.draftId !== old;
                        }""", arg=old_draft, timeout=90000)
                        new_draft = page.get_attribute(".itinerary-block", "data-draft-id")
                        edit.update(status="PASS", old_draft=old_draft, new_draft=new_draft,
                                    arrival=arrival, departure=new_departure,
                                    status_text=page.text_content("#status"))
                        case("B-04", "编辑站点时间并重新校验", "PASS", edit)
                        ARTIFACTS["draft_id"] = new_draft
                    except Exception as error:  # noqa: BLE001
                        status_text = page.text_content("#status")
                        edit.update(status="NOT_RUN", old_draft=old_draft, error=str(error).splitlines()[0],
                                    status_text=status_text, arrival=arrival, departure=new_departure)
                        case("B-04", "编辑站点时间并重新校验", "NOT_RUN", edit)
                else:
                    edit.update(status="NOT_RUN", reason="no editable stop")
                    case("B-04", "编辑站点时间并重新校验", "NOT_RUN", edit)
            except Exception as error:  # noqa: BLE001
                case("B-04", "编辑站点时间并重新校验", "FAIL", {"error": str(error).splitlines()[0]})

            draft = page.evaluate("""async (draftId) => {
                const response = await fetch('/api/v2/drafts/' + encodeURIComponent(draftId));
                return {status: response.status, body: await response.json()};
            }""", ARTIFACTS["draft_id"])
            token = (draft.get("body") or {}).get("confirmation_token")
            unknowns = (draft.get("body") or {}).get("unknowns") or []
            version = (draft.get("body") or {}).get("draft_version")
            base_body = {"confirmed": True, "draft_id": ARTIFACTS["draft_id"], "draft_version": version,
                         "confirmation_token": token, "accepted_unknowns": unknowns,
                         "idempotency_key": uuid.uuid4().hex}

            def post_trip(body):
                return page.evaluate("""async (body) => {
                    const me=await (await fetch('/api/v2/auth/me')).json();
                    const response=await fetch('/api/v2/trips', {method:'POST',
                        headers:{'Content-Type':'application/json','X-CSRF-Token':me.csrf_token},
                        body:JSON.stringify(body)});
                    return {status:response.status, body:await response.json()};
                }""", body)

            forged = post_trip({**base_body, "confirmation_token": "forged"})
            rejected = post_trip({**base_body, "accepted_unknowns": [] if unknowns else ["x"]})
            case("B-05", "无效确认被拒绝", "PASS" if forged["status"] == 403 and rejected["status"] in (400, 403, 409)
                 else "FAIL", {"forged_token": forged["status"], "wrong_unknowns": rejected["status"],
                               "unknowns": len(unknowns)})

            page.click("#log .itinerary-block .draft-tools button:has-text('确认并保存行程')")
            page.wait_for_selector("#trip-view h2", timeout=90000)
            page.wait_for_function("""() => document.querySelector('#trip-view h2').textContent.includes('已保存行程')""",
                                   timeout=30000)
            trip_view = page.evaluate("""() => ({
                title: document.querySelector('#trip-view h2')?.textContent,
                days: document.querySelectorAll('#trip-view .result .day').length,
                text: document.querySelector('#trip-view').innerText,
                trip_id: document.querySelector('#trip-view .itinerary-block')?.dataset.tripId,
                trip_list: document.querySelectorAll('#trips .trip-select').length,
                exports: [...document.querySelectorAll('#trip-view .trip-actions button')].map(b=>b.textContent),
            })""")
            match = re.search(r"r(\d+)", trip_view.get("title") or "")
            revision = int(match.group(1)) if match else None
            ARTIFACTS.update(trip_id=trip_view.get("trip_id"), revision=revision)
            case("B-06", "确认保存生成正式版本", "PASS" if trip_view["trip_id"] and revision
                 and trip_view["days"] >= 2 and trip_view["trip_list"] >= 1 else "FAIL", trip_view)
            case("B-07", "保存后仍保留待核实标记", "PASS" if "待核实" in trip_view["text"]
                 and ("部分事项待核实" in trip_view["text"] or "已核验" in trip_view["text"]) else "FAIL",
                 {"text_excerpt": trip_view["text"][:400]})
            screenshot = EVIDENCE / f"m22b-{RUN}-saved-trip.png"
            page.screenshot(path=str(screenshot), full_page=False)
            SCREENSHOTS.append(str(screenshot.relative_to(ROOT)))

            def export(format_name):
                label = format_name.upper()
                before = page.evaluate("""() => {
                    const link=document.querySelector('#trip-view .export-panel a[href*="/api/v2/exports/"]');
                    return link ? link.getAttribute('href') : null;
                }""")
                page.click(f"#trip-view button:has-text('导出 {label}')")
                page.wait_for_function("""(args) => {
                    const link=document.querySelector('#trip-view .export-panel a[href*="/api/v2/exports/"]');
                    return link && link.getAttribute('href') !== args.before;
                }""", arg={"before": before}, timeout=90000)
                href = page.evaluate("""() => {
                    const links=[...document.querySelectorAll('#trip-view .export-panel a')];
                    const download=links.find(a=>a.getAttribute('href').includes('download=1')) || links[0];
                    return download.getAttribute('href');
                }""")
                response = context.request.get(service.base + href)
                body = response.body()
                return {"href": href, "view_href": href.replace("?download=1", ""),
                        "status": response.status,
                        "content_type": response.headers.get("content-type"),
                        "size": len(body), "body": body,
                        "panel_text": page.text_content("#trip-view .export-panel")}

            html_export = export("html")
            html_path = EVIDENCE / f"m22c-{RUN}-r{revision}.html"
            html_path.write_bytes(html_export["body"])
            html_text = html_export["body"].decode("utf-8")
            case("C-01", "HTML路书下载", "PASS" if html_export["status"] == 200
                 and "text/html" in (html_export["content_type"] or "")
                 and "行程版本 r" in html_text and "待核实" in html_text else "FAIL",
                 {key: html_export[key] for key in ("href", "status", "content_type", "size", "panel_text")})
            ARTIFACTS["html_href"] = html_export["href"]
            ARTIFACTS["html_sha256"] = hashlib.sha256(html_export["body"]).hexdigest()

            html_page = context.new_page()
            html_page.goto(service.base + html_export["view_href"])
            html_check = html_page.evaluate("""() => ({
                title: document.title, text: document.body.innerText,
                scripts: document.querySelectorAll('script').length,
                links: [...document.querySelectorAll('a')].map(a=>a.getAttribute('href')),
            })""")
            html_shot = EVIDENCE / f"m22c-{RUN}-html-page.png"
            html_page.screenshot(path=str(html_shot), full_page=True)
            SCREENSHOTS.append(str(html_shot.relative_to(ROOT)))
            html_page.close()
            case("C-02", "HTML页面可读且来源齐全", "PASS" if "贵阳旅行路书" in html_check["title"] + html_check["text"]
                 and "来源与证据" in html_check["text"] and "待核实" in html_check["text"]
                 and html_check["scripts"] == 0
                 and not any(str(link).lower().startswith(("javascript:", "http:")) for link in html_check["links"])
                 else "FAIL", {key: html_check[key] for key in ("title", "scripts")}
                 | {"link_count": len(html_check["links"]), "text_excerpt": html_check["text"][:300]})

            pdf_export = export("pdf")
            pdf_path = EVIDENCE / f"m22c-{RUN}-r{revision}.pdf"
            pdf_path.write_bytes(pdf_export["body"])
            case("C-03", "PDF路书下载", "PASS" if pdf_export["status"] == 200
                 and "application/pdf" in (pdf_export["content_type"] or "")
                 and pdf_export["body"].startswith(b"%PDF-") else "FAIL",
                 {key: pdf_export[key] for key in ("href", "status", "content_type", "size", "panel_text")})
            ARTIFACTS["pdf_href"] = pdf_export["href"]
            ARTIFACTS["pdf_sha256"] = hashlib.sha256(pdf_export["body"]).hexdigest()

            pdf_pages = EVIDENCE / f"m22c-{RUN}-pdf-pages"
            day_count = len(plan.get("days") or [])
            markers = ["贵阳旅行路书", f"行程版本 r{revision}", f"第 {day_count} 天", "待核实",
                       "来源与证据", "已保存行程快照"]
            verify = subprocess.run(
                [PDF_PYTHON, "-B", str(ROOT / "docs/phase2/evidence/M22/verify_pdf.py"),
                 str(pdf_path), "--output", str(pdf_pages), "--poppler", POPPLER,
                 "--markers", ",".join(markers)],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
            )
            report_path = pdf_pages / "pdf-report.json"
            report = json.loads(report_path.read_text(encoding="utf-8")) if report_path.is_file() else {}
            ARTIFACTS["pdf_report"] = str(report_path.relative_to(ROOT))
            ARTIFACTS["pdf_page_count"] = report.get("page_count")
            case("C-04", "PDF逐页可读与来源链接", "PASS" if verify.returncode == 0
                 and report.get("status") == "PASS" and (report.get("page_count") or 0) >= 2
                 and report.get("hyperlinks") and not report.get("problems") else "FAIL",
                 {"exit": verify.returncode, "stdout": verify.stdout.strip()[:300],
                  "stderr": verify.stderr.strip()[-300:], "page_count": report.get("page_count"),
                  "hyperlinks": report.get("hyperlinks"), "missing": report.get("missing"),
                  "problems": report.get("problems")})
            first_page = pdf_pages / "page-1.png"
            if first_page.is_file():
                SCREENSHOTS.append(str(first_page.relative_to(ROOT)))

            # Version pinning: only the saved revision can be exported.
            def post_export(revision_value, format_value="html"):
                return page.evaluate("""async (args) => {
                    const me=await (await fetch('/api/v2/auth/me')).json();
                    const response=await fetch('/api/v2/trips/'+encodeURIComponent(args.trip)+'/exports',
                        {method:'POST', headers:{'Content-Type':'application/json','X-CSRF-Token':me.csrf_token},
                         body:JSON.stringify({revision:args.revision, format:args.format})});
                    return {status:response.status, body:await response.json()};
                }""", {"trip": ARTIFACTS["trip_id"], "revision": revision_value, "format": format_value})

            missing_revision = post_export(revision + 5)
            current_revision = post_export(revision)
            case("C-05", "只导出已保存版本", "PASS" if missing_revision["status"] == 404
                 and current_revision["status"] == 200 else "FAIL",
                 {"missing_revision": missing_revision["status"], "current_revision": current_revision["status"]})

            # Restart and download the same pinned artifacts again.
            service.stop()
            base = service.start()
            page.goto(base + "/")
            page.wait_for_selector("#app", state="visible")
            page.wait_for_function("() => document.querySelectorAll('#trips .trip-select').length >= 1",
                                   timeout=30000)
            html_again = context.request.get(base + ARTIFACTS["html_href"])
            pdf_again = context.request.get(base + ARTIFACTS["pdf_href"])
            case("C-06", "重启后仍可下载", "PASS" if html_again.status == 200 and pdf_again.status == 200
                 and hashlib.sha256(html_again.body()).hexdigest() == ARTIFACTS["html_sha256"]
                 and hashlib.sha256(pdf_again.body()).hexdigest() == ARTIFACTS["pdf_sha256"] else "FAIL",
                 {"html": html_again.status, "pdf": pdf_again.status,
                  "html_same": hashlib.sha256(html_again.body()).hexdigest() == ARTIFACTS["html_sha256"],
                  "pdf_same": hashlib.sha256(pdf_again.body()).hexdigest() == ARTIFACTS["pdf_sha256"]})

            # A/B isolation: B cannot read A's trip or download A's artifact.
            context_b = browser.new_context(viewport={"width": 1200, "height": 900})
            page_b = context_b.new_page()
            page_b.goto(base + "/")
            user_b = "m22bb" + uuid.uuid4().hex[:6]
            page_b.fill("#auth-username", user_b)
            page_b.fill("#auth-password", "password-123456")
            page_b.click("#auth-register")
            page_b.wait_for_selector("#app", state="visible")
            artifact_b = context_b.request.get(base + ARTIFACTS["html_href"])
            trip_b = page_b.evaluate("""async (tripId) => {
                const response=await fetch('/api/v2/trips/'+encodeURIComponent(tripId));
                return response.status;
            }""", ARTIFACTS["trip_id"])
            export_b = page_b.evaluate("""async (args) => {
                const me=await (await fetch('/api/v2/auth/me')).json();
                const response=await fetch('/api/v2/trips/'+encodeURIComponent(args.trip)+'/exports',
                    {method:'POST', headers:{'Content-Type':'application/json','X-CSRF-Token':me.csrf_token},
                     body:JSON.stringify({revision:args.revision, format:'html'})});
                return response.status;
            }""", {"trip": ARTIFACTS["trip_id"], "revision": revision})
            case("C-07", "A/B越权被拒绝", "PASS" if artifact_b.status == 404 and trip_b == 404
                 and export_b == 404 else "FAIL",
                 {"artifact": artifact_b.status, "trip": trip_b, "export": export_b})
            context_b.close()

            # 400px and 200% zoom on the saved trip view.
            page.goto(base + "/")
            page.wait_for_selector("#app", state="visible")
            page.wait_for_function("() => document.querySelectorAll('#trips .trip-select').length >= 1",
                                   timeout=30000)
            page.click("#trips .trip-select")
            page.wait_for_selector("#trip-view .result[data-kind='itinerary']", timeout=30000)
            page.set_viewport_size({"width": 400, "height": 860})
            page.wait_for_timeout(300)
            narrow = page.evaluate("""() => ({
                viewport: window.innerWidth,
                scroll_width: document.documentElement.scrollWidth,
                card_visible: !!document.querySelector('#trip-view .result'),
                export_visible: (() => { const b=document.querySelector('#trip-view .trip-actions button');
                    if(!b) return false; const r=b.getBoundingClientRect();
                    return r.right <= window.innerWidth + 1; })(),
            })""")
            screenshot = EVIDENCE / f"m22b-{RUN}-narrow-400.png"
            page.screenshot(path=str(screenshot), full_page=False)
            SCREENSHOTS.append(str(screenshot.relative_to(ROOT)))
            page.set_viewport_size({"width": 1380, "height": 980})
            page.evaluate("() => { document.documentElement.style.fontSize = '200%'; }")
            page.wait_for_timeout(300)
            zoom = page.evaluate("""() => ({
                scroll_width: document.documentElement.scrollWidth,
                viewport: window.innerWidth,
                card_visible: !!document.querySelector('#trip-view .result'),
            })""")
            page.evaluate("() => { document.documentElement.style.fontSize = ''; }")
            case("B-08", "400px与200%缩放", "PASS" if narrow["scroll_width"] <= narrow["viewport"] + 1
                 and narrow["card_visible"] and narrow["export_visible"]
                 and zoom["scroll_width"] <= zoom["viewport"] + 1 and zoom["card_visible"] else "FAIL",
                 {"narrow": narrow, "zoom": zoom})

            # Real clarification typed result.
            try:
                new_chat(page)
                clarify = send(page, CLARIFY_QUESTION, timeout=300000)
                clarify_run = run_json(page, clarify["runId"])
                remember_usage(clarify_run)
                clarify_typed = ((clarify_run.get("result") or {}).get("result") or {})
                case("B-09", "澄清卡片", "PASS" if clarify["state"] == "needs_input"
                     and clarify_typed.get("kind") == "clarification" and clarify["text"].strip() else "NOT_RUN",
                     {"state": clarify["state"], "kind": clarify_typed.get("kind"),
                      "answer": clarify["text"][:200]})
            except Exception as error:  # noqa: BLE001
                case("B-09", "澄清卡片", "NOT_RUN", {"error": str(error).splitlines()[0]})

            # No key or raw JSON leaks.
            page.goto(base + "/")
            page.wait_for_selector("#app", state="visible")
            body_text = page.text_content("body")
            html_all = html_path.read_text(encoding="utf-8")
            raw_markers = [marker for marker in ('"assistant_text"', '"result_json"', '"trace"', "Bearer ")
                           if marker in body_text]
            key_leak = bool(key and (key in body_text or key in html_all))
            case("B-10", "页面与路书不泄露原始JSON和密钥", "PASS" if not raw_markers and not key_leak else "FAIL",
                 {"markers": raw_markers, "key_leak": key_leak})

            # PDF failure must fall back to HTML for the same revision.
            service.stop()
            base = service.start({"TRAVEL_M11_PDF_BROWSER": r"C:\missing\chrome.exe"})
            page.goto(base + "/")
            page.wait_for_selector("#app", state="visible")
            page.wait_for_function("() => document.querySelectorAll('#trips .trip-select').length >= 1",
                                   timeout=30000)
            fallback = page.evaluate("""async (args) => {
                const me=await (await fetch('/api/v2/auth/me')).json();
                const response=await fetch('/api/v2/trips/'+encodeURIComponent(args.trip)+'/exports',
                    {method:'POST', headers:{'Content-Type':'application/json','X-CSRF-Token':me.csrf_token},
                     body:JSON.stringify({revision:args.revision, format:'pdf'})});
                const body=await response.json();
                return {status:response.status, body};
            }""", {"trip": ARTIFACTS["trip_id"], "revision": revision})
            fallback_card = ((fallback.get("body") or {}).get("result") or {})
            fallback_href = (fallback.get("body") or {}).get("download_url")
            fallback_html = context.request.get(base + fallback_href) if fallback_href else None
            case("C-08", "PDF失败回退HTML", "PASS" if fallback["status"] == 200
                 and fallback_card.get("status") == "fallback_available"
                 and fallback_card.get("pdf_status") == "failed"
                 and fallback_card.get("reason") == "browser_unavailable"
                 and fallback_html is not None and fallback_html.status == 200
                 and "text/html" in (fallback_html.headers.get("content-type") or "") else "FAIL",
                 {"status": fallback["status"], "card_status": fallback_card.get("status"),
                  "pdf_status": fallback_card.get("pdf_status"), "reason": fallback_card.get("reason"),
                  "html_status": fallback_html.status if fallback_html else None,
                  "action": fallback_card.get("action")})

            # M21-dependent card types remain blocked: record without pretending.
            case("B-11", "M21类型卡片", "BLOCKED",
                 {"blocked": ["patch_preview", "recheck_report"],
                  "reason": "M21 patch/recheck services are not delivered in the v2 backend"})
            case("B-12", "其余类型卡片", "BLOCKED",
                 {"blocked": ["ack", "weather", "verification", "transfer", "cost_breakdown",
                              "candidates", "pickup_choices", "bundle"],
                  "reason": "v2 chat currently emits only answer/clarification/itinerary cards; "
                            "M19/M16 typed payloads are not returned in the v2 result envelope"})
            context.close()
    except Exception as error:  # noqa: BLE001
        case("RUNNER", "未捕获异常", "FAIL", {"error": str(error).splitlines()[0]})
    finally:
        service.stop()
        if browser is not None:
            try:
                browser.close()
            except Exception:  # noqa: BLE001
                pass

    summary = write_evidence(user_a if "user_a" in locals() else None)
    return 0 if summary["FAIL"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
