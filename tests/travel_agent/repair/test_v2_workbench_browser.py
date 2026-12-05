"""V2-06E–G: production API, isolated SQLite, Chrome, and recorded tool responses."""

import asyncio
from pathlib import Path
import re
import sys
import time
import unittest
from urllib.parse import urlsplit
from unittest.mock import patch

from test_v2_react_browser import BrowserSession, CHROME, OfflineRuns, sync_playwright
from test_v2_react_itinerary import exercise_itinerary, timed_itinerary_turn

if sync_playwright:
    from playwright.sync_api import expect

ROOT = Path(__file__).resolve().parents[3]
DAY = "2026-12-05"
QUERY_FIELDS = {
    "rail": {"date": DAY, "origin_city": "上海", "origin": "shanghai-hongqiao",
             "destination_city": "贵阳", "destination": "guiyang-north", "adults": 2, "children": 0},
    "flight": {"origin": "上海", "destination": "贵阳", "depart_date": DAY, "adults": 2},
    "hotel": {"place_id": "guiyang", "check_in": DAY, "check_out": "2026-12-07",
              "adults": 2, "children": 1, "child_ages": 7, "rooms": 1},
}
RESULT = {"rail": "G1321", "flight": "CA1234", "hotel": "喷水池酒店"}
TASK = {"rail": "rail_search", "flight": "flight_search", "hotel": "hotel_search"}
TITLES = {"rail": "火车票", "flight": "航班", "hotel": "酒店", "map": "地图与路线", "itinerary": "行程规划"}


def fixture_server(directory):
    sys.path[:0] = [str(ROOT), str(ROOT / "tests/travel_agent/m20")]
    from backend.agent_service import ChatService
    from backend.app import create_service
    from benchmark import product
    from scripts.travel_agent.run_repair_ui_fixture import CLOCK, Fixtures
    from test_chat_p2 import SecondBatch

    class WorkbenchFixtures(Fixtures):
        observed = []
        _testMethodName = ""

        async def startup(self, chat):
            await super().startup(chat)
            chat.limits.update({service: asyncio.Semaphore(1) for service in ("12306", "flights")})
            return chat

        async def turn(self, messages, **options):
            return timed_itinerary_turn(self, messages, options) or await super().turn(messages, **options)

        async def discover(self, service):
            names = {"12306": ("get-tickets", "get-station-code-by-names"),
                     "flights": ("resolve_airports", "search_flights")}.get(service)
            if not names:
                return await super().discover(service)
            return [{"alias": name, "original_name": name, "service_id": service, "description": name,
                     "input_schema": {"type": "object"}} for name in names]

        async def call(self, name, args):
            if name in {"get-tickets", "get-station-code-by-names"}:
                result = SecondBatch.provider(self, name, args)
                if name == "get-tickets":
                    for row in result:
                        row.update(start_date=args["date"], arrive_date=args["date"])
                return result
            if name == "resolve_airports":
                airport = {"上海": ("SHA", "上海", "metro"), "贵阳": ("KWE", "贵阳", "airport"),
                           "Shanghai": ("SHA", "上海", "metro"), "Guiyang": ("KWE", "贵阳", "airport"),
                           "SHA": ("SHA", "上海", "metro"), "KWE": ("KWE", "贵阳", "airport")}
                code, city, kind = airport[args["query"]]
                return {"airports": [{"iata": code, "name": args["query"], "city": city, "kind": kind, "country": "CN"}]}
            if name == "search_flights":
                day = args["depart_date"]
                return {"source": "variflight", "depart_date": day, "price_scope": "per_traveler_base_fare",
                        "requested_adults": args["adults"], "origin": "SHA", "destination": "KWE", "currency": "CNY",
                        "flights": [{"price": 420, "currency": "CNY", "flight_numbers": ["CA1234"], "legs": [{
                            "flight_number": "CA1234", "origin": "SHA", "destination": "KWE",
                            "depart_local": day + "T09:00:00+08:00", "arrive_local": day + "T12:00:00+08:00"}]}]}
            return await super().call(name, args)

    fixtures = WorkbenchFixtures()
    with patch.object(ChatService, "__aenter__", lambda chat: fixtures.startup(chat)), \
            patch("backend.app.create_service", lambda path, port: create_service(path, port, execute_structured_fixtures=True)), \
            patch("backend.agent.dates._system_now", return_value=CLOCK), \
            patch("backend.agent.quotes.setting", return_value=None), \
            patch("backend.agent.planning_logistics.setting", return_value=None), \
            patch("backend.map_sdk.public_config", return_value={"enabled": True, "browser_key": "OfflineBrowserMap",
                  "service_host": "/_AMapService", "api_version": "2.0"}), \
            product.loopback(directory) as base:
        (directory / "base.txt").write_text(base, encoding="utf-8")
        while not (directory / "stop").exists():
            time.sleep(.02)


