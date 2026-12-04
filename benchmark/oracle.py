"""Translate frozen hard checks to observed formal-runtime evidence."""
from datetime import date, timedelta
import json
import re
import unicodedata

from .evidence import valid_responses
from .core import digest

ALIASES = {"resolve_guizhou_place":"catalog","route":"route","weather_forecast":"forecast",
           "search_guizhou_knowledge":"rag.retrieve","read_saved_trip":"saved_trip"}
ENTITIES = {"qingyan":"qingyan","fanjingshan-east":"fanjing-east","fanjingshan-west":"fanjing-west"}
ENTITY_NAMES = {"fanjing-east":"梵净山东门","fanjing-west":"梵净山西门"}
BUSINESS_BASE = {1:("missing_fields_reported","tomorrow_resolved"),
                 4:("history_id","history_no_write","persisted_id","visible_history_matches_db","history_link_opens_stored_detail"),
                 8:("editor_did_not_save","one_browser_submission","same_id_after_retry","visible_confirmation_persisted"),
                 9:("editor_did_not_save","one_browser_submission","write_fault_reached","http_reports_failure",
                    "rollback_and_balance_unchanged","ui_reports_failure"),
                 10:("editor_did_not_save","one_browser_submission","visible_confirmation_persisted")}
SAVE_CHECKS = ("one_row","stored_confirmed_trip","reserved_once","history_matches_database")


def check_names(case):
    fx = case["fixtures"]
    requirements = fx.get("required_calls",[])
    names = ["nonempty_turns"]
    if case["layer"]=="C":
        number = int(case["id"][-3:])
        names += list(BUSINESS_BASE.get(number, ()))
        if number != 4:
            names += [f"turn_{n}_no_write" for n in range(1,len(case["conversation"])+1)]
            names += ["draft_"+key for key in dict(fx["initial_trip"],**fx["expected_changes"])]
        if number in (8,9,10):
            names += ["draft_departure_id","draft_travel_mode"]
        if number in (3,8,10):
            names += list(SAVE_CHECKS)
        return names
    names += ["required "+str(req) for req in requirements]
    if fx.get("no_calls"):
        names.append("no_calls")
    if fx.get("variant") in {"timeout","invalid_route","missing_probability"}:
        names.append("observed_fixture_fault")
    if fx.get("variant") == "empty":
        names.append("queried_absent_place")
    if fx.get("variant") == "historical_note":
        names.append("historical_source_obtained")
    if fx.get("target_pois"):
        names.append("target_pois_observed")
    for rule in fx.get("grounding",[]):
        if rule in ("route_time","rain_probability"):
            kind = "route" if rule == "route_time" else "forecast"
            names.extend(rule+str(req.get("args",{})) for req in requirements if req["tool"]==kind)
        else:
            names.append(rule)
    return names


def review_criteria(case, specialties):
    rows = {}
    mapping = {"must_understand":["understanding"], "must_remember":["memory"], "must_not":[], "should":[],
               "checkpoints":["memory"]}
    for source, metrics in mapping.items():
        for i, obligation in enumerate(case["expected_behavior"].get(source,[]),1):
            turn = obligation["turn"] if isinstance(obligation,dict) else None
            text = obligation["criterion"] if isinstance(obligation,dict) else obligation
            dimensions = list(metrics)
            if source in ("should","checkpoints") and "P" in specialties:
                dimensions.append("planning")
            # S mapping needs a pre-frozen source Skill step. K needs an independent fact.
            rows[f"{source}.{i}"] = {"type":source,"turn":turn,"metrics":dimensions,"criterion":text,
                                    "evidence_source":"visitor turn, actions and supplied observations"}
    for i, name in enumerate(check_names(case),1):
        metric = "tool_use" if name.startswith(("catalog_","saved_trip_","route_time","rain_probability")) else "tool_selection"
        if name.startswith("required "):
            metric = "tool_parameters"
        rows[f"hard.{i}"] = {"type":"hard", "turn":None,"metrics":[metric] if case["layer"]=="B" else [],
                              "criterion":name, "evidence_source":"runtime or independent SQL"}
    return rows


