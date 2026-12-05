"""Bounded chat adapter for read-only travel notice verification."""
from datetime import date, datetime, timedelta
import re
from urllib.parse import urlsplit
from uuid import uuid4

from jsonschema import Draft202012Validator

from backend.tools.registry import MCPRegistryError
from travel_catalog import public_catalog
from travel_evidence import CLAIM_TYPES, EvidenceService, Material, ToolResult, public_url
from travel_evidence_reader import PublicOriginalReader
from travel_evidence_structure import direction_side, scoped_facts
from .policy_research import discover_index, read_policy, policy_reply
from .dates import clock as beijing_clock, date_spans, question_dates as parse_question_dates

NAME = "verify_travel_notice"
SERVICE = "travel-evidence"
DESCRIPTION = (
    "核对贵州官方旅行规则，读取公告原文和来源。没有给出某日时查询公开规则并保持当前适用性待核实。"
    "subject 填用户说的景点、场馆或车站名称；用户明确问某日才填 target_date，direction 填具体方向。"
    "优先核对适用的本地官方原文，证据不足或用户明确要求在线刷新时核对权威网站。"
    "有用户给出的具体链接时传 known_urls。只在用户明确说用 Parallel 时才选 parallel。"
    "结果 claim 是服务端的核验结论，evidence 中短摘及段落结构来自真实原文。"
)
SCHEMA = {
    "type": "object", "required": ["subject"], "additionalProperties": False,
    "properties": {
        "subject": {"type": "string", "minLength": 1, "maxLength": 80},
        "target_date": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"},
        "claim_type": {"enum": sorted(CLAIM_TYPES | {"research"})},
        "direction": {"type": "string", "maxLength": 80},
        "provider": {"enum": ["default", "parallel"]},
        "known_urls": {"type": "array", "maxItems": 2, "uniqueItems": True,
                       "items": {"type": "string", "maxLength": 1400}},
    },
}
VALIDATE = Draft202012Validator(SCHEMA)
TOOL = {"service_id": SERVICE, "original_name": NAME, "alias": NAME,
        "input_schema": SCHEMA, "description": DESCRIPTION}
CLAIM_PATTERNS = {
    "last_service": r"末班|尾班",
    "shuttle_price": r"(?:接驳车|观光车).{0,12}(?:价|元|收费|钱)",
    "ticket_price": r"门票.{0,12}(?:价|元|收费|钱)|(?:成人票|价格|票价|多少钱)",
    "booking": r"预约|实名|购票须知",
    "opening": r"开放|停运|营业|入园|开园|闭园|关门|开门时间|运营时间|几点进",
}
URL_PATTERN = re.compile(r"https://[^\s，。；、）】「」<>\"']+")
NOTICE = re.compile(r"公告|通告|原文|通知|公示|官网|官方")
POLICY_INTENT = re.compile(r"预约|实名|开放|入园|入馆|闭馆|票价|门票|接驳|方向|末班|限制|入口|东门|西门|观光车")


def notice_intent(question):
    return bool(NOTICE.search(question) and (POLICY_INTENT.search(question) or any(re.search(p, question) for p in CLAIM_PATTERNS.values())))


def local_notice_intent(question):
    if notice_intent(question):
        return True
    precise = re.search(r"放票|实名|停止(?:入园|入馆|检票)|末班|班次|开放时间|闭馆|营业时间|接驳|公共交通|证件要求|预约(?:方式|渠道|时段)", question)
    if not precise:
        return False
    directory = public_catalog()
    if "公共交通" in question and station_route(directory, question) is not None:
        return True
    return any(name in question for entity in directory.entities.values() if entity.authority_hosts
               for name in (entity.label, *entity.aliases))


def explicitly_parallel(question):
    denied = re.search(r"(?:不要|别|禁止|不|切勿)\s*(?:用|使用|通过|选择)?\s*Parallel\b", question, re.I)
    return bool(not denied and re.search(r"(?:用|使用|通过|选择)\s*Parallel\b", question, re.I))


