"""Exercise all four chat entry points using the existing isolated Chrome fixture."""
import json
import sys
from pathlib import Path
from urllib.parse import urlsplit

def check_width(page):
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), page.viewport_size


def check_edition(browser, base, edition, out):
    from playwright.sync_api import expect
    query = "" if edition == "original" else "?edition=" + edition
    context = browser.new_context(viewport={"width": 1440, "height": 810}, service_workers="block")
    errors = []
    external = []
    def route_request(route):
        if route.request.url.startswith(base + "/"):
            return route.continue_()
        external.append(route.request.url)
        route.abort()
    context.route("**/*", route_request)
    page = context.new_page()
    page.set_default_timeout(6500)
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda msg: errors.append(msg.text) if "Content Security Policy" in msg.text else None)
    page.goto(base + "/frontends")
    link = page.locator(f'a[href="/chat{query}"]')
    expect(page.locator("nav a")).to_have_count(4)
    link.click()
    expect(page.locator("#auth")).to_be_visible()
    assert page.locator("html").get_attribute("data-edition") == (None if not query else edition)
    assert page.evaluate("Boolean(window.gsap?.timeline)") == (edition == "gsap")
    page.screenshot(path=out / f"{edition}-auth.png", animations="disabled")
    page.locator("#auth-username").fill("preview-" + edition)
    page.locator("#auth-password").fill("local-preview-account")
    page.locator("#auth-register").click()
    home = page.locator("#empty")
    expect(home).to_be_visible()
    expect(home.locator("[data-task]")).to_have_count(6)
    # Take comparable images with all entrances at rest.
    page.emulate_media(reduced_motion="reduce")
    page.screenshot(path=out / f"{edition}-desktop.png", animations="disabled")
    if query:
        expect(page.locator("#manual-skill")).to_be_hidden()
        expect(page.locator(".topbar .task-switcher")).to_have_count(0)
    for width, height in ((1440, 810), (390, 844), (320, 640)):
        page.set_viewport_size({"width": width, "height": height})
        check_width(page)
        if width == 390:
            page.screenshot(path=out / f"{edition}-mobile.png", animations="disabled")
        def choose(task):
            if query:
                menu = page.locator("#composer .task-switcher")
                menu.locator("summary").click()
                menu.locator(f'[data-task="{task}"]').click()
            else:
                home.locator(f'[data-task="{task}"]').click()
        choose("chat")
        expect(page.locator("#input")).to_be_focused()
        for task in ("flight", "hotel", "rail", "itinerary"):
            choose(task)
            dialog = page.locator("dialog[open]")
            expect(dialog.locator(".task-fields input, .task-fields select").first).to_be_visible()
            assert dialog.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
            if width == 1440 and task == "hotel":
                page.screenshot(path=out / f"{edition}-hotel.png")
            dialog.get_by_role("button", name="返回聊天").click()
            expect(dialog).to_have_count(0)
        if query:
            page.locator(".effort-picker summary").click()
            slider = page.get_by_role("slider", name="思考程度")
            slider.press("Home")
            if width == 1440:
                track = slider.bounding_box()
                y = track["y"] + track["height"] / 2
                page.mouse.move(track["x"] + 8, y)
                page.mouse.down()
                page.mouse.move(track["x"] + track["width"] - 5, y, steps=8)
                page.mouse.up()
                expect(page.locator("#reasoning-effort")).to_have_value("max")
                slider.press("Home")
            slider.press("ArrowRight")
            slider.press("ArrowRight")
            expect(page.locator("#reasoning-effort")).to_have_value("medium")
            expect(slider).to_have_attribute("aria-valuetext", "中 · medium")
            check_width(page)
            slider.press("Escape")
            page.locator("#composer .task-switcher summary").click()
            page.get_by_role("button", name="查天气", exact=True).click()
            expect(page.locator("#manual-skill")).to_have_value("weather")
            page.locator(".active-shortcut").click()
            expect(page.locator("#manual-skill")).to_have_value("")
    choose("map")
    expect(page).to_have_url(base + "/map-workspace" + query)
    dialog = page.locator("dialog[open]")
    expect(dialog.locator(".map-form")).to_be_visible()
    check_width(page)
    dialog.get_by_role("button", name="返回聊天").click()
    expect(page).to_have_url(base + "/chat" + query)
    if query:
        expect(page.locator(".effort-picker summary")).to_have_text("思考 · 中")
    page.locator("#input").fill("贵州位于中国哪个地区？")
    with page.expect_request(lambda req: req.method == "POST" and req.url.endswith("/messages")) as sent:
        page.locator("#send").click()
    if query:
        assert sent.value.post_data_json["reasoning_effort"] == "medium"
    expect(page.locator("#log")).to_contain_text("中国西南", timeout=15000)
    page.reload()
    expect(page.locator("#log")).to_contain_text("中国西南")
    page.set_viewport_size({"width": 1440, "height": 810})
    if query:
        page.locator(".effort-picker summary").click()
    page.screenshot(path=out / f"{edition}-conversation.png", animations="disabled")
    assert not errors, errors
    assert not external, external
    context.close()


def run(base, chrome, out):
    from playwright.sync_api import sync_playwright
    from r12_ui_browser import CHROME_FLAGS
    assert urlsplit(base).hostname == "127.0.0.1"
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, args=CHROME_FLAGS)
        for edition in ("original", "creek", "gsap", "react-bits", "taste"):
            check_edition(browser, base, edition, out)
            print("PASS", edition, flush=True)
        browser.close()


if __name__ == "__main__":
    if len(sys.argv) == 4:
        run(sys.argv[1], sys.argv[2], Path(sys.argv[3]))
    else:
        from time import strftime
        root = Path(__file__).resolve().parents[3]
        sys.path.insert(0, str(root))
        from scripts.travel_agent import run_repair_ui_fixture as fixture
        fixture.BROWSER_CHECKS = Path(__file__).resolve()
        out = root / ".phase2-local" / "frontend-editions" / strftime("%Y%m%d-%H%M%S")
        out.mkdir(parents=True)
        evidence = fixture.run(Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
                               fixture.DRIVER.resolve(), out)
        evidence.pop("cases")  # Those case names belong to the original R12 driver.
        (out / "summary.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")
        print(out, (out / "browser.log").read_text(encoding="utf-8"))
        assert evidence["worker_exit_code"] == 0 and evidence["service_stopped"] and evidence["temporary_data_removed"]
