"""Offline Chrome coverage for the 06C/D migration and frozen V1 reference.

Run from the product checkout to be served. The fixture uses the production
HTTP routes and a temporary SQLite database, with an isolated run event writer.
"""
from __future__ import annotations

import asyncio
from contextlib import ExitStack, contextmanager
import json
import re
import os
import sqlite3
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

try:
    from playwright.sync_api import sync_playwright, expect
except ImportError:
    sync_playwright = None

CHROME = Path(os.environ.get("TRAVEL_TEST_CHROMIUM", "C:/Program Files/Google/Chrome/Application/chrome.exe"))
BASELINE_TITLE = "贵阳周末慢游"
OTHER_TITLE = "安顺两日计划"
TRIP_TITLE = "花溪周末行程"
QUESTION = "周末去贵阳，想在老城散步，怎么安排比较轻松？"
ANSWER = "### 贵阳老城半日\n\n可以从 **甲秀楼** 沿南明河慢慢走，再去附近吃一碗安顺裹卷。\n\n- 上午先看河边和老建筑。\n- 午后累了就休息，行程留一点余量。"
STREAM_QUESTION = "分片验收：继续沿南明河散步"
LONG_QUESTION = "安全长文验收"
LONG_MARKDOWN = ("### 长文验收\n\n" +
                 "| 推荐地点 | 补充说明 |\n| --- | --- |\n| 甲秀楼 | " + "很长的河边散步说明" * 24 + " |\n\n" +
                 "<script>window.__unsafeMarkdown = true;</script>\n\n" +
                 "[危险链接](javascript:alert%281%29) · [省情资料](https://www.guizhou.gov.cn/)")

PREVIEW = "建议沿着南明河慢慢走。"
TERMINAL = "### 核对后的建议\n\n走到桥边后找家店休息，再决定是否继续。"
PRIVATE_DISCLOSURE = "private-browser-fixture"


def fixture_server(directory):
    # The product interpreter and the browser driver can have different
    # installed versions. Import product modules only in the test server child.
    sys.path.insert(0, str(Path.cwd()))
    from backend import agent_storage
    from backend.agent.protocol import reply
    from backend.agent_service import ChatService
    from benchmark.product import loopback

    async def offline_startup(chat):
        # Suppress provider configuration and discovery in both checkouts.
        chat.model = object()
        return chat

    def offline_launch(chat, owner, run_id, question, prior, conversation, token=None):
        async def run():
            if question.startswith("分片验收"):
                for kind, payload in (
                    ("capability.discovered", {"capability_id": "map.route", "arguments": PRIVATE_DISCLOSURE}),
                    ("tool.schema.exposed", {"capability_id": "map.route", "schema": PRIVATE_DISCLOSURE}),
                    ("skill.read.started", {"skill_id": PRIVATE_DISCLOSURE}),
                    ("tool.started", {"call_id": "local-route", "name": "route"}),
                    ("stage.changed", {"private_fixture_data": True}),
                    ("answer.started", {"answer_id": "first", "step": 1, "attempt": 1, "mode": "stream"}),
                    ("answer.delta", {"answer_id": "first", "delta": PREVIEW}),
                ):
                    await asyncio.to_thread(agent_storage.event, chat.repo, owner, run_id, kind, payload)
                _, events = await asyncio.to_thread(agent_storage.run_snapshot, chat.repo, owner, run_id)
                staged = directory / "events.tmp"
                public_events = [visible for event in events if (visible := agent_storage.public_run_event(event))]
                staged.write_text(json.dumps(public_events, ensure_ascii=False), encoding="utf-8")
                staged.replace(directory / "events.json")
                for _ in range(1000):
                    if (directory / "release").exists():
                        break
                    await asyncio.sleep(.02)
                await asyncio.to_thread(agent_storage.event, chat.repo, owner, run_id, "tool.finished",
                                        {"id": "local-route", "name": "route", "status": "PASS", "elapsed_ms": 41})
                for kind, payload in (
                    ("skill.read.finished", {"skill_id": PRIVATE_DISCLOSURE, "status": "ok"}),
                    ("observation.page.read", {"cursor": PRIVATE_DISCLOSURE}),
                ):
                    await asyncio.to_thread(agent_storage.event, chat.repo, owner, run_id, kind, payload)
                for _ in range(1000):
                    if (directory / "finish").exists():
                        break
                    await asyncio.sleep(.02)
                result = reply(run_id, "completed", TERMINAL, "answer", {})
                result["tool_activity"] = [{"call_id": "local-route", "name": "route", "status": "PASS",
                                            "elapsed_ms": 41}]
            else:
                answer = LONG_MARKDOWN if question == LONG_QUESTION else ANSWER
                result = reply(run_id, "completed", answer, "answer", {})
            await asyncio.to_thread(agent_storage.finish, chat.repo, owner, run_id, "completed", result)

        task = asyncio.create_task(run())
        chat.tasks[run_id] = task
        task.add_done_callback(lambda _task: chat.tasks.pop(run_id, None))

    with patch.object(ChatService, "__aenter__", offline_startup), \
            patch.object(ChatService, "launch", offline_launch), loopback(directory) as base:
        (directory / "base.txt").write_text(base, encoding="utf-8")
        while not (directory / "stop").exists():
            time.sleep(.02)


