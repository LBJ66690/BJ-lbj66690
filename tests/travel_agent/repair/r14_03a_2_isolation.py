"""R14-03A-2 real Chrome lab. Separate host, temporary servers, no app routes added."""
import json
from base64 import b64encode
from hashlib import sha256
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic
from urllib.parse import urlsplit, parse_qsl

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
CASES = ("A", "B", "C", "D", "E", "F")
SDK_STYLE_HASH = "sha256-1gVIG4aTDLDD8S61E9bq6qJJZSWqYTdMiqmwLw6vCk0="
RASTER_SOURCES = " ".join(f"https://webrd0{index}.is.autonavi.com/appmaptile" for index in range(1, 5))
INIT = """
const finite = (x, max) => typeof x === 'number' && Number.isFinite(x) && Math.abs(x) <= max;
const pair = x => Array.isArray(x) && x.length === 2 && finite(x[0],180) && finite(x[1],90);
const keys = (x, list) => x && typeof x === 'object' &&
 Object.keys(x).length === list.length && list.every(k => Object.hasOwn(x,k));
const bounded = (x,n) => typeof x === 'string' && x.length <= n;
const size = x => new TextEncoder().encode(JSON.stringify(x)).length;
"""
CHILD = INIT + """
const parentOrigin = __PARENT__;
const state = window.lab = { rejected: 0, accepted: 0, complete: false, markerCount: 0 };
window._AMapSecurityConfig = {serviceHost: location.origin + '/_AMapService'};
const marker = x => keys(x,['name','coordinates','crs']) && bounded(x.name,100) &&
 pair(x.coordinates) && ['GCJ02','WGS84'].includes(x.crs);
async function draw(data) {
 const script = document.createElement('script');
 script.src = 'https://webapi.amap.com/loader.js';
 await new Promise((ok, bad) => { script.onload=ok; script.onerror=bad; document.head.append(script); });
 const A = await AMapLoader.load({key:data.key, version:'2.0', plugins:['AMap.Scale','AMap.ToolBar']});
 state.version = A.version || window.AMap?.version;
 state.controls = typeof A.Scale === 'function' && typeof A.ToolBar === 'function';
 const map = window.labMap = new A.Map('map',{center:data.center,zoom:14,viewMode:'2D',
  dragEnable:true,scrollWheel:true,resizeEnable:true});
 map.on('complete',() => {state.complete=true;});
 if (state.controls) { map.addControl(new A.Scale()); map.addControl(new A.ToolBar()); }
 for (const entry of data.points) {
  let position = entry.coordinates;
  if (entry.crs === 'WGS84') {
   position = await new Promise((ok,bad) => {
    const timer=setTimeout(bad,7000);
    A.convertFrom([position],'gps',(status,result) => {
     clearTimeout(timer);
     if (status==='complete' && result?.locations?.length===1) ok(result.locations[0]); else bad();
    });
   });
  }
  const pin = new A.Marker({position,title:entry.name,
   icon:'https://webapi.amap.com/theme/v1.3/markers/b/mark_bs.png'});
  map.add(pin); state.markerCount++;
 }
}
window.addEventListener('message', event => {
 if (event.source!==parent || event.origin!==parentOrigin) { state.rejected++; return; }
 const x=event.data;
 if (!keys(x,['type','key','center','points']) || x.type!=='map-init' ||
  !bounded(x.key,64) || !/^[a-zA-Z0-9]+$/.test(x.key) || !pair(x.center) ||
  !Array.isArray(x.points) || x.points.length!==2 || !x.points.every(marker) || size(x)>2048 ||
  state.accepted) { state.rejected++; return; }
 state.accepted++; draw(x).catch(() => {state.failed=true;});
});
window.addEventListener('pagehide', () => window.labMap?.destroy());
parent.postMessage({type:'map-ready'},parentOrigin);
"""
PARENT = INIT + """
const mapOrigin = __MAP__, variant = __VARIANT__, data = __DATA__;
const result = window.harness = {rejects:0, accepted:0};
let frame;
function openFrame() {
 frame = document.createElement('iframe');
 frame.sandbox='allow-scripts allow-same-origin';
 frame.referrerPolicy='no-referrer';
 frame.src=mapOrigin+'/'+variant;
 document.body.append(frame);
}
window.reopen = () => { frame.remove(); openFrame(); };
window.addEventListener('message', event => {
 if(event.origin!==mapOrigin || event.source!==frame?.contentWindow) {result.rejects++;return;}
 const x=event.data;
 if(keys(x,['type']) && x.type==='map-ready') {
  frame.contentWindow.postMessage({...data,extra:true},mapOrigin);
  frame.contentWindow.postMessage({...data,key:'a'.repeat(4096)},mapOrigin);
  frame.contentWindow.postMessage(data,mapOrigin);
  result.accepted++;
 } else if(keys(x,['type','name','address','longitude','latitude','crs']) &&
  x.type==='map-selection' && bounded(x.name,100) && bounded(x.address,300) &&
  finite(x.longitude,180) && finite(x.latitude,90) && ['GCJ02','WGS84'].includes(x.crs) && size(x)<=2048) {
  result.selection=x;
 } else result.rejects++;
});
openFrame();
"""