def live_refresh_requested(question):
    return explicitly_parallel(question) or bool(re.search(
        r"重查|刷新|重新|最新|(?:请|要|用|帮我|再)\s*(?:在线|联网|上网)|(?:在线|联网|上网)\s*(?:查|核|搜)",
        question,
    ))


def discovery_services(question):
    if not notice_intent(question):
        return None
    if explicitly_parallel(question):
        return {"parallel-search"}
    return set() if URL_PATTERN.search(question) else {"travel-search"}


def clock():
    return beijing_clock()


def target_tail(question, target):
    text = URL_PATTERN.sub("", question)
    for span in date_spans(text, now=clock()):
        if span.start.isoformat() <= target <= span.end.isoformat():
            return re.split(r"[？?。；;]", text[span.stop:], maxsplit=1)[0]
    return text


def question_direction(question, target):
    text = URL_PATTERN.sub("", question)
    return direction_side(text) or direction_side(target_tail(question, target))


def station_route(directory, question):
    """Find an explicitly named station and destination in the user's route."""
    if not re.search(r"接驳|末班|班次|运营时间|公交|公共交通", question):
        return None
    text = URL_PATTERN.sub("", question)
    places = [(item, name) for item in directory.entities.values()
              if item.kind in {"poi", "entrance", "station"} for name in (item.label, *item.aliases)]
    routes = set()
    for station, name in places:
        if station.kind != "station":
            continue
        for match in re.finditer(re.escape(name) + r"(?:出发)?\s*(?:到|至|往|→)\s*", text):
            tail = text[match.end():]
            destinations = [(len(alias), dest.id, alias) for dest, alias in places
                            if dest.id != station.id and tail.startswith(alias)]
            longest = max((length for length, _, _ in destinations), default=0)
            routes.update((station.id, dest_id, alias) for length, dest_id, alias in destinations
                          if length == longest)
    if not routes and "公共交通" in question:
        route = re.search(r"(?:从|由)\s*[^，。！？、\n]+?(?:出发)?\s*(?:到|至|往|前往|去|→)\s*([^，。！？、\n]+)", text)
        if route:
            targets = [(len(name), item) for item, name in places
                       if route.group(1).startswith(name)]
            longest = max((length for length, _ in targets), default=0)
            for length, destination in targets:
                if length != longest or destination.kind != "entrance" or not destination.station_id:
                    continue
                parent = directory.get(destination.parent_id)
                focus = parent.label if parent else destination.label
                routes.add((destination.station_id, destination.id, focus))
    if len(routes) == 1:
        origin, destination, alias = routes.pop()
        return directory.get(origin), directory.get(destination), alias
    return None


def resolve_subject(directory, raw, question):
    allowed = {"poi", "line_direction", "entrance", "station"}
    candidates = [item for item in directory.resolve(raw) if item.kind in allowed
                  and any(name in question for name in (item.label, *item.aliases))]
    if not candidates:
        # Accept a title with a place name embedded in it only when the same name was in the user request.
        anchored = [(len(name), item) for item in directory.entities.values() if item.kind in allowed
                    for name in (item.label, *item.aliases) if name in raw and name in question]
        longest = max((length for length, _ in anchored), default=0)
        candidates = [item for length, item in anchored if length == longest]
    entities = {item.parent_id or item.id: directory.get(item.parent_id or item.id) for item in candidates}
    return next(iter(entities.values())) if len(entities) == 1 else None


def question_dates(question, *, now=None):
    return parse_question_dates(question, now=clock() if now is None else now)


