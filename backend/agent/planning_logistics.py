"""Evidence-backed travel between itinerary days and daily spending candidates."""
import asyncio
from datetime import timedelta
from math import ceil
import re
import time
from urllib.parse import urlencode

import httpx2

from backend.agent.notice_verification import NoticeVerifier
from backend.agent.quotes import QuoteCalls
from backend.agent.transport import RAIL_SERVICE, RAIL_STATION_CODES, RAIL_TICKETS
from backend.dispatch_budget import DispatchLimit, bounded_timeout, dispatch
from backend.tools.registry import MCPRegistryError
from travel_candidates import HotelAdapter
from travel_candidates_live import setting
from travel_catalog import Entity
from travel_fares import cost_line
from travel_rules import instant
from travel_state import BEIJING
from travel_transport import ProviderFailure, RailAdapter, hash_payload, money_fen

# Station names are checked by 12306 before any schedule can be accepted.
STATIONS = {
    "贵阳": ("guiyang-north", "贵阳北站"),
    "安顺": ("anshun-west", "安顺西站"),
    "荔波": ("libo-station", "荔波站"),
    "凯里": ("kaili-south", "凯里南站"),
    "雷山": ("kaili-south", "凯里南站"),
    "铜仁": ("tongren", "铜仁站"),
    "遵义": ("zunyi", "遵义站"),
    "毕节": ("bijie-station", "毕节站"),
}
CITIES = {"xiaoqikong": "荔波", "yaoshan-village": "荔波", "deng-enming": "荔波",
          "xijiang-miao-village": "雷山", "zhenyuan": "镇远", "zhaoxing-dong-village": "黎平"}
LIBO_PICKUP = "荔波站(出站口)"
XIAOQIKONG_DROPOFF = "荔波小七孔景区东大门停车场"
XIAOQIKONG_ENTRANCE = "xiaoqikong-east-gate"
YAOSHAN_ARRIVAL = "瑶山古寨游客中心"
XIAOQIKONG_NOTICE = "https://www.gzstv.com/a/61168be2b90741a7ba7912ede40fa6fb"
XIAOQIKONG_TICKETING = "https://www.sohu.com/a/1026255980_121106902"
XIAOQIKONG_SLOTS = (("08:00","09:30"), ("09:30","11:30"), ("11:30","13:30"),
                    ("13:30","15:00"), ("15:00","16:00"))


def xiaoqikong_slot(local_time):
    return next((f"{begin}–{end}" for begin,end in XIAOQIKONG_SLOTS
                 if local_time and begin <= local_time < end),None)


def travel_area(point):
    return CITIES.get(point.id, point.county or point.region)


def register_sources(evidence, rows):
    refs = []
    for row in rows:
        item = {key: value for key, value in row.items() if key not in {"provider", "content_hash"}}
        evidence[item["evidence_id"]] = item
        refs.append(item["evidence_id"])
    return refs


