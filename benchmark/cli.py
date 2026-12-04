"""Windows-friendly entry points for the frozen six-group benchmark."""
import argparse
import asyncio
from functools import partial
import json
from pathlib import Path
import platform
import subprocess
import sys
import time

from .core import (GROUPS,MODEL,ROOT,RUNS,assignments,digest,file_hash,load_matrix,
                   manifest,matrix_summary,new_run,read,verify_plan,write_json)
from .evidence import BudgetExceeded,Journal,sanitize,valid_responses
from .materials import Materials
from .oracle import assess, review_criteria
from .product import Blocked,exercise_product,exercise_text,group_boundary,settings_for_model,sql_run
from .results import aggregate,compare_versions,effect_sizes,evidence_stats,grade,repeat_variation


def read_json(path):
    p = Path(path)
    return json.loads(read(p))


def show(data):
    print(json.dumps(data,ensure_ascii=False,indent=2))


def inventory(materials):
    from importlib.metadata import PackageNotFoundError, version

    packages = {}
    for package in ("uvicorn","starlette","httpx2","mcp","jsonschema","playwright"):
        try:
            packages[package] = version(package)
        except PackageNotFoundError:
            packages[package] = None
    return {"groups":{g:group_boundary(g) for g in GROUPS},"materials":materials.inventory(),
            "python":platform.python_version(),"packages":packages}


def conditions(materials):
    info = inventory(materials)
    settings = settings_for_model()
    # Record configuration presence/provenance and content hashes of public assets,
    # never values or hashes of credential-bearing files.
    config = {"provider":settings.provider,"effort":settings.reasoning_effort,"evidence_mode":settings.evidence_mode,
              "provider_credential_present":bool(settings.get("MAAS_API_KEY")),
              "mcp_file_present":(ROOT/".mcp.json").is_file(), "configured_entries":sorted(settings.entries),
              "flags":{name:settings.flag(name) for name in sorted(settings.FLAGS)},
              "no_progress_limit":settings.no_progress_limit}
    return {"sources":info["materials"],"python":info["python"],"deps":info["packages"],"runtime":config,
            "prompt":{p.name:file_hash(p) for p in sorted((ROOT/"prompts").glob("*.txt"))},
            "tool_contracts":{p.name:file_hash(p) for p in sorted((ROOT/"skills/schemas").glob("*.json"))}}


def select(matrix,args):
    ids = {e["original"]["id"] for e in matrix
           if (not args.id or e["original"]["id"] in args.id)
           and (not args.category or e["original"]["category"] in args.category)
           and (not args.layer or e["original"]["layer"] in args.layer)}
    if args.id and set(args.id)-ids:
        raise ValueError("unknown or filtered-out case ID")
    if not args.all and not (args.id or args.category or args.layer or args.group):
        raise ValueError("choose a case, category, layer, group or --all")
    chosen = [r["key"] for r in assignments(matrix,args.seed) if r["id"] in ids
              and (not args.group or r["group"] in args.group)]
    if not chosen:
        raise ValueError("no applicable assignments in the selection")
    return chosen


def review_input(matrix):
    return {e["original"]["id"]:review_criteria(e["original"],e["specialties"]) for e in matrix}


def start_plan(matrix,materials,args):
    selected = select(matrix,args)
    plan = manifest(matrix,args.seed,selected,args.max_model_requests,conditions(materials),
                    text_turn_seconds=args.text_turn_seconds, text_output_tokens=args.text_output_tokens)
    plan_path = new_run(RUNS)/"plan.json"
    write_json(plan_path,plan,new=True)
    chosen = [r for r in plan["assignment"] if r["key"] in set(selected)]
    cases = {e["original"]["id"]:e["original"] for e in matrix}
    lower = sum(len(cases[r["id"]]["conversation"]) for r in chosen)
    write_json(plan_path.parent/"estimate.json",
               {"selected":len(chosen),"planned_attempts":len(plan["assignment"]),
                "model_turns_if_each_sends_once":lower,
                "authorized_max_model_http_requests":args.max_model_requests,"estimated_cost":None,
                "price_basis":"等待核实账单或可用单价。B5 原生步数、重试和仅本地分支影响请求数。"},new=True)
    write_json(plan_path.parent/"criteria.json",review_input(matrix),new=True)
    print(plan_path)
    return 0


