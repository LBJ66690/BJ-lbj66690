"""V2-06E–G: production API, isolated SQLite, Chrome, and recorded tool responses."""

import asyncio
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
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
HOTEL_QUESTION = ("先看 12 月 7 日入住、8 日退房的贵阳市区酒店，甲秀楼一带或附近，每晚 400 元以内。"
                  "给我两家备选，先按两位成人看参考价，儿童入住条件待核实，只查不订。")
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
    from backend.providers.modelarts_runtime import ModelArtsRuntime
    from benchmark import product
    from scripts.travel_agent.run_repair_ui_fixture import CLOCK, Fixtures
    from test_chat_p2 import SecondBatch

    class WorkbenchFixtures(Fixtures):
        observed = []
        _testMethodName = ""

        async def startup(self, chat):
            await super().startup(chat)
            chat.model = ModelArtsRuntime("offline-fixture", reasoning_effort="max")
            chat.model.turn = self.turn
            chat.limits.update({service: asyncio.Semaphore(1) for service in ("12306", "flights")})
            return chat

        async def turn(self, messages, **options):
            tools = {item["function"]["name"] for item in options.get("tools") or ()}
            if (messages[-1]["content"] == HOTEL_QUESTION and "offer_travel_form" in tools
                    and not any(row["role"] == "tool" for row in messages)):
                if options["completion_budget"].reasoning_effort == "max":
                    return 200, {"choices": [{"finish_reason": "length", "message": {}}]}
                return self.tool("offer_travel_form", {"task_type": "hotel_search", "clause": HOTEL_QUESTION})
            if messages[-1]["content"] == "请说明有哪些信息要问餐厅。":
                content = json.dumps({"kind": "answer", "text": "出发前可以致电餐厅确认。",
                                      "uncertainties": ["目标日晚餐营业时间", "是否可以提供不辣菜品"],
                                      "evidence_ids": []}, ensure_ascii=False)
                return 200, {"choices": [{"finish_reason": "stop", "message": {"content": content}}]}
            return timed_itinerary_turn(self, messages, options) or await super().turn(messages, **options)

        async def discover(self, service):
            names = {"12306": ("get-tickets", "get-station-code-by-names"),
                     "flights": ("resolve_airports", "search_flights")}.get(service)
            if not names:
                return await super().discover(service)
            return [{"alias": name, "original_name": name, "service_id": service, "description": name,
                     "input_schema": {"type": "object"}} for name in names]

        async def call(self, name, args):
            if name == "searchHotels" and args["checkInParam"]["checkInDate"] in {"2026-12-07", "2026-12-08"}:
                alternate = "高价酒店" if args["checkInParam"]["checkInDate"] == "2026-12-07" else "缺少房型酒店"
                return {"success": True, "hotelInformationList": [
                    {"hotelId": 12, "name": "喷水池酒店"},
                    {"hotelId": 13, "name": alternate},
                ]}
            if name == "getHotelDetail" and args["dateParam"]["checkInDate"] in {"2026-12-07", "2026-12-08"}:
                if args["dateParam"]["checkInDate"] == "2026-12-08" and args["hotelId"] == 13:
                    return {"success": True, "hotelId": 13, "roomRatePlans": []}
                return {"success": True, "hotelId": args["hotelId"], "roomRatePlans": [
                    {"roomName": "大床房", "averagePrice": {12: 289, 13: 785}[args["hotelId"]], "currency": "CNY"},
                ]}
            if name == "get-station-code-by-names":
                result = SecondBatch.provider(self, name, args)
                return {**result, "重庆西": {"station_code": "CXW"}}
            if name == "get-tickets":
                result = SecondBatch.provider(self, name, args)
                for row in result:
                    row.update(start_date=args["date"], arrive_date=args["date"])
                if args.get("fromStation") == "CXW":
                    row = {**result[0], "from_station": "重庆西", "from_station_telecode": "CXW"}
                    candidates = [
                        {**row, "start_train_code": f"G{1400 + index}", "arrive_time": "13:29"}
                        for index in range(41)
                    ]
                    candidates.extend((
                        {**row, "start_train_code": "G1320", "arrive_date": "2026-12-08", "arrive_time": "14:12"},
                        row,
                        {**row, "start_train_code": "G1323", "arrive_time": "16:29", "prices": []},
                    ))
                    limit = args.get("limitedNum", 0)
                    return candidates[:limit] if limit else candidates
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


