"""Real Chrome, SQLite, local HTTP and official AMap workspace acceptance."""
import json
import os
import sqlite3
import re
import subprocess
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright

from r14_02a_acceptance import CHROME, ROOT, launch_args, open_form, ready, register
from r14_03a_2_isolation import free_port, wait_for


def exercise(browser, port, output, data):
    base, map_origin = f"http://127.0.0.1:{port}", f"http://localhost:{port}"
    ctx = browser.new_context(viewport={"width": 1440, "height": 980}, service_workers="block")
    ctx.route("**/*", lambda route: route.continue_())
    page = ctx.new_page()
    tiles, proxy, errors, wheel_checks = [], [], [], []
    phase = "guiyang"

    def network(response):
        url = urlsplit(response.url)
        headers = response.headers
        mime = headers.get("content-type", "")
        if re.fullmatch(r"webrd0[1-4]\.is\.autonavi\.com", url.hostname or "") and url.path == "/appmaptile":
            tiles.append({"phase": phase, "host": url.hostname, "path": url.path,
                          "z": parse_qs(url.query).get("z", [None])[0], "status": response.status, "type": mime})
        if url.hostname == "localhost" and "/_AMapService/" in url.path:
            proxy.append({"path": url.path.split("/_AMapService/", 1)[1], "status": response.status})

    page.on("response", network)
    page.on("pageerror", lambda error: errors.append(error.name))
    page.add_init_script("""window.mapSecurity=[];
      document.addEventListener('securitypolicyviolation', event => window.mapSecurity.push({
        directive:event.effectiveDirective, uri:event.blockedURI.split('?')[0], line:event.lineNumber}));""")
    auth = register(page, base)
    original = page.request.get(base + "/chat").headers["content-security-policy"]
    assert "frame-src" not in original and "'unsafe-eval'" not in original
    assert page.request.get(base + "/static/tasks/map/workbench.html").status == 404
    assert page.request.get(map_origin + "/chat").status == 404
    assert page.request.get(map_origin + "/bad/_AMapService/v3/log/init").status == 403
    account = page.request.get(base + "/api/v2/auth/me").json()["id"]
    page.evaluate("""() => {
      localStorage.setItem('r1403a3_private','chat');
      document.cookie='r1403a3_private=chat; Path=/; SameSite=Strict';
    }""")
    checks = {}
    for kind, title in (("flight", "航班查询"), ("rail", "火车票查询"), ("hotel", "酒店搜索"), ("itinerary", "行程规划")):
        other = open_form(page, kind)
        expect(other.locator("h2")).to_have_text(title)
        expect(page).to_have_url(base + "/chat")
        expect(other.locator("iframe")).to_have_count(0)
        assert page.request.get(base + "/chat").headers["content-security-policy"] == original
        other.get_by_role("button", name="返回聊天").click()
        expect(other).to_have_count(0)
    checks["normal_chat_and_non_map_form_csp"] = True

    def open_map():
        form = open_form(page, "map")
        expect(page).to_have_url(base + "/map-workspace")
        expect(form.locator(".map-status")).to_contain_text("可拖动", timeout=25000)
        frame = page.frame(url=map_origin + "/map-frame")
        assert frame and page.locator(".map-canvas iframe").count() == 1
        scripts = frame.evaluate("""() => [...document.scripts].filter(s=>s.src.startsWith('https://webapi.amap.com/maps?')).length""")
        assert scripts == 1
        frame.evaluate("""() => {
          for (const key of ['zoomIn','zoomOut']) {
            const action = AMap.Map.prototype[key];
            AMap.Map.prototype[key] = function(...args) {
              window.probeMap = this;
              window.zoomBefore = this.getZoom();
              return action.apply(this,args);
            };
          }
        }""")
        return form, frame

    def go_back(form):
        form.get_by_role("button", name="返回聊天").click()
        expect(page).to_have_url(base + "/chat")
        expect(page.locator("#app")).to_be_visible()

    def conversation():
        return page.evaluate("() => window.currentConversationId()")

    def save(form):
        with page.expect_response(lambda res: res.request.method == "PATCH" and res.url.endswith("/state/map-selection")) as event:
            form.get_by_role("button", name="保存地点").click()
        assert event.value.ok
        expect(form.locator(".map-save-status")).to_contain_text("地点已保存")
        return event.value.json()["map_selection"]

    def good_tiles():
        return [t for t in tiles if t["phase"] == phase and t["status"] == 200 and t["type"].startswith("image/png")]

    def more_tiles(count):
        for _ in range(100):
            if len(good_tiles()) > count:
                return
            page.wait_for_timeout(100)
        raise AssertionError(f"No new AMap PNG after {phase} input")

    def wheel(frame, delta):
        iframe = page.locator(".map-canvas iframe")
        box = iframe.bounding_box()
        assert box["height"] > 300 and box["width"] > 300
        page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        page.mouse.wheel(0, delta)
        sign = ">" if delta < 0 else "<"
        assert wait_for(page, frame, f"() => window.probeMap && window.probeMap.getZoom() {sign} window.zoomBefore")
        page.wait_for_timeout(850)
        values = frame.evaluate("() => [zoomBefore, probeMap.getZoom(), ...probeMap.getCenter().toArray()]")
        wheel_checks.append({"phase": phase, "delta": delta, "before": values[0], "after": values[1], "center": values[2:]})

    with page.expect_response(lambda response: response.request.method == "POST" and
                              response.url.endswith("/conversations")) as created:
        page.locator("#new-chat").click()
    first = created.value.json()["id"]
    assert wait_for(page, page, f"() => window.currentConversationId?.() === '{first}'")
    page.locator("#input").fill("尚未发出的聊天草稿")
    page.locator("#trip-conditions summary").click()
    page.locator("#trip-conditions-fields [name=destination]").fill("贵阳未发送条件")
    form, frame = open_map()
    more_tiles(0)
    form.locator("[name=origin]").select_option("guiyang-north")
    pin_a = frame.locator(".map-pin.origin")
    expect(pin_a).to_be_visible(timeout=12000)
    page.wait_for_timeout(1250)
    before_zoom = {tile["z"] for tile in good_tiles()}
    wheel(frame, -120)
    wheel(frame, 120)
    assert len({tile["z"] for tile in good_tiles()} - before_zoom) >= 1
    checks["guiyang_native_wheel_both_directions"] = True
    viewport = page.locator(".map-canvas iframe")
    box = viewport.bounding_box()
    pin_before = pin_a.bounding_box()
    page.mouse.move(box["x"] + box["width"]/2 + 75, box["y"] + box["height"]/2 + 30)
    page.mouse.down()
    page.mouse.move(box["x"] + box["width"]/2 + 165, box["y"] + box["height"]/2 + 65, steps=10)
    page.mouse.up()
    page.wait_for_timeout(850)
    assert pin_a.bounding_box()["x"] != pin_before["x"]
    checks["native_drag"] = True
    toolbar = frame.locator(".amap-toolbar").first.bounding_box()
    tile_count = len(good_tiles())
    page.mouse.click(toolbar["x"] + toolbar["width"]/2, toolbar["y"] + toolbar["height"]/4)
    more_tiles(tile_count)
    checks["toolbar_zoom"] = True
    form.locator("[name=destination]").select_option("jiaxiu-entry")
    pin_b = frame.locator(".map-pin.destination")
    expect(pin_b).to_be_visible(timeout=10000)
    assert pin_a.evaluate("x=>getComputedStyle(x).backgroundColor") != pin_b.evaluate("x=>getComputedStyle(x).backgroundColor")
    page.wait_for_timeout(1000)
    pin_a.click()
    expect(pin_a).to_have_attribute("aria-pressed", "true")
    saved = save(form)
    assert saved["active_point_id"] == "guiyang-north"
    checks["two_distinct_markers_and_parent_save"] = True
    frame.evaluate("""origin => parent.postMessage({type:'marker-click',revision:0,
        point_id:'jiaxiu-entry'},origin)""", base)
    page.evaluate("() => window.postMessage({type:'marker-click',revision:4,point_id:'jiaxiu-entry'},location.origin)")
    page.wait_for_timeout(350)
    expect(pin_a).to_have_attribute("aria-pressed", "true")
    expect(form.get_by_role("button", name="保存地点")).to_be_disabled()
    checks["malformed_or_stale_message_rejected"] = True
    viewport.screenshot(path=output / "workspace-guiyang.png")
    page.screenshot(path=output / "workspace-full.png", full_page=True)

    map_state = f"{base}/api/v2/conversations/{first}/state/map-selection"
    security = frame.evaluate("""async ({chat, stateURL}) => {
      const blocked = read => { try { read(); return false; } catch(e) {return e.name==='SecurityError';} };
      const denied = async (url, method) => { try {
        await fetch(url,{method,credentials:'include',body:'{}'}); return false;
      } catch(e) { return e.name==='TypeError'; } };
      return {cookie:!document.cookie, storage:localStorage.getItem('r1403a3_private')===null,
        dom:blocked(()=>parent.document.body), parentCookie:blocked(()=>parent.document.cookie),
        parentStorage:blocked(()=>parent.localStorage), chatWrite:await denied(chat,'POST'),
        stateWrite:await denied(stateURL,'PATCH')};
    }""", {"chat": base + "/api/v2/trips", "stateURL": map_state})
    assert all(security.values())
    assert not any(c["name"] in {"travel_session", "r1403a3_private"} for c in ctx.cookies(map_origin))
    assert page.request.patch(map_state, headers={**auth, "Origin": map_origin, "If-Match": '"1"'}, data={}).status == 403
    csp_events = frame.evaluate("() => window.mapSecurity")
    assert not any(e["directive"].startswith("script-src") and e["uri"] in {"inline", "eval"} for e in csp_events)
    assert page.request.get(base + "/chat").headers["content-security-policy"] == original
    checks["cookie_dom_storage_write_and_chat_csp"] = True

    phase = "reopen"
    go_back(form)
    expect(page.locator("#input")).to_have_value("尚未发出的聊天草稿")
    expect(page.locator("#trip-conditions-fields [name=destination]")).to_have_value("贵阳未发送条件")
    form, frame = open_map()
    assert frame.locator(".map-pin.origin").count() <= 1
    expect(frame.locator(".map-pin.destination")).to_be_visible(timeout=12000)
    expect(form.locator("[name=origin]")).to_have_value("guiyang-north")
    expect(form.locator("[name=destination]")).to_have_value("jiaxiu-entry")
    more_tiles(0)
    page.reload()
    expect(page.locator(".map-status")).to_contain_text("可拖动", timeout=25000)
    expect(page.locator("[name=destination]")).to_have_value("jiaxiu-entry")
    checks["close_reopen_refresh_and_restore"] = True

    go_back(form)
    page.locator("#new-chat").click()
    assert wait_for(page, page, f"() => window.currentConversationId?.() !== '{first}'")
    another = conversation()
    assert another != first and another
    phase = "qingyan"
    form, frame = open_map()
    expect(form.locator("[name=origin]")).to_have_value("")
    expect(form.locator("[name=destination]")).to_have_value("")
    form.locator("[name=origin]").select_option("qingyan-north-gate")
    expect(frame.locator(".map-pin.origin")).to_be_visible(timeout=12000)
    page.wait_for_timeout(1300)
    wheel(frame, -120)
    wheel(frame, 120)
    wheel(frame, 120)
    assert len({tile["z"] for tile in good_tiles()}) >= 3
    viewport.screenshot(path=output / "workspace-qingyan.png")
    go_back(form)

    phase = "retry"
    loader = "https://webapi.amap.com/loader.js"
    page.route(loader, lambda route: route.abort(), times=1)
    form = open_form(page, "map")
    retry = form.get_by_role("button", name="重新加载地图")
    expect(retry).to_be_visible(timeout=25000)
    expect(form.locator("iframe")).to_have_count(0)
    retry.click()
    expect(form.locator(".map-status")).to_contain_text("可拖动", timeout=25000)
    expect(form.locator("iframe")).to_have_count(1)
    checks["iframe_failure_retry"] = True
    form.get_by_role("button", name="保留草稿").click()
    expect(form.locator("[name=origin]")).to_have_value("qingyan-north-gate")
    ctx.set_offline(True)
    form.get_by_role("button", name="保存地点").click()
    expect(form.locator(".map-save-status")).to_contain_text("当前地点已保留")
    expect(form.locator("[name=origin]")).to_have_value("qingyan-north-gate")
    ctx.set_offline(False)
    qingyan = save(form)
    assert qingyan["origin"]["point_id"] == "qingyan-north-gate"
    checks["real_offline_then_save_and_conversation_isolation"] = True
    go_back(form)
    page.locator("#logout").click()
    expect(page.locator("#auth-login")).to_be_visible()
    register(page, base)
    assert page.request.get(base + "/api/v2/auth/me").json()["id"] != account
    form, frame = open_map()
    expect(form.locator("[name=origin]")).to_have_value("")
    expect(frame.locator(".map-pin")).to_have_count(0)
    checks["account_switch"] = True
    peer = ctx.new_page()
    peer.goto(base + "/chat")
    expect(peer.locator("#app")).to_be_visible()
    peer.locator("#logout").click()
    register(peer, base)
    expect(page.locator("#map-workbench-entry #status")).to_contain_text("登录状态已变更")
    expect(page.locator("#map-workbench iframe")).to_have_count(0)
    checks["cross_tab_account_change_destroys_old_iframe"] = True
    with closing(sqlite3.connect((data / "travel.sqlite3").as_uri() + "?mode=ro", uri=True)) as database:
        assert database.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        for conversation_id, receipt in ((first, saved), (another, qingyan)):
            current = database.execute("SELECT state_json FROM conversation_state WHERE conversation_id=?",
                                       (conversation_id,)).fetchone()
            assert json.loads(current[0])["map_selection"] == receipt
    checks["sqlite_map_selection_receipts"] = True
    assert not errors, errors
    assert {r["path"] for r in proxy if r["status"] == 200} == {"v3/log/init", "v3/assistant/coordinate/convert"}
    ctx.close()
    return {"status": "PASS", "chrome": browser.version, "checks": checks, "security": security,
            "violations": csp_events, "tiles": tiles, "proxy": proxy, "wheel": wheel_checks, "page_errors": errors}


def main():
    port = free_port()
    output = ROOT / ".phase2-local/r14-03a-3"
    output.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "MAAS_API_KEY": " ", "RADEON_API_KEY": " "}
    with TemporaryDirectory(prefix="amap-workbench-") as directory:
        data = Path(directory)
        service = subprocess.Popen(launch_args("start-local.ps1", data, port), cwd=ROOT, env=env,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            ready(f"http://127.0.0.1:{port}", service)
            with sync_playwright() as driver:
                browser = driver.chromium.launch(executable_path=str(CHROME))
                result = exercise(browser, port, output, data)
                browser.close()
            (output / "workspace-network.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f'PASS {len(result["checks"])} browser groups and {len(result["tiles"])} tile responses', flush=True)
        finally:
            stop = subprocess.run(launch_args("stop-local.ps1", data, port), cwd=ROOT, env=env,
                                  capture_output=True, timeout=30)
            assert service.wait(timeout=25) == stop.returncode == 0


if __name__ == "__main__":
    main()