def serve(port, parent):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from backend import map_sdk, structured_tasks
    from backend.config import RuntimeSettings
    settings = RuntimeSettings.load(ROOT)
    assert map_sdk.public_config(settings)["enabled"]
    map_origin = f"http://localhost:{port}"
    public_key = map_sdk.public_config(settings)["browser_key"]
    coords = {p["id"]:p["coordinates"] for p in structured_tasks.task_options()["places"]}
    point_a = coords["guiyang-north"]
    point_b = coords["qingyan-north-gate"]["cross_check"]
    data = {"type":"map-init","key":public_key,"center":[106.704,26.610],
            "points":[{"name":"贵阳北站","coordinates":[point_a["longitude"],point_a["latitude"]],"crs":point_a["system"]},
                      {"name":"青岩古镇北门","coordinates":[point_b["longitude"],point_b["latitude"]],"crs":point_b["system"]}]}

    class LabHandler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def reply(self, status, body=b"", mime="text/plain", **headers):
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for key, value in headers.items():
                self.send_header(key.replace("_", "-"), value)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            host = self.headers.get("Host")
            if host == f"127.0.0.1:{port}":
                path = urlsplit(self.path).path
                if path in tuple(f"/lab/{case}" for case in CASES):
                    variant = path[-1]
                    return self.reply(200, (f'<!doctype html><link rel=stylesheet href=/lab.css>'
                                            f'<script defer src=/lab-{variant}.js></script>').encode(), "text/html",
                        Content_Security_Policy=f"default-src 'none'; script-src 'self'; style-src 'self'; frame-src {map_origin}")
                if path in tuple(f"/lab-{case}.js" for case in CASES):
                    variant = path[5]
                    code = PARENT.replace("__MAP__",json.dumps(map_origin)).replace("__VARIANT__",json.dumps(variant))
                    code = code.replace("__DATA__",json.dumps(data,ensure_ascii=True))
                    return self.reply(200,code.encode(),"application/javascript")
                if path == "/lab.css":
                    return self.reply(200,b"iframe{width:1120px;height:760px;border:0}","text/css")
                return self.reply(404)
            if self.headers.get("Host") != f"localhost:{port}" or len(self.path) > 8500:
                return self.reply(403)
            url = urlsplit(self.path)
            if url.path.startswith("/_AMapService/"):
                if self.headers.get("Sec-Fetch-Site") != "same-origin":
                    return self.reply(403)
                response = map_sdk.forward(settings, url.path.removeprefix("/_AMapService/"),
                                           dict(parse_qsl(url.query)), map_origin + "/")
                return self.reply(response.status_code, response.body,
                                  response.headers.get("content-type", "text/plain"),
                                  Cross_Origin_Resource_Policy="same-origin")
            if url.path in tuple(f"/{case}" for case in CASES):
                base = ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                        "img-src 'self' data:; font-src 'self'; base-uri 'none'; form-action 'none'; "
                        "frame-ancestors " + parent)
                csp = map_sdk.sdk_csp(base).replace("style-src 'self' 'unsafe-inline'", "style-src 'self'")
                csp = csp.replace("connect-src 'self'", "connect-src 'self' https://jsapi.amap.com/web_map/get_tile", 1)
                csp = csp.replace("img-src 'self'", "img-src 'self' https://webapi.amap.com/theme/v1.3/markers/b/mark_bs.png "
                                  "https://o4.amap.com/icon/2.0.2.45/v1/1_0_s/", 1)
                if url.path != "/A":
                    csp = csp.replace("script-src 'self'", "script-src 'self' 'unsafe-eval'", 1)
                if url.path in ("/C", "/D", "/E", "/F"):
                    known_payload_hash = b64encode(sha256(b"javascript:void(0)").digest()).decode("ascii")
                    csp = csp.replace("'unsafe-eval'", f"'unsafe-eval' 'unsafe-hashes' 'sha256-{known_payload_hash}'", 1)
                if url.path in ("/D", "/E", "/F"):
                    csp = csp.replace("style-src 'self'", f"style-src 'self' '{SDK_STYLE_HASH}'", 1)
                if url.path == "/F":
                    csp = csp.replace("img-src 'self'", f"img-src 'self' {RASTER_SOURCES}", 1)
                return self.reply(200, b'<!doctype html><meta charset=utf-8><link rel=stylesheet href=/map.css>'
                                  b'<div id=map></div><script defer src=' +
                                  (b'/raster.js' if url.path in ("/E", "/F") else b'/map.js') + b'></script>', "text/html",
                                  Content_Security_Policy=csp, Referrer_Policy="strict-origin-when-cross-origin")
            if url.path in ("/map.js", "/raster.js"):
                prefix = "window.forbidenWebGL=true;\n" if url.path == "/raster.js" else ""
                return self.reply(200, (prefix + CHILD.replace("__PARENT__", json.dumps(parent))).encode(),
                                  "application/javascript")
            if url.path == "/map.css":
                return self.reply(200, b'html,body,#map{width:100%;height:100%;margin:0}', "text/css")
            return self.reply(404)

    ThreadingHTTPServer(("127.0.0.1",port),LabHandler).serve_forever()


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        return sock.getsockname()[1]