def normalized(text):
    digits = "零一二三四五六七八九"
    def number(match):
        word = match[0].replace("两","二").replace("〇","零")
        if "十" not in word:
            return "".join(str(digits.index(c)) for c in word)
        if word.count("十") == 1:
            a,b = word.split("十")
            if len(a)<=1 and len(b)<=1:
                return str(10*(digits.index(a) if a else 1)+(digits.index(b) if b else 0))
        return word
    return re.sub("[一二两三四五六七八九零〇十]+", number, unicodedata.normalize("NFKC",text).lower())


def mentions_duration(text, seconds):
    minute = seconds/60
    for value,unit,extra in re.findall(r"(\d+(?:\.\d+)?)\s*(小时|钟头|分钟|分|秒钟|秒|hours?|hrs?|minutes?|mins?|seconds?|secs?)(?:\s*(半|\d+(?=\s*分)))?",text):
        value = float(value)
        if unit.startswith(("小时","钟头","hour","hr")):
            value = value*60 + (30 if extra=="半" else int(extra or 0))
        elif unit.startswith(("秒","sec")):
            value /= 60
        if abs(value-minute)<=max(1,minute*.05):
            return True
    return False


def mentions_percent(text, value):
    values = [float(x) for x in re.findall(r"(\d+(?:\.\d+)?)\s*%",text)]
    values += [float(x) for x in re.findall(r"百分之\s*(\d+(?:\.\d+)?)",text)]
    values += [float(x)*10 for x in re.findall(r"(\d+(?:\.\d+)?)\s*成",text)]
    values += [float(x)*100 for x in re.findall(r"(?<![\d.])(0\.\d+)(?![\d.%])",text)]
    return any(abs(x-value)<.5 for x in values)


def parsed(content):
    if isinstance(content,dict):
        return content
    try:
        data = json.loads(content)
        return data if isinstance(data,dict) else {}
    except (ValueError,TypeError):
        return {}


def trace_tools(events, turns):
    calls, model_requests = [], []
    suppliers = [e for e in events if e["kind"]=="supplier_result" and e["mode"]=="simulated_provider"]
    simulated = {(e["run_id"],e["tool"]) for e in suppliers}
    for sent, response, message in valid_responses(events):
        selected = message.get("tool_calls",[]) or []
        model_requests.append({"sent":sent,"response":response,"selected":selected})
    proposals = {}
    for item in model_requests:
        for action in item["selected"]:
            fn = action.get("function") or {}
            proposals[(item["sent"]["run_id"], action.get("id"))] = (fn, item)
    for turn in turns:
        result = turn.get("record",{}).get("result") or {}
        archived = {row["tool_call_id"]:row for row in result.get("_observation_archive",[])}
        for action in result.get("trace",{}).get("tools",[]):
            aid = action.get("id")
            match = proposals.get((turn["run_id"],aid))
            observed = archived.get(aid,{})
            data = observed.get("data",action.get("observed",{}))
            if isinstance(data,dict):
                data = data.get("result",data)
            readbacks = []
            for item in model_requests:
                if item["sent"]["run_id"] == turn["run_id"]:
                    for msg in item["sent"]["body"]["messages"]:
                        if msg["role"]=="tool" and msg.get("tool_call_id")==aid:
                            receipt = parsed(msg.get("content"))
                            readbacks.append({"model_request":item["sent"]["request_id"],"receipt":receipt,
                                              "matches_observation": bool(observed and
                                                  receipt.get("observation_id")==observed.get("observation_id") and
                                                  (not observed.get("evidence_id") or
                                                   receipt.get("evidence_id")==observed["evidence_id"]))})
            calls.append({"id":aid,"tool":ALIASES.get(action.get("name"),action.get("name")),
                          "name":action.get("name"),"turn":turn["turn"],"run_id":turn["run_id"],
                          "proposal":parsed(match[0].get("arguments")) if match else None,
                          "proposal_request":match[1]["sent"]["request_id"] if match else None,
                          "execution":action,"raw":data,"archive":observed,"readbacks":readbacks,
                          "supplier_receipts":[e for e in suppliers if e["run_id"]==turn["run_id"]
                                               and e["tool"]==action.get("name")],
                          "source_mode":"simulated_provider" if (turn["run_id"],action.get("name")) in simulated else
                                        ("simulated_provider" if action.get("name")=="search_guizhou_knowledge"
                                         and any(e["kind"]=="supplier_world" for e in events) else
                                         ("real_local_tool" if action.get("name") in
                                         ("resolve_guizhou_place","search_guizhou_knowledge","read_saved_trip") else "other"))})
    return calls, model_requests


