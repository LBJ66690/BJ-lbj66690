"""Local hybrid retrieval adapted from knowledge/index.py and knowledge/maas_service.py
at LBJ66690/osint-multi-agent 2265b09602bc68bc15cc8b79f8df4fabda1653c8.
"""
from collections import Counter
import math
import re

FOOD_TERMS = (
    "老凯俚",
    "丝恋",
    "黄大琴",
    "飞碗",
    "王记",
    "小锅凉粉",
    "酸汤鱼",
    "洋芋饭",
    "豆腐丸子",
    "肠旺面",
    "豆花面",
    "丝娃娃",
    "牛肉粉",
    "辣子鸡",
    "彭氏卤味",
    "厕所馒头",
)

def tokens(text, phrases=()):
    terms = set()
    for word in re.findall(r"[\u3400-\u9fff]+|[a-z0-9]+", text.lower()):
        terms.update(word[i : i + 2] for i in range(len(word) - 1))
        if len(word) < 2 or word.isascii():
            terms.add(word)
    terms.update(p for p in (*phrases, *FOOD_TERMS) if p in text)
    return terms



ALIASES = {
    "黄果树大瀑布": "huangguoshu",
    "江口东门": "fanjingshan-east",
    "印江西门": "fanjingshan-west",
}
INTENTS = {
    "旅行笔记": "路线|从哪|交通|步行|返程|换乘|怎么走",
    "景点评价": "值得|景色|雾天|观感|景观",
    "逛吃路线": "逛吃|十字街|小吃街|早餐路线",
    "吃喝评价": "辣|口味|份量|分量|点单|两人|两个人",
}



def scope(q, cards):
    areas = {p["region"] for p in cards.values()}
    city = q.city or q.region
    if city:
        city = next((a for a in areas if city in (a, a + "市", a + "州")), city)
    else:
        named = [a for a in areas if a in q.query]
        city = named[0] if len(named) == 1 else None
    ids = set(q.poi_ids)
    if not ids:
        ids.update(key for key, p in cards.items() if p["name"] in q.query)
        ids.update(key for name, key in ALIASES.items() if name in q.query)
    if any(k.startswith("fanjingshan") for k in ids):
        directions = {
            p
            for s, p in (("东门", "east"), ("东线", "east"), ("西门", "west"), ("西线", "west"))
            if s in q.query
        }
        if directions:
            narrowed = {"fanjingshan-" + d for d in directions}
            if q.poi_ids and "fanjingshan" not in ids:
                narrowed &= ids
                if not narrowed:
                    return city, ids, "入口与所选地点不一致"
            ids = narrowed
        elif ids & {"fanjingshan-west", "fanjingshan-east"}:
            ids.discard("fanjingshan")
    if not city and not q.poi_ids and any(n in q.query for n in ("人民广场", "文昌阁", "东山寺")):
        return city, ids, "请补充市州或指定地点"
    return city, ids, None


def eligible(row, ids):
    refs = row["place_refs"]
    if not ids:
        return True
    if ids.intersection(refs):
        return True
    if ids & {"fanjingshan-east", "fanjingshan-west"} and refs.get("fanjingshan") == "inside":
        return True
    return "fanjingshan" in ids and bool({"fanjingshan-east", "fanjingshan-west"}.intersection(refs))



def rank(candidates, q, cards, semantic, title_matches=()):
    terms = tokens(q.query, [p["name"] for p in cards.values()])
    freq = Counter(t for _, ts in candidates for t in ts & terms)
    weights = {t: math.log1p(len(candidates) / (n + 0.5)) for t, n in freq.items()}
    lexical = {}
    by_id = {}
    for row, ts in candidates:
        cid = row["chunk_id"]
        by_id[cid] = row
        common = ts & terms
        if common or cid in title_matches:
            lexical[cid] = sum(weights[t] for t in common) / math.sqrt(max(1, len(ts)))
    ranking = Counter()
    for i, cid in enumerate(sorted(lexical, key=lexical.get, reverse=True)[: max(20, q.k)]):
        ranking[cid] = 1 / (61 + i)
    for i, cid in enumerate(sorted(semantic, key=semantic.get, reverse=True)[: max(20, q.k)]):
        if lexical.get(cid, 0) >= 0.42 or (q.poi_ids and semantic[cid] >= 0.68):
            # RRF preserves keyword matches. The bounded cosine bonus separates near-tied ranks.
            ranking[cid] += 1 / (61 + i) + 0.04 * max(0, semantic[cid] - 0.5)
    for cid in ranking:
        cat = by_id[cid]["category"]
        if re.search(INTENTS[cat], q.query):
            ranking[cid] *= 1.04
    hits = []
    seen_text = set()
    seen_url = set()
    repeats = []
    for cid in sorted(ranking, key=ranking.get, reverse=True):
        row = by_id[cid]
        if cid not in title_matches and lexical.get(cid, 0) < 0.42 and not (q.poi_ids and semantic.get(cid, 0) >= 0.68):
            continue
        if row["excerpt"] in seen_text:
            continue
        seen_text.add(row["excerpt"])
        hit = {k: v for k, v in row.items() if k != "embedding_text"}
        hit.update(
            fusion_score=ranking[cid],
            poi_id=next(
                (p for p in q.poi_ids if eligible(row, {p})), next(iter(row["place_refs"]), None)
            ),
            applicable_dates=(
                [
                    max(q.trip_dates[0].isoformat(), row["valid_from"] or q.trip_dates[0].isoformat()),
                    min(q.trip_dates[1].isoformat(), row["valid_to"] or q.trip_dates[1].isoformat()),
                ]
                if row["valid_from"] or row["valid_to"]
                else None
            ),
        )
        if row["source_url"] in seen_url and re.search(r"比较|不同游客|各自|不同.{0,3}评价", q.query):
            repeats.append(hit)
        else:
            seen_url.add(row["source_url"])
            hits.append(hit)
    return (hits + repeats)[: q.k]