def _block_reason(state, evidence, checks, mode):
    if state:
        return state
    if mode=="offline_selftest":
        return {"category":"offline_selftest","detail":"脚本响应仅验证执行器，未取得正式实验成绩"}
    if not valid_responses(evidence) and not evidence_stats(evidence)["db_verified"]:
        return {"category":"model_response","detail":"没有有效模型回执或本地业务证据"}
    if any(value is None for value in checks.values()):
        return {"category":"contract_or_observation","detail":"至少一条硬断言缺可核实等价证据"}
    return {"category":"independent_review","detail":"需要独立语义评分"}


def run_attempt(row,entry,directory,materials,remaining,*,browser=False,mock=None,text_limits=None):
    case = entry["original"]
    mode = "offline_selftest" if mock is not None else "controlled"
    attempt = directory/"attempts"/row["key"]
    attempt.mkdir()
    journal = Journal(attempt/"events.jsonl",settings_for_model().credential_values())
    started = time.monotonic()
    stage = None
    checkpoint = partial(write_json,attempt/"checkpoint.json")
    def save():
        evidence = journal.rows()
        checkpoint({"finished_turns":[e["turn"] for e in evidence if e["kind"]=="turn_finished"],
                    "sent":[{k:e.get(k) for k in ("turn","client_request_id","run_id","conversation")}
                            for e in evidence if e["kind"]=="turn_started"],
                    "event_count":len(evidence),"model_requests":sum(e["kind"]=="model_request" for e in evidence)})
    try:
        journal.add("attempt_started", key=row["key"], mode=mode)
        questions = [m["content"] for m in case["conversation"]]
        if row["group"]=="B4":
            from .readonly import exercise_readonly
            asyncio.run(exercise_readonly(case,attempt/"instance",journal,remaining,materials,
                                          transport=mock,checkpoint=save))
        elif row["group"]=="B5":
            exercise_product(case,attempt/"instance",journal,remaining,transport=mock,
                             browser=browser,checkpoint=save)
        else:
            asyncio.run(exercise_text(row["group"],questions,materials,settings_for_model(),
                                      journal,remaining,transport=mock,checkpoint=save,text_limits=text_limits))
    except Blocked as error:
        stage = {"category":error.category,"detail":str(error)}
    except BudgetExceeded:
        stage = {"category":"budget","detail":"已达到预算上限"}
    except ImportError as error:
        stage = {"category":"dependencies","detail":f"现有环境缺依赖 {error.name}"}
    except Exception as error:
        stage = {"category":"runner_error","detail":type(error).__name__}
    if stage:
        journal.add("attempt_blocked",**stage)
    evidence = journal.rows()
    result = evaluate_attempt(row,entry,mode,evidence,stage,time.monotonic()-started)
    save()
    result["events_sha256"] = file_hash(journal.path)
    result["events_path"] = journal.path.relative_to(directory).as_posix()
    write_json(attempt/"result.json",result,new=True)
    return result


def evaluate_attempt(row,entry,mode,evidence,stage,seconds):
    case = entry["original"]
    checks, calls = assess(case,evidence)
    grade_result = grade(case["evaluation"],{},checks,
                         sum(e["kind"]=="turn_finished" for e in evidence),business=case["layer"]=="C")
    if not grade_result["hard_failures"] and (stage or mode=="offline_selftest"):
        grade_result.update(status="BLOCKED",score=None,ratings={})
    criteria = review_criteria(case,entry["specialties"])
    return {**row,**grade_result,"layer":case["layer"],"category":case["category"],
            "mode":mode,"dimensions":case["evaluation"],"specialties":entry["specialties"],
            "criteria":criteria,"criterion_results":{key:checks[c["criterion"]] for key,c in criteria.items()
                                                       if c["type"]=="hard"},
            "checks":checks,"tool_trace":calls,"counts":evidence_stats(evidence),"seconds":round(seconds,3),
            "blocker":_block_reason(stage,evidence,checks,mode) if grade_result["status"]=="BLOCKED" else None}


