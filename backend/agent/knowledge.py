"""Read-only knowledge-base tool for the single travel Agent."""
from dataclasses import dataclass
from datetime import date
from hashlib import sha256
import json
import logging
from pathlib import Path
import re
import time
from urllib.parse import urlsplit

from jsonschema import Draft202012Validator

from backend.tools.registry import MCPRegistryError
from travel_catalog import public_catalog

from .kb_ranking import eligible, rank, scope, tokens
from .kb_vectors import load_vectors

LOG = logging.getLogger(__name__)

NAME = "search_guizhou_knowledge"
SERVICE = "guizhou-knowledge"
PLACE_NAME = "resolve_guizhou_place"
DESCRIPTION = (
    "查贵州团队自己的真实知识库。景区游览、路线经验、排队体验、吃喝评价等资料优先用这个工具。"
    "query 保留景点、城市及要问的细节。回执保留原文、来源 URL、地点和适用时间，命中不等于证据充分。"
    "识别历史游客经验与其他来源的适用范围。"
    "遇到当前票价、库存、营业、演出等实时问题，需要另外查证；空结果不能当成关闭或无票。"
    "query 填需要查的事实和地点。比较旧游记和当天情况时，分别保留各自的事实和时效范围。"
)
SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["query"],
    "properties": {
        "query": {"type": "string", "minLength": 2, "maxLength": 360},
        "freshness_requirement": {"type": "string", "enum": ["historical", "current", "not_specified"],
                                  "description": "所查事实的时效。过去游客经验用 historical，"
                                                 "今天营业、实时票价等用 current，未要求时效用 not_specified。"},
        "historical_only": {"type": "boolean", "description": "只查游客过往经验。和天气、现行公告一起问时，query 只传经验部分。"},
        "city": {"type": "string", "minLength": 1, "maxLength": 30},
        "poi_ids": {"type": "array", "maxItems": 8, "items": {"type": "string", "maxLength": 100},
                    "description": "可选，只填已知的知识库或地点目录景点 ID。只有名称时将名称写入 query。"},
        "trip_dates": {"type": "array", "minItems": 2, "maxItems": 2,
                       "items": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"}},
    },
}
VALIDATE = Draft202012Validator(SCHEMA)
CURRENT_FACT = re.compile(
    r"(?:此刻|现在|目前|当前|实时|最新|今天|今日|明天|明日|今晚|明早|明晚|当天|当日|"
    r"[本这下]个?周[末一二三四五六日天]?|\d{1,2}月\d{1,2}日)[^，。；？！,.;?!]{0,32}"
    r"(?:开放|售票|停售|闭园|关门|营业|演出|预约|优惠|票价|余票|库存|开门|末班|停运|价格|"
    r"门票|天气|能见度|排队多久|班次|公告|封闭|维修|场次|可订|活动|免票)"
    r"|(?:还有票|有没有票|是否有票|售罄|还剩几|库存|余票|现价|票价多少|门票多少钱|还能预约|是否开放|开放吗)"
)
PRIVATE = re.compile(r"私人.{0,4}(?:手机|号码|电话)|供应商合同号")
HISTORICAL = re.compile(r"那(?:趟|次|天|位|班)|老游记|原帖|游记里|曾经|当时|历史|旧(?:记录|攻略|游记)")
COMPARISON = re.compile(
    r"[,，；;。？?]\s*(?=(?:还|就|那么|这)?(?:能|可|是否|是不是|足以|说明|代表))"
)
INFERENCE = re.compile(r"当作|算作|看成|推出|推断|证明|说明|代表|等同|认定|保证|还是")
EXPLICIT_LOOKUP = re.compile(r"(?:请|帮我|顺便|再|同时|能否|能不能)?(?:[核查复]实|查询|搜索|查(?:一下|下|证))")
PERSONAL_ACCOUNT = re.compile(r"(?:一位|有位|有个|某位|那位|这位)(?:游客|旅客|作者)")
FRESHNESS_NOTICE = "团队资料没有适用当天的实时或官方证据，请另行核实。"
TOOL = {"service_id": SERVICE, "original_name": NAME, "alias": NAME,
        "input_schema": SCHEMA, "description": DESCRIPTION}


PLACE_DESCRIPTION = (
    "query 也可使用行程中记录的准确地点 ID。"
    "按名称核对贵州景点、景区出入口、停车场和火车站。传准确的景区/站名和类别；"
    "只有用户给了市州才传 region。同名返回多个候选时只问一句，禁止擅选。"
    "命中景区时，matches 中的 access_points 列出所属入口和停车场；可用 label 继续查询路线，coordinates 为空表示目录没有核实该点坐标。若要核对两个地方是否相同，分别查两个名字。"
)
PLACE_SCHEMA = {
    "type": "object", "required": ["query"], "additionalProperties": False,
    "properties": {
        "query": {"type": "string", "minLength": 1, "maxLength": 80},
        "kind": {"enum": ["poi", "entrance", "station", "parking", "city", "airport", "line_direction"]},
        "region": {"type": "string", "minLength": 1, "maxLength": 20},
    },
}
PLACE_VALIDATE = Draft202012Validator(PLACE_SCHEMA)
PLACE_TOOL = {"service_id": SERVICE, "original_name": PLACE_NAME, "alias": PLACE_NAME,
              "input_schema": PLACE_SCHEMA, "description": PLACE_DESCRIPTION}


