"""Drive the real chat page with a local-only Playwright browser context."""

import argparse
import json
from pathlib import Path
from datetime import datetime, timedelta
import re
from time import monotonic
from urllib.parse import urlsplit
from uuid import uuid4

from playwright.sync_api import sync_playwright

CHROME_FLAGS = (
    "--disable-background-networking", "--disable-component-update", "--disable-sync",
    "--disable-domain-reliability", "--disable-quic", "--no-first-run", "--no-default-browser-check",
    "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
    "--proxy-server=http://127.0.0.1:9", "--proxy-bypass-list=127.0.0.1",
    "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
)
CLOCK = datetime.fromisoformat("2026-12-04T10:00:00+08:00")
DATE = "2026-12-05"
END = "2026-12-06"
COMPOSITE = "明天两位成人在贵阳市区住一晚，一间房，请找酒店并查贵阳天气。"


class CaseBlocked(RuntimeError):
    """A condition outside the browser code prevented the exact case from running."""


class BrowserChecks:
    def __init__(self, page, base):
        self.page = page
        self.base = base
        self.trip_id = None
        self.original = None
        self.rows = {}

    def register(self):
        self.page.goto(self.base + "/")
        self.page.fill("#auth-username", "r12fixture-" + uuid4().hex[:10])
        self.page.fill("#auth-password", uuid4().hex + "Aa!")
        self.page.click("#auth-register")
        self.page.wait_for_selector("#app", state="visible")

    def new_conversation(self):
        with self.page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/conversations")) as pending:
            self.page.click("#new-chat")
        conversation = pending.value.json()["id"]
        self.page.wait_for_selector(f'li[data-conversation-id="{conversation}"][data-current="true"]')

    def send(self, text):
        self.page.fill("#input", text)
        with self.page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/messages")) as pending:
            self.page.click("#send")
        response = pending.value
        assert response.status == 202, response.status
        run_id = response.json()["run_id"]
        self.pending_inputs.append({"text": text, "run_id": run_id})
        return run_id

    def fetch_json(self, path):
        response = self.page.request.get(self.base + path)
        assert response.ok, (path, response.status)
        return response.json()

    def result(self, run_id):
        card = self.page.locator(f'.msg.assistant[data-run-id="{run_id}"]:not([data-placeholder])')
        card.wait_for()
        displayed = card.inner_text()
        snapshot = self.fetch_json(f"/api/v2/runs/{run_id}")
        events = self.page.request.get(self.base + f"/api/v2/runs/{run_id}/events")
        assert events.ok and "text/event-stream" in events.headers["content-type"]
        packets = [json.loads(line[6:]) for line in events.text().splitlines() if line.startswith("data: ")]
        assert packets and all(event["run_id"] == run_id for event in packets)
        assert [event["seq"] for event in packets] == sorted({event["seq"] for event in packets})
        assert packets[-1]["type"] == "run." + snapshot["state"]
        assert card.locator(".badge").first.get_attribute("data-state") == snapshot["state"]
        assert not re.search(r"fixture-token|Traceback \(most recent call last\)|(?:Bearer |api[_-]key[=:])", displayed, re.I)
        secured = json.dumps([snapshot, packets], ensure_ascii=False)
        assert "fixture-token" not in secured and "_observation_archive" not in secured
        result = snapshot["result"] or {}
        trace = result.get("trace", {})
        self.notes.append({"run_id": run_id, "state": snapshot["state"], "visible": displayed,
                           "sse": [event["type"] for event in packets], "evidence_ids": result.get("evidence_ids", []),
                           "tools": [{key: item[key] for key in ("name", "status", "error") if key in item}
                                     for item in trace.get("tools", [])]})
        return snapshot, displayed, card

    def ask(self, text):
        return self.result(self.send(text))

    def run(self, name):
        self.notes = []
        self.pending_inputs = []
        started = monotonic()
        try:
            detail = getattr(self, name)()
        except CaseBlocked as exc:
            status = "BLOCKED"
            detail = {"reason": str(exc)}
        except Exception as exc:
            status = "FAIL"
            detail = {"reason": f"{type(exc).__name__}: {exc}"}
        else:
            status = "PASS"
        self.rows[name] = {"status": status, "elapsed_ms": round((monotonic() - started) * 1000),
                           "inputs": self.pending_inputs, "turns": self.notes, **(detail or {})}
        print(name, status, flush=True)

    def composite(self):
        self.new_conversation()
        packet, visible, _ = self.ask(COMPOSITE)
        assert all(part in visible for part in ("喷水池酒店", "℃", "240")), visible
        result = packet["result"]
        tools = result["trace"]["tools"]
        accepted = {row.get("observation_evidence_id") for row in tools if row["status"] == "PASS"}
        assert {row["name"] for row in tools if row["status"] == "PASS"} == {"weather_forecast", "hotel_search"}
        assert set(result["evidence_ids"]) == accepted and len(accepted) == 2

    def clarification(self):
        self.new_conversation()
        first, visible, _ = self.ask("明天两大一小在贵阳市区住一晚，一间房，请帮忙查酒店。")
        assert first["state"] == "needs_input" and visible.count("？") == 1
        assert first["result"]["result"]["field"] == "child_ages"
        resumed, visible, _ = self.ask("孩子8岁")
        assert "喷水池酒店" in visible and resumed["state"] in {"completed", "partial"}, visible
        tool, = [row for row in resumed["result"]["trace"]["tools"] if row["name"] == "hotel_search"]
        calls = tool["provider_calls"]
        details, = [row for row in calls if row["tool"] == "getHotelDetail"]
        assert details["parameters"]["occupancyParam"] == {"adultCount": 2, "roomCount": 1,
                                                           "childCount": 1, "childAgeDetails": [8]}

    def tool_failure(self):
        self.new_conversation()
        result, visible, _ = self.ask("帮忙查甲秀楼明天的天气。")
        assert result["state"] in {"failed", "partial"}, visible
        assert not result["result"]["evidence_ids"] and "℃" not in visible
        assert any(tool["name"] == "weather_forecast" and tool["status"] == "FAIL"
                   for tool in result["result"]["trace"]["tools"]), visible

    def cancel(self):
        self.new_conversation()
        old = self.send("慢查询，帮我查贵阳明天天气。")
        self.page.locator("#status").filter(has_text="正在查询").wait_for()
        with self.page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith(f"/{old}/cancel")) as pending:
            self.page.click("#stop")
        assert pending.value.json()["state"] == "cancelled"
        stopped, visible, _ = self.result(old)
        assert stopped["result"] is None and "已停止" in visible and "℃" not in visible
        fresh, visible, _ = self.ask("贵州位于中国哪个地区？")
        assert fresh["state"] == "completed" and "中国西南" in visible
        assert self.fetch_json(f"/api/v2/runs/{old}")["state"] == "cancelled"

    def candidate(self):
        self.new_conversation()
        result, visible, card = self.ask("从贵阳北站打车去青岩古镇北门，让我选上下车点。")
        choices = result["result"]["result"]
        assert result["state"] == "needs_input" and choices["kind"] == "candidate_choices", visible
        assert len(choices["options"]) == 2
        displayed = card.locator("[data-candidate-id]").evaluate_all("(nodes) => nodes.map(n => n.dataset.candidateId)")
        assert displayed == [row["id"] for row in choices["options"]]
        card.get_by_text("请回复候选序号。", exact=True).wait_for()
        picked, visible, _ = self.ask("2")
        assert picked["result"]["result"]["selected_id"] == displayed[1]
        assert "贵阳北站西广场" in visible and "50" in visible and "80" in visible
        card.get_by_text("这组候选已结束。", exact=True).wait_for()
        again, visible, _ = self.ask("2")
        assert again["state"] == "needs_input" and "查询候选" in visible
        self.new_conversation()
        waiting, _, expired_card = self.ask("从贵阳北站打车去青岩古镇北门，让我选上下车点。")
        expires = datetime.fromisoformat(waiting["result"]["result"]["expires_at"])
        expired_card.get_by_text("请回复候选序号。", exact=True).wait_for()
        now = self.page.evaluate("Date.now()")
        self.page.clock.fast_forward(max(1, int(expires.timestamp() * 1000) - now + 2000))
        expired_card.get_by_text("这组候选已结束。", exact=True).wait_for(timeout=1500)
        assert not expired_card.locator("[data-candidate-id]").first.is_visible()
        return {"consumed_candidate": displayed[1], "idle_expiry_checked": True}

    def itinerary(self):
        self.new_conversation()
        plan, visible, card = self.ask("12月5日开始在贵阳玩两天，两位成人，必去甲秀楼。每天都从贵阳北站出发，帮我规划两天行程。")
        result = plan["result"]["result"]
        assert result["kind"] == "itinerary" and "甲秀楼" in visible and "青岩古镇" in visible, visible
        timeline = result["timeline"]["result"]
        assert [day["date"] for day in timeline["days"]] == [DATE, END]
        assert all(day["stops"] and day["stops"][0]["incoming_leg"] for day in timeline["days"])
        assert not self.fetch_json("/api/v2/trips")["items"]
        with self.page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/api/v2/trips")) as pending:
            card.get_by_role("button", name="确认并保存行程", exact=True).click()
        response = pending.value
        assert response.ok, response.status
        self.original = response.json()
        self.trip_id = self.original["trip_id"]
        self.page.get_by_role("heading", name="已保存行程 r1", exact=True).wait_for()
        return {"saved_revision": self.original["revision"]}

    def revision(self):
        assert self.trip_id, "missing itinerary preparation"
        result, visible, card = self.ask("只把第二天青岩古镇的时间调整到11:00到、12:30离开，其他保持原样。")
        assert result["result"]["result"]["kind"] == "patch_preview", visible
        expected_before = self.original["timeline"]["result"]
        trip = self.fetch_json("/api/v2/trips/" + self.trip_id)
        assert trip["revision"] == self.original["revision"]
        with self.page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/patch/commit")) as pending:
            card.get_by_role("button", name="确认这次修改", exact=True).click()
        response = pending.value
        assert response.ok, response.status
        assert response.json()["revision"] == self.original["revision"] + 1
        self.page.get_by_role("heading", name="已保存行程 r2", exact=True).wait_for()
        trip = self.fetch_json("/api/v2/trips/" + self.trip_id)
        timeline = trip["timeline"]["result"]
        assert timeline["days"][0] == expected_before["days"][0]
        assert timeline["days"][1]["stops"][0]["arrival_local"][11:16] == "11:00"
        return {"before_revision": self.original["revision"], "after_revision": trip["revision"]}

    def export(self):
        assert self.trip_id, "missing itinerary preparation"
        with self.page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/exports")) as pending:
            self.page.get_by_role("button", name="导出 HTML", exact=True).click()
        response = pending.value
        assert response.ok, response.status
        result = response.json()
        link = self.page.get_by_role("link", name="下载文件", exact=True)
        link.wait_for()
        assert link.get_attribute("href").split("?")[0] == result["download_url"]
        with self.page.expect_download() as pending_download:
            link.click()
        download = pending_download.value
        path = download.path()
        body = path.read_bytes()
        assert len(body) > 100 and "青岩古镇".encode() in body and "甲秀楼".encode() in body
        return {"filename": download.suggested_filename, "bytes": len(body)}


