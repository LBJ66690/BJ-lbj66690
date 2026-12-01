"""Check the workbench against the isolated local fixture; save desktop/mobile screenshots."""

import argparse
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from r12_ui_browser import CHROME_FLAGS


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
                    fill_query(dialog, kind, (date.today() + timedelta(days=3)).isoformat())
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
                field.fill((date.today() + timedelta(days=offset)).isoformat())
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
        assert not errors, errors
        browser.close()
    print("PASS: six entries, four structured forms and itinerary preview at four widths, chat history")


if __name__ == "__main__":
    main()