def read_materials(path):
    materials = {}
    if not path.is_file():
        return materials
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            item = json.loads(line)
            if sha256(item["raw"].encode("utf-8")).hexdigest() != item["sha256"]:
                raise ValueError("invalid corpus material checksum")
            doc = json.loads(item["raw"])
            if doc["id"] in materials:
                raise ValueError("duplicate corpus material")
            parts = {part["id"]: part["text"] for part in doc["chunks"]}
            if not parts or not all(parts.values()):
                raise ValueError("empty corpus material")
            date.fromisoformat(item["indexed_on"])
            materials[doc["id"]] = {"upstream_path": item["path"], "sha256": item["sha256"],
                                   "indexed_on": item["indexed_on"], "parts": parts}
    return materials


def requires_freshness(text):
    """Enforce freshness for explicitly time-sensitive facts in a scoped query."""
    return bool(CURRENT_FACT.search(text))


def historical_comparison(text):
    parts = COMPARISON.split(text, maxsplit=1)
    if (len(parts) == 2 and HISTORICAL.search(parts[0])
            and not PRIVATE.search(text) and INFERENCE.search(parts[1])
            and not EXPLICIT_LOOKUP.search(parts[1])
            and not requires_freshness(parts[0]) and requires_freshness(parts[1])):
        return parts[0]
    return None


@dataclass
class Query:
    query: str
    city: str | None = None
    region: str | None = None
    poi_ids: tuple = ()
    k: int = 4
    trip_dates: tuple = (date.min, date.max)


