"""Scoring, coverage, repeated-case aggregation, and paired estimands."""
from collections import Counter, defaultdict
from datetime import datetime
from math import ceil
import random
from statistics import mean, stdev

from .core import GROUPS
from .evidence import packets, valid_responses

WEIGHTS = {"understanding":15,"decision":15,"tools":20,"grounding":15,"memory":15,"completion":20}
FINAL = ("PASS","FAIL")
STATES = (*FINAL,"BLOCKED","NOT_RUN","NOT_APPLICABLE")
METRICS = ("understanding","local_knowledge","memory","planning","skills","tool_selection",
           "tool_parameters","tool_use","delivery","transaction","latency","token_cost")


def grade(dimensions, ratings, checks, turn_count, *, business=False):
    if not checks:
        raise ValueError("hard check inventory is required")
    hard_failure = [k for k,v in checks.items() if v is False]
    unresolved = [k for k,v in checks.items() if v is None]
    for value in checks.values():
        if value is not None and type(value) is not bool:
            raise ValueError("invalid hard check status")
    score = None
    scored = []
    if business and not unresolved:
        ratings = {"completion":{"score":0 if hard_failure else 5,
                   "reason":"独立业务断言","evidence":list(checks)}}
    if ratings:
        if set(dimensions)!=set(ratings):
            raise ValueError("rating dimensions do not match the frozen case")
        for dimension in dimensions:
            cell = ratings[dimension]
            value = cell.get("score")
            if (type(value) is not int or not 0<=value<=5 or not cell.get("reason","").strip()
                    or not cell.get("evidence") or not all(isinstance(e,str) and e.strip() for e in cell["evidence"])):
                raise ValueError(f"invalid grade evidence: {dimension}")
            turns = cell.get("turns",[])
            if not business and (not turns or any(type(n) is not int or not 1<=n<=turn_count for n in turns)):
                raise ValueError(f"invalid turn for grade: {dimension}")
            scored.append((WEIGHTS[dimension],value))
        if not unresolved:
            score = 20*sum(w*v for w,v in scored)/sum(w for w,_ in scored)
    if hard_failure:
        status = "FAIL"
    elif score is None:
        status = "BLOCKED"
    else:
        status = "PASS" if score>=80 and min(v for _,v in scored)>=3 else "FAIL"
    return {"status":status,"score":round(score,2) if score is not None else None,"ratings":ratings or {},
            "hard_failures":hard_failure,"unresolved":unresolved}


def fraction(num, den):
    return round(num/den, 6) if den else None


def distribution(values):
    a = sorted(values)
    n = len(a)
    return {"n":n,"mean":mean(a) if n else None,"p50":a[ceil(.5*n)-1] if n else None,
            "p95":a[ceil(.95*n)-1] if n else None}


def blocked_turn_observations(events):
    active = None
    observations = []
    for event in events:
        if event["kind"] == "turn_started":
            active = event
        elif event["kind"] == "turn_finished":
            active = None
        elif event["kind"] == "attempt_blocked" and active:
            seconds = None
            if active.get("at") and event.get("at"):
                elapsed = datetime.fromisoformat(event["at"]) - datetime.fromisoformat(active["at"])
                seconds = round(elapsed.total_seconds(), 3)
            observations.append({"turn":active["turn"], "category":event["category"], "seconds":seconds})
            active = None
    return observations