class DailyLogistics:
    def __init__(self, planner, owner, draft, catalog, evidence, trace, text):
        self.planner, self.owner, self.draft = planner, owner, draft
        self.evidence, self.trace = evidence, trace
        self.chat, self.clock = planner.chat, planner.clock
        self.rows = {row["original_name"]: row for row in catalog}
        self.quotes = QuoteCalls(self.chat.registry, catalog, owner=owner, conversation=draft.draft_id,
                                 store=self.chat.candidate_store, limits=self.chat.limits, clock=self.clock)
        self.fields = draft.fields
        self.adults, self.children = self.fields.get("adults"), self.fields.get("children", 0)
        self.total = self.fields.get("travelers_total", (self.adults or 0) + self.children)
        self.ages = self.fields.get("child_ages", [])
        self.verified_costs = []

    @staticmethod
    def hotel_area(area):
        if area in {"荔波", "雷山", "镇远", "黎平"}:
            return area+"县","区县"
        return (area if area.startswith("黔") else area+"市"),"城市"

    def station(self, area):
        entry = STATIONS.get(area)
        if entry:
            key, label = entry
            return self.planner.catalog.get(key) or Entity(key, "station", label)

    async def rail(self, start, end, day, earliest, latest):
        requests = []
        detail = {"name":"rail_transfer", "date":day, "from":start.label, "to":end.label, "status":"FAIL"}
        started = time.monotonic()

        async def call(name, args):
            if name == RAIL_TICKETS:
                # The original eight results can all depart before the planned morning window.
                args = {**args,"earliestStartTime":earliest.hour,"latestStartTime":latest.hour+1,
                        "sortFlag":"startTime","limitedNum":20}
            alias = self.rows[RAIL_TICKETS].get("station_alias") if name == RAIL_STATION_CODES else self.rows[RAIL_TICKETS]["alias"]
            try:
                async with self.chat.limits[RAIL_SERVICE]:
                    returned = await self.chat.registry.call(alias,args)
            except MCPRegistryError as exc:
                requests.append({"name":name,"status":exc.code})
                raise ProviderFailure("provider_error",exc.code) from None
            raw = returned.get("result",returned)
            requests.append({"name":name,"sha256":hash_payload(raw)})
            return raw

        try:
            if self.adults is None:
                detail["error"] = "party_composition_unknown"
                return None, []
            if RAIL_TICKETS not in self.rows:
                detail["error"] = "unbound"
                return None, []
            points = {start.id:start,end.id:end}
            adapter = RailAdapter(points,call,lambda:self.clock().astimezone(BEIJING),mode="live")
            result = await asyncio.wait_for(adapter.query(start.id,end.id,day,
                                      adults=self.adults,children=self.children),timeout=24)
            if result.status!="success":
                detail["error"] = result.reason or result.status
                return None,[]
            refs = register_sources(self.evidence,result.data["evidence"])
            trains = [t for t in result.data["options"]
                      if instant(t["depart_at"])[0] >= earliest and instant(t["arrive_at"])[0] <= latest]
            if not trains:
                detail["error"] = "no_train_in_window"
                return None,refs
            train = min(trains,key=lambda t:(not any(s["availability"]=="available" for s in t["seats"]),
                                             t["arrive_at"]))
            detail["status"] = "PASS"
            return train,refs
        except TimeoutError:
            detail["error"] = "timeout"
            return None,[]
        finally:
            self.trace["tools"].append(dict(detail, provider_calls=requests,
                                            elapsed_ms=round((time.monotonic()-started)*1000)))

    def park_guidance(self, day, arrival):
        if day < "2026-05-22":
            return None
        sources = []
        for key, url, observed, excerpt in (
            ("hours", XIAOQIKONG_NOTICE, "2026-05-05",
             "08:00 开始入园，16:00 停售，16:30 停止入园。公告列出五个线上预约时段。"),
            ("booking", XIAOQIKONG_TICKETING, "2026-05-21",
             "管理处恢复营业通告列明可通过荔波小七孔售票官网公众号、云游荔波小程序等渠道购票。"),
        ):
            ref = f"xiaoqikong-published-{key}"
            self.evidence[ref] = dict(evidence_id=ref,source_url=url,publisher="荔波樟江风景名胜区管理处",
                source_group_id=ref,collected_at="2026-11-30T10:25:00+08:00",applies_to=[],
                source_kind="provider",data_mode="snapshot",excerpt=f"{observed} 发布。{excerpt}")
            sources.append(ref)
        return dict(status="regular_hours_only",date=day,opens_at="08:00",ticket_cutoff="16:00",
                    entry_cutoff="16:30",suggested_slot=xiaoqikong_slot(arrival.strftime("%H:%M") if arrival else None),
                    entry="东门",ticket_channel="云游荔波",
                    service_phone="0854-3516116",evidence_ids=sources)

    async def libo_route(self, day, endpoints, *, purpose="egress", depart_at=None, transit=False):
        if "amap-taxi" not in self.chat.limits or not (key := self.chat.settings.get("AMAP_KEY") if self.chat.settings else setting("AMAP_KEY")):
            return None
        started = time.monotonic()
        calls = []
        detail = dict(name="amap_transfer_bus" if transit else "amap_transfer_taxi",
                      date=day, purpose=purpose, status="FAIL", provider_calls=calls)
        (origin_query, origin_name), (destination_query, destination_name) = endpoints

        async def get(client, path, **params):
            call_started = time.monotonic()
            call = dict(service="amap", tool=path, status="FAIL")
            try:
                async with self.chat.limits["amap-taxi"]:
                    with dispatch("amap_route_http"):
                        response = await client.get(path, params=dict(key=key, **params), timeout=bounded_timeout(6))
                response.raise_for_status()
                payload = response.json()
                call.update(sha256=hash_payload(payload), infocode=payload.get("infocode"))
                if payload.get("status") != "1":
                    raise ProviderFailure("provider_error","amap_rejected")
                call["status"] = "PASS"
                return payload
            finally:
                calls.append(dict(call, elapsed_ms=round((time.monotonic()-call_started)*1000)))

        async def locate(client, query, label):
            payload = await get(client, "place/text", keywords=query, region="荔波县",
                                city_limit="true", page_size=10)
            locations = {p["location"] for p in payload.get("pois", [])
                         if p.get("name") == label and p.get("adname") == "荔波县"
                         and re.fullmatch(r"\d{1,3}\.\d+,\d{1,2}\.\d+",p.get("location") or "")}
            if len(locations) != 1:
                raise ProviderFailure("provider_error","taxi_point_unconfirmed")
            return locations.pop()

        try:
            async with httpx2.AsyncClient(base_url="https://restapi.amap.com/v5/", timeout=6,
                                         follow_redirects=False) as client:
                pickup = await locate(client, origin_query, origin_name)
                dropoff = await locate(client, destination_query, destination_name)
                params = dict(origin=pickup,destination=dropoff,show_fields="cost")
                if transit:
                    payload = await get(client, "direction/transit/integrated", **params, date=day,
                                        time=depart_at.strftime("%H-%M"),city1="522722",city2="522722",strategy=0)
                else:
                    payload = await get(client, "direction/driving", **params)
            route = payload["route"]
            if transit:
                result = self.libo_bus(route, depart_at)
                if result is None:
                    detail["error"] = "no_usable_bus"
                    return None
            else:
                result = self.libo_taxi(route)
            mode = result["mode"]
            params = {"from": f"{pickup},{origin_name}", "to": f"{dropoff},{destination_name}",
                      "mode": "bus" if transit else "car", "coordinate": "gaode"}
            url = "https://uri.amap.com/navigation?" + urlencode(params)
            ref = f"amap-libo-{mode}-{day}-{purpose}"
            excerpt = f"{origin_name}至{destination_name}约 {result['minutes']} 分钟。"
            if transit:
                excerpt += f"{result['line']}，{result['board']}上车，{result['alight']}下车。"
                excerpt += f"全段步行 {result['walk_m']} 米，目标时段实际发车待核实。"
            elif result["price_fen"] is not None:
                excerpt += f"整车参考 {result['price_fen']/100:g} 元。"
            self.evidence[ref] = dict(evidence_id=ref,source_url=url,publisher="高德路径规划",
                source_group_id="amap",collected_at=self.clock().isoformat(),applies_to=[],
                source_kind="provider",data_mode="live",excerpt=excerpt)
            detail.update(status="PASS" if transit or result["price_fen"] is not None else "partial",evidence_id=ref)
            return dict(result,kind=purpose,from_label=origin_name,to_label=destination_name,
                        evidence_ids=[ref],status="estimate")
        except (httpx2.HTTPError, DispatchLimit, ProviderFailure, ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
            detail["error"] = getattr(exc,"reason",None) or type(exc).__name__
            return None
        finally:
            self.trace["tools"].append(dict(detail,elapsed_ms=round((time.monotonic()-started)*1000)))

    @staticmethod
    def libo_taxi(route):
        path = route["paths"][0]
        seconds, distance = int(path["cost"]["duration"]), int(path["distance"])
        if not (0 < seconds < 7200 and 0 < distance < 80_000):
            raise ProviderFailure("provider_error","invalid_taxi_route")
        return dict(mode="taxi",minutes=ceil(seconds/60),duration_s=seconds,distance_m=distance,
                    price_fen=money_fen(route.get("taxi_cost")))

    @staticmethod
    def libo_bus(route, departure):
        for option in route.get("transits", []):
            walk = int(option["walking_distance"])
            if not 0 <= walk <= 1500:
                continue
            legs = [line for segment in option["segments"] for line in segment.get("bus",{}).get("buslines",[])]
            if len(legs) != 1:
                continue
            line = legs[0]
            board, alight = line["departure_stop"]["name"], line["arrival_stop"]["name"]
            first, last = line.get("station_start_time",""), line.get("station_end_time","")
            if not board or not alight or not first <= departure.strftime("%H%M") < last:
                continue
            seconds = int(option["cost"]["duration"])
            if 0 < seconds < 7200:
                return dict(mode="bus",minutes=ceil(seconds/60),line=line["name"].split("(")[0],
                            direction=line["name"],board=board,alight=alight,walk_m=walk,
                            fare_fen=money_fen(option["cost"].get("transit_fee")))
        return None

    async def libo_hotel_transfer(self, hotel, start, *, to_hotel):
        point = ("小七孔东门",XIAOQIKONG_DROPOFF) if to_hotel else (YAOSHAN_ARRIVAL,YAOSHAN_ARRIVAL)
        lodging_point = (hotel["label"],hotel["label"])
        endpoints = (point,lodging_point) if to_hotel else (lodging_point,point)
        day = start.date().isoformat()
        purpose = "to_hotel" if to_hotel else "from_hotel"
        bus = await self.libo_route(day,endpoints,purpose=purpose,depart_at=start,transit=True)
        taxi = await self.libo_route(day,endpoints,purpose=purpose)
        return dict(purpose=purpose,depart_at=start.isoformat(),bus=bus,taxi=taxi,
                    from_label=endpoints[0][1],to_label=endpoints[1][1])

    async def transfer(self, first, last, point, day, starts, latest, alias, hotel=None):
        a, b = self.station(first), self.station(last)
        result = dict(from_area=first,to_area=last,date=day,segments=[],earliest_arrival=None,
                      status="unconfirmed",evidence_ids=[])
        if not a or not b or a.id == b.id:
            result["reason"] = "两地的车站或替代交通待核实"
            return result
        hotel_label = hotel["label"] if hotel else first+"住宿点（待选）"
        first_leg = hotel.get("next_stop_leg") if hotel else None
        access = first_leg.get("travel_min") if isinstance(first_leg,dict) and first_leg.get("to_id")==a.id else None
        access_refs = first_leg.get("evidence_ids",[]) if access is not None else []
        result["segments"].append(dict(kind="access",from_label=hotel_label,to_label=a.label,
                                      minutes=access,evidence_ids=access_refs,
                                      status="estimate" if access is not None else "unconfirmed"))
        # A 30-minute planning allowance is distinct from a station rule.
        # With no first-leg estimate, the train remains a candidate and the day has no computed arrival.
        minimum_departure = starts+timedelta(minutes=30)
        if access is not None:
            minimum_departure += timedelta(minutes=access)
        train,refs = await self.rail(a,b,day,minimum_departure,latest)
        result["segments"].append(dict(kind="rail",from_label=a.label,to_label=b.label,train=train,
                                      evidence_ids=refs,status="candidate" if train else "unconfirmed"))
        end = self.planner.endpoint(point)
        egress = await self.planner.get_leg(b if b.coordinates else None,end,"car",day,
                                           self.evidence,self.trace,alias)
        local_refs = list(egress["evidence_ids"])
        notice = None
        libo_to_park = b.id=="libo-station" and point.id=="xiaoqikong"
        if libo_to_park and self.chat.official_corpus:
            verifier = NoticeVerifier([],None,owner=self.owner,official=self.chat.official_corpus, evidence_mode="offline")
            ask = "请核对从荔波站到小七孔东门的接驳班次和运营时间。"
            try:
                checked = await verifier.verify({"subject":"荔波站","claim_type":"research"},ask)
                notice = "当日直通车班次和上车点待核实，可先问荔波站服务台"
                for row in checked.get("evidence",[])[:2]:
                    if row.get("excerpt") and row.get("source_url"):
                        key = row["evidence_id"]
                        self.evidence.setdefault(key,dict(evidence_id=key,source_url=row["source_url"],
                            publisher=row.get("publisher") or "接驳公告",source_group_id=key,
                            collected_at=row.get("retrieved_at") or self.clock().isoformat(),applies_to=[],
                            source_kind="provider",data_mode="snapshot",excerpt=row["excerpt"][:500]))
                        local_refs.append(key)
            except (MCPRegistryError,ValueError):
                pass
        taxi = await self.libo_route(day, (("荔波站网约车上车点",LIBO_PICKUP),
                                          ("小七孔东门",XIAOQIKONG_DROPOFF))) if libo_to_park else None
        if taxi:
            local_refs.extend(taxi["evidence_ids"])
            last_leg = dict(taxi,note=notice or "当日直通车待核实",entrance_id=XIAOQIKONG_ENTRANCE,buffer_min=30)
            result["entrance_id"] = XIAOQIKONG_ENTRANCE
        else:
            duration = egress["travel_min"]
            last_leg = dict(kind="egress",from_label=b.label,to_label=end.label if end else point.label,
                            minutes=duration,evidence_ids=list(dict.fromkeys(local_refs)),note=notice,
                            status="estimate" if duration is not None else "unconfirmed")
        result["segments"].append(last_leg)
        result["evidence_ids"] = list(dict.fromkeys([*access_refs,*refs,*local_refs]))
        if train and last_leg["minutes"] is not None and (taxi or (end and end.kind=="entrance")):
            estimated = instant(train["arrive_at"])[0] + timedelta(minutes=last_leg["minutes"]+last_leg.get("buffer_min",0))
            if taxi:
                # These times apply if the train is boarded, even before the hotel to station leg is known.
                last_leg["arrival_if_on_train"] = estimated.isoformat()
                result["station_target_at"] = (instant(train["depart_at"])[0]-timedelta(minutes=30)).isoformat()
            if access is not None and estimated < latest:
                result.update(status="estimate",earliest_arrival=estimated.isoformat())
        return result

    async def hotel_district(self, label, area):
        key = self.chat.settings.get("AMAP_KEY") if self.chat.settings else setting("AMAP_KEY")
        if not key or "amap-taxi" not in self.chat.limits:
            return None
        started = time.monotonic()
        trace = {"name":"amap_hotel_district","status":"FAIL"}
        try:
            async with self.chat.limits["amap-taxi"]:
                async with httpx2.AsyncClient(timeout=bounded_timeout(8),follow_redirects=False) as client:
                    with dispatch("amap_place_http"):
                        response = await client.get("https://restapi.amap.com/v5/place/text",params={
                            "key":key,"region":area,"city_limit":"true","keywords":label,"page_size":"10"})
            response.raise_for_status()
            body = response.json()
            trace["sha256"] = hash_payload(body)
            districts = {row["adname"] for row in body.get("pois",[]) if row.get("name")==label and row.get("adname")}
            if body.get("status")=="1" and len(districts)==1:
                district = districts.pop()
                trace.update(status="PASS",district=district)
                return district
        except (httpx2.HTTPError,DispatchLimit,ValueError,KeyError,TypeError,AttributeError):
            return None
        finally:
            self.trace["tools"].append(dict(trace,elapsed_ms=round((time.monotonic()-started)*1000)))

    async def lodging(self, area, day, nights, next_id, *, exclude=None, requested=None, district=None):
        if (("rollinggo", "searchHotels") not in self.quotes.aliases or self.adults is None
                or self.children != len(self.ages)):
            return None
        start = time.monotonic()
        async def in_scope(name):
            return (name != exclude and (not requested or requested in name)
                    and (not district or await self.hotel_district(name,area)==district))
        # Reuse provider detail/price/occupancy handling. Accommodation is still a choice.
        adapter = HotelAdapter(self.quotes._call("rollinggo"),self.clock,mode="live",
                               route=self.quotes._hotel_route,details=1,
                               locations={"plan-area":(district,"区县") if district else self.hotel_area(area)},
                               eligible=in_scope if district or exclude or requested else None)
        try:
            packet = await asyncio.wait_for(adapter.query(dict(place_id="plan-area",check_in=day,
                nights=nights,adults=self.adults,children=self.children,child_ages=self.ages,
                rooms=(self.adults+1)//2,next_stop_id=next_id)),timeout=24)
        except TimeoutError:
            self.trace["tools"].append(dict(name="hotel_search",area=area,date=day,status="timeout",
                                             elapsed_ms=round((time.monotonic()-start)*1000),
                                             provider_calls=list(self.quotes.provider_calls)))
            self.quotes.provider_calls.clear()
            return None
        raw = packet["result"]
        options = raw.get("options",[])
        refs = register_sources(self.evidence,packet.get("evidence",[])) if options else []
        self.trace["tools"].append(dict(name="hotel_search",area=area,date=day,status="PASS" if options else "FAIL",
                                       elapsed_ms=round((time.monotonic()-start)*1000),
                                       provider_calls=list(self.quotes.provider_calls)))
        self.quotes.provider_calls.clear()
        if not options:
            return None
        hotel = next((item for item in options if item.get("room_name")),options[0])
        fields = ("id","label","address","room_name","currency","nightly_reference_fen",
                  "stay_total_fen","next_stop_leg","inventory_detail")
        hotel = {key:hotel.get(key) for key in fields}
        if hotel["next_stop_leg"]:
            leg = hotel["next_stop_leg"]
            leg.setdefault("to_id",leg.get("next_stop_id") or next_id)
            if leg.get("travel_min") is not None:
                leg["evidence_ids"] = [ref for ref in refs if self.evidence[ref]["source_group_id"]=="osm"]
        return dict(**hotel,area=area,check_in=day,nights=nights,evidence_ids=refs)

    async def meal(self, point, day, *, exclude=None, requested=None):
        target = self.planner.endpoint(point) or (point if point.id=="jiaxiulou" else None)
        if target is None:
            return None
        started = time.monotonic()
        self.quotes.provider_calls.clear()
        try:
            data = await asyncio.wait_for(self.quotes.dining_search({
                "place_id":target.id,"meal_at":day+"T12:00","party_size":self.total}),timeout=18)
        except (MCPRegistryError,ProviderFailure,TimeoutError) as exc:
            self.trace["tools"].append(dict(name="dining_search",date=day,place=point.label,status="FAIL",
               error=getattr(exc,"reason",None) or getattr(exc,"code",None) or type(exc).__name__,
               elapsed_ms=round((time.monotonic()-started)*1000),provider_calls=list(self.quotes.provider_calls)))
            return None
        self.trace["tools"].append(dict(name="dining_search",date=day,place=point.label,
            status="PASS" if data["candidates"] else "empty",elapsed_ms=round((time.monotonic()-started)*1000),
            provider_calls=list(data["provider_calls"])))
        self.quotes.provider_calls.clear()
        candidates = [item for item in data["candidates"] if item["label"] != exclude
                      and (not requested or requested in item["label"])]
        if not candidates:
            return None
        item = candidates[0]
        ref = f"dining-{point.id}-{day}"
        if exclude or requested:
            ref += "-" + hash_payload(item["label"])[:12]
        self.evidence[ref] = dict(evidence_id=ref,source_url="https://www.amap.com/",publisher="高德地点搜索",
            source_group_id="amap-place",collected_at=self.clock().isoformat(),applies_to=[],
            source_kind="provider",data_mode="live",excerpt=item["label"]+"，平台候选，目标日期营业待核实。")
        return {k:item.get(k) for k in ("label","address","distance_m","price_per_person_fen",
                                        "opening_status","price_scope")} | dict(evidence_ids=[ref])

    async def ticket(self, key, point, day):
        if point.id != "huangguoshu" or self.adults is None or len(self.ages) != self.children:
            return []
        try:
            data = await self.quotes.family_fare({"park_id":point.id,"date":day,"adults":self.adults,
                                                   "child_ages":self.ages})
        except (ProviderFailure,MCPRegistryError,ValueError):
            return []
        refs = []
        for row in data["sources"]:
            ref = row["evidence_id"]+"-"+day
            refs.append(ref)
            self.evidence[ref] = dict(evidence_id=ref,source_url=row["url"],publisher=row["publisher"],
                source_group_id=row["evidence_id"],collected_at=self.clock().isoformat(),applies_to=[day],
                source_kind="provider",data_mode="snapshot",excerpt=row["excerpt"])
        self.trace["tools"].append(dict(name="family_fare",status="PASS",date=day,poi_id=point.id))
        items = []
        for source in data["lines"]:
            item = {k:v for k,v in source.items() if k != "data_mode"}
            item["item_id"] = key + "-" + source["item_id"]
            item["traveler_group"] = {"adult":"adults", "child":"children", "group":"all"}[source["traveler_group"]]
            item["evidence_ids"] = [ref + "-" + day for ref in source["evidence_ids"] if ref + "-" + day in refs]
            item["eligibility"] = {"status":"eligible"}
            if item["price_status"] == "free_by_policy" and item["evidence_ids"]:
                item["eligibility"]["policy_evidence_id"] = item["evidence_ids"][0]
            if item["unit_fen"] is None or not item["evidence_ids"]:
                item.update(unit_fen=None, subtotal_fen=None, price_status="unknown",
                            eligibility={"status":"unknown"}, missing_reason="票种或适用价格待核实")
            else:
                self.verified_costs.append(item.copy())
            items.append(item)
        return items

    def money(self,key,category,amount,refs):
        if type(amount) is not int or amount <= 0 or not refs:
            return self.planner.unknown_cost(key,category)
        row = cost_line(dict(item_id=key,category=category,unit="group",quantity=1,
                             unit_fen=amount,evidence_ids=refs),traveler_group="group",data_mode="live")
        row.pop("data_mode")
        self.verified_costs.append(row.copy())
        return row