class KnowledgeBase:
    def __init__(self, path: Path):
        raw = path.read_bytes()
        source = json.loads(raw)
        self.version = source["corpus_version"]
        self.commit = source["upstream_commit"]
        self.index_version = sha256(raw).hexdigest()[:24]
        self.cards = source["places"]
        self.catalog = public_catalog()
        self.directory_cards = {p.id: {"name": p.label, "region": p.region} for p in self.catalog.entities.values()
                                if p.kind == "poi" and p.id not in self.cards}
        self.search_places = self.cards | self.directory_cards
        self.materials = read_materials(path.with_name("guizhou_corpus_documents.jsonl"))
        if self.materials and any(row["chunk_id"] not in self.materials.get(row["doc_id"], {}).get("parts", {})
                                  for row in source["chunks"]):
            raise ValueError("corpus chunk lacks an indexed original")
        names = tuple(card["name"] for card in self.cards.values())
        self.rows = []
        self.vectors = load_vectors(source["chunks"], self.index_version)
        for row in source["chunks"]:
            link = urlsplit(row["source_url"])
            if link.scheme not in {"https", "http"} or not link.hostname or link.username or link.password:
                raise ValueError("invalid corpus source URL")
            self.rows.append((row, tokens(row["embedding_text"], names)))

    def resolve_place(self, arguments):
        if not PLACE_VALIDATE.is_valid(arguments) or not arguments["query"].strip():
            raise MCPRegistryError("invalid_arguments")
        query = arguments["query"].strip()
        kind = arguments.get("kind")
        region = arguments.get("region")
        entities = self.catalog.resolve(query, kind=kind, region=region)
        # Generic pedestrian-entry wording can follow an established entrance alias.
        # Keep every matching entrance and never broaden to the parent POI.
        if not entities and (kind is None or kind == "entrance") and query.endswith("步行入口"):
            entities = self.catalog.resolve(query.removesuffix("步行入口"), kind="entrance", region=region)
        matches = [
            {key: getattr(item, key) for key in ("id", "kind", "label", "region", "county", "parent_id",
                                                 "coordinates", "source_url", "collected_at")}
            for item in entities
        ]
        card = self.cards.get(query)
        if not matches and card and kind in (None,"poi") and (not region or region==card["region"]):
            return {"status":"resolved","catalog_version":self.version,"matches":[
                {"id":query,"kind":"poi","label":card["name"],"region":card["region"],
                 "coordinates":None,"access_points":[],"source":"knowledge_snapshot"}]}
        for match in matches:
            if match["kind"] == "poi":
                match["access_points"] = [
                    {"id": point.id, "label": point.label, "kind": point.kind, "coordinates": point.coordinates}
                    for point in self.catalog.entities.values()
                    if point.parent_id == match["id"] and point.kind in {"entrance", "parking"}
                ]
        status = "not_found" if not matches else "resolved" if len(matches) == 1 else "ambiguous"
        return {"status": status, "catalog_version": self.catalog.version, "matches": matches}

    def search(self, arguments, original_question):
        if not VALIDATE.is_valid(arguments) or not arguments["query"].strip():
            raise MCPRegistryError("invalid_arguments")
        started = time.monotonic()
        ids = tuple(arguments.get("poi_ids", ()))
        if set(ids) - self.search_places.keys():
            raise MCPRegistryError("unknown_place_id")
        try:
            dates = tuple(date.fromisoformat(value) for value in arguments.get("trip_dates", []))
        except ValueError:
            raise MCPRegistryError("invalid_dates") from None
        if dates and dates[0] > dates[-1]:
            raise MCPRegistryError("invalid_dates")
        q = Query(arguments["query"].strip(), city=arguments.get("city"), poi_ids=ids,
                  **({"trip_dates": dates} if dates else {}))
        private = PRIVATE.search(original_question) or PRIVATE.search(q.query)
        requirement = arguments.get("freshness_requirement", "not_specified")
        unscoped = not private and requirement == "not_specified" and not arguments.get("historical_only")
        historical = historical_comparison(original_question) if unscoped else None
        live = requirement == "current" or requires_freshness(q.query)
        if historical and live:
            q.query = historical
        experience_only = bool(requirement == "historical" or arguments.get("historical_only") or historical)
        if (unscoped and not historical and not live and len(original_question) <= 360
                and PERSONAL_ACCOUNT.search(original_question)):
            q.query = original_question
        city, ids, reason = scope(q, self.search_places)
        # The source corpus has untagged travel notes. A directory POI can still
        # identify one by its title and city, without changing the source metadata.
        named_places = {(p["region"], p["name"]) for key, p in self.directory_cards.items() if key in ids}
        ids.update(key for key, p in self.cards.items() if (p["region"], p["name"]) in named_places)
        title_matches = set()
        for region, name in named_places:
            topic = tokens(q.query.replace(name, " ").replace(region, " "))
            title_matches.update(row["chunk_id"] for row, terms in self.rows
                                 if row["city"] == region and name in row["title"] and (not topic or topic & terms))
        if private:
            reason = "没有可公开核实的资料"
        candidates = []
        if not reason:
            exact_entrance = (ids & {"fanjingshan-east", "fanjingshan-west"}
                              and re.search(r"换乘|步道|进山|检票|入园|接驳|索道下站|[东西]门怎么走", q.query))
            candidates = [item for item in self.rows
                          if (not city or item[0]["city"] == city)
                          and (eligible(item[0], ids) or item[0]["chunk_id"] in title_matches)
                          and (not exact_entrance or ids.intersection(item[0]["place_refs"]))
                          and (not item[0]["valid_from"] or item[0]["valid_from"] <= q.trip_dates[1].isoformat())
                          and (not item[0]["valid_to"] or item[0]["valid_to"] >= q.trip_dates[0].isoformat())]
        semantic = {}
        if candidates and self.vectors:
            try:
                semantic = self.vectors.search(q.query, candidates)
            except Exception as exc:
                LOG.warning("Guizhou query embedding failed (%s); using lexical retrieval", type(exc).__name__)
        mode = "not_queried" if reason else "hybrid_bge" if semantic else "lexical_only"
        hits = [self._public(row) for row in rank(candidates, q, self.cards, semantic, title_matches)] if candidates else []
        if reason:
            retrieval_status = "not_queried"
        elif hits:
            retrieval_status = "hits_found"
        elif candidates:
            retrieval_status = "hits_insufficient"
            reason = "本地库有候选资料，但没有足够相关的内容"
        else:
            retrieval_status = "queried_no_hits"
            reason = "本地库在所查范围内未找到资料"
        evidence_status = retrieval_status
        if retrieval_status != "not_queried" and live:
            evidence_status = "current_data_requires_verification"
        elif hits:
            evidence_status = "historical_only" if experience_only else "hits_available"
        return {"corpus_version": self.version, "upstream_commit": self.commit,
                "index_version": self.index_version,
                "retrieval_mode": mode,
                "retrieval_status": retrieval_status,
                "evidence_status": evidence_status,
                "vector_index_version": self.vectors.version if semantic else None,
                "historical_only": bool(experience_only or live),
                "freshness_notice": FRESHNESS_NOTICE if (experience_only or live) and not private else None,
                "candidate_count": len(candidates), "elapsed_ms": round((time.monotonic()-started)*1000),
                "reason": reason,
                "hits": hits}

    def _public(self, row):
        fields = ("doc_id", "chunk_id", "title", "excerpt", "source_type", "statement_kind",
                  "source_url", "category", "city", "place_refs", "observed_at", "observed_display",
                  "valid_from", "valid_to", "applicable_dates", "collected_at")
        hit = {k: row[k] for k in fields}
        doc = self.materials.get(row["doc_id"])
        if doc:
            hit["material"] = {
                "kind": "team_corpus_document", "upstream_commit": self.commit,
                "upstream_path": doc["upstream_path"], "sha256": doc["sha256"],
                "text": doc["parts"][row["chunk_id"]], "indexed_on": doc["indexed_on"],
            }
        return hit