class LiveBrowserChecks(BrowserChecks):
    """Run the same interactions with live outcomes and explicit prerequisites."""

    required_services = {
        "composite": {"open-meteo", "rollinggo"}, "clarification": {"rollinggo"},
        "tool_failure": {"open-meteo"}, "cancel": {"open-meteo"}, "candidate": {"amap-taxi"},
        "itinerary": {"osm"}, "revision": {"osm"},
    }

    def __init__(self, page, base, reference, services):
        super().__init__(page, base)
        self.services = services
        self.date = (reference.date() + timedelta(days=1)).isoformat()
        self.end = (reference.date() + timedelta(days=2)).isoformat()

    def run(self, name):
        missing = self.required_services.get(name, set()) - self.services
        if missing:
            self.rows[name] = {"status": "BLOCKED", "reason": "unconfigured providers: " + ", ".join(sorted(missing))}
        else:
            super().run(name)

    @staticmethod
    def observed(packet, name):
        result = packet.get("result") or {}
        trace = result.get("trace", {})
        received = {value for item in trace.get("model", []) if item.get("finish_reason") in {"stop", "tool_calls"}
                    for value in item.get("readback_ids", [])}
        matches = [tool for tool in trace.get("tools", []) if tool.get("name") == name and tool.get("status") == "PASS"
                   and tool.get("id") in received and tool.get("observation_evidence_id") in result.get("evidence_ids", [])]
        if not matches and any(row.get("status") == "FAIL" and row.get("name") == name
                               for row in trace.get("tools", [])):
            raise CaseBlocked("provider did not return a usable " + name)
        assert len(matches) == 1, (name, "missing live evidence or model readback")
        return matches[0]["observed"]

    def composite(self):
        self.new_conversation()
        packet, visible, _ = self.ask(f"{self.date} 两位成人在贵阳市区住一晚，一间房，请找酒店并查贵阳天气。")
        weather = self.observed(packet, "weather_forecast")
        hotel = self.observed(packet, "hotel_search")
        assert weather["date"] == self.date and "℃" in visible
        assert (hotel["check_in"], hotel["adults"], hotel["rooms"], hotel["nights"]) == (self.date,2,1,1)
        assert any(row["label"] in visible and (row.get("nightly_reference_fen") is not None
                   or row.get("stay_total_fen") is not None) for row in hotel.get("candidates", [])), visible

    def clarification(self):
        self.new_conversation()
        first, _, _ = self.ask(f"{self.date} 两大一小在贵阳市区住一晚，一间房，请帮忙查酒店。")
        result = first["result"]
        assert first["state"] == "needs_input" and result["assistant_text"].count("？") == 1
        assert result["result"]["field"] == "child_ages"
        assert all(tool.get("name") != "hotel_search" or tool.get("status") != "PASS"
                   for tool in result["trace"].get("tools", []))
        resumed, visible, _ = self.ask("孩子8岁")
        hotel = self.observed(resumed, "hotel_search")
        assert hotel["check_in"] == self.date and hotel.get("child_ages") == [8]
        assert any(row["label"] in visible for row in hotel.get("candidates", []))

    def tool_failure(self):
        self.new_conversation()
        packet, visible, _ = self.ask(f"帮忙查甲秀楼{self.date}的天气。")
        result = packet.get("result") or {}
        tools = result.get("trace", {}).get("tools", [])
        if not any(row.get("name") == "weather_forecast" and row.get("status") == "FAIL"
                   for row in tools):
            raise CaseBlocked("no live supplier fault occurred")
        assert packet["state"] in {"failed", "partial"} and "℃" not in visible
        assert not result.get("evidence_ids")

    def cancel(self):
        self.new_conversation()
        old = self.send(f"帮我查{self.date}贵阳和甲秀楼的天气。")
        if not self.page.locator("#stop").is_visible():
            raise CaseBlocked("run finished before the stop action")
        with self.page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith(f"/{old}/cancel")) as pending:
            self.page.click("#stop")
        if pending.value.json().get("state") != "cancelled":
            raise CaseBlocked("run completed before cancellation took effect")
        stopped, visible, _ = self.result(old)
        assert stopped["result"] is None and "已停止" in visible
        fresh, visible, _ = self.ask("贵州位于中国哪个地区？")
        assert fresh["state"] == "completed" and "西南" in visible
        assert self.fetch_json(f"/api/v2/runs/{old}")["state"] == "cancelled"

    def candidate(self):
        self.new_conversation()
        packet, _, card = self.ask("从贵阳北站打车去青岩古镇北门，让我选上下车点。")
        result = (packet.get("result") or {}).get("result", {})
        if packet["state"] != "needs_input" or result.get("kind") != "candidate_choices":
            raise CaseBlocked("live supplier did not return selectable candidates")
        options = result.get("options", [])
        assert options
        displayed = card.locator("[data-candidate-id]").evaluate_all("(nodes) => nodes.map(n => n.dataset.candidateId)")
        assert displayed == [row["id"] for row in options]
        picked, visible, _ = self.ask("1")
        chosen = (picked.get("result") or {}).get("result", {})
        assert chosen.get("selected_id") == displayed[0]
        assert "整车" in visible
        card.get_by_text("这组候选已结束。", exact=True).wait_for()
        assert not card.locator("[data-candidate-id]").first.is_visible()
        return {"consumed_candidate": displayed[0]}

    def itinerary(self):
        self.new_conversation()
        plan, visible, card = self.ask(
            f"{self.date}开始在贵阳玩两天，两位成人，全团预算2400元，必去甲秀楼。"
            "每天都从贵阳北站出发，帮我规划两天行程。")
        result = plan["result"]["result"]
        assert result["kind"] == "itinerary" and "甲秀楼" in visible
        timeline = result["timeline"]["result"]
        assert [day["date"] for day in timeline["days"]] == [self.date, self.end]
        assert all(day["stops"] and day["stops"][0]["incoming_leg"] for day in timeline["days"])
        assert not self.fetch_json("/api/v2/trips")["items"]
        button = card.get_by_role("button", name="确认并保存行程", exact=True)
        if not button.is_enabled():
            raise CaseBlocked("live itinerary failed the save prerequisite")
        with self.page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/api/v2/trips")) as pending:
            button.click()
        assert pending.value.ok, pending.value.status
        self.original = pending.value.json()
        self.trip_id = self.original["trip_id"]
        self.page.get_by_role("heading", name="已保存行程 r1", exact=True).wait_for()
        return {"saved_revision": self.original["revision"]}

    def revision(self):
        assert self.original
        before = self.original["timeline"]["result"]
        stop = before["days"][1]["stops"][0]
        if not stop.get("arrival_local"):
            raise CaseBlocked("second day has no verified time to revise")
        begin = datetime.fromisoformat(stop["arrival_local"]) + timedelta(minutes=5)
        end_value = stop.get("depart_local") or stop.get("departure_local")
        if not end_value:
            raise CaseBlocked("second day has no verified end time to revise")
        end = datetime.fromisoformat(end_value) + timedelta(minutes=5)
        arrival, departure = begin.strftime("%H:%M"), end.strftime("%H:%M")
        packet, visible, card = self.ask(
            f"只把第二天{stop['label']}的时间调整到{arrival}到、{departure}离开，其他保持原样。")
        assert packet["result"]["result"]["kind"] == "patch_preview", visible
        self.trip_path = "/api/v2/trips/" + self.trip_id
        assert self.fetch_json(self.trip_path)["revision"] == self.original["revision"]
        confirm = card.get_by_role("button", name="确认这次修改", exact=True)
        if not confirm.is_enabled():
            raise CaseBlocked("live itinerary revision did not pass feasibility checks")
        with self.page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/patch/commit")) as pending:
            confirm.click()
        assert pending.value.ok and pending.value.json()["revision"] == self.original["revision"] + 1
        self.page.get_by_role("heading", name="已保存行程 r2", exact=True).wait_for()
        revised = self.fetch_json(self.trip_path)
        timeline = revised["timeline"]["result"]
        assert timeline["days"][0] == before["days"][0]
        assert timeline["days"][1]["stops"][0]["arrival_local"][11:16] == arrival
        return {"before_revision": self.original["revision"], "after_revision": revised["revision"]}

    def export(self):
        assert self.trip_id
        trip = self.fetch_json("/api/v2/trips/" + self.trip_id)
        with self.page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/exports")) as pending:
            self.page.get_by_role("button", name="导出 HTML", exact=True).click()
        assert pending.value.ok, pending.value.status
        result = pending.value.json()
        link = self.page.get_by_role("link", name="下载文件", exact=True)
        link.wait_for()
        assert link.get_attribute("href").split("?")[0] == result["download_url"]
        with self.page.expect_download() as pending_download:
            link.click()
        download = pending_download.value
        body = download.path().read_bytes()
        assert len(body) > 100 and "甲秀楼".encode() in body
        return {"filename": download.suggested_filename, "bytes": len(body), "revision": trip["revision"]}