class OfflineRuns:
    @contextmanager
    def server(self, script=__file__):
        with TemporaryDirectory() as instance:
            self.directory = Path(instance)
            log = self.directory / "server.log"
            python = os.environ.get("TRAVEL_REACT_SERVER_PYTHON",
                                    str(Path.cwd() / ".venv-flight/Scripts/python.exe"))
            with log.open("wb") as output:
                child = subprocess.Popen([python, "-X", "utf8", "-B", str(Path(script).resolve()),
                                          "--fixture-server", instance],
                                         stdout=output, stderr=subprocess.STDOUT)
                try:
                    ready = self.directory / "base.txt"
                    for _ in range(400):
                        if ready.is_file():
                            base = ready.read_text(encoding="utf-8")
                            if base:
                                break
                        if child.poll() is not None:
                            raise AssertionError(log.read_text(encoding="utf-8", errors="replace"))
                        time.sleep(.025)
                    else:
                        raise AssertionError("isolated fixture service did not start")
                    self.base = base
                    yield base
                finally:
                    (self.directory / "release").touch()
                    (self.directory / "finish").touch()
                    (self.directory / "stop").touch()
                    try:
                        child.wait(timeout=12)
                    except subprocess.TimeoutExpired:
                        child.kill()
                        child.wait(timeout=5)

    def seed_trip(self, username):
        """Seed only this fixture's SQLite, without exercising formal writes."""
        from contextlib import closing
        trip = uuid4().hex
        data = {
            "fields": {"destination": TRIP_TITLE, "start_date": "2026-12-05", "end_date": "2026-12-06"},
            "timeline": None,
        }
        with closing(sqlite3.connect(self.directory / "travel.sqlite3")) as db, db:
            owner = db.execute("SELECT owner_id FROM accounts WHERE username=?", (username,)).fetchone()[0]
            db.execute("INSERT INTO trips(trip_id,owner_id) VALUES (?,?)", (trip, owner))
            db.execute("INSERT INTO trip_versions VALUES (?,?,?,?)", (trip, 1, "1.0",
                        json.dumps(data, ensure_ascii=False)))
        return trip


class BrowserSession:
    def __init__(self, browser, base, viewport):
        self.base = base
        self.context = browser.new_context(viewport=viewport, locale="zh-CN", timezone_id="Asia/Shanghai")
        self.context.route("**/*", lambda route: route.continue_() if
                           route.request.url.startswith(base + "/") else route.abort())
        self.page = self.context.new_page()
        self.page.set_default_timeout(6500)
        self.username = "offline-" + uuid4().hex[:12]
        response = self.context.request.post(base + "/api/v2/auth/register",
                                             headers={"Origin": base},
                                             data={"username": self.username, "password": "local-fixture-password-123"})
        assert response.ok, (response.status, response.text())
        self.csrf = ""
        self.csrf = self.api("GET", "/auth/me")["csrf_token"]

    def api(self, method, path, data=None):
        response = self.context.request.fetch(self.base + "/api/v2" + path, method=method, data=data,
                                              headers={"Origin": self.base, "X-CSRF-Token": self.csrf})
        assert response.ok, (response.status, response.text())
        return response.json()

    def conversation(self, title):
        return self.api("POST", "/conversations", {"title": title})["id"]

    def seed(self, conversation, text=QUESTION):
        response = self.api("POST", f"/conversations/{conversation}/messages",
                            {"text": text, "client_request_id": uuid4().hex})
        for _ in range(150):
            run = self.api("GET", f"/runs/{response['run_id']}")
            if run["state"] != "running":
                assert run["state"] == "completed", run
                return
            self.page.wait_for_timeout(20)
        raise AssertionError("isolated fixture failed to finish")

    def screenshot(self, name):
        if directory := os.environ.get("TRAVEL_REACT_SCREENSHOTS"):
            target = Path(directory)
            target.mkdir(parents=True, exist_ok=True)
            self.page.screenshot(path=str(target / name), animations="disabled")