def notice_action_scopes(directory, question):
    """Resolve only independently named locations and claim types from the user's turns."""
    if station_route(directory, question):
        return {}
    known_entities = [entity for entity in directory.entities.values()
                      if entity.kind in {"poi", "station", "line_direction", "entrance"}]
    names = {}
    for entity in known_entities:
        parent_id = entity.parent_id or entity.id
        for name in (entity.label, *entity.aliases):
            names.setdefault(name, set()).add(parent_id)
    shared_dates = question_dates(question)
    scopes = {}
    for clause in re.split(r"[；。！？\n]+", question):
        plain = URL_PATTERN.sub("", clause)
        matches = sorted((match.start(), -len(name), next(iter(ids)))
                         for name, ids in names.items() if len(ids) == 1 and name in plain
                         for match in re.finditer(re.escape(name), plain))
        mentions = []
        for start, width, entity_id in matches:
            if not mentions or start >= mentions[-1][1]:
                mentions.append((start, start - width, entity_id))
        all_kinds = [kind for kind, pattern in CLAIM_PATTERNS.items() if re.search(pattern, plain)]
        for index, (start, end, entity_id) in enumerate(mentions):
            limit = mentions[index + 1][0] if index + 1 < len(mentions) else len(plain)
            fragment = plain[end:limit]
            kinds = [kind for kind in all_kinds if re.search(CLAIM_PATTERNS[kind], fragment)]
            if not kinds and len(all_kinds) == 1:
                kinds = all_kinds
            for kind in kinds:
                if re.search(r"(?:不要|别|无需|不用|不必)(?:再)?(?:查|核对|核验)?\s*$", plain[max(0, start-12):start]):
                    continue
                scoped = clause
                urls = [raw for raw in URL_PATTERN.findall(clause)]
                # Where two locations share a clause, an explicit URL can only be assigned
                # to the owning authority. Across separate clauses normal comparison applies.
                if len({item[2] for item in mentions}) > 1 and urls:
                    hosts = directory.get(entity_id).authority_hosts
                    kept = [url for url in urls if (valid := public_url(url.rstrip(")!?，。")))
                            and urlsplit(valid).hostname in hosts]
                    if not kept:
                        continue
                    scoped = directory.get(entity_id).label + fragment + " " + " ".join(kept)
                if not question_dates(scoped) and len(shared_dates) == 1:
                    scoped = " " + next(iter(shared_dates)) + " " + scoped
                if explicitly_parallel(question) and not explicitly_parallel(scoped):
                    scoped = "使用 Parallel 核验。" + scoped
                days = question_dates(scoped)
                scope_day = next(iter(days)) if len(days) == 1 else None
                scopes.setdefault((entity_id, kind, scope_day), scoped)
    return scopes if len(scopes) > 1 else {}


def select_notice_scope(directory, question, scopes, arguments):
    subject = arguments.get("subject")
    entity = resolve_subject(directory, subject, question) if isinstance(subject, str) and subject else None
    matches = [key for key in scopes if entity and key[0] == entity.id]
    wanted = arguments.get("claim_type")
    if wanted and wanted != "research":
        matches = [key for key in matches if key[1] == wanted]
    if len(matches) > 1 and arguments.get("target_date"):
        matches = [key for key in matches if key[2] == arguments["target_date"]]
    if len(matches) != 1:
        raise MCPRegistryError("unverified_notice_scope")
    key, = matches
    if key[2] and arguments.get("target_date") not in {None, key[2]}:
        raise MCPRegistryError("unverified_target_date")
    return key