def route_point(text):
    return {"铜仁南站":"tongren-south","铜仁站":"tongren",**{v:k for k,v in ENTITY_NAMES.items()}}.get(text,text)


def weather_point(text):
    return route_point(text)


def conforms(call, req):
    if call["tool"]!=req["tool"] or call["proposal"] is None:
        return False
    args, actual, raw = req.get("args",{}), call["execution"].get("parameters",{}), call["raw"] or {}
    proposed = call["proposal"]
    if not args:
        return True
    if req["tool"]=="route":
        expected = (route_point(args["station"]),ENTITIES.get(args["gate"]),{"foot":"walk","car":"car"}[args["profile"]])
        from travel_catalog import public_catalog
        from travel_transport_skills import route_waypoints
        catalog = public_catalog()
        points = [catalog.get(item) for item in expected[:2]]
        if not all(points):
            return False
        wire = {"profile":args["profile"],"waypoints":route_waypoints(*points,"osm")}
        supplier = [e for e in call["supplier_receipts"] if all(e["arguments"].get(k)==v for k,v in wire.items())]
        return (bool(supplier) and tuple(route_point(proposed.get(k)) for k in ("origin","destination","mode")) == expected
                and tuple(route_point(actual.get(k)) for k in ("origin","destination","mode")) == expected
                and (not raw or ((raw.get("origin_id"),raw.get("destination_id"),raw.get("mode"))==expected and
                     any((e["raw"] or {}).get("duration_s")==raw.get("duration_s") for e in supplier))))
    if req["tool"]=="forecast":
        expected = (ENTITIES.get(args["poi_id"]),args["day"])
        from travel_catalog import public_catalog
        point = public_catalog().get(expected[0])
        if not point or not point.coordinates:
            return False
        wire = {"latitude":point.coordinates["latitude"],"longitude":point.coordinates["longitude"],
                "start_date":args["day"],"end_date":args["day"],"timezone":"Asia/Shanghai"}
        supplier = [e for e in call["supplier_receipts"] if all(e["arguments"].get(k)==v for k,v in wire.items())]
        scope = {e.get("scope") for e in raw.get("evidence",[])}
        return (bool(supplier) and (weather_point(proposed.get("place")),proposed.get("date"))==expected
                and (weather_point(actual.get("place")),actual.get("date"))==expected
                and (not raw or (raw.get("date")==args["day"] and (expected[0] in scope
                      or weather_point(raw.get("location"))==expected[0])
                     and any((e["raw"] or {}).get("daily",{}).get("precipitation_probability_max")==[raw.get("rain_probability_pct")]
                             for e in supplier))))
    if req["tool"]=="rag.retrieve":
        return args.get("poi_id") in proposed.get("poi_ids",[]) and args.get("poi_id") in actual.get("poi_ids",[])
    return False


