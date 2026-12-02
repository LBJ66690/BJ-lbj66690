"""Exercise POI search in a real Chrome against an isolated local database."""
from contextlib import closing
import re
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from playwright.sync_api import expect, sync_playwright
from r14_02a_acceptance import CHROME, launch_args, open_form, ready, register
from r14_03a_2_isolation import free_port
from urllib.parse import urlsplit, parse_qs


def main():
    out=Path(__file__).resolve().parents[3]/'.phase2-local/r14-03b'
    out.mkdir(parents=True,exist_ok=True)
    port=free_port()
    base=f'http://127.0.0.1:{port}'
    with TemporaryDirectory() as tmp:
        args=lambda action:launch_args(action+'-local.ps1', Path(tmp),port)
        import time
        started=time.monotonic()
        proc=subprocess.Popen(args('start'),stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        try:
            ready(base,proc)
            with sync_playwright() as pw:
                browser=pw.chromium.launch(executable_path=str(CHROME))
                ctx=browser.new_context(viewport={'width':1440,'height':980})
                page=ctx.new_page()
                ctx.route("**/*",lambda route: route.continue_())
                page.on("pageerror", lambda e: print("pageerror",e.name,flush=True))
                auth = register(page,base)
                form=open_form(page,'map')
                expect(form.locator('.map-status')).to_contain_text('可拖动',timeout=35000)
                frame=page.frame(url=f'http://localhost:{port}/map-frame')
                evidence={'places':{},'network':[], 'checks':[]}
                def network(res):
                    if '/_AMapService/v3/place/text' in res.url:
                        evidence['network'].append({'error':res.headers.get('x-amap-error'),'keyword':parse_qs(urlsplit(res.url).query)['keywords'][0],'status':res.status})
                page.on('response',network)
                page.evaluate("""()=>{window.searchMessages=[];addEventListener('message',e=>{
                    if(e.source===document.querySelector('iframe').contentWindow && e.data.type==='place-search-results')searchMessages.push(e.data)})}""")
                field=form.locator('#poi-keyword')
                rows=form.locator('.poi-row')
                def search(word):
                    field.fill(word)
                    for attempt in range(2):
                        field.press('Enter')
                        expect(form.locator('.poi-status')).to_have_text(re.compile('找到 [0-9]+ 个地点|高德搜索失败，请重试。|搜索超时，请重试。'),timeout=18000)
                        if rows.count():
                            return
                    raise AssertionError("No results after a manual retry: "+word)
                try:
                    for idx,word in enumerate(('贵阳北站','甲秀楼','青岩古镇','贵阳龙洞堡国际机场')):
                        search(word)
                        msg=page.evaluate('searchMessages.at(-1)')
                        assert msg['status']=='ok' and 1<=len(msg['places'])<=10
                        p=msg['places'][0]
                        assert word in p['label'] and p['address'] and p['point_id']=='amap:'+p['provider_id'] and p['coordinate_system']=='GCJ02'
                        evidence['places'][word]={**msg,'count':len(msg['places'])}
                        first=rows.first
                        frame.evaluate("""() => {
                          const original = AMap.Map.prototype.setZoomAndCenter;
                          AMap.Map.prototype.setZoomAndCenter = function(...args) {
                            window.testCamera = this;
                            return original.apply(this,args)
                          }
                        }""")
                        first.locator('button').first.click()
                        frame.wait_for_function("""p=>window.testCamera &&
                          Math.abs(testCamera.getCenter().getLng()-p.longitude)<0.0001 &&
                          Math.abs(testCamera.getCenter().getLat()-p.latitude)<0.0001""",arg=p,timeout=5000)
                        expect(frame.locator('.poi-pin[aria-pressed=true]')).to_be_visible()
                        frame.locator('.poi-pin[aria-pressed=true]').click()
                        page.screenshot(path=out/(str(idx)+'-poi.png'))
                        side='origin' if idx%2==0 else 'destination'
                        with page.expect_response(lambda r:r.request.method=='PATCH' and r.url.endswith('map-selection')) as receipt:
                            first.get_by_role('button',name='设为起点' if side=='origin' else '设为终点').click()
                        assert receipt.value.ok, (receipt.value.status,receipt.value.text())
                        saved=receipt.value.json()['map_selection']
                        evidence['places'][word]['saved']=saved
                        assert saved[side]['provider_id']==p['provider_id'] and saved[side]['confirmed_at']
                        if idx: assert saved['destination' if side=='origin' else 'origin']=={**other,'confirmed_at':saved[side]['confirmed_at']}
                        other=saved[side]
                        expect(form.locator('.map-save-status')).to_contain_text('地点已保存')
                        page.reload()
                        expect(form.locator('[name='+side+']')).to_have_value(p['point_id'])
                        frame=page.frame(url=f'http://localhost:{port}/map-frame')
                        expect(frame.locator('.map-pin.'+side)).to_be_visible(timeout=20000)
                        page.evaluate("""()=>{window.searchMessages=[];addEventListener('message',e=>{if(e.data.type==='place-search-results')searchMessages.push(e.data)})}""")
                        evidence['checks'].append(word)
                    field.fill('喀叭圐圙虚构地名873941')
                    field.press('Enter')
                    expect(form.locator('.poi-search [role=status]')).to_contain_text('没有找到',timeout=16000)
                    count=len(evidence['network'])
                    for word in ('','超'*65):
                        field.fill(word)
                        field.press('Enter')
                        expect(form.locator('.poi-search [role=status]')).to_contain_text('64')
                    assert count==len(evidence['network'])
                    evidence['checks'].append('empty/long/no data')
                    field.fill('贵阳北')
                    field.fill('青岩古镇')
                    expect(rows.first).to_contain_text('青岩古镇',timeout=15000)
                    assert len(evidence['network'])==count+1
                    frame.evaluate("o=>parent.postMessage({type:'place-search-results',request_id:'stale',status:'empty',places:[]},o)",base)
                    page.evaluate("()=>window.postMessage({type:'place-selected',request_id:'bad',point_id:'bad'},location.origin)")
                    expect(rows.first).to_contain_text('青岩古镇')
                    evidence['checks'].append('debounce/stale/source')
                    ctx.set_offline(True)
                    field.fill('贵阳北站');field.press('Enter')
                    expect(form.locator('.poi-search [role=status]')).to_have_text(re.compile('.*(失败|超时).*'),timeout=16000)
                    ctx.set_offline(False)
                    expect(form.locator('[name=destination]')).to_have_value(other['point_id'])
                    evidence['checks'].append('offline')
                    import sqlite3
                    with closing(sqlite3.connect(Path(tmp)/'travel.sqlite3')) as db:
                        record=json.loads(db.execute('select state_json from conversation_state').fetchone()[0])
                        assert record['map_selection']==saved and db.execute('pragma integrity_check').fetchone()[0]=='ok'
                    evidence['checks'].append('sqlite')
                    # Hold only the search request to exercise the real iframe's timeout.
                    held=[]
                    pattern="**/_AMapService/v3/place/text?**"
                    page.route(pattern,lambda route:held.append(route))
                    field.fill('贵州省博物馆');field.press('Enter')
                    expect(form.locator('.poi-status')).to_contain_text('超时',timeout=15000)
                    assert held
                    held[0].abort()
                    page.unroute(pattern)
                    evidence['checks'].append('injected transport timeout')
                    search('甲秀楼')
                    ctx.set_offline(True)
                    rows.first.get_by_role('button',name='设为终点').click()
                    expect(form.locator('.map-save-status')).to_contain_text('当前地点已保留')
                    expect(rows.first).to_contain_text('甲秀楼')
                    ctx.set_offline(False)
                    form.get_by_role('button',name='保存地点').click()
                    expect(form.locator('.map-save-status')).to_contain_text('地点已保存')
                    evidence['checks'].append('failed write retains results and retries')
                    cid=page.evaluate("window.currentConversationId()")
                    path=base+'/api/v2/conversations/'+cid+'/state'
                    snap=page.request.get(path).json()
                    pair={k:snap['map_selection'][k] for k in ('origin','destination')}
                    pair={k:{i:v for i,v in p.items() if i!='confirmed_at'} for k,p in pair.items()}
                    headers={**auth,'If-Match':f'"{snap["version"]}"'}
                    for key,value in [('label','替换名称'),('longitude',0),('provider_id','UNKNOWN')]:
                        fake={**pair,'origin':{**pair['origin'],key:value}}
                        assert page.request.patch(path+'/map-selection',data=fake,headers=headers).status==422
                    assert page.request.get(path).json()['version']==snap['version']
                    evidence['checks'].append('tampered name/coordinate/provider rejected')
                    evidence['opposite_side']=[]
                    for idx,word in enumerate(('贵阳北站','甲秀楼','青岩古镇','贵阳龙洞堡国际机场')):
                        search(word)
                        side='destination' if idx%2==0 else 'origin'
                        keep='origin' if side=='destination' else 'destination'
                        before=page.request.get(path).json()['map_selection']
                        with page.expect_response(lambda r:r.request.method=='PATCH' and r.url.endswith('map-selection')) as event:
                            rows.first.get_by_role('button',name='设为终点' if side=='destination' else '设为起点').click()
                        assert event.value.ok
                        receipt=event.value.json()['map_selection']
                        assert receipt[keep]['point_id']==before[keep]['point_id']
                        assert receipt[side]['point_id']==evidence['places'][word]['places'][0]['point_id']
                        page.reload()
                        expect(form.locator('.map-status')).to_contain_text('可拖动',timeout=25000)
                        expect(form.locator('[name='+side+']')).to_have_value(receipt[side]['point_id'])
                        evidence['opposite_side'].append({'keyword':word,'side':side,'saved':receipt})
                    evidence['checks'].append('all four POIs also saved and restored on opposite side')
                    form.get_by_role('button',name='返回聊天').click()
                    with page.expect_response(lambda r:r.request.method=='POST' and r.url.endswith('/conversations')):
                        page.locator('#new-chat').click()
                    fresh=open_form(page,'map')
                    expect(fresh.locator('[name=origin]')).to_have_value('')
                    expect(fresh.locator('[name=destination]')).to_have_value('')
                    expect(fresh.locator('.poi-row')).to_have_count(0)
                    evidence['checks'].append('new conversation isolated')
                    evidence.update(status='PASS',elapsed_s=round(time.monotonic()-started,2),chrome=browser.version)
                    print('PASS',len(evidence['checks']),'groups',flush=True)
                finally:
                    (out/'poi-evidence.json').write_text(json.dumps(evidence,ensure_ascii=False,indent=2),encoding='utf8')
        finally:
            subprocess.run(args('stop'),stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            assert proc.wait(timeout=25)==0


if __name__ == "__main__":
    main()