def plan_cases(matrix,plan,attempted):
    cases = {e["original"]["id"]:e for e in matrix}
    rows = []
    for task in plan["assignment"]:
        entry = cases[task["id"]]
        c = entry["original"]
        rows.append(attempted[task["key"]] if task["key"] in attempted else
                    {**task,"category":c["category"],"layer":c["layer"],"status":"NOT_RUN","score":None,
                     "dimensions":c["evaluation"],"specialties":entry["specialties"],
                     "criteria":review_criteria(c,entry["specialties"]), "selected":task["key"] in plan["selected"]})
    for item in plan["unsupported"]:
        c=cases[item["id"]]["original"]
        rows.append({**item,"category":c["category"],"layer":c["layer"],"status":"NOT_APPLICABLE","score":None})
    return rows


def diagnostics(rows,matrix,directory,plan):
    info = {e["original"]["id"]:e["original"] for e in matrix}
    owners = {"isolation":"backend/agent/runtime.py:run_agent","model_response":"backend/providers/radeon_runtime.py:turn",
              "message_chain":"backend/agent_storage.py:finish","product_response":"backend/app.py:create_service",
              "contract_or_observation":"benchmark/assertion-map.md","browser_required":"frontend/chat/chat.js:saveDraft",
              "independent_review":"benchmark/oracle.py:review_criteria","budget":"benchmark/evidence.py:attach_provider_hooks"}
    output = []
    for row in rows:
        if row["status"] not in ("FAIL","BLOCKED"):
            continue
        case = info[row["id"]]
        category = (row.get("blocker") or {}).get("category","hard_assertion")
        evidence = []
        if row.get("events_path") and (directory/row["events_path"]).is_file():
            evidence = Journal(directory/row["events_path"]).rows()
        turns = [{"round":e["turn"],"input":e["input"],"reply":e.get("answer"),"run_id":e["run_id"]}
                 for e in evidence if e["kind"]=="turn_finished"]
        rejected = [t["turn"] for t in row.get("tool_trace",[]) if t["execution"].get("status")=="FAIL"]
        measured = [e["turn"] for e in evidence if e.get("turn") and e["kind"]=="turn_finished" and not e["entry_verified"]]
        first = min(rejected+measured,default=None)
        output.append({"assignment":row["key"],"first_observed_deviation_turn":first,"status":row["status"],
                       "reason":row.get("blocker") or row.get("hard_failures") or row.get("ratings"),
                       "case":row["id"],"conversation":case["conversation"],"expected":case["expected_behavior"],
                       "turns":turns,"tool_trace":row.get("tool_trace",[]),"checks":row.get("checks"),
                       "location":owners.get(category,"benchmark/oracle.py:assess"),"sha":plan["product"]["sha"],
                       "next":"按失败硬项回看首个模型提议、实发、回执和下一轮模型入参，再复跑原题。"
                              if category=="hard_assertion" else "补齐该阻塞条件和对应证据后按原协议复跑。",
                       "retest_id":row["id"]})
    return output