def evidence_stats(events):
    paired = packets(events)
    usage = [r["payload"].get("usage") or {} for _,r in paired]
    valid = valid_responses(events)
    requests = [e for e in events if e["kind"]=="model_request"]
    used = [e for e in events if e["kind"]=="turn_finished"]
    synthetic_kb = any(e["kind"]=="supplier_world" and e["tool"]=="search_guizhou_knowledge" for e in events)
    turn_failures = [e for e in events if e["kind"]=="attempt_blocked" and e.get("category")=="turn_timeout"]
    read_phases = Counter(e.get("phase", "unknown") for e in events
                          if e["kind"] == "request_outcome" and e.get("outcome") == "network_read_timeout")
    blocked = blocked_turn_observations(events)
    good_requests = {(r["mode"],r["request_id"]) for _,r,_ in valid}
    counts = Counter(e["mode"] for e in requests)
    successful = Counter(mode for mode,_ in good_requests)
    suppliers = Counter(e["mode"] for e in events if e["kind"]=="supplier_result")
    records = [(turn["record"].get("result") or {}).get("trace",{}).get("tools",[])
               for turn in used if turn.get("record")]
    if synthetic_kb:
        suppliers["simulated_provider"] += sum(t.get("name")=="search_guizhou_knowledge" for rows in records for t in rows)
    return {"requests":dict(counts),"valid_model_responses":dict(successful),
            "failed_or_empty":{k:v-successful[k] for k,v in counts.items()},
            "provider_attempts":sum(suppliers.values()),"suppliers":dict(suppliers),
            "blocked_supplier_attempts":sum(e["kind"]=="supplier_unavailable" for e in events),
            "tool_proposals":sum(len(m.get("tool_calls") or []) for _,_,m in valid),
            "executed_tools":sum(t.get("status") not in {"reused","SKIPPED"} for rows in records for t in rows),
            "rejected_or_failed_tools":sum(t.get("status")=="FAIL" for rows in records for t in rows),
            "cache":sum(t.get("status")=="reused" for rows in records for t in rows),
            "real_local_tool":sum(t.get("status")=="PASS" and t.get("name") in
                ({"resolve_guizhou_place","read_saved_trip"} if synthetic_kb else
                 {"resolve_guizhou_place","read_saved_trip","search_guizhou_knowledge"})
                for rows in records for t in rows),
            "db_verified":sum(bool(e.get("entry_verified") and e.get("record") and
                                   e.get("entry")!="readonly_runtime") for e in used),
            "browser_verified":sum(bool(e.get("verified")) for e in events if e["kind"]=="browser_turn"),
            "turns":len(used),"turn_seconds":[e["seconds"] for e in used],"timeouts":len(turn_failures)+sum(read_phases.values()),
            "read_timeouts":sum(read_phases.values()), "read_timeout_phases":dict(read_phases),
            "blocked_turns":len(blocked), "blocked_turn_observations":blocked,
            "model_usage_responses":sum(type(u.get("prompt_tokens")) is int and type(u.get("completion_tokens")) is int for u in usage),
            "input_tokens":sum(u["prompt_tokens"] for u in usage if type(u.get("prompt_tokens")) is int) if usage else None,
            "output_tokens":sum(u["completion_tokens"] for u in usage if type(u.get("completion_tokens")) is int) if usage else None,
            "cost":{"amount":None,"currency":None,"basis":"未取账单或核实单价"}}


def bootstrap(values, strata=None, *, iterations=10000, seed=20261203):
    if not values:
        return None
    groups = defaultdict(list)
    for case_id,value in values.items():
        groups[(strata or {}).get(case_id,"all")].append(value)
    if all(len(v)==1 for v in groups.values()):
        m = mean(values.values())
        return [round(m,6),round(m,6)]
    rng = random.Random(seed)
    candidates = list(groups.values())
    n = len(values)
    draws = sorted(sum(sum(rng.choices(g,k=len(g))) for g in candidates)/n for _ in range(iterations))
    return [round(draws[max(0,ceil(.025*iterations)-1)],6),round(draws[ceil(.975*iterations)-1],6)]


def paired(cells, coefficients, *, strata=None, iterations=10000, maximum=100):
    if iterations < 1:
        raise ValueError("bootstrap requires at least one draw")
    deltas, excluded, available = {}, {}, {}
    low, high = [], []
    for uid, groups in cells.items():
        expected = [groups.get(g) for g in coefficients]
        missing = [g for g in coefficients if not groups.get(g) or any(x is None for x in groups[g])]
        usable = {g:mean(x for x in groups.get(g,[]) if x is not None) for g in coefficients
                  if any(x is not None for x in groups.get(g,[]))}
        if len(usable)==len(coefficients):
            available[uid] = sum(coefficients[g]*usable[g] for g in coefficients)
        lo,hi = 0,0
        for g, series in zip(coefficients,expected):
            scores = series or [None]
            known = sum(x for x in scores if x is not None)
            limit = (known+maximum*sum(x is None for x in scores))/len(scores)
            lower = known/len(scores)
            lo += coefficients[g]*(lower if coefficients[g]>0 else limit)
            hi += coefficients[g]*(limit if coefficients[g]>0 else lower)
        low.append(lo)
        high.append(hi)
        if missing:
            excluded[uid] = "缺少完整计划重复：" + ", ".join(missing)
            continue
        deltas[uid] = round(sum(coef*mean(groups[g]) for g,coef in coefficients.items()),6)
    return {"applicable":len(cells),"n":len(deltas),"mean":round(mean(deltas.values()),6) if deltas else None,
            "ci95":bootstrap(deltas,strata,iterations=iterations),"points":deltas,"excluded":excluded,
            "available_case":{"n":len(available),"mean":round(mean(available.values()),6) if available else None},
            "missing_bounds":[round(mean(low),6),round(mean(high),6)] if low else None}


