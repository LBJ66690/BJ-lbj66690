"""Browser-only map component regression with a local AMap SDK double; no provider calls."""
import argparse
from pathlib import Path
from uuid import uuid4
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from r12_ui_browser import CHROME_FLAGS

ROOT = Path(__file__).resolve().parents[3]
MAP_DIR = ROOT / "frontend" / "chat" / "tasks" / "map"
BASE = "http://127.0.0.1:8769"
FAKE_SDK = """
window.record = { converted: [], markers: [], lines: [], destroy: 0, loads: 0, controls: [] };
window.AMap = {
  convertFrom(batch, type, cb) {
    if (type !== 'gps') throw Error(type);
    record.converted.push(...batch);
    cb('complete', {locations: batch.map(([x,y]) => [x+.003,y-.002])});
  },
  Scale: class {}, ToolBar: class {},
  Map: class {
    addControl(control) {record.controls.push(control);}
    on(type, handler) { if (type === 'complete') setTimeout(handler); }
    add() {} setFitView() {} setZoomAndCenter() {} resize() {}
    destroy() {record.destroy++;}
  },
  Marker: class {
    constructor(opts) { Object.assign(this, opts); record.markers.push(this); }
    on(type, handler) { this.clicked = handler; }
    setTitle(v) {this.title=v;} hide() {this.hidden=true;} show() {this.hidden=false;}
    getPosition() {return this.position;}
  },
  Polyline: class {constructor(opts) {record.lines.push(opts);}}
};
window.AMapLoader = {load(options) {
  if (options.version !== '2.0' || options.plugins.length !== 2 ||
      !window._AMapSecurityConfig.serviceHost.endsWith('/_AMapService')) throw Error('loader options');
  record.loads++;
  return Promise.resolve(window.AMap);
}};
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("browser", type=Path)
    args = parser.parse_args()
    with sync_playwright() as driver:
        browser = driver.chromium.launch(executable_path=str(args.browser), args=CHROME_FLAGS)
        context = browser.new_context(viewport={"width": 390, "height": 844}, service_workers="block")
        for mode in ("disabled", "failed", "enabled"):
            page = context.new_page()
            errors, loads = [], []
            page.on("pageerror", lambda exc: errors.append(str(exc)))

            def resource(route):
                url = urlsplit(route.request.url)
                if url.hostname == "webapi.amap.com":
                    loads.append(url.path)
                    if mode == "failed":
                        route.abort()
                    else:
                        route.fulfill(body=FAKE_SDK, content_type="text/javascript")
                elif url.hostname == "127.0.0.1" and url.path == "/":
                    route.fulfill(body='<link rel="stylesheet" href="/map.css"><form><div id="fields"></div></form><div id="log"></div>', content_type="text/html")
                elif url.hostname == "127.0.0.1" and url.path == "/map.css":
                    route.fulfill(body=(MAP_DIR / "map.css").read_bytes(), content_type="text/css")
                elif url.hostname == "127.0.0.1" and url.path[1:] in ("map-panel.js", "map-route.js", "map-provider.js"):
                    route.fulfill(body=(MAP_DIR / url.path[1:]).read_bytes(), content_type="text/javascript")
                else:
                    route.abort()

            page.route("**/*", resource)
            page.goto(BASE)
            page.evaluate("""async ([enabled,key]) => {
              const mod = await import('/map-panel.js');
              const place = (id,label,x,y) => ({id,label,kind:'station',region:'贵阳',address:'车站地址',
                coordinates:{system:'WGS84',longitude:x,latitude:y}});
              const a=place('a','贵阳北站',106.67,26.62), b=place('b','贵阳东站',106.74,26.67);
              a.aliases=['北站别名'];
              window.opts = {places:[a,b], map_places:[a,b,{id:'c',label:'未测绘景区',kind:'poi',region:'铜仁'}],
                map_config:{enabled,browser_key:key,service_host:'/_AMapService',api_version:'2.0'}};
              window.api = async () => opts;
              window.dispose = mod.buildMapPanel(document.querySelector('#fields'),opts);
            }""", [mode != "disabled", uuid4().hex])
            status = page.locator(".map-status")
            if mode == "enabled":
                expect(status).to_contain_text("点击地点标记")
                assert page.evaluate("record.markers.length") == 2
                assert page.evaluate("record.controls.length") == 2
                assert page.evaluate("record.converted[0]") == [106.67, 26.62]
                assert page.evaluate("record.markers[0].position[0] !== record.converted[0][0]")
                page.evaluate("record.markers[0].clicked()")
            else:
                expect(status).to_contain_text("暂不可用" if mode == "failed" else "未配置")
                page.locator('.map-place[data-place-id="a"]').click()
            page.get_by_role("button", name="设为起点").click()
            page.locator('.map-place[data-place-id="b"]').click()
            page.get_by_role("button", name="设为终点").click()
            page.get_by_role("button", name="交换起终点").click()
            expect(page.locator('[name="origin"]')).to_have_value("b")
            expect(page.locator('[name="destination"]')).to_have_value("a")
            page.get_by_role("button", name="清空选择").click()
            expect(page.locator('[name="origin"]')).to_have_value("")
            page.locator("#map-search").fill("北站别名")
            expect(page.locator(".map-place")).to_have_count(1)
            expect(page.locator(".map-place")).to_contain_text("贵阳北站")
            page.locator("#map-search").fill("")
            page.locator("#map-region").select_option("铜仁")
            page.locator('.map-place[data-place-id="c"]').click()
            expect(page.get_by_role("button", name="设为起点")).to_be_disabled()
            if mode == "enabled":
                page.evaluate("dispose()")
                assert page.evaluate("record.destroy") == 1
                page.evaluate("""async () => {
                  const {routeMap}=await import('/map-route.js');
                  routeMap(document.querySelector('#log'), {origin:opts.places[0],destination:opts.places[1]});
                }""")
                page.get_by_text("查看路线位置").click()
                expect(page.locator(".map-result .map-status")).to_contain_text("位置示意")
                assert page.evaluate("record.lines[0].strokeStyle") == "dashed"
                page.get_by_text("查看路线位置").click()
                page.wait_for_function("record.destroy === 2")
            else:
                page.evaluate("dispose()")
            assert loads == ([] if mode == "disabled" else ["/loader.js"])
            if mode == "enabled":
                assert page.evaluate("record.loads") == 1
            assert not errors, errors
            page.close()
        browser.close()
    print("PASS: no key, SDK load error, SDK initialization and GPS conversion, marker selection, swap, reset and cleanup (offline double)")


if __name__ == "__main__":
    main()