@unittest.skipUnless(sync_playwright and CHROME.is_file(), "requires installed Chrome and Playwright")
class WorkbenchBrowser(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from contextlib import ExitStack
        cls.lifetime = stack = ExitStack()
        cls.addClassCleanup(stack.close)
        cls.fixture = OfflineRuns()
        cls.base = stack.enter_context(cls.fixture.server(__file__))
        driver = stack.enter_context(sync_playwright())
        cls.browser = driver.chromium.launch(executable_path=str(CHROME), headless=True)
        stack.callback(cls.browser.close)

    def session(self, kind):
        from r12_ui_browser import CLOCK
        session = BrowserSession(self.browser, self.base, {"width": 1440, "height": 900})
        self.addCleanup(session.context.close)
        self.errors = []
        session.page.on("pageerror", lambda error: self.errors.append(str(error)))
        session.page.clock.install(time=CLOCK)
        cid = session.conversation("离线验收 " + TITLES[kind])
        return session, cid

    def open_tool(self, session, cid, kind):
        page = session.page
        page.goto(self.base + f"/chat/react/c/{cid}")
        page.get_by_text("旅行工具", exact=True).click()
        page.get_by_role("link", name=TITLES[kind], exact=True).click()
        expect(page).to_have_url(re.compile("/workbench/" + kind + r"$"))

    def responsive(self, session, kind, control):
        session.screenshot(f"workbench-{kind}-1440.png")
        session.page.set_viewport_size({"width": 390, "height": 844})
        control.scroll_into_view_if_needed()
        expect(control).to_be_visible()
        self.assertTrue(control.evaluate("""el => {
          const r = el.getBoundingClientRect();
          const pane = el.closest('main');
          return document.documentElement.scrollWidth <= innerWidth && r.left >= 0 &&
            r.right <= innerWidth + 1 && (!pane || pane.scrollWidth <= pane.clientWidth + 1);
        }"""), kind)
        session.screenshot(f"workbench-{kind}-390.png")

    def query(self, kind, lose_response=False):
        session, cid = self.session(kind)
        page = session.page
        writes = []
        page.on("request", lambda req: writes.append(req.post_data_json)
                if req.method == "POST" and req.url.endswith("/messages") else None)
        self.open_tool(session, cid, kind)
        workbench = page.locator(".query-workbench--" + kind)
        for name, value in QUERY_FIELDS[kind].items():
            field = workbench.locator(f'[name="{name}"]')
            field.wait_for()
            if field.evaluate("el => el.tagName") == "SELECT":
                field.select_option(str(value))
            else:
                field.fill(str(value))
        confirm = workbench.get_by_role("button", name="确认并开始查询")
        expect(confirm).to_be_enabled()
        self.assertEqual(writes, [], "prefill must not dispatch")
        def is_message(event):
            request = event.request if hasattr(event, "request") else event
            return request.method == "POST" and request.url.endswith("/messages")

        if lose_response:
            captured = []
            pattern = re.compile(r"/api/v2/conversations/[^/]+/messages$")

            def dispatch_without_response(route):
                if route.request.method != "POST":
                    route.continue_()
                    return
                captured.append((route.request, route.fetch()))
                route.abort()

            page.route(pattern, dispatch_without_response)
            with page.expect_request(lambda req: req.method == "GET" and "client_request_id=" in req.url) as lookup:
                confirm.click()
            page.unroute(pattern, dispatch_without_response)
            self.assertEqual(len(captured), 1)
            posted_request, response = captured[0]
            self.assertIn(posted_request.post_data_json["client_request_id"], lookup.value.url)
        else:
            with page.expect_response(is_message) as posted:
                confirm.click()
            response = posted.value
            posted_request = response.request
        self.assertEqual(response.status, 202, response.text())
        dispatch = posted_request.post_data_json
        self.assertEqual(dispatch["entry_point"], "frontend_form")
        self.assertEqual(dispatch["task_request"]["task_type"], TASK[kind])
        if kind == "hotel":
            self.assertEqual(dispatch["task_request"]["parameters"]["nights"], 2)
            self.assertEqual(dispatch["task_request"]["parameters"]["child_ages"], [7])
        self.assertIn("x-task-form", posted_request.headers)
        self.assertIn("if-match", posted_request.headers)
        run_id = response.json()["run_id"]
        card = workbench.locator("[data-candidate-id]").filter(has_text=RESULT[kind]).first
        expect(card).to_be_visible(timeout=15000)
        packet = session.api("GET", f"/runs/{run_id}")["result"]["result"]
        candidate = next(row for row in packet["cards"] if RESULT[kind] in row["title"])
        self.assertEqual(card.get_attribute("data-candidate-id"), candidate["candidate_id"])
        self.assertNotIn("可预订", card.inner_text())
        select = card.get_by_role("button", name="选择这项")
        select.click()
        selected = card.get_by_role("button", name="已选择")
        expect(selected).to_be_visible()
        self.responsive(session, kind, selected)
        page.reload()
        expect(selected).to_be_visible()
        ask = card.get_by_role("button", name="继续询问此结果")
        ask.click()
        composer = page.get_by_role("textbox", name="输入旅行问题")
        expect(composer).to_be_visible()
        self.assertIn(RESULT[kind], composer.input_value())
        composer.fill(composer.input_value() + "下一步怎么安排？")
        with page.expect_request(lambda req: req.method == "POST" and req.url.endswith("/messages")) as asked:
            page.get_by_role("button", name="发送", exact=True).click()
        self.assertEqual(asked.value.post_data_json["result_action"], {
            "action": "ask", "query_id": packet["query_id"], "candidate_id": candidate["candidate_id"]})
        self.assertEqual(len([row for row in writes if row.get("task_request")]), 1)
        self.assertFalse(self.errors, self.errors)

    def test_rail(self):
        self.query("rail", lose_response=True)

    def test_flight(self):
        self.query("flight")

    def test_default_entry_uses_react_auth_and_restores_conversation(self):
        session, cid = self.session("rail")
        session.page.goto(self.base + "/")
        expect(session.page).to_have_url(self.base + f"/chat/react/c/{cid}")
        expect(session.page.get_by_role("textbox", name="输入旅行问题")).to_be_visible()
        expect(session.page.get_by_role("combobox", name="对话模式")).to_have_value("")
        session.page.get_by_role("button", name="退出登录").click()
        expect(session.page.get_by_role("button", name="登录", exact=True)).to_be_visible()
        session.page.get_by_label("账号").fill(session.username)
        session.page.get_by_label("密码").fill("local-fixture-password-123")
        session.page.get_by_role("button", name="登录", exact=True).click()
        expect(session.page.get_by_role("textbox", name="输入旅行问题")).to_be_visible()
        session.page.goto(self.base + "/chat/legacy")
        expect(session.page.locator("#input")).to_be_visible()

    def test_dismiss_one_chat_suggestion_without_dismissing_independent_offer(self):
        session, cid = self.session("flight")
        page = session.page
        page.goto(self.base + f"/chat/react/c/{cid}")
        page.get_by_role("textbox", name="输入旅行问题").fill("帮我查上海到贵阳的航班，同时查甲秀楼附近的酒店。")
        page.get_by_role("button", name="发送", exact=True).click()
        flight = page.get_by_role("region", name="航班建议")
        hotel = page.get_by_role("region", name="酒店建议")
        expect(flight.get_by_role("link", name="核对并打开")).to_be_visible(timeout=15000)
        expect(hotel.get_by_role("link", name="核对并打开")).to_be_visible()
        with page.expect_response(lambda res: res.request.method == "POST" and "/suggestions/" in res.url) as posted:
            flight.get_by_role("button", name="取消建议").click()
        self.assertTrue(posted.value.ok)
        expect(flight.get_by_role("status")).to_have_text("已取消")
        expect(hotel.get_by_role("link", name="核对并打开")).to_be_visible()
        state = session.api("GET", f"/conversations/{cid}/state")["suggestion_states"]
        self.assertEqual(state[flight.get_attribute("data-suggestion-id")], "cancelled")
        self.assertEqual(state[hotel.get_attribute("data-suggestion-id")], "ready")
        page.reload()
        expect(flight.get_by_role("status")).to_have_text("已取消")
        expect(hotel.get_by_role("link", name="核对并打开")).to_be_visible()
        hotel.get_by_role("link", name="核对并打开").click()
        expect(page.locator(".query-workbench--hotel")).to_be_visible()
        expect(page.get_by_role("button", name="确认并开始查询")).to_be_enabled()

    def test_hotel(self):
        self.query("hotel")

    def test_itinerary(self):
        session, cid = self.session("itinerary")
        exercise_itinerary(self, session, cid)
        self.assertFalse(self.errors, self.errors)

    def test_map(self):
        from r13_map_browser import FAKE_SDK
        session, cid = self.session("map")
        page = session.page
        port = urlsplit(self.base).port
        map_origin = f"http://localhost:{port}"
        coordinates = [[106.672, 26.617], [106.688, 26.594], [106.721, 26.576]]
        outside = []
        loader = []
        projections = set()
        sdk = FAKE_SDK + """
        Object.assign(AMap.Map.prototype, {
          setCenter() {},
          add(layers) { for (const layer of [layers].flat()) {
            if (layer.content) document.querySelector('#map').append(layer.content);
            else record.currentLine = layer;
          }},
          remove(layers) { for (const layer of [layers].flat()) {
            layer.content?.remove();
            if (record.currentLine === layer) record.currentLine = null;
          }},
        });
        """
        session.context.unroute("**/*")

        def local(route):
            url = route.request.url
            if url in projections:
                response = route.fetch()
                packet = response.json()
                packet["result"]["result"]["cards"][0]["map_route"]["geometry"] = {"type": "LineString", "coordinates": coordinates}
                route.fulfill(response=response, json=packet)
            elif url.startswith(self.base + "/") or url in {map_origin + path for path in ("/map-frame", "/frame.css", "/frame.js")}:
                route.continue_()
            elif url == "https://webapi.amap.com/loader.js":
                loader.append(url)
                route.fulfill(body=sdk, content_type="application/javascript")
            else:
                outside.append(url)
                route.abort()

        session.context.route("**/*", local)
        with page.expect_response(lambda res: res.url.endswith("/chat/map-frame")) as authenticated:
            self.open_tool(session, cid, "map")
        self.assertEqual(authenticated.value.status, 200)
        self.assertRegex(authenticated.value.json()["grant"], r"^\d+\.[a-f0-9]{32}\.[a-f0-9]{64}$")
        expect(page.get_by_text("高德地图 · 可拖动", exact=False)).to_be_visible()
        frame = page.frame(url=map_origin + "/map-frame")
        self.assertTrue(frame)
        expect(frame.get_by_role("button")).to_have_count(0)
        for field, text, option in [("搜索起点", "贵阳北站", "贵阳北站"), ("搜索终点", "甲秀楼", "甲秀楼 · 浮玉桥南端步行口")]:
            page.get_by_role("searchbox", name=field).fill(text)
            page.get_by_role("button", name=option, exact=True).click()
        expect(frame.get_by_role("button", name="起点 贵阳北站", exact=True)).to_be_visible()
        expect(frame.get_by_role("button", name="终点 甲秀楼 · 浮玉桥南端步行口", exact=True)).to_be_visible()
        self.assertEqual(frame.evaluate("record.lines.length"), 0)
        route = page.get_by_role("button", name="查询路线", exact=True)
        expect(route).to_be_disabled()
        with page.expect_response(lambda res: res.request.method == "PATCH" and res.url.endswith("/state/map-selection")) as saved:
            page.get_by_role("button", name="保存地点", exact=True).click()
        self.assertTrue(saved.value.ok)
        self.assertIn("if-match", saved.value.request.headers)
        authority = saved.value.json()["map_selection"]
        self.assertEqual([authority[side]["point_id"] for side in ("origin", "destination")], ["guiyang-north", "jiaxiu-entry"])
        self.assertTrue(all(authority[side]["confirmed_at"] for side in ("origin", "destination")))
        page.get_by_label("出行方式").select_option("walk")
        expect(route).to_be_enabled()
        with page.expect_response(lambda res: res.request.method == "POST" and res.url.endswith("/messages")) as queried:
            route.click()
        receipt = queried.value
        self.assertEqual(receipt.status, 202)
        self.assertIn("x-task-form", receipt.request.headers)
        self.assertIn("if-match", receipt.request.headers)
        self.assertEqual(receipt.request.post_data_json["task_request"], {"task_type": "map_route", "parameters": {
            "origin": "guiyang-north", "destination": "jiaxiu-entry", "mode": "walk"}})
        handoff = page.get_by_role("button", name="带入聊天", exact=True)
        expect(handoff).to_be_enabled(timeout=15000)
        expect(page.get_by_text("1.4 公里", exact=True)).to_be_visible()
        expect(page.get_by_text("15 分钟", exact=True)).to_be_visible()
        expect(page.get_by_text("步行估时", exact=True)).to_be_visible()
        expect(page.get_by_text("供应商未返回轨迹，地图仅显示起终点。")).to_be_visible()
        self.assertEqual(frame.evaluate("record.lines.length"), 0)
        run_id = receipt.json()["run_id"]
        result = session.api("GET", f"/runs/{run_id}")["result"]["result"]
        candidate = result["cards"][0]
        expect(page.get_by_text(candidate["map_route"]["source"], exact=True)).to_be_visible()
        # Keep the real run and its evidence. Inject only an optional observed line to test its rendering.
        projections.add(self.base + f"/api/v2/runs/{run_id}")
        map_url = page.url
        page.reload()
        expect(handoff).to_be_enabled()
        frame = page.frame(url=map_origin + "/map-frame")
        frame.wait_for_function("Boolean(record.currentLine)")
        actual = frame.evaluate("record.lines.at(-1).path")
        self.assertEqual(actual, [[longitude + .003, latitude - .002] for longitude, latitude in coordinates])
        expect(frame.get_by_role("button", name="起点 贵阳北站", exact=True)).to_be_visible()
        expect(frame.get_by_role("button", name="终点 甲秀楼 · 浮玉桥南端步行口", exact=True)).to_be_visible()
        self.responsive(session, "map", handoff)
        handoff.click()
        editor = page.get_by_role("textbox", name="输入旅行问题")
        expect(editor).to_be_visible()
        self.assertIn("甲秀楼", editor.input_value())
        expect(page.get_by_text("这条消息会关联所选查询结果。")).to_be_visible()
        expect(page.locator("iframe[title='高德旅行地图']")).to_have_count(0)
        editor.fill(editor.input_value() + "步行预计多久？")
        with page.expect_response(lambda res: res.request.method == "POST" and res.url.endswith("/messages")) as asked:
            page.get_by_role("button", name="发送", exact=True).click()
        self.assertEqual(asked.value.status, 202, asked.value.text())
        self.assertEqual(asked.value.request.post_data_json["result_action"], {
            "action": "ask", "query_id": result["query_id"], "candidate_id": candidate["candidate_id"]})
        follow_up = asked.value.json()["run_id"]
        for _ in range(50):
            if session.api("GET", f"/runs/{follow_up}")["state"] != "running":
                break
            page.wait_for_timeout(20)
        else:
            self.fail("The offline map follow-up did not finish.")
        page.goto(map_url)
        expect(handoff).to_be_enabled()
        frame = page.frame(url=map_origin + "/map-frame")
        frame.wait_for_function("Boolean(record.currentLine)")
        page.get_by_role("button", name="交换起终点", exact=True).click()
        expect(page.get_by_text("15 分钟", exact=True)).to_have_count(0)
        frame.wait_for_function("record.currentLine === null")
        expect(frame.get_by_role("button", name="终点 贵阳北站", exact=True)).to_be_visible()
        expect(route).to_be_disabled()
        state_url = f"/conversations/{cid}/state"
        latest = session.api("GET", state_url)
        server = latest["map_selection"]
        peer = {side: {key: value for key, value in server[side].items() if key != "confirmed_at"}
                for side in ("origin", "destination")}
        peer["active_point_id"] = peer["origin"]["point_id"]
        response = session.context.request.patch(self.base + "/api/v2" + state_url + "/map-selection", data=peer,
            headers={"Origin": self.base, "X-CSRF-Token": session.csrf, "If-Match": f'"{latest["version"]}"'})
        self.assertEqual(response.status, 200, response.text())
        page.get_by_role("button", name="保存地点", exact=True).click()
        expect(page.get_by_role("button", name="重新加载并保留草稿")).to_be_visible()
        self.assertEqual(session.api("GET", state_url)["map_selection"], response.json()["map_selection"])
        page.get_by_role("button", name="使用已保存地点").click()
        expect(frame.get_by_role("button", name="起点 贵阳北站", exact=True)).to_be_visible()
        expect(page.get_by_role("button", name="保存地点", exact=True)).to_be_disabled()
        self.assertGreaterEqual(len(loader), 3)
        self.assertEqual(outside, [])
        self.assertFalse(self.errors, self.errors)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--fixture-server":
        fixture_server(Path(sys.argv[2]))
    else:
        unittest.main()