class NoticeVerifier:
    def __init__(self, catalog, limited_call, *, cache=None, owner=None, official=None, evidence_mode="live",
                 corpus_status=None, prefer_official=False):
        self.catalog = public_catalog()
        self.tools = {t["original_name"]: t for t in catalog
                      if (t["service_id"], t["original_name"]) in {
                          ("travel-search", "search_travel_sources"),
                          ("parallel-search", "web_search"), ("parallel-search", "web_fetch"),
                      }}
        self.limited_call = limited_call
        self.cache = cache
        self.owner = owner
        if evidence_mode not in {"live", "cache_first", "offline"}:
            raise ValueError("Invalid evidence mode")
        self.evidence_mode = evidence_mode
        self.prefer_official = prefer_official
        self.corpus_status = corpus_status or ("ready" if official is not None else "not_configured")
        self.official = official
        self.session = uuid4().hex

    def local_documents(self, entity, urls):
        return self.official.documents(entity, urls) if self.official is not None else []

    def prefer_local(self, question, documents, applicable):
        if self.evidence_mode == "offline":
            return True
        if (not (self.prefer_official or self.evidence_mode == "cache_first")
                or live_refresh_requested(question) or not documents):
            return False
        now = clock()
        for doc in documents:
            try:
                stamp = datetime.fromisoformat(doc.retrieved_at)
                if stamp.utcoffset() is None or not timedelta(0) <= now - stamp < timedelta(minutes=30):
                    return False
            except (ValueError, TypeError):
                return False
            if not applicable(doc):
                return False
        return True

    def source_report(self, report, documents):
        rows = report["evidence"]
        for row in rows:
            row["read_at"] = row["retrieved_at"]
            if row.get("provider") == "cache" and row.get("freshness") == "expired":
                row["data_mode"] = "snapshot"
        usable = [row for row in rows if row.get("excerpt")]
        report["source_mode"] = self.evidence_mode
        report["corpus_status"] = "no_match" if self.corpus_status == "ready" and not documents else self.corpus_status
        modes = {row["data_mode"] for row in usable}
        report["data_mode"] = ("mixed" if len(modes) > 1 else next(iter(modes), "unavailable"))
        return report

    async def invoke(self, name, arguments):
        if self.evidence_mode == "offline":
            raise MCPRegistryError("offline")
        tool = self.tools.get(name)
        if not tool:
            raise MCPRegistryError("unbound")
        return await self.limited_call(tool["alias"], arguments)

    async def search_originals(self, entity, terms, *, query_context="", phase="primary", rejected_urls=(), missing=()):
        labels = [item for item in (entity.label, *entity.aliases) if item in query_context and len(item) >= 3]
        label = min(labels, key=len) if labels else entity.label
        route = station_route(self.catalog, query_context)
        focus = route[2] if route else " ".join(
            item for item in ("水帘洞", "天星桥", "楼内") if item in query_context)
        if "水帘洞" in focus:
            terms = "开放 实名 分时预约 公告 site:movement.gzstv.com"
        elif route:
            label = next((name for name in entity.aliases if name.endswith("高铁站")), label)
            terms = "旅游直通车 接驳"
        elif re.search(r"接驳|末班", query_context):
            terms = "公交 接驳 快速直达专线 运营时间"
        if phase == "fallback" and missing:
            terms = " ".join((terms, *missing))
        domains = sorted(entity.authority_hosts)
        query = " ".join(filter(None, (label, focus, terms)))
        try:
            result = await self.invoke("search_travel_sources", {
                "query": query,
                "subject": label, "limit": 5, "source_domains": domains,
                "subject_aliases": list(dict.fromkeys((entity.label, *entity.aliases)))[:12],
                "discovery_phase": phase, "rejected_urls": list(rejected_urls),
                **({"required_terms": [focus]} if route else {}),
            })
        except MCPRegistryError as error:
            return {"sources": [], "attempts": [{"provider": phase, "status": error.code, "query": query}]}
        return {**result, "attempts": [{**attempt, "query": query} for attempt in result["attempts"]]}

    async def verify(self, args, question):
        if not VALIDATE.is_valid(args):
            raise MCPRegistryError("invalid_arguments")
        scopes = notice_action_scopes(self.catalog, question)
        scoped_kind = None
        if scopes:
            key = select_notice_scope(self.catalog, question, scopes, args)
            question, scoped_kind = scopes[key], key[1]
        dates = question_dates(question)
        route = station_route(self.catalog, question)
        entity = route[0] if route else resolve_subject(self.catalog, args["subject"], question)
        if entity is None:
            raise MCPRegistryError("ambiguous_or_unverified_subject")
        raw_urls = tuple(sorted({link for raw in URL_PATTERN.findall(question)
                                 if (link := public_url(raw.rstrip(")!?，。")))}))[:2]
        if route and "公共交通" in question and not explicitly_parallel(question):
            return await read_policy(self, entity, question, raw_urls, clock, route=route, target_dates=dates)
        if not dates and (self.evidence_mode == "offline" or not explicitly_parallel(question)):
            topic = {"last_service": "transport", "shuttle_price": "ticket_price"}.get(scoped_kind, scoped_kind)
            return await read_policy(self, entity, question, raw_urls, clock, route=route, topic=topic)
        target = next(iter(dates)) if len(dates) == 1 else args.get("target_date")
        if target not in dates:
            raise MCPRegistryError("unverified_target_date")
        kind = scoped_kind or next((name for name, pattern in CLAIM_PATTERNS.items() if re.search(pattern, question)), None)
        if not kind:
            raise MCPRegistryError("unverified_claim_type")
        if re.search(r"步道|栈道|索道|游客中心|水帘洞|天星桥|红云金顶|老金顶", target_tail(question, target)):
            raise MCPRegistryError("unverified_facility")
        wanted_side = question_direction(question, target)
        directions = entity.directions
        raw_direction = args.get("direction", "")
        direction = next((key for key, label in directions.items()
                          if raw_direction in (key, label)
                          or (wanted_side and key == wanted_side and direction_side(raw_direction) == wanted_side)), None)
        if wanted_side and wanted_side in directions:
            direction = wanted_side
        named_directions = [key for key, label in directions.items() if label in target_tail(question, target)]
        if len(named_directions) == 1:
            direction = named_directions[0]
        if direction and direction not in {"east", "west"} and directions[direction] not in question:
            raise MCPRegistryError("unverified_direction")
        if direction in {"east", "west"} and direction != wanted_side:
            raise MCPRegistryError("unverified_direction")

        question_urls = {public_url(raw.rstrip(")!?，。")) for raw in URL_PATTERN.findall(question)}
        question_urls.discard(None)
        selected = tuple(public_url(url) for url in args.get("known_urls", ()))
        if selected and (None in selected or not set(selected) <= question_urls):
            raise MCPRegistryError("url_not_in_question")
        if question_urls:
            # Explicit user URLs are the evidence scope, including safe-to-refuse off-domain links.
            selected = tuple(sorted(question_urls))[:2]
        provider = "parallel" if explicitly_parallel(question) else "default"
        hosts = frozenset(entity.authority_hosts)
        index = public_url(entity.discovery_index) if entity.discovery_index else None
        index_host = urlsplit(index).hostname if index and kind == "opening" else None
        index_discovery = []

        async def search(query, subject, *, limit):
            if index_host in hosts:
                rows, stage = await discover_index(reader, entity, kind, question, target_date=target)
                index_discovery.append({"stage": "discover", "tool": "read_original", "provider": "authority_index",
                                        "status": stage["status"], "attempted": True})
                source_rows = [row for row in rows if
                               (link := public_url(row["url"])) and urlsplit(link).hostname == index_host]
                if source_rows:
                    return {"status": "candidates", "sources": source_rows, "attempts": []}
            if kind == "booking":
                query = f"{subject} 购票须知 分时预约"
            elif kind == "shuttle_price":
                query = f"{subject} 景区 观光车票价 公示"
            payload = {"query": query, "subject": subject, "limit": limit, "source_domains": sorted(hosts)}
            if hosts:
                payload["query"] = query + " site:" + (index_host if index_host in hosts else min(hosts))
            if index_host in hosts:
                payload["subject_aliases"] = list(dict.fromkeys((entity.label, *entity.aliases)))[:12]
            try:
                return await self.invoke("search_travel_sources", payload)
            except MCPRegistryError as error:
                return {"status": "unbound" if error.code == "unbound" else "unavailable", "sources": [],
                        "attempts": ([] if error.code == "unbound" else
                                     [{"provider": "travel-search", "status": "error", "reason": error.code}])}

        async def parallel_search(query):
            try:
                data = await self.invoke("web_search", {
                    "objective": "Locate the original travel authority notice for this question.",
                    "search_queries": [query + " site:" + host for host in sorted(hosts)[:2]],
                    "session_id": self.session,
                })
            except MCPRegistryError:
                return ToolResult("provider_error", provider="parallel")
            return ToolResult("success", data.get("results", []), provider="parallel")

        async def parallel_fetch(url):
            if not public_url(url) or urlsplit(url).hostname not in hosts:
                return ToolResult("invalid_response", provider="parallel")
            try:
                data = await self.invoke("web_fetch", {"urls": [url], "full_content": False, "session_id": self.session})
            except MCPRegistryError:
                return ToolResult("provider_error", provider="parallel")
            for row in data.get("results", []):
                if not isinstance(row, dict) or public_url(row.get("url")) != public_url(url):
                    continue
                text = "\n".join(s for s in row.get("excerpts", []) if isinstance(s, str))[:12000]
                if text.strip():
                    # Provider-selected snippets remain non-confirming material. Full verified originals
                    # in the default reader are the only source of live applicability decisions here.
                    material = Material(url, text, clock().isoformat(), "snapshot",
                                        published_at=row.get("publish_date") if isinstance(row.get("publish_date"), str) else None,
                                        source_kind="provider_excerpt")
                    return ToolResult("success", material, provider="parallel")
            return ToolResult("empty", provider="parallel")

        documents = self.local_documents(entity, selected)
        direction_label = entity.directions.get(direction)
        def applicable(doc):
            return (doc.source_kind in {"official", "operator"} and urlsplit(doc.url).hostname in hosts
                    and any(fact["applicable"] for fact in scoped_facts(doc, entity, kind, direction_label, target)))

        historical = None
        if documents or self.evidence_mode == "offline":
            async def read_local(url):
                return self.official.read(entity, url) if self.official else ToolResult("empty", provider="official_corpus")

            urls = selected or tuple(doc.url for doc in documents
                                     if re.search(CLAIM_PATTERNS[kind], doc.text))[:4]
            service = EvidenceService(self.catalog, clock=clock, reader=read_local,
                                      extractor=scoped_facts, max_reads=4)
            historical = await service.verify_claim(entity.id, kind, target, line_direction=direction,
                                                    known_urls=urls, owner=self.owner)
            complete = not selected or set(selected) <= {doc.url for doc in documents}
            if self.evidence_mode == "offline" and not complete:
                historical["claim"].update(status="unconfirmed", evidence_ids=[], simulation_status=None,
                                           independent_source_count=0, confidence_basis="unconfirmed", value=None)
                historical["claim"]["uncertainties"].append("部分指定原文没有本地快照，无法完成离线对照核验。")
            if self.evidence_mode == "offline" or (
                    complete and self.prefer_local(question, documents, applicable)
                    and historical["claim"]["status"] in {"confirmed", "contradicted"}):
                return self.source_report(historical, documents)
        reader = PublicOriginalReader(hosts, clock=clock, enabled=True, structured=True)
        service = EvidenceService(self.catalog, clock=clock, reader=reader, search=search if hosts else None,
                                  parallel_search=parallel_search if hosts else None, parallel_fetch=parallel_fetch,
                                  extractor=scoped_facts, cache=self.cache if provider == "default" else None,
                                  allow_cached=bool(self.evidence_mode == "cache_first" and self.cache and provider == "default"
                                                    and not live_refresh_requested(question)),
                                  cache_applicable=applicable, timeout=40, max_reads=2)
        result = await service.verify_claim(entity.id, kind, target, line_direction=direction,
                                          known_urls=selected, provider=provider, owner=self.owner,
                                          require_all_sources=len(selected) > 1 and provider == "default")
        if index_discovery:
            result["stages"][:0] = index_discovery
            result["tool_calls"] += len(index_discovery)
        if historical:
            merge_history(result, historical)
        return self.source_report(result, documents)


