"""Verify the formal chat page with the same injected providers as test_chat_p2."""
import argparse
import asyncio
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))


def serve(port, data_dir):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, patch

    import uvicorn
    from backend.agent.planning import TripPlanner
    from backend.agent_service import ChatService
    from backend.app import create_service
    from test_chat_p2 import SecondBatch

    app = create_service(data_dir, port)
    fixture = SecondBatch("test_taxi_choice")
    fixture.observed = []
    original_draft = TripPlanner.draft

    async def startup(chat):
        chat.limits = {name: asyncio.Semaphore(1) for name in ("osm", "amap-taxi", "rollinggo")}
        chat.registry = SimpleNamespace(discover=AsyncMock(side_effect=fixture.discover),
                                        call=AsyncMock(side_effect=fixture.provider))
        chat.model = SimpleNamespace(turn=AsyncMock(side_effect=model))
        return chat

    def model(messages, **kwargs):
        if "挑选候选景点" in messages[0]["content"]:
            fixture._testMethodName = "test_form_and_override"
            fixture.next_call = None
        else:
            fixture._testMethodName = "test_taxi_choice"
            fixture.next_call = ("taxi_points", {"origin": "贵阳北站", "destination": "青岩古镇北门"})
        return fixture.answer(messages, **kwargs)

    async def capture(planner, token, owner, text, prior, form, trace, effort):
        fixture.observed.append({"planner_form": form})
        return await original_draft(planner, token, owner, text, prior, form, trace, effort)

    with patch.object(ChatService, "__aenter__", startup), patch.object(TripPlanner, "draft", capture), \
            patch("backend.agent.quotes.setting", return_value=None), \
            patch("backend.agent.planning_logistics.setting", return_value=None):
        uvicorn.run(app, host="127.0.0.1", port=port, access_log=False, log_level="warning")


def browser(executable, evidence):
    from playwright.sync_api import expect, sync_playwright

    app_python = ROOT / ".venv-flight" / "Scripts" / "python.exe"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    with tempfile.TemporaryDirectory(prefix="chat-p2-page-") as data:
        server = subprocess.Popen([str(app_python), "-X", "utf8", __file__, "--server", str(port), data],
                                  cwd=ROOT)
        try:
            with sync_playwright() as pw:
                chrome = pw.chromium.launch(executable_path=executable, headless=True)
                page = chrome.new_page(viewport={"width": 1280, "height": 1000})
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                for _ in range(100):
                    try:
                        page.goto(base + "/chat", timeout=1000)
                        break
                    except Exception:
                        if server.poll() is not None:
                            raise RuntimeError(f"Fixture server exited {server.returncode}") from None
                        time.sleep(.1)
                else:
                    raise RuntimeError("Fixture server did not start")
                page.locator("#auth-username").fill("pagefixture")
                page.locator("#auth-password").fill("FixtureTourist12345")
                page.locator("#auth-register").click()
                expect(page.locator("#new-chat")).to_be_visible(timeout=15000)
                not_yet = page.locator("#trip-conditions-fields")
                page.locator("#new-chat").click()
                page.locator("#trip-conditions summary").click()
                expect(not_yet).to_be_enabled()
                day = page.evaluate("new Date(Date.now() + 86400000).toLocaleDateString('sv-SE', {timeZone: 'Asia/Shanghai'})")
                for name, value in {"destination": "贵阳", "start_date": day, "days": "2",
                                    "adults": "2", "budget_yuan": "2400"}.items():
                    page.locator(f"#trip-conditions [name={name}]").fill(value)
                page.locator("[name=budget_scope]").select_option("group")

                def send(message):
                    page.locator("#input").fill(message)
                    with page.expect_request(lambda request: request.method == "POST" and request.url.endswith("/messages")) as sent:
                        page.locator("#send").click()
                    return sent.value.post_data_json

                first = send("按我刚填的条件安排行程。")
                assert first["form_patch"]["changes"]["budget_yuan"] == 2400, first
                form_card = page.locator(".itinerary-block").last
                expect(form_card).to_be_visible(timeout=20000)
                expect(form_card.get_by_text("2 位成人", exact=True)).to_be_visible()
                expect(form_card.get_by_text("计划站", exact=False)).to_have_count(2)
                expect(form_card.get_by_text("2,400.00", exact=False)).to_be_visible()
                expect(not_yet).to_be_enabled()
                edit = send("改成三天，预算和人数都不变。")
                assert "form_patch" not in edit, edit
                expect(page.locator(".itinerary-block")).to_have_count(2, timeout=20000)
                expect(form_card.get_by_text("计划站", exact=False)).to_have_count(3)
                expect(form_card.get_by_text("2 位成人", exact=True)).to_be_visible()
                expect(form_card.get_by_text("2,400.00", exact=False)).to_be_visible()
                plan_text = form_card.inner_text()

                page.locator("#new-chat").click()
                expect(not_yet).to_be_enabled()
                send("我从贵阳北站打车去青岩古镇北门，先让我选上下车点。")
                options = page.locator(".candidate-card li")
                expect(options).to_have_count(2, timeout=15000)
                second = options.nth(1).get_attribute("data-candidate-id")
                expect(options.nth(1)).to_contain_text("西广场")
                page.reload()
                expect(options).to_have_count(2, timeout=15000)
                assert options.nth(1).get_attribute("data-candidate-id") == second
                expect(page.locator(".candidate-prompt")).to_have_text("请回复候选序号。")
                send("2")
                quote = page.locator(".msg.assistant").last
                expect(quote.get_by_text("整车预估", exact=False).first).to_be_visible(timeout=15000)
                expect(quote.get_by_text("贵阳北站西广场", exact=False)).to_be_visible()
                expect(page.locator(".candidate-prompt")).to_have_text("这组候选已结束。")
                assert not errors, errors
                evidence.write_text(json.dumps({"mode": "injected model and suppliers", "browser": chrome.version,
                                               "form_message": first, "edit_message": edit, "plan_card": plan_text,
                                               "second_candidate_id": second, "quote_on_page": quote.inner_text(),
                                               "page_errors": errors}, ensure_ascii=False, indent=2), encoding="utf-8")
                chrome.close()
        finally:
            server.terminate()
            server.wait(timeout=15)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--server"]:
        serve(int(sys.argv[2]), Path(sys.argv[3]))
    else:
        parser = argparse.ArgumentParser()
        parser.add_argument("--chrome", required=True)
        parser.add_argument("--evidence", type=Path, required=True)
        args = parser.parse_args()
        browser(args.chrome, args.evidence)

