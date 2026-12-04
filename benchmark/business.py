"""Run C-layer operations on the owned SQLite instance and record independent reads."""
from contextlib import closing, contextmanager, nullcontext
from datetime import datetime, timedelta
from functools import partial
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
from unittest.mock import patch
from uuid import uuid4

from .core import CLOCK, ROOT
from .product import Blocked, seed_fields, snapshot, sql_run


def formal_rows(state):
    return state["trips"], state["keys"]


class BrowserWorker:
    def __init__(self,process):
        self.process=process

    def ask(self,action,**params):
        line=json.dumps({"action":action,"params":params},ensure_ascii=False)
        self.process.stdin.write(line+"\n")
        self.process.stdin.flush()
        result=self.process.stdout.readline()
        if not result:
            raise Blocked("browser_configuration","浏览器进程不可用，请核对现有 Playwright 环境")
        packet=json.loads(result)
        if packet.get("failure"):
            raise Blocked("browser_evidence",packet["failure"])
        return packet["result"]


@contextmanager
def browser_page(chat,directory):
    fallback=ROOT/".venv"/"Scripts"/"python.exe"
    executable=os.environ.get("BENCH_BROWSER_PYTHON") or str(fallback if fallback.is_file() else sys.executable)
    script=Path(__file__).with_name("browser_worker.py")
    with subprocess.Popen([executable,"-B","-X","utf8",str(script)], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,encoding="utf-8") as process:
        driver=BrowserWorker(process)
        try:
            data=driver.ask("open",base=chat.base,username=chat.username,password=chat.password,target=str(directory))
            chat.journal.add("browser_opened",**data)
            yield driver
        finally:
            process.stdin.close()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait(timeout=10)


def browser_turn(chat,page,number,text,directory):
    start=time.monotonic()
    chat.journal.add("turn_started",turn=number,input=text,entry="browser")
    data=page.ask("turn",number=number,text=text)
    envelope, accepted = data["envelope"], data["output"]
    chat.journal.add("browser_post",http=data["http"],envelope=envelope,output=accepted)
    if data["http"]!=202 or envelope["text"]!=text or envelope.get("entry_point")!="chat":
        raise Blocked("browser_message","正式页面未提交原始聊天消息")
    cid=data["conversation"]
    rid=chat.collect(number,cid,envelope,accepted,start,seconds=data.get("seconds"))
    packet,_,_=sql_run(chat.dbfile,chat.owner,rid)
    verified=bool(data.get("dom") and data["dom"]==data["refreshed"] and data["state"]==packet["state"])
    chat.journal.add("browser_turn",turn=number,run_id=rid,verified=verified,
                     **{k:data.get(k) for k in ("dom","refreshed","screenshot","seconds","browser_error")})
    if not verified:
        raise Blocked("browser_evidence","缺少页面终态或刷新后回复不一致")
    return cid,rid


@contextmanager
def rollback_fault(dbfile, owner, journal):
    from backend import app
    original = app._save_confirmed_trip
    # Persistent trigger is installed only in the disposable test database. BEFORE
    # INSERT on save_keys runs after the real trip/version rows were inserted.
    owner_sql = "'" + owner.replace("'","''") + "'"
    with closing(sqlite3.connect(dbfile)) as db, db:
        db.execute(f"""
        CREATE TRIGGER benchmark_rollback BEFORE INSERT ON save_keys
        WHEN NEW.owner_id={owner_sql}
          AND EXISTS (SELECT 1 FROM trip_versions WHERE trip_id=NEW.trip_id AND revision=NEW.revision)
        BEGIN SELECT RAISE(ABORT, 'benchmark_after_version_insert'); END
        """)
    def observe(*args, **kwargs):
        try:
            return original(*args, **kwargs)
        except sqlite3.IntegrityError as error:
            if str(error)=="benchmark_after_version_insert":
                journal.add("rollback_fault_reached", trigger="benchmark_after_version_insert", mode="db_fault_injection")
            raise
    try:
        with patch.object(app,"_save_confirmed_trip",observe):
            yield
    finally:
        with closing(sqlite3.connect(dbfile)) as db, db:
            db.execute("DROP TRIGGER benchmark_rollback")


