"""Check the workbench against the isolated local fixture; save desktop/mobile screenshots."""

import argparse
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from r12_ui_browser import CHROME_FLAGS, CLOCK


def fill_query(dialog, kind, day):
    values = {
        "rail": {"date": day, "origin_city": "上海", "origin": "shanghai-hongqiao",
                 "destination_city": "贵阳", "destination": "guiyang-north", "adults": 2, "children": 0},
        "flight": {"origin": "上海", "destination": "贵阳", "depart_date": day, "adults": 2},
        "hotel": {"place_id": "guiyang", "check_in": day, "nights": 2, "adults": 2, "children": 1,
                  "child_ages": "7", "rooms": 1},
        "map": {"origin": "guiyang-north", "destination": "jiaxiu-entry", "mode": "car"},
    }[kind]
    for name, value in values.items():
        field = dialog.locator(f'[name="{name}"]')
        if field.evaluate("el => el.tagName") == "SELECT":
            field.select_option(value=str(value))
        else:
            field.fill(str(value))
    return values


def check_width(page):
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), page.viewport_size
    dialog = page.locator("dialog[open]")
    if dialog.count():
        assert dialog.evaluate("(el) => el.scrollWidth <= el.clientWidth + 1 && el.getBoundingClientRect().right <= innerWidth")


def check_tasks(page, out):
    home = page.locator("#empty")
    expect(home).to_be_visible()
    kinds = ["chat", "rail", "flight", "hotel", "map", "itinerary"]
    assert set(home.locator("[data-task]").evaluate_all("(items) => items.map(el => el.dataset.task)")) == set(kinds)
    for width, height in [(1440, 900), (820, 1180), (390, 844), (320, 640)]:
        page.set_viewport_size({"width": width, "height": height})
        page.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
        check_width(page)
        if width in (390, 1440):
            page.screenshot(path=out / f"home-{width}.png")
        for kind in kinds:
            entry = home.locator(f'[data-task="{kind}"]')
            entry.click()
            if kind == "chat":
                expect(page.locator("#input")).to_be_focused()
                continue
            dialog = page.locator("dialog[open]")
            expect(dialog).to_be_visible()
            dialog.locator(".task-fields input, .task-fields select").first.wait_for()
            check_width(page)
            if kind != "itinerary":
                query = dialog.get_by_role("button", name="开始查询")
                if width == 1440:
                    query.click()
                    assert dialog.locator(":invalid").count()
                    fill_query(dialog, kind, (CLOCK.date() + timedelta(days=3)).isoformat())
                    if kind == "map":
                        modes = dialog.locator("[name=mode] option").evaluate_all("rows=>rows.map(r=>r.value)")
                        assert modes == ["car", "walk"]
                if (width, kind) in [(390, "map"), (1440, "hotel")]:
                    page.screenshot(path=out / f"{kind}-{width}.png")
                dialog.get_by_role("button", name="返回聊天").click()
                continue
            if width == 1440:
                dialog.get_by_role("button", name="带入聊天").click()
                assert dialog.locator(":invalid").count()
            fields = dialog.locator("input[type=text][required]")
            for field in fields.all():
                field.fill("贵阳北站" if field.get_attribute("name") == "origin" else "甲秀楼")
            for field in dialog.locator('input[type=date]').all():
                offset = 3 if field.get_attribute("name") == "checkOut" else 2
                field.fill((CLOCK.date() + timedelta(days=offset)).isoformat())
            dialog.get_by_role("button", name="查看静态示例").click()
            expect(dialog.locator(".task-sample")).to_contain_text("未进行实时查询")
            check_width(page)
            if width == 390 and kind == "map":
                page.screenshot(path=out / "map-390.png")
            if width == 1440 and kind == "hotel":
                page.screenshot(path=out / "hotel-1440.png")
            dialog.get_by_role("button", name="带入聊天").click()
            expect(page.locator("#input")).to_be_focused()
            assert "甲秀楼" in page.locator("#input").input_value()
            page.locator("#input").fill("")