def merge_history(result, history):
    """Carry older originals without granting them live confirmation."""
    claim = result["claim"]
    live_ids = set(claim["evidence_ids"])
    rows = result["evidence"]
    present = {row["evidence_id"] for row in rows}
    prior = [row for row in history["evidence"] if row["excerpt"] and row["evidence_id"] not in present]
    if not prior:
        return
    rows.extend(prior)
    day = claim["target_date"]
    historical_ids = {row["evidence_id"] for row in prior if row["source_kind"] in {"official", "operator"}
                      and row.get("effective_from") and row["effective_from"] <= day
                      and (not row.get("effective_to") or day <= row["effective_to"])}
    supported = live_ids | historical_ids
    comparable = [row for row in rows if row["evidence_id"] in supported and row.get("observed_value") is not None]
    if len({repr(row["observed_value"]) for row in comparable}) > 1:
        claim.update(status="conflicted", value=None, simulation_status=None, confidence_basis="unconfirmed",
                     evidence_ids=[row["evidence_id"] for row in comparable],
                     independent_source_count=len({row["source_group_id"] for row in comparable}))
        claim["uncertainties"].append("覆盖同一目标日期、地点和方向的官方原文记录存在冲突。")
    elif claim["status"] == "unconfirmed":
        claim["uncertainties"].append("历史资料保留原采集时间，目标日情况待核实。")