class HotelBudgetPresentation(unittest.TestCase):
    def test_budget_does_not_count_pending_or_other_currency_prices(self):
        from backend.agent.form_queries import cards_for, query_summary

        data = {"publisher": "RollingGo", "checked_at": "2026-12-06T10:00:00+08:00", "candidates": [
            {"label": "预算内", "nightly_reference_fen": 28900, "currency": "CNY"},
            {"label": "预算边界", "nightly_reference_fen": 40000, "currency": "CNY"},
            {"label": "超出预算", "nightly_reference_fen": 40001, "currency": "CNY"},
            {"label": "缺少报价", "nightly_reference_fen": None, "currency": "CNY"},
            {"label": "外币报价", "nightly_reference_fen": 1000, "currency": "USD"},
        ]}
        params = {"max_nightly_yuan": 400}
        cards = cards_for("hotel_search", data, params)
        self.assertEqual([card["title"] for card in cards], ["预算内", "预算边界", "缺少报价", "外币报价"])
        fields = [{field["label"]: field["value"] for field in card["fields"]} for card in cards]
        self.assertEqual([row["每晚参考"] for row in fields], ["289 CNY", "400 CNY", "待核实", "10 USD"])
        self.assertEqual([row.get("预算符合性") for row in fields], [None, None, "待核实", "待核实"])
        self.assertEqual(len(cards_for("hotel_search", data, {})), 5)
        summary = query_summary("hotel_search", {"observed": data}, {}, params)
        self.assertIn("2 家每晚参考价在 400 元以内", summary)
        self.assertIn("2 家缺少可比较的人民币每晚参考价", summary)
        self.assertEqual(cards_for("hotel_search", {**data, "candidates": data["candidates"][2:3]}, params), [])
        no_match = query_summary("hotel_search", {"observed": {**data, "candidates": data["candidates"][2:3]}}, {}, params)
        self.assertIn("本次返回的酒店中，没有每晚参考价在 400 元以内的酒店", no_match)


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

    def test_chat_qualifications_are_collapsed_and_keyboard_accessible(self):
        session, cid = self.session("hotel")
        page = session.page
        page.goto(self.base + f"/chat/react/c/{cid}")
        page.get_by_role("textbox", name="输入旅行问题").fill("请说明有哪些信息要问餐厅。")
        page.get_by_role("button", name="发送", exact=True).click()
        row = page.get_by_role("article", name="黔游回复").last
        disclosure = row.locator("details.react-chat__qualifications > summary")
        expect(disclosure).to_have_text("待核实（2）")
        note = row.get_by_text("目标日晚餐营业时间", exact=True)
        expect(note).to_be_hidden()
        session.screenshot("qualifications-collapsed.png")
        disclosure.focus()
        disclosure.press("Enter")
        expect(note).to_be_visible()
        expect(row.get_by_text("是否可以提供不辣菜品", exact=True)).to_be_visible()
        session.screenshot("qualifications-expanded.png")
        disclosure.press("Space")
        expect(note).to_be_hidden()
        page.reload()
        expect(disclosure).to_be_visible()
        expect(note).to_be_hidden()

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

    def test_chongqing_west_rail_form_can_submit_confirmed_route(self):
        session, cid = self.session("rail")
        page = session.page
        page.goto(self.base + f"/chat/react/c/{cid}")
        question = ("查 12 月 7 日重庆西到贵阳北的高铁，优先下午 2 点到 5 点到达。"
                    "给我两趟可比较的车，看看发到时间和二等座参考票价，只查不订。")
        page.get_by_role("textbox", name="输入旅行问题").fill(question)
        page.get_by_role("button", name="发送", exact=True).click()
        page.get_by_role("region", name="火车票建议").get_by_role("link", name="核对并打开").click(timeout=15000)
        expect(page.locator('[name="origin_city"] option[value="重庆"]')).to_have_count(1, timeout=5000)
        city = page.get_by_label("出发城市")
        if not city.input_value():
            city.select_option("重庆")
        origin = page.get_by_label("出发车站")
        if not origin.input_value():
            origin.select_option(label="重庆西站")
        if not page.get_by_label("出发日期").input_value():
            page.get_by_label("出发日期").fill("2026-12-07")
        if not page.get_by_label("到达城市").input_value():
            page.get_by_label("到达城市").select_option("贵阳")
        destination = page.get_by_label("到达车站")
        if not destination.input_value():
            destination.select_option(label="贵阳北站")
        self.assertFalse(any(r.get("result", {}).get("result", {}).get("kind") == "structured_task"
                             for r in session.api("GET", f"/conversations/{cid}/runs")["items"]))
        page.get_by_text("更多条件", exact=True).click(timeout=5000)
        page.get_by_label("优先到达起时").fill("14:00")
        page.get_by_label("优先到达止时").fill("17:00")
        page.get_by_label("最多比较车次数").fill("2")
        with page.expect_response(lambda res: res.request.method == "POST" and res.url.endswith("/messages")) as post:
            page.get_by_role("button", name="确认并开始查询").click()
        self.assertEqual(post.value.status, 202, post.value.text())
        parameters = post.value.request.post_data_json["task_request"]["parameters"]
        self.assertEqual((parameters["origin"], parameters["destination"], parameters["date"]),
                         ("chongqing-west", "guiyang-north", "2026-12-07"))
        self.assertEqual((parameters["arrival_from"], parameters["arrival_to"], parameters["max_results"]),
                         ("14:00", "17:00", 2))
        cards = page.locator("[data-candidate-id]")
        expect(cards).to_have_count(2, timeout=15000)
        expect(cards.nth(0)).to_contain_text("G1321")
        expect(cards.nth(1)).to_contain_text("G1323")
        expect(cards.nth(1)).to_contain_text("待核实")
        self.assertNotIn("G1400", page.locator(".query-workbench").inner_text())
        with closing(sqlite3.connect(self.fixture.directory / "travel.sqlite3")) as db:
            stored = db.execute("SELECT result_json FROM runs WHERE id=?", (post.value.json()["run_id"],)).fetchone()
        calls = json.loads(stored[0])["trace"]["tools"][0]["provider_calls"]
        self.assertEqual([call["tool"] for call in calls], ["get-station-code-by-names", "get-tickets"])
        self.assertEqual(calls[-1]["parameters"]["limitedNum"], 0)

    def test_submitted_hotel_suggestion_does_not_show_conflict_after_completion(self):
        self._assert_submitted_hotel_result(partial=False)

    def test_submitted_hotel_suggestion_does_not_show_conflict_with_partial_result(self):
        self._assert_submitted_hotel_result(partial=True)

    def _assert_submitted_hotel_result(self, *, partial):
        session, cid = self.session("hotel")
        page = session.page
        page.goto(self.base + f"/chat/react/c/{cid}")
        page.get_by_role("textbox", name="输入旅行问题").fill(HOTEL_QUESTION)
        page.get_by_role("button", name="发送", exact=True).click()
        offer = page.get_by_role("region", name="酒店建议")
        expect(offer).to_be_visible(timeout=15000)
        runs = session.api("GET", f"/conversations/{cid}/runs")["items"]
        with closing(sqlite3.connect(self.fixture.directory / "travel.sqlite3")) as db:
            stored, = db.execute("SELECT result_json FROM runs WHERE conversation_id=?", (cid,)).fetchone()
        trace = json.loads(stored)["trace"]
        self.assertEqual(len(runs), 1, "the form suggestion is not a hotel query")
        self.assertEqual(trace["initial_decision_retry"]["reason"], "empty_output_truncation")
        self.assertEqual(trace["model"][0]["finish_reason"], "length")
        self.assertEqual(trace["model"][1]["reasoning_effort"], "none")
        self.assertEqual(sum(not row["tool_schema_hashes"] for row in trace["model"]), 1)
        offer.get_by_role("link", name="核对并打开").click()
        area = page.get_by_label("入住区域")
        if not area.input_value():
            area.select_option(label="甲秀楼")
        page.get_by_label("入住日期").fill("2026-12-08" if partial else "2026-12-07")
        page.get_by_label("退房日期").fill("2026-12-09" if partial else "2026-12-08")
        page.get_by_label("每晚上限（元，选填）").fill("400", timeout=5000)
        confirm = page.get_by_role("button", name="确认并开始查询")
        expect(confirm).to_be_enabled()
        expect(page.get_by_text("查询已完成。", exact=True)).to_have_count(0)
        with page.expect_response(lambda res: res.request.method == "POST" and res.url.endswith("/messages")) as post:
            confirm.click()
        self.assertEqual(post.value.status, 202, post.value.text())
        self.assertEqual(post.value.request.post_data_json["task_request"]["parameters"]["max_nightly_yuan"], 400)
        status = "部分信息待核实，请查看结果。" if partial else "查询已完成。"
        expect(page.get_by_text(status, exact=True)).to_be_visible(timeout=15000)
        expect(page.locator("[data-candidate-id]")).to_have_count(2 if partial else 1)
        expect(page.locator("[data-candidate-id]").first).to_contain_text("喷水池酒店")
        expect(page.locator(".query-answer")).to_contain_text("1 家每晚参考价在 400 元以内")
        expect(page.get_by_text("高价酒店", exact=False)).to_have_count(0)
        expect(confirm).to_be_disabled()
        expect(page.get_by_text("这项建议已提交、过期或尚未就绪。", exact=False)).to_have_count(0)
        page.reload(wait_until="networkidle")
        expect(page.get_by_text(status, exact=True)).to_be_visible(timeout=15000)
        expect(page.locator("[data-candidate-id]").first).to_contain_text("喷水池酒店")
        expect(page.get_by_text("这项建议已提交、过期或尚未就绪。", exact=False)).to_have_count(0)
        expect(page.get_by_text("这条查询建议已失效。", exact=False)).to_have_count(0)
        expect(confirm).to_be_disabled()
        if partial:
            expect(page.locator("[data-candidate-id]").nth(1)).to_contain_text("是否符合预算待核实。")
            denied = "没有权限确认这项建议。"
            page.route(re.compile(r"/state\?.*form_type=hotel_search"), lambda route: route.fulfill(
                status=403, json={"error": {"code": "FORBIDDEN", "message": denied, "retryable": False}},
            ))
            page.reload(wait_until="networkidle")
            expect(page.get_by_role("alert").filter(has_text="此操作未获授权")).to_be_visible()
            expect(confirm).to_be_disabled()

    def test_cancelled_hotel_suggestion_still_reports_unavailable(self):
        session, cid = self.session("hotel")
        page = session.page
        page.goto(self.base + f"/chat/react/c/{cid}")
        page.get_by_role("textbox", name="输入旅行问题").fill(HOTEL_QUESTION)
        page.get_by_role("button", name="发送", exact=True).click()
        offer = page.get_by_role("region", name="酒店建议")
        link = offer.get_by_role("link", name="核对并打开")
        expect(link).to_be_visible(timeout=15000)
        previous_url = link.get_attribute("href")
        offer.get_by_role("button", name="取消建议").click()
        expect(offer.get_by_role("status")).to_have_text("已取消")
        page.goto(self.base + previous_url)
        expect(page.get_by_text("这条查询建议已失效。", exact=False)).to_be_visible()
        expect(page.get_by_text("查询已完成。", exact=True)).to_have_count(0)
        expect(page.locator("[data-candidate-id]")).to_have_count(0)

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
