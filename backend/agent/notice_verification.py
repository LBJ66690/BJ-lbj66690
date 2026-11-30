"""Bounded chat adapter for read-only travel notice verification."""
from datetime import date, datetime, timedelta
import re
from urllib.parse import urlsplit
from uuid import uuid4
from zoneinfo import ZoneInfo

from jsonschema import Draft202012Validator

from backend.tools.registry import MCPRegistryError
from travel_catalog import public_catalog
from travel_evidence import CLAIM_TYPES, EvidenceService, Material, ToolResult, public_url
from travel_evidence_reader import PublicOriginalReader
from travel_evidence_structure import direction_side, scoped_facts
from .policy_research import read_policy, policy_reply

NAME = "verify_travel_notice"
SERVICE = "travel-evidence"
DESCRIPTION = (
    "核对贵州官方旅行规则，读取公告原文和来源。没有给出某日时查询公开规则并保持当前适用性待核实。"
    "subject 填用户说的景点、场馆或车站名称；用户明确问某日才填 target_date，direction 填具体方向。"
    "有用户给出的具体链接时传 known_urls，否则搜索。只在用户明确说用 Parallel 时才选 parallel。"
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
    "opening": r"开放|停运|营业|入园|开园|闭园|关门|运营时间|几点进",
}
DATE_PATTERN = re.compile(r"(?:(20\d{2})[年/-])?(\d{1,2})[月/-](\d{1,2})日?")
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


def discovery_services(question):
    if not notice_intent(question):
        return None
    if explicitly_parallel(question):
        return {"parallel-search"}
    return set() if URL_PATTERN.search(question) else {"travel-search"}


def clock():
    return datetime.now(ZoneInfo("Asia/Shanghai"))


def target_tail(question, target):
    text = URL_PATTERN.sub("", question)
    for match in DATE_PATTERN.finditer(text):
        year, month, day = match.groups()
        try:
            parsed = date(int(year or clock().year), int(month), int(day)).isoformat()
        except ValueError:
            continue
        if parsed == target:
            return re.split(r"[？?。；;]", text[match.end():], maxsplit=1)[0]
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


def question_dates(question):
    now = clock().date()
    days = set()
    for year, month, day in DATE_PATTERN.findall(URL_PATTERN.sub("", question)):
        try:
            days.add(date(int(year or now.year), int(month), int(day)).isoformat())
        except ValueError:
            continue
    for pattern, offset in ((r"今天|今日", 0), (r"明天|明日", 1), (r"后天", 2), (r"昨天|昨日", -1)):
        if re.search(pattern, question):
            days.add((now + timedelta(days=offset)).isoformat())
    return days


class NoticeVerifier:
    def __init__(self, catalog, limited_call, *, cache=None, owner=None, official=None):
        self.catalog = public_catalog()
        self.tools = {t["original_name"]: t for t in catalog
                      if (t["service_id"], t["original_name"]) in {
                          ("travel-search", "search_travel_sources"),
                          ("parallel-search", "web_search"), ("parallel-search", "web_fetch"),
                      }}
        self.limited_call = limited_call
        self.cache = cache
        self.owner = owner
        self.official = official
        self.session = uuid4().hex

    async def invoke(self, name, arguments):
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
        dates = question_dates(question)
        route = station_route(self.catalog, question)
        entity = route[0] if route else resolve_subject(self.catalog, args["subject"], question)
        if entity is None:
            raise MCPRegistryError("ambiguous_or_unverified_subject")
        raw_urls = tuple(sorted({link for raw in URL_PATTERN.findall(question)
                                 if (link := public_url(raw.rstrip(")!?，。")))}))[:2]
        if route and "公共交通" in question and (self.official is not None or not explicitly_parallel(question)):
            return await read_policy(self, entity, question, raw_urls, clock, route=route)
        if not dates and (self.official is not None or not explicitly_parallel(question)):
            return await read_policy(self, entity, question, raw_urls, clock, route=route)
        target = next(iter(dates)) if len(dates) == 1 else args.get("target_date")
        if target not in dates:
            raise MCPRegistryError("unverified_target_date")
        kind = next((name for name, pattern in CLAIM_PATTERNS.items() if re.search(pattern, question)), None)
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
        provider = "parallel" if self.official is None and explicitly_parallel(question) else "default"
        hosts = frozenset(entity.authority_hosts)

        async def search(query, subject, *, limit):
            if kind == "booking":
                query = f"{subject} 购票须知 分时预约"
            elif kind == "shuttle_price":
                query = f"{subject} 景区 观光车票价 公示"
            payload = {"query": query, "subject": subject, "limit": limit, "source_domains": sorted(hosts)}
            if hosts:
                payload["query"] = query + " site:" + sorted(hosts)[0]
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

        if self.official is not None:
            async def read_local(url):
                return self.official.read(entity, url)

            urls = selected or tuple(doc.url for doc in self.official.documents(entity)
                                     if re.search(CLAIM_PATTERNS[kind], doc.text))[:4]
            service = EvidenceService(self.catalog, clock=clock, reader=read_local,
                                      extractor=scoped_facts, max_reads=4)
            return await service.verify_claim(entity.id, kind, target, line_direction=direction,
                                              known_urls=urls, owner=self.owner,
                                              require_all_sources=len(selected) > 1)
        reader = PublicOriginalReader(hosts, clock=clock, enabled=True, structured=True)
        service = EvidenceService(self.catalog, clock=clock, reader=reader, search=search if hosts else None,
                                  parallel_search=parallel_search if hosts else None, parallel_fetch=parallel_fetch,
                                  extractor=scoped_facts, cache=self.cache if provider == "default" else None,
                                  allow_cached=bool(self.cache and provider == "default"
                                                    and not re.search(r"重查|刷新|重新|最新", question)),
                                  timeout=40, max_reads=2)
        return await service.verify_claim(entity.id, kind, target, line_direction=direction,
                                          known_urls=selected, provider=provider, owner=self.owner,
                                          require_all_sources=len(selected) > 1 and provider == "default")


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
        answer += f"\n\n{label}「{row['excerpt']}」{period}。\n来源 {row['source_url']}"
        if len(seen) >= 2:
            break
    if state not in {"confirmed", "contradicted"} and kind == "last_service" and entity is not None:
        # An unconfirmed last service still needs an actionable way to verify it.
        answer += (f"\n\n核实方式：可致电 12306 或向{entity.label}、车站官方客服询问末班时间，"
                   "也可查看官方公众号或现场公告；如时间紧，可改乘更早班次或打车。")
    return answer