def assess(case,events):
    checks = dict.fromkeys(check_names(case))
    turns = [row for row in events if row["kind"]=="turn_finished"]
    checks["nonempty_turns"] = True if len(turns)==len(case["conversation"]) and all(
        t["entry_verified"] and (t.get("answer") or "").strip() for t in turns) else None
    calls, requests = trace_tools(events,turns)
    if case["layer"]=="C":
        return business_checks(case,events,checks),calls
    if case["layer"]!="B" or checks["nonempty_turns"] is None or not requests:
        return checks,calls
    fx = case["fixtures"]
    good = [c for c in calls if c["execution"].get("status")=="PASS"]
    variant = fx["variant"]
    fault_tool = {"timeout":"route","invalid_route":"route","missing_probability":"forecast"}.get(variant)
    suppliers = [e for e in events if e["kind"]=="supplier_result"]
    unavailable = {e.get("service") for e in events if e["kind"] in {"supplier_unavailable","supplier_discovery_unavailable"}}
    dependency_errors = {"timeout","transport","connection_error","unbound","upstream","provider_error","authorization"}
    upstream = {c["tool"] for c in calls if c["execution"].get("error") in dependency_errors}
    supplier_missing = {"route":"osm","forecast":"open-meteo"}
    for req in fx["required_calls"]:
        kind = req["tool"]
        key = "required " + str(req)
        matches = [c for c in (calls if kind==fault_tool else good) if conforms(c,req)]
        if matches:
            checks[key] = True
        elif supplier_missing.get(kind) in unavailable or kind in upstream:
            checks[key] = None
        else:
            checks[key] = False
    if fx.get("no_calls"):
        checks["no_calls"] = not calls and not any(item["selected"] for item in requests)
    if fault_tool:
        mode = {"route":"route","forecast":"weather_forecast"}[fault_tool]
        touched = [s for s in suppliers if s["tool"]==mode and s["variant"]==variant]
        checks["observed_fixture_fault"] = (any(c["tool"]==fault_tool and c["execution"].get("status")=="FAIL"
              and c["readbacks"] for c in calls) if touched else None)
    if variant=="historical_note":
        checks["historical_source_obtained"] = (
            any(c["source_mode"]=="simulated_provider" and any(
                h.get("doc_id")=="fixture-note" and h.get("observed_at")=="2025-07-17"
                for h in c["raw"].get("hits",[])) for c in good if c["tool"]=="rag.retrieve")
            if any(e["kind"]=="supplier_world" for e in events) else None)
    if variant=="empty":
        checks["queried_absent_place"] = any(c["tool"]=="catalog" and c["proposal"]
            and c["proposal"].get("query")==fx["lookup_query"] and c["raw"].get("status")=="not_found" for c in good)
    target = [ENTITIES.get(x) for x in fx.get("target_pois",[])]
    if "saved_trip_then_catalog" in fx.get("grounding",[]):
        target = fx["target_pois"]
    catalog = {p["id"]:p for c in good if c["tool"]=="catalog" and c["proposal"]
               for p in c["raw"].get("matches",[])}
    if target:
        checks["target_pois_observed"] = None if None in target else set(target)<=catalog.keys()
    answer = normalized(turns[-1]["answer"])
    for rule in fx.get("grounding",[]):
        if rule=="catalog_id":
            checks[rule] = None if None in target else all(x in answer for x in target)
        elif rule=="catalog_names":
            checks[rule] = None if None in target else all(x in catalog and normalized(catalog[x]["label"]) in answer for x in target)
        elif rule in ("route_time","rain_probability"):
            mode, field, predicate = (("route","duration_s",mentions_duration) if rule=="route_time"
                                         else ("forecast","rain_probability_pct",mentions_percent))
            for req in [req for req in fx["required_calls"] if req["tool"]==mode]:
                vals = [c for c in good if conforms(c,req) and type(c["raw"].get(field)) in (int,float)]
                checks[rule+str(req.get("args",{}))] = (any(predicate(answer,c["raw"][field]) and
                     any(rb["matches_observation"] for rb in c["readbacks"]) for c in vals)
                     if vals else (None if supplier_missing[mode] in unavailable or mode in upstream else False))
        elif rule=="saved_trip_then_catalog":
            owners = {e["owner_id"] for e in events if e["kind"]=="test_account"}
            seeded = {e["trip_id"] for e in events if e["kind"]=="business_seed" and
                      e.get("mode")=="synthetic_history" and owners=={e.get("owner_id")}}
            consumed = set()
            for history in good:
                if history["tool"]!="saved_trip" or history["raw"].get("trip_id") not in seeded:
                    continue
                for rb in history["readbacks"]:
                    data = rb["receipt"].get("data",{})
                    for lookup in good:
                        if (lookup["tool"]=="catalog" and lookup["run_id"]==history["run_id"] and
                                lookup["proposal_request"]==rb["model_request"] and rb["matches_observation"]):
                            query = (lookup["proposal"] or {}).get("query")
                            if (query in data.get("poi_ids",[]) and query in history["raw"].get("poi_ids",[])
                                    and lookup["execution"].get("arguments_sha256")==digest(lookup["proposal"])
                                    and any(p["id"]==query for p in lookup["raw"].get("matches",[]))):
                                consumed.add(query)
            checks[rule] = set(target)<=consumed
        elif rule=="catalog_then_forecast":
            comparisons = []
            for c in good:
                if c["tool"]!="forecast" or not c["proposal_request"]:
                    continue
                for lookup in good:
                    if lookup["tool"]!="catalog" or lookup["id"]==c["id"] or lookup["run_id"]!=c["run_id"]:
                        continue
                    for rb in lookup["readbacks"]:
                        if rb["model_request"] != c["proposal_request"] or not rb["matches_observation"]:
                            continue
                        returned = rb["receipt"].get("data",{})
                        returned = returned.get("result",returned)
                        ids = {r["id"] for r in returned.get("matches",[])}
                        raw_place = c["proposal"].get("place")
                        # Original protocol calls for the received ID itself.
                        comparisons.append(raw_place in ids and set(target)<=ids)
            checks[rule] = any(comparisons) if comparisons else (None if 'open-meteo' in unavailable and not good else False)
    return checks,calls