def save_cases(directory, rows):
    output = directory / "browser-cases.json"
    pending = output.with_suffix(".pending")
    pending.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf8")
    pending.replace(output)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("base")
    parser.add_argument("browser", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--mode", choices=("fixture","live"), default="fixture")
    parser.add_argument("--reference-time")
    parser.add_argument("--services", default="")
    args = parser.parse_args()
    reference = datetime.fromisoformat(args.reference_time) if args.reference_time else CLOCK
    assert args.mode == "fixture" or args.reference_time and reference.utcoffset() is not None
    parsed = urlsplit(args.base)
    assert parsed.scheme == "http" and parsed.hostname == "127.0.0.1" and parsed.port
    assert args.base == f"http://127.0.0.1:{parsed.port}"
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=str(args.browser), headless=True, args=CHROME_FLAGS)
        context = browser.new_context(viewport={"width": 1260, "height": 850}, service_workers="block")
        blocked = []
        def only_fixture(route):
            if route.request.url.startswith(args.base + "/"):
                route.continue_()
            else:
                blocked.append(urlsplit(route.request.url).hostname)
                route.abort()

        context.route("**/*", only_fixture)
        context.set_default_timeout(9000 if args.mode == "fixture" else 95000)
        page = context.new_page()
        if args.mode == "fixture":
            page.clock.install(time=CLOCK)
            runner = BrowserChecks(page, args.base)
        else:
            runner = LiveBrowserChecks(page, args.base, reference, set(args.services.split(",")) - {""})
        cases = ("composite", "clarification", "tool_failure", "cancel", "candidate", "itinerary", "revision", "export")
        try:
            runner.register()
            stopped = False
            for name in cases:
                if stopped:
                    runner.rows[name] = {"status": "SKIPPED", "reason": "live browser run stopped after a failure"}
                elif name in {"revision", "export"} and not runner.trip_id:
                    runner.rows[name] = {"status": "BLOCKED", "reason": "itinerary did not produce a persisted trip"}
                else:
                    runner.run(name)
                    stopped = args.mode == "live" and runner.rows[name]["status"] == "FAIL"
                save_cases(args.out, runner.rows)
        finally:
            save_cases(args.out, runner.rows)
            (args.out / "browser-network.json").write_text(json.dumps({"blocked_hosts": blocked}), encoding="utf8")
            context.close()
            browser.close()
    status = {row["status"] for row in runner.rows.values()}
    return 0 if status == {"PASS"} else 1 if "FAIL" in status else 2


if __name__ == "__main__":
    raise SystemExit(main())