def _status(row):
    return row["status"] if row else "NOT_RUN"


def aggregate(rows, selected=()):
    counts = Counter(_status(row) for row in rows)
    selected = set(selected)
    judged = counts["PASS"]+counts["FAIL"]
    cells = defaultdict(list)
    latencies = []
    blocked_latencies = []
    read_phases = Counter()
    dimensions = defaultdict(list)
    cell_metrics = defaultdict(list)
    totals = Counter()
    for row in rows:
        if row["status"]=="NOT_APPLICABLE":
            continue
        cells[row["id"]].append(row)
        usage = row.get("counts",{})
        latencies.extend(usage.get("turn_seconds",[]))
        blocked_latencies.extend(t["seconds"] for t in usage.get("blocked_turn_observations", [])
                                 if t["seconds"] is not None)
        read_phases.update(usage.get("read_timeout_phases", {}))
        for k in ("read_timeouts","blocked_turns","real_local_tool","cache","db_verified","browser_verified","tool_proposals","executed_tools",
                  "provider_attempts","blocked_supplier_attempts","model_usage_responses","timeouts"):
            totals[k] += usage.get(k,0)
        for name,n in usage.get("requests",{}).items():
            totals["model_requests_"+name] += n
        for name,n in usage.get("suppliers",{}).items():
            totals[name] += n
    scores, task_success, complete_scores = [], [], []
    for uid, cases in cells.items():
        judged_rows = [r for r in cases if r["status"] in FINAL]
        if judged_rows:
            task_success.append(mean(r["status"]=="PASS" for r in judged_rows))
        points = [r["score"] for r in cases if r.get("score") is not None]
        if points:
            scores.append(mean(points))
        if len(points)==len(cases):
            complete_scores.append(mean(points))
        for dim in WEIGHTS:
            values = [r["ratings"][dim]["score"] for r in cases
                      if dim in r.get("ratings",{}) and r.get("score") is not None]
            if values:
                dimensions[dim].append(mean(values))
        for metric in METRICS[:8]:
            expected = done = correct = 0
            for r in cases:
                criteria = r.get("criteria",{})
                for key,c in criteria.items():
                    if metric in c["metrics"]:
                        expected += 1
                        val = r.get("criterion_results",{}).get(key)
                        done += val is not None
                        correct += val is True
            if expected:
                cell_metrics[metric].append((correct,done,expected))
    applicable = len(rows)-counts["NOT_APPLICABLE"]
    measured = [r["counts"] for r in rows if r.get("counts",{}).get("model_usage_responses",0) and
                sum(r["counts"]["requests"].values())==r["counts"]["model_usage_responses"]]
    complete_measured = [r for r in measured if r.get("input_tokens") is not None and r.get("output_tokens") is not None]
    metrics = {}
    for metric in METRICS[:8]:
        local = cell_metrics[metric]
        values = [(n,d) for n,d,_ in local if d]
        metrics[metric] = {"correct":sum(n for n,_,_ in local),"judged":sum(d for _,d,_ in local),
                           "planned":sum(total for _,_,total in local),"rated_cases":len(values),
                           "rate":mean(n/d for n,d in values) if values else None,
                           "coverage":fraction(sum(d for _,d,_ in local),sum(t for _,_,t in local))}
    metrics["local_knowledge"]["missing_gold"] = sum(any("K" in r.get("specialties",[]) for r in v) for v in cells.values())
    metrics["skills"]["missing_frozen_step_mapping"] = sum(any("S" in r.get("specialties",[]) for r in v) for v in cells.values())
    delivery_kinds = defaultdict(list)
    for r in rows:
        if r["status"] in FINAL:
            mode = r.get("mode")
            if mode == "offline_selftest":
                kind = mode
            elif r["layer"]=="C":
                kind = "db_transaction"
            elif r["layer"]=="B":
                kind = "controlled_supplier" if r.get("counts",{}).get("suppliers",{}).get("simulated_provider") else "tool_attempt"
            else:
                kind = "text"
            delivery_kinds[kind].append(r)
    metrics["delivery"] = {k:{"passing":sum(r["status"]=="PASS" for r in v),"judged":len(v),
                               "rate":fraction(sum(r["status"]=="PASS" for r in v),len(v))}
                           for k,v in delivery_kinds.items()}
    tx = [r for r in rows if r["layer"]=="C" and r["status"] in FINAL]
    metrics["transaction"] = {"passing":sum(r["status"]=="PASS" for r in tx),"judged":len(tx),
                              "rate":fraction(sum(r["status"]=="PASS" for r in tx),len(tx))}
    metrics["latency"] = {"turn":distribution(latencies + blocked_latencies),
                          "completed_turn":distribution(latencies), "blocked_turn":distribution(blocked_latencies),
                          "blocked_wait_seconds":round(sum(blocked_latencies), 3),
                          "read_timeout_phases":dict(read_phases),
                          "attempt":distribution([r["seconds"] for r in rows if r.get("seconds") is not None])}
    metrics["token_cost"] = {"measured":len(complete_measured),
                            "mean_input":mean(r["input_tokens"] for r in complete_measured) if complete_measured else None,
                            "mean_output":mean(r["output_tokens"] for r in complete_measured) if complete_measured else None,
                            "amount":None,"currency":None,"unknown_attempts":judged+counts["BLOCKED"]}
    stable = sum(all(r["status"]=="PASS" for r in rs) for rs in cells.values())
    return {"statuses":{s:counts[s] for s in STATES},"planned":applicable,
            "selected":sum(row.get("key") in selected for row in rows),
            "attempted":judged+counts["BLOCKED"],"judged":judged,
            "n_scored_cases":len(scores),"case_count":len(cells),"pass_fraction":mean(task_success) if task_success else None,
            "attempt_pass_rate":fraction(counts["PASS"],judged),"judged_coverage":fraction(judged,applicable),
            "executed_coverage":fraction(judged+counts["BLOCKED"],applicable),"stable_pass_cases":stable,
            "observed_coverage":fraction(counts["PASS"],applicable),
            "observed_deliverable_from_100":stable/100,
            "mean_scored_cases":mean(scores) if scores else None,
            "full_applicable_score":mean(complete_scores) if cells and len(complete_scores)==len(cells) else None,
            "dimensions":{d:{"n":len(dimensions[d]),"applicable":sum(d in v[0]["dimensions"] for v in cells.values()),
                             "mean":mean(dimensions[d]) if dimensions[d] else None} for d in WEIGHTS},
            "counts":dict(totals),"metrics":metrics}