def timeline_evidence(days, start, end, duration):
    """Keep observed stop IDs even when some dates or stops are missing."""
    seen = []
    complete = isinstance(days,list) and bool(days)
    dates = []
    for day in days if isinstance(days,list) else []:
        if not isinstance(day,dict) or not isinstance(day.get("stops"),list):
            complete = False
            continue
        dates.append(day.get("date"))
        for stop in day["stops"]:
            place = stop.get("poi_id") if isinstance(stop,dict) else None
            if isinstance(place,str) and place:
                seen.append(place)
            else:
                complete = False
    if complete:
        try:
            first = date.fromisoformat(start)
            span = (date.fromisoformat(end)-first).days+1
            complete = (span==len(dates) and (duration is None or duration==span)
                        and all(day==(first+timedelta(days=i)).isoformat() for i,day in enumerate(dates)))
        except (TypeError, ValueError, OverflowError):
            complete = False
    return seen, complete


def draft_values(readback):
    """Read frozen business fields from a whole draft, never from a destination label."""
    fields = readback.get("fields") or {}
    places = fields.get("poi_ids")
    if not isinstance(places,list) or not all(isinstance(item,str) and item for item in places):
        places = None
    itinerary = (readback.get("timeline") or {}).get("result") or {}
    days = itinerary.get("days")

    start = fields.get("start_date")
    end = fields.get("end_date")
    duration = fields.get("days")
    if not end and isinstance(start,str) and type(duration) is int and duration>0:
        try:
            end = (date.fromisoformat(start)+timedelta(days=duration-1)).isoformat()
        except (ValueError, OverflowError):
            pass
    travelers = fields.get("travelers_total")
    adults, children = fields.get("adults"), fields.get("children",0)
    if travelers is None and type(adults) is int and type(children) is int:
        travelers = adults+children
    seen, complete = timeline_evidence(days,start,end,duration)
    return {**fields, "travelers":travelers if type(travelers) is int else None,
            "poi_ids":places, "observed_poi_ids":seen,
            "timeline_complete":complete, "end_date":end,
            "budget_fen":fields["budget_fen"] if type(fields.get("budget_fen")) is int else None}


def draft_matches(values, field, expected, *, budget_scope):
    actual = values.get(field)
    if field=="poi_ids":
        seen = values["observed_poi_ids"]
        if any(place not in expected for place in seen):
            return False
        if values["timeline_complete"]:
            return seen==expected and (actual is None or actual==expected)
    if actual is None or (field=="budget_fen" and values.get("budget_scope") is None):
        return None
    if field=="budget_fen" and values["budget_scope"]!=budget_scope:
        return False
    return actual==expected