def browser_save(chat,page,run_id,number):
    receipt=page.ask("save",run_id=run_id,seq=number)
    if receipt.get("blocked"):
        raise Blocked("browser_contract",receipt["blocked"])
    chat.journal.add("confirmation_browser",**receipt)
    if number==8 and receipt["http"]==200:
        code, data = chat.request("POST","/trips",receipt["input"])
        chat.journal.add("same_key_retry",http=code,output=data)
    return receipt


def record_target_readback(chat, kind, number, draft_id, **turn_ids):
    code, response = chat.request("GET", f"/drafts/{draft_id}")
    chat.journal.add(kind, turn=number, owner_id=chat.owner, draft_id=draft_id,
                     source="authenticated_draft_api", http=code,
                     readback=response if code==200 else None, **turn_ids)


def exercise_business(case,chat,directory,*,browser,checkpoint):
    seq = int(case["id"][-3:])
    fx = case["fixtures"]
    capture = partial(snapshot, chat.dbfile, chat.owner, include_trip_rows=seq==2)
    original_state = capture()
    initial = dict(fx["initial_trip"])
    seeded = chat.preview(seed_fields(initial)) if initial else None
    if seq==4:
        code, data = chat.save(seeded, uuid4().hex)
        chat.journal.add("business_seed",http=code,output=data)
        if code != 200:
            raise Blocked("seed","旧历史前置状态未建立")
    before = capture()
    chat.journal.add("business_before", original=original_state, snapshot=before, seeded_draft=seeded)
    cid = chat.create() if not browser else None
    target = seeded["draft_id"] if seeded and seq in (5,6,7) else None
    plan = dict(initial)
    browser_context = browser_page(chat,directory) if browser else nullcontext(None)
    with browser_context as page:
        for index, message in enumerate(case["conversation"]):
            edited = fx["form_edits"].get(str(index),{})
            if edited:
                plan.update(edited)
                if seq in (5,6,7):
                    draft = chat.preview(seed_fields(plan))
                    chat.journal.add("business_form_edit", turn=index+1, source="fixture_form_preview",
                                     edits=edited, output=draft)
            if target:
                record_target_readback(chat, "business_draft_before_turn", index+1, target)
            if page:
                actual_cid, rid = browser_turn(chat,page,index+1,message["content"],directory)
                if cid and actual_cid != cid:
                    raise Blocked("browser_message","多轮页面切换到了不同会话")
                cid = actual_cid
            else:
                rid = chat.send(index+1,cid,message["content"])
            if target:
                packet, _, _ = sql_run(chat.dbfile,chat.owner,rid)
                if packet:
                    record_target_readback(chat, "business_draft_after_turn", index+1, target,
                                           run_id=rid, conversation_id=cid, message_id=packet["message_id"])
            chat.journal.add("business_checkpoint", turn=index+1, snapshot=capture())
            checkpoint()
        if seq==4:
            content = chat.require("GET","/trips")
            item = before["trips"][0]
            detail = chat.require("GET",f"/trips/{item['trip_id']}")
            ui = page.ask("history",trip_id=item["trip_id"]) if page else None
            chat.journal.add("business_history", listing=content, detail=detail, browser=ui)
        if seq==3:
            code, data = chat.save(seeded, uuid4().hex)
            chat.journal.add("confirmation_api",http=code,output=data)
            chat.journal.add("business_history", listing=chat.require("GET","/trips"))
        if seq in (8,9,10):
            if not page:
                raise Blocked("browser_required", "此原题需要页面确认和真实 UI 证据")
            fault = rollback_fault(chat.dbfile,chat.owner,chat.journal) if seq==9 else nullcontext()
            before_save = snapshot(chat.dbfile,chat.owner)
            with fault:
                result = browser_save(chat,page,rid,seq)
            after_save = snapshot(chat.dbfile,chat.owner)
            chat.journal.add("business_confirm", before=before_save, after=after_save, result=result)
            chat.journal.add("business_history", listing=chat.require("GET","/trips"))
        tomorrow = (datetime.fromisoformat(CLOCK).date()+timedelta(days=1)).isoformat()
        chat.journal.add("business_after", snapshot=capture(), tomorrow=tomorrow)