def effect_sizes(matrix, rows):
    case_results = {(r["group"],r["id"],r["repeat"]):r for r in rows if r.get("repeat")}
    contrasts = [
        ("B1-B0",{"B1":1,"B0":-1},["public","K"]),("B2-B0",{"B2":1,"B0":-1},["public","S"]),
        ("B3-B1",{"B3":1,"B1":-1},["public","S"]),("B3-B2",{"B3":1,"B2":-1},["public","K"]),
        ("interaction",{"B3":1,"B1":-1,"B2":-1,"B0":1},["public","K_and_S"]),
        ("B4-B3",{"B4":1,"B3":-1},["public"]),("B5-B4",{"B5":1,"B4":-1},["public","B","shared"]),
        ("B5-B0",{"B5":1,"B0":-1},["public"])]
    output = {}
    for name,coef,slices in contrasts:
        out = output[name] = {}
        for subset in slices:
            entries = [entry for entry in matrix if all(entry["groups"][g]=="APPLICABLE" for g in coef)
                       and _slice(entry,subset)]
            strata = {e["original"]["id"]:e["original"]["category"] for e in entries} if subset=="public" else None
            metric = out[subset] = {}
            for dim in ("score","pass_pp",*WEIGHTS):
                values, excluded_review = {}, {}
                for e in entries:
                    case = e["original"]
                    if dim in WEIGHTS and dim not in case["evaluation"]:
                        continue
                    uid = case["id"]
                    collected = {g:[case_results.get((g,uid,n),{})
                                    for n in range(1,e["repetitions"]+1)] for g in coef}
                    rated = [r for group in collected.values() for r in group if r.get("score") is not None]
                    comparable = len({(r.get("reviewer"),r.get("mode")) for r in rated})<=1
                    values[uid] = {g:[_value(r,dim) if comparable else None for r in rs]
                                   for g,rs in collected.items()}
                    if not comparable:
                        excluded_review[uid] = "评审身份或模式不一致"
                metric[dim] = paired(values,coef,strata=strata,maximum=5 if dim in WEIGHTS else 100)
                metric[dim]["excluded"].update(excluded_review)
            if len(coef)==2:
                a,b = coef
                flips = Counter()
                for entry in entries:
                    uid = entry["original"]["id"]
                    for repeat in range(1,entry["repetitions"]+1):
                        before = _status(case_results.get((b,uid,repeat)))
                        after = _status(case_results.get((a,uid,repeat)))
                        if before in FINAL and after in FINAL:
                            flips[before+"→"+after] += 1
                metric["attempt_transitions"] = dict(flips)
    return output