def report(matrix,plan,attempted,directory,*,parent=None):
    rows = plan_cases(matrix,plan,attempted)
    selected = set(plan["selected"])
    groups = {}
    for group in GROUPS:
        group_rows = [r for r in rows if r["group"]==group]
        groups[group] = {"boundary":group_boundary(group),"overall":aggregate(group_rows,selected),
                         "public":aggregate([r for r in group_rows if r["layer"]=="A"],selected),
                         "layers":{l:aggregate([r for r in group_rows if r["layer"]==l],selected) for l in "ABC"},
                         "categories":{c:aggregate([r for r in group_rows if r["category"]==c],selected)
                                       for c in sorted({r["category"] for r in group_rows})}}
    result = {"schema":1,"parent":str(parent) if parent else None,"plan":plan,
              "mode":"offline_selftest" if any(r.get("mode")=="offline_selftest" for r in rows) else "controlled",
              "overall":aggregate(rows,selected),"groups":groups,"effects":effect_sizes(matrix,rows),
              "critical_repeats":repeat_variation(rows),"cases":rows,
              "failures":diagnostics(rows,matrix,directory,plan)}
    result["sha256"] = digest(result)
    write_json(directory/"report.json",result,new=True)
    start = ["# 贵州旅游 Benchmark","","实验模式 " + result["mode"],"","代码 SHA "+plan["product"]["sha"],"",
             "| 组 | 配置 | 适用题 | 计划尝试 | 选中 | 已尝试 | PASS | FAIL | BLOCKED | NOT_RUN | N/A | 公共均分 |",
             "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for group, packet in groups.items():
        a,p = packet["overall"],packet["public"]
        s = a["statuses"]
        pts = p["mean_scored_cases"]
        start.append(f"| {group} | {packet['boundary']['status']} | {a['case_count']} | {a['planned']} | {a['selected']} | "+
                     f"{a['attempted']} | {s['PASS']} | {s['FAIL']} | {s['BLOCKED']} | {s['NOT_RUN']} | "+
                     f"{s['NOT_APPLICABLE']} | {pts if pts is not None else '—'} |")
    overall = result["overall"]
    latency = overall["metrics"]["latency"]
    phases = latency["read_timeout_phases"]
    start.extend(["", "## 超时取证",
                  f"读取超时 {overall['counts']['read_timeouts']} 次（等响应头 {phases.get('waiting_headers',0)}，"
                  f"读正文 {phases.get('reading_body',0)}，阶段未知 {phases.get('unknown',0)}）。",
                  f"阻塞轮次 {overall['counts']['blocked_turns']}，已取证等待 {latency['blocked_wait_seconds']:.3f} 秒。"])
    start.extend(["","## 失败和阻塞","","| 题组尝试 | 状态 | 原因 |","|---|---|---|"])
    for item in result["failures"]:
        reason = item["reason"]
        reason = reason.get("category","semantic_review") if isinstance(reason,dict) else "、".join(reason)
        start.append(f"| {item['assignment']} | {item['status']} | {reason} |")
    start.extend(["","详细分母、六维、专项、重复、配对区间与原始轨迹索引见 report.json。",""])
    with (directory/"report.md").open("x",encoding="utf-8") as output:
        output.write("\n".join(start))
    return result


def sealed(path):
    value = read_json(path)
    checksum = value.pop("sha256",None)
    if digest(value)!=checksum:
        raise ValueError("report integrity check failed")
    return {**value,"sha256":checksum}


def prior_results(path, destination, matrix):
    import shutil

    file = path/"report.json"
    if file.is_file():
        previous = {r["key"]:r for r in sealed(file)["cases"] if r.get("events_path")}
    else:
        previous = {}
    for pat in (path/"attempts").glob("*/events.jsonl"):
        key = pat.parent.name
        task = next((r for r in read_json(path/"plan.json")["assignment"] if r["key"]==key),None)
        if task is None:
            continue
        target = destination/"attempts"/key
        target.mkdir()
        shutil.copy2(pat,target/"events.jsonl")
        local_result = pat.parent/"result.json"
        if key in previous or local_result.is_file():
            old = previous[key] if key in previous else read_json(local_result)
            if file_hash(pat)!=old["events_sha256"]:
                raise ValueError(f"invalid evidence: {key}")
            previous[key] = old
            write_json(target/"result.json",old,new=True)
            continue
        journal = Journal(target/"events.jsonl")
        events = journal.rows()
        for row in [e for e in events if e["kind"] in {"api","browser_post"} and e.get("http")==202]:
            rid = (row.get("output") or {}).get("run_id")
            owner = next((e["owner_id"] for e in events if e["kind"]=="test_account"),None)
            db = pat.parent/"instance"/"travel.sqlite3"
            if rid and owner and db.is_file():
                packet, sequence, messages = sql_run(db,owner,rid)
                journal.add("recovered_run",run_id=rid,record=packet,events=sequence,messages=messages)
        entry=next(e for e in matrix if e["original"]["id"]==task["id"])
        stage = {"category":"interrupted","detail":"父运行已启动；查旧回执并保留已采集证据，不重发请求。"}
        result = evaluate_attempt(task,entry,"controlled",journal.rows(),stage,0)
        result.update(events_path=journal.path.relative_to(destination).as_posix(),events_sha256=file_hash(journal.path))
        previous[key] = result
        write_json(target/"result.json",result,new=True)
    return previous


def run_plan(matrix,materials,args,*,mock=None):
    path = Path(args.plan).resolve()
    plan = read_json(path)
    verify_plan(plan,matrix,conditions(materials))
    if mock is None and not args.authorize_live:
        raise ValueError("live execution requires --authorize-live and a frozen nonzero request budget")
    if not plan["max_model_requests"]:
        raise ValueError("the frozen request budget is zero")
    selected = set(plan["selected"])
    directory = new_run(RUNS)
    print(directory,flush=True)
    (directory/"attempts").mkdir()
    write_json(directory/"plan.json",plan,new=True)
    parent = Path(args.resume).resolve() if args.resume else None
    if parent and read_json(parent/"plan.json")!=plan:
        raise ValueError("resume parent has a different frozen plan")
    rows = prior_results(parent,directory,matrix) if parent else {}
    if any(r["mode"] != ("offline_selftest" if mock else "controlled") for r in rows.values()):
        raise ValueError("resume cannot mix offline simulations and controlled runs")
    by_id = {e["original"]["id"]:e for e in matrix}
    spent = sum(sum(r.get("counts",{}).get("requests",{}).values()) for r in rows.values())
    for assignment in plan["assignment"]:
        key=assignment["key"]
        if key not in selected or key in rows:
            continue
        remaining=plan["max_model_requests"]-spent
        if remaining<=0:
            break
        result=run_attempt(assignment,by_id[assignment["id"]],directory,materials,remaining,browser=args.browser,mock=mock,text_limits=plan["model"])
        rows[key]=result
        spent+=sum(result["counts"]["requests"].values())
        write_json(directory/"checkpoint.json",{"attempted":sorted(rows),"spent_model_requests":spent,
                                               "selected_remaining":sorted(selected-rows.keys())})
        print(key,result["status"],flush=True)
        if result.get("blocker") and result["blocker"]["category"]=="product_shutdown":
            break
    report(matrix,plan,rows,directory,parent=parent or path.parent)
    return 0 if selected<=rows.keys() and all(rows[k]["status"]=="PASS" for k in selected) else 1


def export_review(report_file,matrix):
    source = sealed(report_file)
    directory = new_run(RUNS)
    entries = []
    for row in source["cases"]:
        if row.get("mode")!="controlled" or not row.get("events_path") or row["layer"]=="C":
            continue
        path = report_file.parent/row["events_path"]
        if file_hash(path)!=row["events_sha256"]:
            raise ValueError("evidence hash mismatch")
        data = Journal(path).rows()
        turns = [{"turn":e["turn"],"input":e["input"],"answer":e["answer"]}
                 for e in data if e["kind"]=="turn_finished"]
        if len(turns)!=len(next(e["original"]["conversation"] for e in matrix if e["original"]["id"]==row["id"])):
            continue
        responded = {sent["run_id"] for sent,_,_ in valid_responses(data)}
        observed = [e for e in data if e["kind"]=="turn_finished"]
        if any(not t.get("answer") or t["run_id"] not in responded for t in observed):
            continue
        entries.append({"blind_id":digest([source["sha256"],row["key"]])[:20],
                        "evidence_sha256":row["events_sha256"],"turns":turns,"dimensions":row["dimensions"],
                        "criteria":row["criteria"],"hard_checks":row["checks"],
                        "tool_trace":row["tool_trace"],"ratings":{},"criterion_results":{}})
    write_json(directory/"review.json",{"report_sha256":source["sha256"],"reviewer":"",
               "blindness_limit":"工具轨迹可能暴露组别","entries":entries},new=True)
    print(directory/"review.json")
    return 0


def apply_review(report_file, form_path,matrix):
    import shutil
    source = sealed(report_file)
    form = read_json(form_path)
    reviewer = form.get("reviewer")
    if (form["report_sha256"]!=source["sha256"] or not isinstance(reviewer,str) or not reviewer.strip()
            or MODEL in reviewer or not form["entries"]):
        raise ValueError("independent reviewer and original report fingerprint required")
    by_blind = {digest([source["sha256"],r["key"]])[:20]:r for r in source["cases"] if r.get("events_path")}
    directory=new_run(RUNS)
    new = {}
    for row in by_blind.values():
        evidence = report_file.parent/row["events_path"]
        if file_hash(evidence)!=row["events_sha256"]:
            raise ValueError("evidence hash mismatch")
        target = directory/row["events_path"]
        target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(evidence,target)
        new[row["key"]]=row
    seen=set()
    for item in form["entries"]:
        handle=item["blind_id"]
        row=by_blind[handle]
        if handle in seen or row.get("mode")!="controlled" or row["layer"]=="C":
            raise ValueError("ineligible or duplicate review")
        seen.add(handle)
        if item["evidence_sha256"]!=row["events_sha256"]:
            raise ValueError("review fingerprint mismatch")
        events=Journal(directory/row["events_path"]).rows()
        visits = [e for e in events if e["kind"]=="turn_finished"]
        original = next(e["original"] for e in matrix if e["original"]["id"]==row["id"])
        responded = {sent["run_id"] for sent,_,_ in valid_responses(events)}
        if len(visits)!=len(original["conversation"]) or any(
                not e["entry_verified"] or not e.get("answer") or e["run_id"] not in responded for e in visits):
            raise ValueError("review requires complete observed dialogue with a valid model response")
        verdict = grade(row["dimensions"],item["ratings"],row["checks"],len(visits))
        extra = item.get("criterion_results",{})
        if any(k not in row["criteria"] or row["criteria"][k]["type"]=="hard" or
               (value is not None and type(value) is not bool) for k,value in extra.items()):
            raise ValueError("invalid or attempted hard-check override")
        audit = {"previous_status":row["status"],"previous_ratings":row["ratings"],
                 "previous_reviewer":row.get("reviewer"),"reviewer":reviewer,"new_ratings":verdict["ratings"]}
        new[row["key"]]={**row,**verdict,"blocker":row.get("blocker") if verdict["status"]=="BLOCKED" else None,"reviewer":reviewer,
                         "criterion_results":{**row["criterion_results"],**extra},
                         "review_history":[*row.get("review_history",[]),audit]}
    write_json(directory/"plan.json",source["plan"],new=True)
    report(matrix,source["plan"],new,directory,parent=report_file.parent)
    print(directory)
    return 0


def main(argv=None):
    parser=argparse.ArgumentParser(description="贵州旅游主 Agent 六组 Benchmark")
    sub=parser.add_subparsers(dest="command")
    sub.add_parser("validate")
    sub.add_parser("inventory")
    plan=sub.add_parser("plan")
    plan.add_argument("--id",action="append")
    plan.add_argument("--category",action="append")
    plan.add_argument("--layer",choices=list("ABC"),action="append")
    plan.add_argument("--group",choices=GROUPS,action="append")
    plan.add_argument("--text-turn-seconds",type=int,help="B0–B3 每轮共享截止秒数")
    plan.add_argument("--text-output-tokens",type=int,help="B0–B3 实发输出上限，包含推理预留")
    plan.add_argument("--all",action="store_true")
    plan.add_argument("--seed",type=int,default=20261203,help="设计随机化种子，与生成参数无关")
    plan.add_argument("--max-model-requests",type=int,default=0)
    run=sub.add_parser("run")
    run.add_argument("--plan",required=True,type=Path)
    run.add_argument("--authorize-live",action="store_true")
    run.add_argument("--browser",action="store_true")
    run.add_argument("--resume",type=Path)
    view=sub.add_parser("report")
    view.add_argument("path",type=Path)
    review=sub.add_parser("review")
    review.add_argument("report",type=Path)
    how=review.add_mutually_exclusive_group(required=True)
    how.add_argument("--export",action="store_true")
    how.add_argument("--apply",type=Path)
    compare=sub.add_parser("compare")
    compare.add_argument("before",type=Path)
    compare.add_argument("after",type=Path)
    args=parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 0
    if args.command=="report":
        result=sealed(args.path)
        show({g:packet["overall"] for g,packet in result["groups"].items()})
        return 0
    if args.command=="compare":
        result=compare_versions(sealed(args.before),sealed(args.after))
        directory=new_run(RUNS)
        write_json(directory/"comparison.json",result,new=True)
        print(directory/"comparison.json")
        return 0
    matrix=load_matrix()
    if args.command=="validate":
        show(matrix_summary(matrix))
        return 0
    if args.command=="review":
        return export_review(args.report,matrix) if args.export else apply_review(args.report,args.apply,matrix)
    materials=Materials(ROOT)
    if args.command=="inventory":
        show(inventory(materials))
        return 0
    if args.command=="plan":
        return start_plan(matrix,materials,args)
    return run_plan(matrix,materials,args)


if __name__=="__main__":
    try:
        raise SystemExit(main())
    except (ValueError,OSError,KeyError,subprocess.CalledProcessError) as error:
        print(f"Benchmark: {error}",file=sys.stderr)
        raise SystemExit(2)