def check_route_actions(page, out):
    """Real UI, isolated provider fixture, no remote SDK or external queries."""
    page.set_viewport_size({"width": 390, "height": 844})
    page.locator(".task-switcher summary").click()
    page.locator('.task-switcher [data-task="map"]').click()
    dialog = page.locator("dialog[open]")
    expect(dialog.locator(".map-status")).to_contain_text("未配置")
    expect(dialog.locator(".map-canvas")).to_be_hidden()
    for text, point, action in [("贵阳北站", "guiyang-north", "设为起点"),
                                ("浮玉桥", "jiaxiu-entry", "设为终点")]:
        dialog.locator("#map-search").fill(text)
        dialog.locator(f'[data-place-id="{point}"]').click()
        dialog.get_by_role("button", name=action).click()
    swap = dialog.get_by_role("button", name="交换起终点")
    swap.click()
    expect(dialog.locator("[name=origin]")).to_have_value("jiaxiu-entry")
    swap.click()
    dialog.get_by_role("button", name="清空选择").click()
    expect(dialog.locator("[name=origin]")).to_have_value("")
    expect(dialog.locator("[name=destination]")).to_have_value("")
    fill_query(dialog, "map", "")
    dialog.locator("[name=mode]").select_option("walk")
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/messages")) as pending:
        dialog.get_by_role("button", name="开始查询").click()
    request = pending.value.request.post_data_json
    assert pending.value.status == 202 and request["task_request"]["parameters"]["mode"] == "walk"
    # The workbench returns to the chat document after the durable receipt.
    runs_url = pending.value.url.removesuffix("/messages") + "/runs"
    run = next(row["run_id"] for row in page.request.get(runs_url).json()["items"]
               if row["client_request_id"] == request["client_request_id"])
    result = page.locator(f'[data-run-id="{run}"] .task-result-card').first
    expect(result).to_contain_text("步行")
    result.locator("details summary").click()
    expect(result).to_contain_text("不是导航路径")
    page.screenshot(path=out / "fixture-route-action-390.png")
    result.get_by_role("button", name="选择这项").click()
    expect(result.get_by_role("button", name="已选择")).to_be_visible()
    page.reload()
    expect(result.get_by_role("button", name="已选择")).to_be_visible()
    result.get_by_role("button", name="继续询问此结果").click()
    composer = page.locator("#input")
    composer.fill(composer.input_value() + "走过去多久？")
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/messages")) as ask:
        page.locator("#send").click()
    action = ask.value.request.post_data_json["result_action"]
    assert action["action"] == "ask" and action["query_id"] == run and action["candidate_id"]
    expect(page.locator("#send")).to_be_enabled(timeout=20000)
    result.get_by_role("button", name="重新查询").click()
    expect(page.locator(".task-result-card")).to_have_count(2, timeout=20000)
    result.get_by_role("button", name="返回任务入口").click()
    expect(page.locator(".task-switcher")).to_have_attribute("open", "")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", help="Loopback URL of the isolated fixture server")
    parser.add_argument("browser", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    assert urlsplit(args.base).hostname == "127.0.0.1"
    args.out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=str(args.browser), args=CHROME_FLAGS)
        context = browser.new_context(viewport={"width": 1440, "height": 900}, service_workers="block")
        context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(args.base + "/") else route.abort())
        page = context.new_page()
        page.clock.install(time=CLOCK)
        errors = []
        messages = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("request", lambda req: messages.append(req.url) if req.method == "POST" and req.url.endswith("/messages") else None)
        page.goto(args.base + "/chat")
        page.fill("#auth-username", "r13-" + uuid4().hex[:8])
        page.fill("#auth-password", uuid4().hex)
        page.click("#auth-register")
        check_tasks(page, args.out)
        assert not messages, "Task previews sent a message"
        page.set_viewport_size({"width": 1440, "height": 900})
        page.fill("#input", "贵州位于中国哪个地区？")
        page.click("#send")
        expect(page.locator("#log")).to_contain_text("中国西南", timeout=15000)
        expect(page.locator("#empty")).to_be_hidden()
        page.reload()
        expect(page.locator("#log")).to_contain_text("中国西南")
        expect(page.locator("#empty")).to_be_hidden()
        page.screenshot(path=args.out / "conversation-1440.png")
        page.locator(".task-switcher summary").click()
        page.locator('.task-switcher [data-task="map"]').click()
        expect(page.locator("dialog[open] h2")).to_have_text("地图与路线")
        page.get_by_role("button", name="返回聊天").click()
        expect(page.locator("#log")).to_contain_text("中国西南")
        assert len(messages) == 1
        check_route_actions(page, args.out)
        assert not errors, errors
        browser.close()
    print("PASS: six entries, four structured forms and itinerary preview at four widths, chat history")


if __name__ == "__main__":
    main()
