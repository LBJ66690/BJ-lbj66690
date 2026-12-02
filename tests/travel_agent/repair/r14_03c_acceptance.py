"""Native Chrome click, official reverse geocoding, authenticated HTTP and SQLite."""
from contextlib import closing
import json
import re
from pathlib import Path
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
import time
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright
from r14_02a_acceptance import CHROME, ROOT, launch_args, open_form, ready, register
from r14_03a_2_isolation import free_port


def run(page, base, output, data, evidence):
    auth = register(page, base)
    original = page.request.get(base + "/chat").headers["content-security-policy"]
    form = open_form(page, "map")
    expect(form.locator(".map-status")).to_contain_text("可拖动", timeout=30000)
    frame = next(f for f in page.frames if f.url.endswith("/map-frame"))
    panel = form.locator(".click-panel")
    path = base + "/api/v2/conversations/" + page.evaluate("window.currentConversationId()") + "/state"

    def observe(response):
        tail = urlsplit(response.url).path.rsplit("/_AMapService/", 1)[-1]
        if tail in ("v3/geocode/regeo", "v3/place/text"):
            evidence["network"].append([tail, response.status, response.headers.get("x-amap-error")])
    page.on("response", observe)

    # Capture the real camera on a native wheel gesture solely to position the test viewport.
    frame.evaluate("""() => {
      const zoom = AMap.Map.prototype.zoomIn;
      AMap.Map.prototype.zoomIn = function(...args) { window.camera = this; return zoom.apply(this,args); };
    }""")
    canvas = frame.locator("#map")
    canvas.hover()
    page.mouse.wheel(0, -100)
    frame.wait_for_function("Boolean(window.camera)")
    page.evaluate("""() => {
      window.clicks = [];
      addEventListener('message', e => {
        if (e.source === document.querySelector('iframe').contentWindow &&
            ['click-start','click-address'].includes(e.data.type)) clicks.push(e.data);
      });
    }""")

    def click_at(lng, lat):
        frame.evaluate("p => camera.setZoomAndCenter(17,p,true)", [lng,lat])
        frame.wait_for_function("p => Math.abs(camera.getCenter().getLng()-p[0])<0.00003", arg=[lng,lat])
        size = canvas.bounding_box()
        canvas.click(position={"x":int(size["width"]/2), "y":int(size["height"]/2)})
        expect(panel).to_be_visible()
        coords = page.evaluate("clicks.filter(m=>m.type==='click-start').at(-1)")
        assert abs(coords["longitude"]-lng)<.00015 and abs(coords["latitude"]-lat)<.00015
        return coords

    def snapshot():
        return page.request.get(path).json()

    for side, target, action in (
        ("origin", (106.672720,26.617003), "设为上车地点"),
        ("destination", (106.719921,26.571258), "设为下车地点"),
    ):
        before = snapshot()
        coords = click_at(*target)
        expect(frame.locator(".click-pin")).to_be_visible()
        confirm = panel.get_by_role("button", name=action)
        expect(confirm).to_be_visible(timeout=15000)
        msg = page.evaluate("clicks.filter(m=>m.type==='click-address').at(-1)")
        assert msg["id"] == coords["id"] and "贵阳市" in msg["address"]["formatted_address"]
        assert msg["address"]["formatted_address"] in panel.inner_text() and before == snapshot()
        page.screenshot(path=output / (side + ".png"))
        with page.expect_response(lambda r:r.request.method=="PATCH" and r.url.endswith("map-selection")) as event:
            confirm.click()
        assert event.value.ok, event.value.status
        receipt = event.value.json()
        point = receipt["map_selection"][side]
        assert point["address"] == msg["address"]["formatted_address"] and point["confirmed_at"]
        assert point["longitude"] == coords["longitude"] and point["latitude"] == coords["latitude"]
        assert point["source"] == "amap_click" and point["coordinate_system"] == "GCJ02"
        assert "provider_id" not in point and point["point_id"].startswith("amap:click:")
        assert receipt["version"] == before["version"] + 1
        evidence[side] = {"click":coords, "geocoder":msg["address"], "saved":point}
        expect(panel).to_be_hidden()
        expect(form.locator(".map-save-status")).to_contain_text("地点已保存")

    saved = snapshot()["map_selection"]
    with closing(sqlite3.connect(data / "travel.sqlite3")) as db:
        assert json.loads(db.execute("SELECT state_json FROM conversation_state").fetchone()[0])["map_selection"] == saved
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    page.reload()
    expect(form.locator(".map-status")).to_contain_text("可拖动",timeout=30000)
    frame = next(f for f in page.frames if f.url.endswith("/map-frame"))
    for side in ("origin","destination"):
        expect(form.locator("[name="+side+"]")).to_have_value(saved[side]["point_id"])
        expect(frame.locator(".map-pin."+side)).to_be_visible(timeout=10000)
    page.screenshot(path=output/"restored.png")
    query = form.locator("#poi-keyword")
    query.fill("贵阳北站")
    query.press("Enter")
    row = form.locator(".poi-row").first
    expect(row).to_contain_text("贵阳北站",timeout=15000)
    row.get_by_role("button", name="设为起点").click()
    expect(form.locator(".map-save-status")).to_contain_text("地点已保存")
    mixed = snapshot()
    assert mixed["map_selection"]["origin"]["source"] == "amap_poi"
    assert mixed["map_selection"]["destination"]["point_id"] == saved["destination"]["point_id"]

    page.reload()
    expect(form.locator(".map-status")).to_contain_text("可拖动",timeout=30000)
    frame = next(f for f in page.frames if f.url.endswith("/map-frame"))
    canvas = frame.locator("#map")
    expect(frame.locator(".map-pin.destination")).to_be_visible(timeout=10000)
    canvas.click(position={"x":100,"y":155})
    expect(panel.get_by_role("button",name="设为上车地点")).to_be_visible(timeout=15000)
    panel.get_by_role("button",name="取消选择").click()
    expect(panel).to_be_hidden()
    assert mixed == snapshot()

    # Fail only the reverse-geocode request. Basemap, SDK and pointer events remain real.
    page.route("**/_AMapService/v3/geocode/regeo?**",lambda route:route.abort())
    canvas.click(position={"x":145,"y":175})
    expect(panel).to_contain_text("暂时无法识别地址",timeout=14000)
    expect(panel.locator("small")).to_have_text(re.compile(r"GCJ02 · -?\d+\.\d+, -?\d+\.\d+"))
    expect(panel.get_by_role("button",name="设为上车地点")).to_have_count(0)
    page.screenshot(path=output/"failure.png")
    assert mixed == snapshot()
    payload = {side:{k:v for k,v in mixed["map_selection"][side].items() if k!="confirmed_at"}
               for side in ("origin","destination")}
    payload["destination"]["address"] = "篡改地址"
    assert page.request.patch(path+"/map-selection",headers={**auth,"If-Match":f'"{mixed["version"]}"'},data=payload).status == 422
    assert mixed == snapshot()
    assert frame.evaluate("() => {try {parent.document.body;return false} catch {return true}}")
    assert page.request.get(base+"/chat").headers["content-security-policy"] == original
    form.get_by_role("button",name="返回聊天").click()
    with page.expect_response(lambda r:r.request.method=="POST" and r.url.endswith("/conversations")):
        page.locator("#new-chat").click()
    fresh = open_form(page,"map")
    for side in ("origin","destination"):
        expect(fresh.locator("[name="+side+"]")).to_have_value("")
    expect(fresh.locator(".click-panel")).to_be_hidden()
    evidence["mixed_selection"] = mixed["map_selection"]
    evidence["status"] = "PASS"


def main():
    out = ROOT / ".phase2-local/r14-03c"
    out.mkdir(parents=True,exist_ok=True)
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    started = time.monotonic()
    evidence = {"network":[], "status":"FAIL"}
    with TemporaryDirectory() as tmp:
        data = Path(tmp)
        service = subprocess.Popen(launch_args("start-local.ps1",data,port), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            ready(base,service)
            with sync_playwright() as driver:
                browser = driver.chromium.launch(executable_path=str(CHROME))
                evidence["chrome"] = browser.version
                ctx = browser.new_context(viewport={"width":1440,"height":980},service_workers="block")
                ctx.route("**/*",lambda route:route.continue_())
                run(ctx.new_page(),base,out,data,evidence)
                browser.close()
        finally:
            stop = subprocess.run(launch_args("stop-local.ps1",data,port),capture_output=True,timeout=30)
            evidence["elapsed_s"] = round(time.monotonic()-started,2)
            (out/"click-evidence.json").write_text(json.dumps(evidence,ensure_ascii=False,indent=2),encoding="utf8")
            assert service.wait(timeout=25) == stop.returncode == 0
    print(evidence["status"],evidence["elapsed_s"])


if __name__ == "__main__":
    main()