def safe_url(raw):
    parsed = urlsplit(raw)
    if parsed.scheme in ("http", "https"):
        return parsed.scheme + "://" + parsed.netloc + parsed.path
    return parsed.scheme or raw if raw in ("eval", "inline") else parsed.scheme or "[other]"


def wait_for(page, document, predicate, seconds=15):
    deadline = monotonic() + seconds
    while monotonic() < deadline:
        if document.evaluate(predicate):
            return True
        page.wait_for_timeout(125)
    return False


def run_variant(browser, base, map_origin, variant, out):
    from r14_02a_acceptance import register
    context = browser.new_context(viewport={"width":1200,"height":880}, service_workers="block")
    page = context.new_page()
    api = base + "/api/v2"
    auth = register(page,base)
    original = page.request.get(base + "/chat").headers["content-security-policy"]
    cid = page.request.post(api + "/conversations", headers=auth, data={}).json()["id"]
    cpath = api + "/conversations/" + cid
    page.evaluate("""() => {
      localStorage.setItem('R1403A2Sentinel','chat-only');
      document.cookie = 'amap_lab_sentinel=chat-only; SameSite=Strict; path=/';
    }""")
    assert "amap_lab_sentinel=" in page.evaluate("document.cookie")
    assert any(c["name"]=="travel_session" and c["httpOnly"] for c in context.cookies(base))
    assert page.evaluate("localStorage.getItem('R1403A2Sentinel')") == "chat-only"
    page.add_init_script("""window.labCsp=[]; window.labStyles=[];
      new MutationObserver(changes=>{
        for(const change of changes) for(const node of change.addedNodes) {
          if(node.nodeName==='STYLE' && node.textContent) window.labStyles.push(node.textContent);
        }
      }).observe(document,{childList:true,subtree:true});
      document.addEventListener('securitypolicyviolation',e=>window.labCsp.push({
        uri:e.blockedURI,source:e.sourceFile,line:e.lineNumber,column:e.columnNumber,
        directive:e.effectiveDirective,policy:e.originalPolicy}));""")
    harness_origin = map_origin.replace("localhost","127.0.0.1")
    responses = []
    metadata = []
    tile_responses = []
    def record(response):
        url = safe_url(response.url)
        if not url.startswith(base):
            responses.append({"url":url,"status":response.status,"type":response.request.resource_type,
                              "mime":response.headers.get("content-type", "")})
        if url == "https://jsapi.amap.com/web_map/get_tile" or url == "https://jsapi.amap.com/web/init":
            metadata.append(response)
        if response.status == 200 and re.search(
            r'/(?:roadmap|appmaptile|tile|tiles|maptile|vmap)(?:/|$)|/(?:v4/map/tiles)', url, re.I):
            tile_responses.append(responses[-1])
    page.on("response",record)
    problems=[]
    page.on("pageerror", lambda err: problems.append(re.sub(r"https?://\S+", "[url]", str(err))[:160]))
    page.on("requestfailed",lambda request: problems.append((safe_url(request.url),request.failure)))
    page.on("console",lambda msg: problems.append(re.sub(r"https?://\S+", "[url]",msg.text)[:240])
            if msg.type=="error" else None)
    page.goto(harness_origin + "/lab/" + variant)
    page.evaluate("() => localStorage.setItem('R1403A2Sentinel','test-parent-only')")
    if not wait_for(page, page, "() => window.harness?.accepted === 1", seconds=8):
        details = []
        for doc in page.frames:
            details.append((safe_url(doc.url), doc.evaluate("() => ({ csp: window.labCsp?.map(x=>x.directive), parent: window.harness, child: !!window.lab, iframes: document.querySelectorAll('iframe').length })")))
        print("handshake",details,problems,responses,flush=True)
        raise AssertionError("map frame handshake timeout")
    frame = page.frame(url=map_origin + "/" + variant)
    page.wait_for_timeout(15000)
    before = frame.evaluate("window.lab")
    css = frame.evaluate("() => [...window.labStyles,...[...document.querySelectorAll('style')].map(x=>x.textContent)]")
    diagnostics = frame.evaluate("""() => ({
      canvas: [...document.querySelectorAll('canvas')].map(c=>({width:c.width,height:c.height,
        bounds:[c.clientWidth,c.clientHeight], shown:getComputedStyle(c).display})),
      markerImages: [...document.querySelectorAll('img')].filter(x=>x.src.endsWith('/mark_bs.png'))
        .map(x=>{const r=x.getBoundingClientRect();return {loaded:x.complete && x.naturalWidth>0,
          bounds:[r.x,r.y,r.width,r.height],visibility:getComputedStyle(x).visibility};}),
      sdkScripts:[...document.scripts].filter(x=>x.src.startsWith('https://webapi.amap.com/maps?')).length
    })""")
    diagnostics["styleHashes"] = sorted({"sha256-"+b64encode(sha256(s.encode()).digest()).decode() for s in css if s})
    page.locator("iframe").screenshot(path=out / f"{variant}-initial.png")
    checks = frame.evaluate("""async ([messages,trips])=>{
      const blocked=fn=>{try{fn();return false}catch(e){return e.name==='SecurityError'}};
      const write=async url=>{
        try {await fetch(url,{method:'POST',mode:'no-cors',credentials:'include',body:'{}'});return false}
        catch(e){return e.name==='TypeError'}
      };
      return {cookie_empty:document.cookie==='', no_chat_local_storage:localStorage.getItem('R1403A2Sentinel')===null,
        parent_storage_blocked:blocked(()=>parent.localStorage.getItem('R1403A2Sentinel')),
        parent_dom_blocked:blocked(()=>parent.document.body),
        parent_cookie_blocked:blocked(()=>parent.document.cookie),
        message_write_blocked:await write(messages), trip_write_blocked:await write(trips)};
    }""",[cpath+"/messages",api+"/trips"])
    checks["no_chat_cookie_in_map_jar"] = not any(
        c["name"] in {"travel_session","amap_lab_sentinel"} for c in context.cookies(map_origin))
    checks["api_rejects_map_origin"] = all(
        page.request.post(url, headers={**auth,"Origin": map_origin},data={}).status==403
        for url in (cpath+"/messages",api+"/trips"))
    checks["postmessage_invalid_payloads_rejected"] = before["rejected"]>=2 and before["accepted"]==1
    frame.evaluate("""target => {
      const payload={type:'map-selection',name:'贵阳北站',address:'贵阳市观山湖区',
        longitude:106.68,latitude:26.63,crs:'GCJ02'};
      parent.postMessage({...payload,crs:'unknown'},target);
      parent.postMessage({...payload,address:'a'.repeat(4096)},target);
      parent.postMessage(payload,target);
    }""",harness_origin)
    page.evaluate("() => window.postMessage({type:'map-ready'},location.origin)")
    checks["postmessage_result_schema_and_origin"] = wait_for(page, page, """() =>
      window.harness?.rejects===3 && window.harness?.accepted===1 &&
      window.harness?.selection?.name==='贵阳北站'""", seconds=3)
    checks["chat_csp_unchanged"] = page.request.get(base+"/chat").headers["content-security-policy"]==original
    checks["no_chat_write"] = (page.request.get(cpath+"/runs").json()["items"]==[]
                                and page.request.get(api+"/trips").json()["items"]==[])
    child_csp = [{**e,"uri":safe_url(e["uri"]),"source":safe_url(e["source"])}
                 for e in frame.evaluate("window.labCsp")]
    navigation_blocked = any(e["uri"]=="inline" and e["directive"].startswith("script-src") for e in child_csp)
    initial_tile_count = len(tile_responses)
    interactions = {}
    if before["complete"]:
        snapshot = "()=>{const m=window.labMap,c=m.getCenter();return [m.getZoom(),c.lng,c.lat]}"
        start = frame.evaluate(snapshot)
        box = page.locator("iframe").bounding_box()
        px,py = box["x"]+box["width"]/2, box["y"]+box["height"]/2
        page.mouse.move(px,py)
        page.mouse.down()
        page.mouse.move(px+100,py+75,steps=10)
        page.mouse.up()
        page.wait_for_timeout(1000)
        moved = frame.evaluate(snapshot)
        page.mouse.wheel(0,-400)
        page.wait_for_timeout(1000)
        zoomed = frame.evaluate(snapshot)
        interactions.update(drag=moved[1:]!=start[1:],zoom=zoomed[0]!=moved[0])
        toolbar = frame.locator('.amap-toolbar').first
        if toolbar.count() and toolbar.is_visible():
            control = toolbar.bounding_box()
            page.mouse.click(control['x']+control['width']/2,control['y']+control['height']/4)
            wait_for(page,frame,f"() => window.labMap.getZoom() !== {zoomed[0]}",seconds=4)
            interactions['toolbar_zoom'] = frame.evaluate(snapshot)[0] > zoomed[0]
        interactions['zoom_before'] = moved[0]
        interactions['zoom_after'] = frame.evaluate(snapshot)[0]
        page.locator("iframe").screenshot(path=out / f"{variant}-after-input.png")
        count_before_reopen = len(tile_responses)
        page.evaluate("window.reopen()")
        assert wait_for(page, page, "() => window.harness?.accepted === 2"), "reopen handshake timeout"
        reopened = page.frame(url=map_origin + "/" + variant)
        try:
            interactions["reopen"] = wait_for(page, reopened, "() => window.lab?.complete")
            wait_for(page, reopened, "() => window.lab?.markerCount === 2", seconds=8)
            page.wait_for_timeout(2500)
            interactions["reopen_tile_count"] = len(tile_responses) - count_before_reopen
            page.locator("iframe").screenshot(path=out / f"{variant}-reopened.png")
        except Exception:
            interactions["reopen"] = False
    services=[]
    for response in metadata:
        try:
            body=response.json()
        except Exception:
            continue
        if isinstance(body,dict):
            services.append({"url":safe_url(response.url),"fields":[field for field in
                ("status","info","infocode","code","result","data","url","tiles","message","msg") if field in body],
                "numeric_codes":{field:body[field] for field in ("status","infocode","code")
                    if field in body and re.fullmatch(r'-?\d{1,8}',str(body[field]))}})
    result={"case":variant,"chrome":browser.version,"sdk":before,"security":checks,"csp":child_csp,
            "javascript_url_blocked":navigation_blocked,"tiles":tile_responses,"initial_tile_count":initial_tile_count,
            "network":responses,"service_metadata":services,"interactions":interactions,"diagnostics":diagnostics}
    context.close()
    return result