def safe_reply(report, catalog):
    """Build the user-facing verdict from validated fields and actual source excerpts."""
    claim = report["claim"]
    if report.get("mode") == "research":
        return policy_reply(report, catalog.get(claim["subject_id"]))
    state = claim["status"]
    kind = claim["claim_type"]
    entity = catalog.get(claim["subject_id"])
    label = entity.label + (" " + entity.directions[claim["line_direction"]] if claim["line_direction"] else "")
    target = f"{claim['target_date']} {label}"
    found = report["evidence"]
    if state == "conflicted":
        answer = f"{target} 有互相冲突的公告内容，目前不能确认。"
    elif state == "contradicted":
        answer = f"{target} 在这份公告的适用范围内，原文说明暂停开放。"
    elif state == "confirmed":
        value = claim["value"]
        wording = ({"required": "公告要求预约", "not_required": "公告写明无需预约", "open": "公告写明开放"}.get(value, value)
                   if isinstance(value, str) else f"公告列出的单程票价为 {value['amount_fen']/100:g} 元/人次"
                   if kind == "shuttle_price" else f"公告列出的成人门票为 {value['amount_fen']/100:g} 元")
        answer = f"{target} 在所查公告的适用范围内。{wording}。"
    elif not found:
        answer = f"{target} 待核实。本轮没读到可用公告原文，搜索摘要不能确认。"
    else:
        answer = f"{target} 待核实。已读取的资料缺少能同时支持这个日期、地点和方向的证据。"
    evidence_ids = set(claim["evidence_ids"])
    seen = set()
    for row in sorted(found, key=lambda item: item["evidence_id"] not in evidence_ids):
        if row["source_group_id"] in seen and state != "conflicted" or not row["excerpt"]:
            continue
        seen.add(row["source_group_id"])
        if row["effective_from"]:
            period = "。该段注明从 " + row["effective_from"]
            period += f" 至 {row['effective_to']}" if row["effective_to"] else " 起"
        else:
            period = "。该段未提供可核实的适用日期"
        label = "供应商返回的摘录" if row["source_kind"] == "provider_excerpt" else "公告原文"
        if row["data_mode"] == "snapshot" and row["source_kind"] != "provider_excerpt":
            label = f"历史原文（采集于{row['retrieved_at']}）"
        answer += f"\n\n{label}「{row['excerpt']}」{period}。\n来源 {row['source_url']}"
        if len(seen) >= 2:
            break
    if state not in {"confirmed", "contradicted"} and kind == "last_service" and entity is not None:
        # An unconfirmed last service still needs an actionable way to verify it.
        answer += (f"\n\n核实方式：可致电 12306 或向{entity.label}、车站官方客服询问末班时间，"
                   "也可查看官方公众号或现场公告；如时间紧，可改乘更早班次或打车。")
    return answer
