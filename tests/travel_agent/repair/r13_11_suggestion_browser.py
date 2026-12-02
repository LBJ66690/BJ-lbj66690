"""Exercise R13-11 from the real chat composer against the isolated UI fixture."""

import argparse
import json
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from r12_ui_browser import CHROME_FLAGS, CLOCK
from r14_03a_2_isolation import wait_for


def send(page, question):
    page.locator("#input").fill(question)
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/messages")) as reply:
        page.click("#send")
    run_id = reply.value.json()["run_id"]
    message = page.locator(f'.assistant[data-run-id="{run_id}"]')
    expect(message.locator(".msg-actions").last).to_be_visible(timeout=20000)
    return message


def run(page, out):
    submissions, versions, stations, suggestion_ids = [], [], [], []
    origin = urlsplit(page.url)
    base = f"{origin.scheme}://{origin.netloc}"

    def observe(req):
        if "/chat/task-stations?" in req.url:
            stations.append(req.url)
        if req.method == "POST" and req.url.endswith("/messages") and "task_request" in req.post_data_json:
            submissions.append(req.post_data_json["task_request"])
            versions.append(req.headers.get("if-match", ""))
            suggestion_ids.append(req.headers.get("x-task-suggestion", ""))

    page.on("request", observe)
    # Change a manual draft in this same chat, then make a fresh natural-language request.
    send(page, "贵州位于中国哪个地区？")
    page.locator(".task-switcher summary").click()
    page.locator('.task-switcher [data-task="rail"]').click()
    dialog = page.locator("dialog[open]")
    dialog.locator("[name=adults]").fill("8")
    dialog.get_by_role("button", name="返回聊天").click()

    cases = [
        ("上海到贵阳有哪些火车票？", "火车票查询", {"origin_city": "上海", "destination_city": "贵阳"},
         ["origin", "destination", "adults", "date"]),
        ("帮我查上海到贵阳的航班。", "航班查询", {"origin": "上海", "destination": "贵阳"},
         ["depart_date", "adults", "cabin"]),
        ("帮我查贵阳甲秀楼附近的酒店。", "酒店搜索", {"place_id": "jiaxiulou"},
         ["check_in", "rooms", "adults"]),
        ("帮我在地图上选一下酒店到景区的路线。", "地图与路线", {}, ["origin", "destination", "mode"]),
    ]
    for index, (question, title, known, missing) in enumerate(cases):
        card = send(page, question).locator(".task-suggestion")
        open_form = card.get_by_role("button", name="打开" + title)
        expect(open_form).to_be_enabled()
        expect(dialog).to_have_count(0)
        expect(card).to_contain_text("已确认")
        expect(card).to_contain_text("待填写")
        if title == "酒店搜索":
            expect(card).to_contain_text("甲秀楼")
            assert "jiaxiulou" not in card.inner_text()
            page.screenshot(path=out / "suggestion-hotel.png")
        open_form.click()
        expect(dialog.locator("h2")).to_have_text(title)
        for key, value in known.items():
            expect(dialog.locator(f"[name={key}]")).to_have_value(value)
        for key in missing:
            expect(dialog.locator(f"[name={key}]")).to_have_value("")
        assert not submissions and not stations, "A suggestion performed a query before confirmation"
        if title == "地图与路线":
            page.set_viewport_size({"width": 390, "height": 844})
            dialog.locator("[name=origin]").select_option("guiyang-north")
            dialog.locator("[name=destination]").select_option("jiaxiu-entry")
            dialog.locator("[name=mode]").select_option("walk")
            dialog.get_by_role("button", name="返回聊天").click()
            expect(card).to_have_attribute("data-task-state", "confirm")
            expect(card).to_contain_text("等待你确认")
            open_form.click()
            # R14-02B restores unsaved map points only after an explicit choice.
            dialog.get_by_role("button", name="保留草稿").click()
            expect(dialog.locator("[name=origin]")).to_have_value("guiyang-north")
            expect(dialog.locator("[name=destination]")).to_have_value("jiaxiu-entry")
            expect(dialog.locator("[name=mode]")).to_have_value("walk")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            # Keep the outgoing message in flight while the visitor returns to chat.
            delayed = []
            page.route("**/conversations/*/messages", lambda route: delayed.append(route), times=1)
            with page.expect_request(lambda req: req.method == "POST" and req.url.endswith("/messages")):
                dialog.get_by_role("button", name="开始查询").click()
            expect(dialog.get_by_role("button", name="开始查询")).to_be_disabled()
            dialog.get_by_role("button", name="返回聊天").click()
            expect(dialog).to_have_count(0)
            delayed.pop().continue_()
            expect(page.locator(".assistant .task-result-card").last).to_contain_text("步行", timeout=20000)
            assert len(versions) == 1 and versions[0][0] == versions[0][-1] == '"' and versions[0][1:-1].isdigit()
            assert submissions == [{"task_type": "map_route", "parameters": {
                "origin": "guiyang-north", "destination": "jiaxiu-entry", "mode": "walk"}}]
        else:
            if index == 0:
                dialog.locator("[name=adults]").fill("3")
            dialog.get_by_role("button", name="返回聊天").click()
            card.get_by_role("button", name="取消").click()
            expect(card).to_contain_text("已取消")
            expect(page.locator("#input")).to_be_focused()

    page.set_viewport_size({"width": 1280, "height": 880})
    mixed = send(page, "查贵阳明天天气，同时查甲秀楼附近的酒店。")
    expect(mixed.locator(".msg-body")).to_be_visible()
    assert mixed.locator(".msg-body").inner_text().strip()
    expect(mixed.get_by_role("button", name="打开酒店搜索")).to_be_visible()
    expect(dialog).to_have_count(0)
    # Leave a valid form open while a second tab changes or cancels the request.
    for change in ["换成帮我查贵阳甲秀楼附近的酒店。", "取消", "重新开始一趟新的旅行。"]:
        card = send(page, "帮我在地图上选一下酒店到景区的路线。").locator(".task-suggestion")
        page.reload()
        opener = card.get_by_role("button", name="打开地图与路线")
        opener.click()
        expect(dialog).to_be_visible()
        dialog.locator("[name=origin]").select_option("guiyang-north")
        dialog.locator("[name=destination]").select_option("jiaxiu-entry")
        dialog.locator("[name=mode]").select_option("walk")
        peer = page.context.new_page()
        peer.goto(base + "/chat")
        current_card = peer.locator(".task-suggestion").last
        expect(current_card).to_be_visible()
        if change == "取消":
            current_card.get_by_role("button", name="取消").click()
            peer.reload()
            expect(peer.locator(".task-suggestion").last).to_contain_text("已取消")
        else:
            send(peer, change)
        peer.close()
        dialog.get_by_role("button", name="开始查询").click()
        expect(dialog.locator(".task-status")).to_contain_text("重新描述")
        expect(dialog.get_by_role("button", name="开始查询")).to_be_disabled()
        expect(dialog.locator("[name=origin]")).to_have_count(0)
        dialog.get_by_role("button", name="返回聊天").click()
        if opener.is_enabled():
            opener.click()
        expect(card).to_contain_text("已取消" if change == "取消" else "已过期")
        expect(dialog).to_have_count(0)
        assert len(submissions) == 1, "Stale suggestion submitted a second route"

    # Another turn commits between the local version check and the structured POST.
    card = send(page, "帮我在地图上选一下酒店到景区的路线。").locator(".task-suggestion")
    card.get_by_role("button", name="打开地图与路线").click()
    dialog.locator("[name=origin]").select_option("guiyang-north")
    dialog.locator("[name=destination]").select_option("jiaxiu-entry")
    dialog.locator("[name=mode]").select_option("walk")

    def change_before_commit(route):
        request = route.request
        other = page.context.request.post(request.url, headers={"Origin": base, "X-CSRF-Token": request.headers["x-csrf-token"]},
                                          data={"text": "先不查了。", "client_request_id": uuid4().hex})
        assert other.status == 202, other.text()
        assert page.context.request.get(base + "/api/v2/runs/" + other.json()["run_id"] + "/events").ok
        route.continue_()

    page.route("**/conversations/*/messages", change_before_commit, times=1)
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/messages")) as old_form:
        dialog.get_by_role("button", name="开始查询").click()
    assert old_form.value.status == 409
    expect(dialog.locator(".task-status")).to_contain_text("重新描述")
    expect(dialog.locator("[name=origin]")).to_have_count(0)
    expect(dialog.get_by_role("button", name="开始查询")).to_be_disabled()
    assert len(submissions) == 2
    dialog.get_by_role("button", name="返回聊天").click()

    question = "帮我查明天上海到贵阳的航班，同时查甲秀楼附近的酒店。"
    msg = send(page, question)
    cards = msg.locator(".task-suggestion")
    expect(cards).to_have_count(2)
    expect(cards.locator("h3")).to_have_text(["航班查询", "酒店搜索"])
    flight, hotel = cards.nth(0), cards.nth(1)
    flight.get_by_role("button", name="打开航班查询").click()
    expect(dialog.locator("[name=depart_date]")).to_have_value("2026-12-05")
    expect(dialog.locator("[name=origin]")).to_have_value("上海")
    expect(dialog.locator("[name=destination]")).to_have_value("贵阳")
    dialog.get_by_role("button", name="返回聊天").click()
    flight.get_by_role("button", name="取消").click()
    expect(flight).to_contain_text("已取消")
    hotel.get_by_role("button", name="打开酒店搜索").click()
    expect(dialog.locator("[name=check_in]")).to_have_value("")
    expect(dialog.locator("[name=place_id]")).to_have_value("jiaxiulou")
    dialog.get_by_role("button", name="返回聊天").click()

    msg = send(page, question)
    flight, hotel = msg.locator(".task-suggestion").nth(0), msg.locator(".task-suggestion").nth(1)
    hotel.get_by_role("button", name="打开酒店搜索").click()
    dialog.locator("[name=rooms]").fill("2")
    dialog.get_by_role("button", name="返回聊天").click()
    flight.get_by_role("button", name="打开航班查询").click()
    dialog.locator("[name=adults]").fill("1")
    dialog.locator("[name=cabin]").select_option("economy")
    dialog.locator("[name=max_results]").fill("2")
    dialog.locator("[name=nonstop]").select_option("true")
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/messages")) as accepted:
        dialog.get_by_role("button", name="开始查询").click()
    assert accepted.value.status == 202
    expect(page.locator("#send")).to_be_enabled(timeout=20000)
    outcome = page.locator(f'.assistant[data-run-id="{accepted.value.json()["run_id"]}"]')
    expect(outcome.locator(".badge").first).to_have_text("查询失败")
    expect(outcome.locator(".task-result-card")).to_have_count(0)
    hotel.get_by_role("button", name="打开酒店搜索").click()
    expect(dialog.locator("[name=rooms]")).to_have_value("2")
    expect(dialog.locator("[name=check_in]")).to_have_value("")
    dialog.locator("[name=check_in]").fill("2026-12-05")
    for name, value in (("nights", "1"), ("adults", "2"), ("children", "0")):
        dialog.locator(f"[name={name}]").fill(value)
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/messages")) as booked:
        dialog.get_by_role("button", name="开始查询").dblclick()
    assert booked.value.status == 202
    results = page.locator(f'.assistant[data-run-id="{booked.value.json()["run_id"]}"] .task-result-card')
    expect(results.first).to_be_visible(timeout=20000)
    page.reload()
    expect(results.first).to_be_visible()
    expect(dialog).to_have_count(0)
    assert len(submissions) == 4 and submissions[-1]["task_type"] == "hotel_search"
    assert all(suggestion_ids) and suggestion_ids[-1] != suggestion_ids[-2]

    # A later unrelated conversation turn must retain the outcome of the old cards.
    send(page, "贵州位于中国哪个地区？")
    page.reload()
    expect(flight).to_have_attribute("data-task-state", "failed")
    expect(hotel).to_have_attribute("data-task-state", "completed")

    # The direct task entry needs the same revision check as a chat suggestion.
    page.locator(".task-switcher summary").click()
    page.locator('.task-switcher [data-task="map"]').click()
    dialog.locator("[name=origin]").select_option("guiyang-north")
    dialog.locator("[name=destination]").select_option("jiaxiu-entry")
    dialog.locator("[name=mode]").select_option("walk")
    conversation = page.evaluate("() => window.currentConversationId()")
    state_url = f"{base}/api/v2/conversations/{conversation}/state"
    before = page.request.get(state_url).json()["version"]
    peer = page.context.new_page()
    peer.goto(base + "/chat")
    assert wait_for(peer, peer, f"() => window.currentConversationId?.() === {json.dumps(conversation)}")
    send(peer, "重新开始一趟新的旅行。")
    peer.close()
    assert page.request.get(state_url).json()["version"] > before
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/messages")) as stale:
        dialog.get_by_role("button", name="开始查询").click()
    assert stale.value.status == 409, stale.value.status
    expect(dialog.locator(".task-status")).to_contain_text("已过期")
    expect(dialog.get_by_role("button", name="开始查询")).to_be_disabled()
    page.screenshot(path=out / "stale-manual-form.png")
    dialog.get_by_role("button", name="返回聊天").click()

    page.clock.fast_forward(11 * 60 * 1000)
    expect(results.first.get_by_role("button", name="选择这项")).to_be_disabled()
    expect(results.first.get_by_role("button", name="继续询问此结果")).to_be_disabled()
    expect(results.first.get_by_role("button", name="重新查询")).to_be_enabled()
    expect(results.first).to_contain_text("这组结果已过期")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base")
    parser.add_argument("browser", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    assert urlsplit(args.base).hostname == "127.0.0.1"
    args.out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=str(args.browser), args=CHROME_FLAGS)
        context = browser.new_context(service_workers="block")
        context.route("**/*", lambda route: route.continue_()
                      if route.request.url.startswith(args.base + "/") else route.abort())
        page = context.new_page()
        page.clock.install(time=CLOCK)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(args.base + "/chat")
        page.fill("#auth-username", "r11-" + uuid4().hex[:8])
        page.fill("#auth-password", uuid4().hex)
        page.click("#auth-register")
        run(page, args.out)
        assert not errors, errors
        browser.close()
    print("PASS: four forms, weather and hotel, history, cross-tab updates, HTTP 409 race and independent flight/hotel forms")


if __name__ == "__main__":
    main()