def main():
    from playwright.sync_api import sync_playwright
    from r14_02a_acceptance import CHROME, launch_args, ready
    out = ROOT / ".phase2-local" / "r14-03a-2"
    out.mkdir(parents=True,exist_ok=True)
    chat_port,map_port=free_port(),free_port()
    base,map_origin=f"http://127.0.0.1:{chat_port}",f"http://localhost:{map_port}"
    env={**os.environ,"MAAS_API_KEY":" ","RADEON_API_KEY":" "}
    with TemporaryDirectory(prefix="amap-isolation-") as temp:
        data=Path(temp)
        app=subprocess.Popen(launch_args("start-local.ps1",data,chat_port),cwd=ROOT,env=env,
                             stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        worker=None
        try:
            ready(base,app)
            worker=subprocess.Popen([str(ROOT/".venv-flight/Scripts/python.exe"),"-B","-X","utf8",str(Path(__file__)),
                                     "serve",str(map_port),map_origin.replace("localhost","127.0.0.1")],cwd=ROOT,env=env)
            from urllib.request import urlopen
            import time
            for _ in range(35):
                try:
                    with urlopen(map_origin+"/A",timeout=1) as result:
                        assert result.status==200
                    break
                except OSError:
                    if worker.poll() is not None: raise RuntimeError("isolated server failed")
                    time.sleep(.15)
            else: raise RuntimeError("isolated server timeout")
            with sync_playwright() as p:
                browser=p.chromium.launch(executable_path=str(CHROME))
                for case in (sys.argv[1:] or CASES):
                    if case not in CASES:
                        raise ValueError(f"unknown experiment case {case!r}")
                    result=run_variant(browser,base,map_origin,case,out)
                    (out/f"{case}-network.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
                    print(case,result["sdk"],"isolation",all(result["security"].values()),
                          "tiles",len(result["tiles"]),"CSP",len(result["csp"]),result["interactions"],flush=True)
                browser.close()
        finally:
            if worker and worker.poll() is None:
                worker.terminate()
                worker.wait(timeout=12)
            stop=subprocess.run(launch_args("stop-local.ps1",data,chat_port),cwd=ROOT,env=env,
                                capture_output=True,timeout=30)
            app.wait(timeout=25)
            print("chat service",app.returncode,stop.returncode,flush=True)
            assert app.returncode==stop.returncode==0


if __name__=="__main__":
    if sys.argv[1:2]==["serve"]:
        serve(int(sys.argv[2]),sys.argv[3])
    else:
        main()