@unittest.skipUnless(sync_playwright and CHROME.is_file(), "installed Playwright and Chrome required")
class FrozenV1Browser(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("TRAVEL_REACT_CAPTURE_BASELINE") == "1", "frozen V1 capture only")
    def test_reference_desktop_and_phone(self):
        fixture = OfflineRuns()
        with fixture.server() as base, sync_playwright() as driver:
            browser = driver.chromium.launch(executable_path=str(CHROME), headless=True)
            try:
                for width, height, name in ((1440, 900, "desktop"), (390, 844, "phone")):
                    with self.subTest(width=width):
                        session = BrowserSession(browser, base, {"width": width, "height": height})
                        session.conversation(OTHER_TITLE)
                        fixture.seed_trip(session.username)
                        cid = session.conversation(BASELINE_TITLE)
                        session.seed(cid)
                        page = session.page
                        page.goto(base + "/chat")
                        page.wait_for_load_state("networkidle")
                        expect(page.locator("#conversation-title")).to_have_text(BASELINE_TITLE)
                        expect(page.locator("#log")).to_contain_text("贵阳老城半日")
                        session.screenshot(f"v1-{name}.png")
                        if width == 390:
                            page.get_by_role("button", name="会话菜单").click()
                            expect(page.get_by_role("complementary", name="会话侧栏")).to_be_visible()
                            session.screenshot("v1-phone-drawer.png")
                        session.context.close()
            finally:
                browser.close()