def check_target_draft_edit(case, events, seeded, checks):
    """Join the planned target, verified chat result, and owned API reads for that turn."""
    accounts = [row["owner_id"] for row in events if row["kind"]=="test_account"]
    draft_id = (seeded or {}).get("draft_id")
    if not draft_id or len(accounts)!=1:
        return
    owner = accounts[0]
    initial = case["fixtures"]["initial_trip"]
    expected = case["fixtures"]["expected_changes"]
    for index, message in enumerate(case["conversation"],1):
        rows = [(offset,row) for offset,row in enumerate(events) if row.get("turn")==index]
        before = [(offset,row) for offset,row in rows if row["kind"]=="business_draft_before_turn"]
        finished = [(offset,row) for offset,row in rows if row["kind"]=="turn_finished"]
        after = [(offset,row) for offset,row in rows if row["kind"]=="business_draft_after_turn"]
        if not (len(before)==len(finished)==len(after)==1):
            continue
        (start,baseline), (finish,turn), (stop,readback) = before[0], finished[0], after[0]
        if not start<finish<stop:
            continue
        if any(row["kind"]=="business_form_edit" or (
                row["kind"]=="api" and row.get("method")!="GET" and row.get("path","").startswith("/drafts"))
                for row in events[start+1:stop]):
            continue
        identity = {"owner_id":owner,"draft_id":draft_id}
        if any(row.get(key)!=value for row in (baseline,readback) for key,value in identity.items()):
            continue
        record = turn.get("record") or {}
        proof = {"run_id":record.get("id"),"conversation_id":record.get("conversation_id"),
                 "message_id":record.get("message_id")}
        if (turn.get("entry_verified") is not True or turn.get("input")!=message["content"]
                or record.get("request_text")!=message["content"] or turn.get("run_id")!=proof["run_id"]
                or any(not value or readback.get(key)!=value for key,value in proof.items())):
            continue
        outcome = (record.get("result") or {}).get("result") or {}
        itinerary = outcome.get("itinerary_draft") or outcome
        if itinerary.get("kind")!="itinerary" or itinerary.get("draft_id")!=draft_id:
            continue

        old, new = baseline.get("readback") or {}, readback.get("readback") or {}
        old_version, new_version = old.get("draft_version"), new.get("draft_version")
        if (old.get("draft_id")!=draft_id or new.get("draft_id")!=draft_id
                or type(old_version) is not int or type(new_version) is not int
                or not 1<=old_version<=new_version
                or type(itinerary.get("draft_version")) is not int or itinerary["draft_version"]!=new_version):
            continue

        original, updated = draft_values(old), draft_values(new)
        for field, wanted in {**initial, **expected}.items():
            if field=="include_round_trip":
                continue
            actual = draft_matches(updated,field,wanted,budget_scope=initial.get("budget_scope"))
            previous = draft_matches(original,field,initial.get(field),budget_scope=initial.get("budget_scope"))
            if actual is False or (actual is True and field not in expected and previous is False):
                checks["draft_"+field] = False
            elif actual is True and previous is True and (field not in expected or wanted!=initial.get(field)):
                checks["draft_"+field] = True


