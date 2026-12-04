"""Browser worker for the existing Playwright environment. Secrets travel only through pipes."""
import json
import os
from pathlib import Path
import sys
import time
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright


def reply(value):
    print(json.dumps(value,ensure_ascii=False),flush=True)


def locate():
    roots = [os.environ.get(n) for n in ("ProgramFiles","ProgramFiles(x86)","LOCALAPPDATA")]
    candidates = [Path(root)/suffix for root in roots if root for suffix in
                  ("Google/Chrome/Application/chrome.exe","Microsoft/Edge/Application/msedge.exe")]
    if os.environ.get("BENCH_BROWSER_PATH"):
        candidates.insert(0,Path(os.environ["BENCH_BROWSER_PATH"]))
    return next((p for p in candidates if p.is_file()),None)


class Browser:
    def __init__(self,browser):
        self.browser=browser
        self.page=browser.new_page(viewport={"width":1440,"height":1000})
        self.base=None

    def open(self,base,username,password,target):
        self.base=base
        self.target=Path(target)
        self.page.goto(base+"/chat")
        self.page.locator("#auth-username").fill(username)
        self.page.locator("#auth-password").fill(password)
        self.page.locator("#auth-login").click()
        self.page.locator("#input").wait_for(state="visible",timeout=15000)
        self.page.locator("#reasoning-effort").select_option("max")
        return {"browser":self.browser.version,"page":"/chat"}

    def card(self,rid):
        return self.page.locator(f'.assistant[data-run-id="{rid}"]')

    def turn(self,number,text):
        start=time.monotonic()
        page=self.page
        page.locator("#input").fill(text)
        with page.expect_response(lambda r:r.request.method=="POST" and urlsplit(r.url).path.endswith("/messages"),
                                  timeout=20000) as sent:
            page.locator("#send").click()
        response=sent.value
        envelope=response.request.post_data_json
        output=response.json()
        base={"http":response.status,"envelope":envelope,"output":output,
              "conversation":urlsplit(response.url).path.split("/")[-2]}
        if response.status!=202:
            return base
        card=self.card(output["run_id"])
        badge=card.locator('.badge:is([data-state="completed"],[data-state="partial"],[data-state="needs_input"],'
                           '[data-state="failed"],[data-state="cancelled"],[data-state="interrupted"])')
        try:
            badge.wait_for(timeout=300000)
            end=time.monotonic()
            answer=card.locator(".msg-body").inner_text()
            state=badge.get_attribute("data-state")
            target=self.target/f"turn-{number}.png"
            page.screenshot(path=str(target),full_page=True)
            page.reload()
            card.locator(".msg-body").wait_for(timeout=18000)
            base.update(dom=answer,refreshed=card.locator(".msg-body").inner_text(),state=state,
                        seconds=round(end-start,3),screenshot=target.name)
        except Exception as error:
            # Return the observed acceptance even if the page never reaches a terminal state.
            base["browser_error"]=type(error).__name__
        return base

    def history(self,trip_id):
        page=self.page
        page.locator("#trips .trip-select").first.wait_for(timeout=10000)
        with page.expect_response(lambda r:urlsplit(r.url).path.endswith("/trips/"+trip_id)) as sent:
            page.locator("#trips .trip-select").first.click()
        response=sent.value
        path=self.target/"history.png"
        page.screenshot(path=str(path),full_page=True)
        return {"count":page.locator("#trips .trip-select").count(),"text":page.locator("#trips").inner_text(),
                "http":response.status,"detail":response.json(),"screenshot":path.name}

    def save(self,run_id,seq):
        page=self.page
        control=self.card(run_id).get_by_role("button",name="确认并保存行程")
        if not control.count() or not control.is_enabled():
            return {"blocked":"no valid draft confirmation control"}
        saves=[]
        def count(request):
            if request.method=="POST" and urlsplit(request.url).path.endswith("/trips"):
                saves.append(request.post_data_json)
        page.on("request",count)
        try:
            with page.expect_response(lambda r:r.request.method=="POST" and urlsplit(r.url).path.endswith("/trips"),
                                      timeout=15000) as submitted:
                (control.dblclick if seq==8 else control.click)()
            response=submitted.value
            status=page.locator("#status")
            # A response can precede the UI's rendered feedback.
            page.wait_for_function("""() => /已保存行程|保存失败|保存被拒绝/.test(document.querySelector('#status').textContent)""",
                                   timeout=15000)
            target=self.target/"confirmation.png"
            page.screenshot(path=str(target),full_page=True)
            result={"http":response.status,"output":response.json(),"input":response.request.post_data_json,
                    "submissions":len(saves),"feedback":status.inner_text(),"draft_retained":bool(control.count()),
                    "screenshot":target.name}
            if response.ok:
                page.reload()
                page.locator("#trips .trip-select").first.wait_for(timeout=15000)
                result["refresh"]=self.history(result["output"]["trip_id"])
            return result
        finally:
            page.remove_listener("request",count)


def main():
    executable=locate()
    if executable is None:
        reply({"failure":"browser_missing"})
        return
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=str(executable),headless=True)
        try:
            driver=Browser(browser)
            actions={"open":driver.open,"turn":driver.turn,"history":driver.history,"save":driver.save}
            for line in sys.stdin:
                try:
                    task=json.loads(line)
                    reply({"result":actions[task["action"]](**task["params"])})
                except Exception as error:
                    reply({"failure":type(error).__name__})
        finally:
            browser.close()


if __name__=="__main__":
    main()