def _slice(entry, subset):
    layer = entry["original"]["layer"]
    tags = set(entry["specialties"])
    return {"public":layer=="A","B":layer=="B","shared":layer!="C","K":"K" in tags,"S":"S" in tags,
            "K_and_S":{"K","S"}<=tags}[subset]


def _value(row, dim):
    if dim=="score":
        return row.get("score")
    if dim=="pass_pp":
        return (100 if row["status"]=="PASS" else 0) if row.get("status") in FINAL else None
    if row.get("score") is not None:
        return row["ratings"][dim]["score"]
    return None


def repeat_variation(rows):
    cases = defaultdict(list)
    for r in rows:
        if r.get("repeat"):
            cases[(r["group"],r["id"])].append(r)
    return [{"group":group,"case":uid,"scores":points,"statuses":statuses,
             "range":max(nums)-min(nums) if len(nums)>1 else None,
             "sample_stdev":stdev(nums) if len(nums)>1 else None,
             "flip":set(FINAL)<=set(statuses)}
            for (group,uid), items in cases.items() if len(items)>1
            for ordered in [sorted(items,key=lambda item:item["repeat"])]
            for points in [[r.get("score") for r in ordered]]
            for nums in [[v for v in points if v is not None]]
            for statuses in [[r["status"] for r in ordered]]]


def compare_versions(before,after):
    old = {r["key"]:r for r in before["cases"] if r.get("key")}
    current = {r["key"]:r for r in after["cases"] if r.get("key")}
    drift = [k for k in ("protocol","clock","model","materials","supplier_mode","review_mode")
             if before["plan"].get(k) != after["plan"].get(k)]
    sets = defaultdict(dict)
    excluded,transitions = {}, Counter()
    for key,row in current.items():
        prior = old.get(key)
        if prior is None:
            excluded[key] = "previous assignment absent"
        elif drift:
            excluded[key] = "conditions differ: " + ", ".join(drift)
        elif any(row.get(k)!=prior.get(k) for k in ("case_sha256","reviewer","mode")):
            excluded[key] = "case, reviewer or execution mode differs"
        elif row["status"] not in FINAL or prior["status"] not in FINAL or row.get("score") is None or prior.get("score") is None:
            excluded[key] = "insufficient scored evidence"
        else:
            sets[(row["group"],row["id"])][row["repeat"]] = (prior,row)
            transitions[prior["status"]+"→"+row["status"]] += 1
    paired_per_group = {}
    for group in GROUPS:
        cells = {}
        for r in current.values():
            uid = r["id"]
            if r["group"]!=group or uid in cells:
                continue
            count = max(q["repeat"] for q in current.values() if q["id"]==uid and q["group"]==group)
            available = sets.get((group,uid),{})
            cells[uid]={"after":[available[n][1]["score"] if n in available else None for n in range(1,count+1)],
                        "before":[available[n][0]["score"] if n in available else None for n in range(1,count+1)]}
        sections = {"score":paired(cells,{"after":1,"before":-1}),"dimensions":{}}
        for dimension in WEIGHTS:
            dimension_cells = {}
            for uid in cells:
                rows = [r for r in current.values() if r["group"]==group and r["id"]==uid]
                if dimension not in rows[0]["dimensions"]:
                    continue
                available = sets.get((group,uid),{})
                repeat_count = len(rows)
                dimension_cells[uid] = {
                    side:[_value(available[n][index],dimension) if n in available else None
                          for n in range(1,repeat_count+1)]
                    for index,side in enumerate(("before","after"))}
            sections["dimensions"][dimension] = paired(dimension_cells,{"after":1,"before":-1},maximum=5)
        paired_per_group[group] = sections
    return {"before_sha":before["plan"]["product"]["sha"],"after_sha":after["plan"]["product"]["sha"],
            "drift":drift,"transitions":dict(transitions),"excluded":excluded,"groups":paired_per_group,
            "coverage_before":{g:before["groups"][g]["overall"]["judged_coverage"] for g in GROUPS},
            "coverage_after":{g:after["groups"][g]["overall"]["judged_coverage"] for g in GROUPS}}