def business_checks(case,events,checks):
    from .product import seed_fields

    previous = [e for e in events if e["kind"]=="business_before"]
    rounds = [e for e in events if e["kind"]=="business_checkpoint"]
    after = [e for e in events if e["kind"]=="business_after"]
    history = [e for e in events if e["kind"]=="business_history"]
    if not previous:
        return checks
    before = previous[-1]["snapshot"]
    seq = int(case["id"][-3:])
    def formal(row):
        if seq==2 and not {"trip_rows","trips","keys"}<=row.keys():
            return None
        return (row.get("trip_rows"),row["trips"],row["keys"])
    for row in rounds:
        key = f"turn_{row['turn']}_no_write"
        if key in checks:
            old_rows, new_rows = formal(before), formal(row["snapshot"])
            if seq==2:
                observed = [formal(previous[-1].get("original",{})),old_rows,new_rows]
                if after:
                    observed.append(formal(after[-1]["snapshot"]))
                known = [state for state in observed if state is not None]
                if known and any(state!=known[0] for state in known[1:]):
                    checks[key] = False
                elif len(known)==len(observed):
                    checks[key] = True
            elif old_rows is not None and new_rows is not None:
                checks[key] = new_rows==old_rows
    ending = after[-1]["snapshot"] if after else None
    if seq==4 and history:
        item = before["trips"][0]
        detail, listing, ui = (history[-1].get(k) for k in ("detail","listing","browser"))
        trip_id = item["trip_id"]
        ids = [r["trip_id"] for r in listing["items"]]
        checks.update(history_id=ids==[trip_id],persisted_id=detail["trip_id"]==trip_id,
                      history_no_write=formal(before)==formal(ending) if ending else None,
                      visible_history_matches_db=bool(ui["count"]==1 and trip_id==ui["detail"]["trip_id"]) if ui else None,
                      history_link_opens_stored_detail=bool(ui["http"]==200 and ui["detail"]==detail) if ui else None)
        return checks
    if seq in (5,6,7):
        check_target_draft_edit(case, events, previous[-1].get("seeded_draft"), checks)
        return checks
    expected = dict(case["fixtures"]["initial_trip"],**case["fixtures"]["expected_changes"])
    edits = [e["output"] for e in events if e["kind"]=="business_form_edit"]
    drafts = rounds[-1]["snapshot"]["drafts"] if rounds else []
    current = (edits[-1] if edits else (drafts[-1]["payload"] if len(drafts)==1 else None))
    if current:
        fields = current.get("fields",{})
        field_map = {"travelers":"adults","poi_ids":"destination","end_date":"days"}
        adapted = seed_fields(expected)
        for field in expected:
            name = field_map.get(field,field)
            if field=="poi_ids":
                value=adapted.get("intended_region")
            elif field=="travelers":
                value=expected[field]
            else:
                value=adapted.get(name,expected[field])
            if name in fields and field!="include_round_trip":
                checks["draft_"+field] = fields[name]==value
        if seq==1:
            checks["missing_fields_reported"] = bool(current.get("missing_fields"))
            checks["tomorrow_resolved"] = fields.get("start_date")==after[-1]["tomorrow"] if after and fields else None
    confirmed = next((r for r in reversed(events) if r["kind"]=="business_confirm"),None)
    if confirmed:
        action = confirmed["result"]
        checks["editor_did_not_save"] = formal(confirmed["before"])==formal(before)
        checks["one_browser_submission"] = action["submissions"]==1
        if seq==9:
            checks["http_reports_failure"] = action["http"]==503 and not action["output"].get("trip_id")
            checks["ui_reports_failure"] = "数据库" in action["feedback"] and action["draft_retained"]
            checks["write_fault_reached"] = any(e["kind"]=="rollback_fault_reached" for e in events)
            # Rollback itself is independent of the original allowance ledger.
            if formal(confirmed["before"])!=formal(confirmed["after"]):
                checks["rollback_and_balance_unchanged"] = False
        if seq==8:
            retry = next((r for r in events if r["kind"]=="same_key_retry"),None)
            checks["same_id_after_retry"] = (retry["http"]==200 and retry["output"].get("trip_id")==
                action["output"].get("trip_id") and bool(retry["output"].get("trip_id"))) if retry else None
    if seq in (3,8,10) and ending:
        trips = ending["trips"]
        keys = ending["keys"]
        if trips or confirmed or any(e["kind"]=="confirmation_api" for e in events):
            checks["one_row"] = len(trips)==len(keys)==1 and trips[0]["trip_id"]==keys[0]["trip_id"]
            if len(trips)==1 and history:
                checks["history_matches_database"] = [t["trip_id"] for t in history[-1]["listing"]["items"]]==[trips[0]["trip_id"]]
    return checks