@unittest.skipUnless(sync_playwright and CHROME.is_file(), "installed Playwright and Chrome required")
@unittest.skipIf(os.environ.get("TRAVEL_REACT_CAPTURE_BASELINE") == "1", "React coverage uses the V2 checkout")
class ReactBrowser(unittest.TestCase):
    def setUp(self):
        self.fixture = OfflineRuns()
        lifetime = ExitStack()
        self.addCleanup(lifetime.close)
        self.base = lifetime.enter_context(self.fixture.server())
        driver = lifetime.enter_context(sync_playwright())
        self.browser = driver.chromium.launch(executable_path=str(CHROME), headless=True)
        self.addCleanup(self.browser.close)

    def session(self, width=1440, height=900):
        session = BrowserSession(self.browser, self.base, {"width": width, "height": height})
        self.addCleanup(session.context.close)
        return session

    def open(self, session, conversation):
        session.page.goto(self.base + f"/chat/react/c/{conversation}")
        session.page.wait_for_load_state("networkidle")
        expect(session.page.get_by_role("log", name="聊天记录")).to_be_visible()

    def test_sidebar_search_pagination_rename_create_and_delete(self):
        session = self.session()
        old = session.conversation(OTHER_TITLE)
        trip_id = self.fixture.seed_trip(session.username)
        for i in range(26):
            session.conversation(f"贵州独立草稿 {i:02}")
        cid = session.conversation(BASELINE_TITLE)
        session.seed(cid)
        self.open(session, cid)
        page = session.page
        side = page.get_by_role("navigation", name="历史对话")
        expect(side.get_by_role("button", name=BASELINE_TITLE, exact=True)).to_have_attribute("aria-current", "true")
        search = page.get_by_role("searchbox", name="搜索对话")
        search.fill("安顺")
        expect(page.get_by_text("已加载的对话中没有匹配标题")).to_be_visible()
        page.get_by_role("button", name="加载更多对话").click()
        expect(side.get_by_role("button", name=OTHER_TITLE, exact=True)).to_be_visible()
        expect(side.get_by_role("button", name=BASELINE_TITLE, exact=True)).to_have_count(0)
        side.get_by_role("button", name=OTHER_TITLE, exact=True).click()
        expect(page).to_have_url(re.compile(r"/c/" + re.escape(old) + r"$"))
        side.get_by_role("button", name=f"更多操作：{OTHER_TITLE}").click()
        side.get_by_role("button", name="重命名", exact=True).click()
        side.get_by_role("textbox", name="对话名称").fill("安顺周末计划")
        side.get_by_role("button", name="保存", exact=True).click()
        expect(side.get_by_role("button", name="安顺周末计划", exact=True)).to_have_attribute("aria-current", "true")
        self.assertEqual(session.api("GET", f"/conversations/{old}")["title"], "安顺周末计划")
        side.get_by_role("button", name="更多操作：安顺周末计划").click()
        page.once("dialog", lambda dialog: dialog.accept())
        side.get_by_role("button", name="删除", exact=True).click()
        expect(side.get_by_role("button", name="安顺周末计划", exact=True)).to_have_count(0)
        self.assertEqual(session.api("GET", "/trips")["items"][0]["trip_id"], trip_id)
        search.fill("")
        with page.expect_response(lambda response: response.request.method == "POST"
                                  and response.url.endswith("/api/v2/conversations")) as created:
            page.get_by_role("button", name="新建对话", exact=True).click()
        data = created.value.json()
        expect(page).to_have_url(re.compile(r"/c/" + re.escape(data["id"]) + r"$"))

    def test_real_pause_disconnect_cursor_and_same_bubble_completion(self):
        session = self.session()
        cid = session.conversation(BASELINE_TITLE)
        session.seed(cid)
        self.open(session, cid)
        page = session.page
        requests = []
        resumes = []
        page.on("request", lambda req: requests.append((req.method, urlsplit(req.url).path)))

        def disconnect_first(route):
            query = parse_qs(urlsplit(route.request.url).query)
            if resumes or query.get("after_seq", ["0"])[0] != "0":
                resumes.append(query)
                route.continue_()
                return
            rows = self.fixture.directory / "events.json"
            for _ in range(200):
                if rows.exists():
                    break
                time.sleep(.01)
            events = json.loads(rows.read_text(encoding="utf-8"))
            replayed = next(row for row in events if row["type"] == "capability.discovered")
            self.assertEqual(set(replayed["payload"]), {"label"})
            events.insert(events.index(replayed) + 1, replayed)
            wire = "".join(f"id: {row['seq']}\nevent: {row['type']}\ndata: {json.dumps(row, ensure_ascii=False)}\n\n"
                           for row in events)
            resumes.append(query)
            route.fulfill(status=200, headers={"Content-Type": "text/event-stream"}, body=wire)

        page.route(re.compile(r"/api/v2/runs/[^/]+/events"), disconnect_first)
        editor = page.get_by_role("textbox", name="输入旅行问题")
        editor.fill(STREAM_QUESTION)
        editor.dispatch_event("compositionstart")
        editor.press("Enter")
        self.assertEqual([row for row in requests if row == ("POST", f"/api/v2/conversations/{cid}/messages")], [])
        editor.dispatch_event("compositionend")
        with page.expect_response(lambda response: response.request.method == "POST" and
                                  response.url.endswith(f"/conversations/{cid}/messages")) as submitted:
            page.get_by_role("button", name="发送", exact=True).click()
        response = submitted.value.json()
        run = response["run_id"]
        bubble = page.locator(f'[data-run-id="{run}"]')
        expect(bubble.locator(".react-chat__candidate")).to_have_text(PREVIEW)
        bubble.evaluate("(node) => { window.__previewArticle = node; }")
        expect(bubble.locator('[data-tool-call-id="local-route"]')).to_have_count(1)
        rows = json.loads((self.fixture.directory / "events.json").read_text(encoding="utf-8"))
        activity = bubble.get_by_role("list", name="本次运行活动")
        labels = ["已发现路线查询能力", "已加载路线查询能力", "正在读取旅行规程"]
        for label in labels:
            expect(activity.get_by_text(label, exact=True)).to_have_count(1)
        self.assertNotIn(PRIVATE_DISCLOSURE, json.dumps(rows))
        self.assertNotIn(PRIVATE_DISCLOSURE, bubble.inner_html())
        sequence = next(row["seq"] for row in rows if row["type"] == "answer.delta")
        if len(resumes) == 1:
            page.wait_for_event("request", predicate=lambda req: f"/events?after_seq={sequence}" in req.url)
        stream_request = ("GET", f"/api/v2/runs/{run}/events")
        offsets = [i for i, request in enumerate(requests) if request == stream_request]
        self.assertEqual(len(offsets), 2, requests)
        self.assertIn(("GET", f"/api/v2/runs/{run}"), requests[offsets[0] + 1:offsets[1]])
        self.assertEqual([row for row in requests if row == ("POST", f"/api/v2/conversations/{cid}/messages")],
                         [("POST", f"/api/v2/conversations/{cid}/messages")])
        self.assertEqual(self.fixture.directory.joinpath("release").exists(), False)
        (self.fixture.directory / "release").touch()
        for label in [*labels, "已读取旅行规程", "已展开更多查询资料"]:
            expect(activity.get_by_text(label, exact=True)).to_be_visible()
            expect(activity.get_by_text(label, exact=True)).to_have_count(1)
        page.set_viewport_size({"width": 390, "height": 844})
        expect(activity.get_by_text("已展开更多查询资料", exact=True)).to_be_visible()
        self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
        expect(bubble.locator(".react-chat__candidate")).to_have_text(PREVIEW)
        expect(page.get_by_role("button", name="停止", exact=True)).to_be_visible()
        self.assertNotIn(PRIVATE_DISCLOSURE, bubble.inner_html())
        (self.fixture.directory / "finish").touch()
        expect(bubble.get_by_role("heading", name="核对后的建议")).to_be_visible()
        expect(bubble.locator(".react-chat__candidate")).to_have_count(0)
        bubble.get_by_text("工具进度（7）", exact=True).click()
        expect(activity.get_by_text("答复已整理", exact=True)).to_be_visible()
        for label in labels:
            expect(activity.get_by_text(label, exact=True)).to_have_count(1)
        self.assertTrue(bubble.evaluate("(node) => node === window.__previewArticle"))
        stored = session.api("GET", f"/runs/{run}")
        self.assertEqual(stored["result"]["assistant_text"], TERMINAL)
        page.reload()
        expect(page.get_by_role("heading", name="核对后的建议")).to_have_count(1)
        expect(page.locator(".react-chat__candidate")).to_have_count(0)

    def test_fast_terminal_snapshot_shows_activity_without_opening_sse(self):
        session = self.session()
        cid = session.conversation(BASELINE_TITLE)
        self.open(session, cid)
        page = session.page
        stream_requests = []
        page.on("request", lambda req: stream_requests.append(req.url)
                if urlsplit(req.url).path.endswith("/events") else None)

        def wait_for_terminal_snapshot(route):
            (self.fixture.directory / "release").touch()
            (self.fixture.directory / "finish").touch()
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                response = route.fetch()
                self.assertTrue(response.ok)
                if response.json()["state"] == "completed":
                    route.fulfill(response=response)
                    return
                time.sleep(.03)
            route.abort()

        page.route(re.compile(r"/api/v2/runs/[^/]+$"), wait_for_terminal_snapshot)
        page.get_by_role("textbox", name="输入旅行问题").fill(STREAM_QUESTION)
        page.get_by_role("button", name="发送", exact=True).click()
        bubble = page.get_by_role("article", name="黔游回复")
        expect(bubble.get_by_role("heading", name="核对后的建议")).to_be_visible()
        bubble.get_by_text("工具进度（7）", exact=True).click()
        activity = bubble.get_by_role("list", name="本次运行活动")
        for label in ("已发现路线查询能力", "已展开更多查询资料", "答复已整理"):
            expect(activity.get_by_text(label, exact=True)).to_be_visible()
        self.assertNotIn(PRIVATE_DISCLOSURE, bubble.inner_html())
        self.assertEqual(stream_requests, [])

    def test_history_paging_keeps_the_visible_message_anchor(self):
        session = self.session()
        cid = session.conversation(BASELINE_TITLE)
        for i in range(22):
            session.seed(cid, f"旧问题 {i:02}：花溪公园可以慢慢逛吗？")
        self.open(session, cid)
        page = session.page
        log = page.get_by_role("log", name="聊天记录")
        expect(log.get_by_text("旧问题 00", exact=False)).to_have_count(0)
        log.evaluate("(node) => { node.scrollTop = 0; }")
        latest_start = log.locator("article").first
        key = latest_start.get_attribute("data-message-id")
        anchor = log.locator(f'[data-message-id="{key}"]')
        relative_offset = "(node) => node.getBoundingClientRect().top - node.closest('[role=log]').getBoundingClientRect().top"
        before = anchor.evaluate(relative_offset)
        page.get_by_role("button", name="加载更早消息").click()
        expect(log.get_by_text("旧问题 00", exact=False)).to_be_attached()
        self.assertLess(abs(before - anchor.evaluate(relative_offset)), 3)
        page.get_by_role("button", name="回到底部").click()
        expect(log.get_by_text("旧问题 21", exact=False)).to_be_visible()

    def test_lost_submit_response_reconciles_by_id_and_handoff_keeps_the_same_conversation(self):
        session = self.session()
        older = session.conversation(BASELINE_TITLE)
        session.conversation(OTHER_TITLE)
        self.open(session, older)
        page = session.page
        calls = []
        editor = page.get_by_role("textbox", name="输入旅行问题")
        next_draft = "这是等待回执时编辑的下一条草稿。"

        def lose_response(route):
            if route.request.method != "POST":
                route.continue_()
                return
            response = route.fetch()
            self.assertEqual(response.status, 202)
            calls.append((route.request.post_data_json["client_request_id"], response.json()["run_id"]))
            editor.fill(next_draft)
            route.abort()

        pattern = re.compile(r"/api/v2/conversations/[^/]+/messages(?:\?|$)")
        page.route(pattern, lose_response)
        editor.fill(QUESTION)
        with page.expect_request(lambda req: "client_request_id=" in req.url and req.method == "GET") as received:
            page.get_by_role("button", name="发送", exact=True).click()
        expect(page.get_by_role("heading", name="贵阳老城半日")).to_be_visible()
        expect(editor).to_have_value(next_draft)
        self.assertEqual(len(calls), 1)
        self.assertEqual(parse_qs(urlsplit(received.value.url).query)["client_request_id"], [calls[0][0]])
        self.assertEqual(session.api("GET", f"/conversations/{older}/runs")["items"][0]["run_id"], calls[0][1])
        self.assertEqual(len(session.api("GET", f"/conversations/{older}/runs")["items"]), 1)
        page.unroute(pattern, lose_response)
        page.get_by_text("旅行工具", exact=True).click()
        page.get_by_role("link", name="火车票", exact=True).click()
        expect(page).to_have_url(re.compile(r"/chat/react/c/" + re.escape(older) + r"/workbench/rail$"))
        expect(page.get_by_role("heading", name="火车票查询")).to_be_visible()
        page.get_by_role("button", name="返回聊天", exact=True).click()
        expect(page).to_have_url(re.compile(re.escape(older) + "$"))
        expect(editor).to_have_value(next_draft)

    def test_saved_trip_is_explicitly_bound_and_scoped_to_the_conversation(self):
        session = self.session()
        first = session.conversation(BASELINE_TITLE)
        second = session.conversation(OTHER_TITLE)
        trip = self.fixture.seed_trip(session.username)
        self.open(session, first)
        page = session.page
        trip_selector = page.get_by_role("button", name=re.compile(TRIP_TITLE))
        if not trip_selector.count():
            page.get_by_text("我的行程", exact=True).click()
        trip_selector.click()
        expect(trip_selector).to_have_attribute("aria-current", "true")
        def submit_and_body(text):
            page.get_by_role("textbox", name="输入旅行问题").fill(text)
            with page.expect_response(lambda res: res.request.method == "POST" and
                                      urlsplit(res.url).path.endswith("/messages")) as sent:
                page.get_by_role("button", name="发送", exact=True).click()
            run_id = sent.value.json()["run_id"]
            bubble = page.locator(f'[data-run-id="{run_id}"]')
            expect(bubble.get_by_role("heading", name="贵阳老城半日")).to_be_visible()
            return sent.value.request.post_data_json
        self.assertNotIn("trip_ref", submit_and_body("打开行程以后，还是单独问一个问题。"))
        page.get_by_role("button", name="继续讨论此行程").click()
        body = submit_and_body("结合刚才点选的行程回答。")
        self.assertEqual(body["trip_ref"], {"trip_id": trip, "revision": 1})
        page.get_by_role("navigation", name="历史对话").get_by_role("button", name=OTHER_TITLE, exact=True).click()
        expect(page).to_have_url(re.compile(second + "$"))
        self.assertNotIn("trip_ref", submit_and_body("这是另一趟旅行。"))
        handoff = f"/chat?conversation={second}&trip={trip}"
        page.goto(self.base + handoff + "&revision=2")
        expect(page.locator("#status")).to_contain_text("行程版本已变化")
        expect(page.locator("#trip-view")).to_be_hidden()
        page.goto(self.base + handoff + "&revision=1")
        expect(page.locator("#trip-view").get_by_role("button", name="继续讨论此行程")).to_be_visible()
        page.locator("#input").fill("仅从旧工作台查看行程，再问一个问题。")
        with page.expect_request(lambda req: req.method == "POST" and "/messages" in req.url) as legacy:
            page.locator("#send").click()
        self.assertNotIn("trip_ref", legacy.value.post_data_json)

    def test_account_change_in_another_tab_retires_old_history_and_draft(self):
        session = self.session()
        cid = session.conversation(BASELINE_TITLE)
        session.seed(cid)
        self.open(session, cid)
        page = session.page
        page.get_by_role("textbox", name="输入旅行问题").fill("旧账号的私有草稿")
        other = session.context.new_page()
        other.goto(self.base + f"/chat/react/c/{cid}")
        other.get_by_role("button", name="退出登录").click()
        expect(page.get_by_role("button", name="登录", exact=True)).to_be_visible()
        expect(page.get_by_text(BASELINE_TITLE, exact=True)).to_have_count(0)
        other.get_by_role("button", name="注册账号").click()
        other.get_by_role("textbox", name="账号").fill("other-" + uuid4().hex[:12])
        other.get_by_label("密码").fill("BrowserFixture123!")
        other.get_by_role("button", name="注册并登录").click()
        expect(page.get_by_role("textbox", name="输入旅行问题")).to_have_value("")
        expect(page.get_by_text(BASELINE_TITLE, exact=True)).to_have_count(0)
        expect(page.get_by_role("heading", name="贵阳老城半日")).to_have_count(0)

    def test_responsive_drawer_focus_theme_and_markdown(self):
        for width, height, name in ((1440, 900, "desktop"), (768, 900, "tablet"), (390, 844, "phone")):
            with self.subTest(width=width):
                session = self.session(width, height)
                session.conversation(OTHER_TITLE)
                self.fixture.seed_trip(session.username)
                cid = session.conversation(BASELINE_TITLE)
                session.seed(cid)
                self.open(session, cid)
                page = session.page
                expect(page.get_by_role("heading", name="贵阳老城半日")).to_be_visible()
                session.screenshot(f"v2-{name}.png")
                if width <= 768:
                    trigger = page.get_by_role("button", name="打开侧栏")
                    trigger.click()
                    panel = page.get_by_role("dialog", name="会话与行程")
                    expect(panel).to_be_visible()
                    session.screenshot(f"v2-{name}-drawer.png")
                    page.keyboard.press("Escape")
                    expect(panel).not_to_be_visible()
                    expect(trigger).to_be_focused()
                else:
                    theme = page.get_by_role("combobox", name="外观")
                    theme.select_option(label="深色")
                    page.reload()
                    expect(theme.locator("option:checked")).to_have_text("深色")
                if width == 390:
                    session.seed(cid, LONG_QUESTION)
                    self.open(session, cid)
                    expect(page.get_by_role("heading", name="长文验收")).to_be_visible()
                    expect(page.get_by_role("table")).to_have_count(1)
                    self.assertFalse(page.evaluate("window.__unsafeMarkdown === true"))
                    self.assertEqual(page.locator('a[href^="javascript:"]').count(), 0)
                    self.assertEqual(page.get_by_role("link", name="省情资料").get_attribute("href"),
                                     "https://www.guizhou.gov.cn/")
                    self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
                    session.screenshot("v2-phone-long-markdown.png")
                session.context.close()


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--fixture-server":
        fixture_server(Path(sys.argv[2]))
    else:
        unittest.main()
