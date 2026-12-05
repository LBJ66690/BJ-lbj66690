"""Bounded retrieval of official public-text records for standing travel questions."""
from datetime import date
import re
from urllib.parse import urlsplit

from travel_evidence import digest, group_sources, public_url
from travel_evidence_reader import PublicOriginalReader
from travel_evidence_structure import INDEFINITE, INJECTION, RANGE, notice_period

POLICY_TOPICS = {
    "booking": (r"预约|实名|证件|放票|身份证|购票", "购票须知 预约 实名 时段 证件"),
    "opening": (r"开放|停止入园|停止入馆|闭馆|闭园|停止检票|开园|限制|极端天气|分时预约|实名制预约|单独预约", "开放时间 停止入园"),
    "ticket_price": (r"票价|门票|优惠|观光车|元/人", "门票 观光车 价格"),
    "transport": (r"接驳|上车|下车|末班|运行|公交|发车|运营时间|方向|始发|终点|起讫|去向|回向|直达", "接驳 上车 运营时间"),
    "entrance": (r"东门|西门|东线|西线|入园通道|游客中心", "入口 东门 西门"),
    "restriction": (r"降雨|天气|凝冻|限流|客流|停运|封闭|预警|恢复", "天气 限流 规则 公告"),
}


def profile(question):
    if re.search(r"天气|人群|触发条件|限流|防汛", question):
        return "restriction"
    if re.search(r"末班|接驳|上下车点|公共交通", question):
        return "transport"
    if re.search(r"票价|计价|分项|分列|多少钱|价格", question):
        return "ticket_price"
    if re.search(r"预约|放票|证件要求|实名", question):
        return "booking"
    if re.search(r"入口|(?:东门|西门).{0,25}(?:功能|名称)", question):
        return "entrance"
    return "opening"


def block_priority(text, question, entity, topic):
    pattern = re.compile(POLICY_TOPICS[topic][0])
    terms = tuple(term for term in ("水帘洞", "天星桥", "楼内", "小七孔", "东门", "西门", "末班")
                  if term in question and term not in entity.label)
    score = len(set(pattern.findall(text))) + 4 * sum(term in text for term in terms)
    if topic == "transport":
        score += 6 * bool(re.search(r"(?:[01]?\d|2[0-3])[:：]\d{2}", text))
        score += 5 * bool(re.search(r"始发.{0,4}终点|(?:去向|回向)[:：]", text))
    if any(name in text for name in (entity.label, *entity.aliases)):
        score += 2
    return score


TERMINALS = re.compile(r"始发.{0,5}终点|起讫")
ROUTE_ID = re.compile(r"\d+[A-Z]?路.{0,10}(?:专线|快线)|(?:开通|新辟).{0,12}(?:专线|线路)|接驳点")
SCHEDULE = re.compile(r"运营时间|发车时间|首班|末班")
SECTION = re.compile(r"^(?:[一二三四五六七八九十]+[、.]|(?:调整|暂停|新辟))")


def transport_section(blocks, names, destination):
    """Select one route section so times from later routes cannot displace its terminals."""
    sections = []
    for i, block in enumerate(blocks):
        text = block["text"]
        if not (ROUTE_ID.search(text) or TERMINALS.search(text)) or not any(name in text for name in names):
            continue
        if destination and not any(0 <= text.find(name) < text.find(destination) for name in names):
            continue
        start = next((j for j in range(i, max(-1, i - 5), -1)
                      if ROUTE_ID.search(blocks[j]["text"]) and any(n in blocks[j]["text"] for n in names)), i)
        end = next((j for j in range(i + 1, min(i + 10, len(blocks)))
                    if SECTION.search(blocks[j]["text"]) and not ROUTE_ID.search(blocks[j]["text"])),
                   min(i + 10, len(blocks)))
        rows = blocks[start:end]
        score = sum(3 * bool(TERMINALS.search(b["text"]))
                    + 4 * bool(SCHEDULE.search(b["text"]) and RANGE.search(b["text"])) for b in rows)
        sections.append((score, rows))
    return max(sections, key=lambda pair: pair[0])[1] if sections else []


def pdf_subject_rows(material, names, topic):
    """Use only this venue's rows and preserve the table's column meaning."""
    tables = {}
    rows = []
    for block in material.blocks:
        if block["kind"] != "table_row":
            continue
        key = (block["page"], block["table"])
        cells = block["cells"]
        if block["row"] <= 2:
            tables.setdefault(key, []).append(cells)
        if len(cells) >= 2 and any(name in cells[1] for name in names):
            rows.append(block)
    output = []
    for row in rows:
        key = (row["page"], row["table"])
        cells = row["cells"]
        headers = tables.get(key, [])
        if topic == "ticket_price" and len(cells) >= 9 and len(headers) == 2 and all(len(h) >= 9 for h in headers):
            columns = headers[1][6:9]
            if ("门票价格" in headers[0][6] and "旺季" in columns[0]
                    and "淡季" in columns[1] and "观光车" in columns[2]):
                row = {**row, "original_row": row["text"], "headers": headers,
                       "text": f"{cells[1]}：门票价格（元/人次）旺季 {cells[6]}、淡季 {cells[7]}；观光车 {cells[8]}。"}
        output.append(row)
    return output


def select_blocks(material, question, entity, topic, destination=None):
    """Quote relevant full clauses, keeping each block linked to the read document."""
    pattern = re.compile(POLICY_TOPICS[topic][0])
    names = (entity.label, *entity.aliases)
    if not any(name in material.text for name in names):
        return []
    candidates = pdf_subject_rows(material, names, topic) if material.file_sha256 else material.blocks
    blocks = [b for b in candidates if not INJECTION.search(b["text"])]
    if not material.file_sha256 and topic in {"booking", "opening"}:
        existing = {b["text"] for b in blocks}
        # Some public pages place policy content directly in article divs.
        blocks.extend({"block": -index, "kind": "paragraph", "text": line}
                      for index, line in enumerate(material.text.splitlines(), 1)
                      if line not in existing and not INJECTION.search(line) and 20 <= len(line) <= 450
                      and (re.search(r"购票渠道|预约时段.{0,12}凭身份证|预约成功.{0,24}身份证", line)
                           if topic == "booking" else
                           re.search(r"景区开园时间|景区闭园时间|开闭园时间.{0,14}具体|起至.{0,18}止", line)))
    if topic == "transport":
        section = transport_section(blocks, names, destination)
        if section or destination:
            blocks = section
    focus = next((word for word in ("水帘洞", "天星桥") if word in question), None)
    focused_notice = bool(focus and any(focus in b["text"] for b in blocks[:3]))
    ranked = []
    for block in blocks:
        text = block["text"]
        period = policy_period(text) or re.search(r"\d{1,2}月\d{1,2}日\s*起.{0,20}(?:调整|执行|施行|生效)", text)
        if (not 8 <= len(text) <= 900 or block["kind"] in {"heading", "title"}
                or not (pattern.search(text) or period) or INDEFINITE.search(text)):
            continue
        if focus and not focused_notice and focus not in text and not period:
            continue
        priority = block_priority(text, question, entity, topic)
        if topic == "transport":
            priority += 12 * bool(TERMINALS.search(text) or ROUTE_ID.search(text))
            priority += 14 * bool(SCHEDULE.search(text) and RANGE.search(text))
        if focus:
            priority += 20 * bool(re.search(r"实行实名|不能单独预约|极端天气|分时预约游览", text))
        priority += 8 * bool(period)
        priority += 4 * sum(bool(re.search(rx, text)) for _, rx in requested_fields(question, topic))
        ranked.append((priority, block))
    return sorted(ranked, key=lambda pair: -pair[0])[:5]


# These are request categories and evidence selectors, never expected answers.
FIELD_RULES = {
    "booking": (
        (r"入口|渠道|方式|预约|购票", "预约渠道", r"(?:公众号|小程序|官网|平台|窗口|网站).{0,22}(?:预约|购票)|购票渠道"),
        (r"时段|放票|实名", "预约时段或放票", r"(?:提前|未来).{0,10}天|预约时段|分时预约|(?:放票|可购).{0,18}\d"),
        (r"证件|入园要求|实名", "实名与证件", r"身份证|有效证件|实名"),
    ),
    "opening": (
        (r"开放|开园|范围|闭馆", "开放范围或安排", r"开放时间|开放范围|闭馆|开园|闭园|实名|单独预约|动态调整"),
        (r"停止|停检", "停止入园或游览时间", r"\d{1,2}[:：]\d{2}.{0,10}停止(?:入园|入馆|检票|游览)|(?:停止入园|停止入馆|闭园).{0,15}\d{1,2}[:：]\d{2}"),
        (r"适用日期|有效日期|适用范围", "适用日期", r"(?!)"),
        (r"限制条件", "限制条件", r"单独预约|极端天气|分时|暂缓|限流"),
    ),
    "transport": (
        (r"接驳|线路|终点|上下车", "线路和站点", r"始发|终点|去向|回向|直达|接驳点"),
        (r"运营时间|班次|末班", "班次或分方向时段", r"(?:首班|末班|运营时间|发车时间).{0,40}\d{1,2}[:：]\d{2}"),
        (r"适用日期", "适用日期", r"(?!)"),
    ),
    "ticket_price": (
        (r"门票", "门票口径", r"门票.{0,20}\d+元|票价|旺季|淡季"),
        (r"交通|观光车", "景区交通口径", r"观光车|元/人次"),
        (r"优惠", "优惠条件", r"免票|半价|减免|优待"),
        (r"日期", "适用日期", r"(?!)"),
    ),
}


def requested_fields(question, topic):
    return [(name, pattern) for intent, name, pattern in FIELD_RULES.get(topic, ()) if re.search(intent, question)]


def policy_period(text):
    # Notice prose often uses “起至” rather than a bare range separator.
    return notice_period(re.sub(r"(?<=日)起(?=\s*至)", "", text))


def scoped_start(material, block):
    text = block["text"]
    period = policy_period(text)
    if period and re.search(r"起|执行|施行|生效|至", text):
        return period[0]
    short = re.search(r"(?<!\d)(\d{1,2})月(\d{1,2})日\s*起", text)
    if not short:
        return None
    signed = re.compile(r"^(20\d{2})年(\d{1,2})月(\d{1,2})日$")
    dates = set()
    for index, item in enumerate(material.blocks[:80]):
        if index == 0 or not signed.fullmatch(item["text"]):
            continue
        before = material.blocks[index - 1]["text"]
        if not (len(before) <= 35 and re.search(r"管理处|景区|纪念馆|博物馆|公司|保护中心|文旅局|委员会", before)):
            continue
        written = signed.fullmatch(item["text"])
        try:
            publication = date(*(int(n) for n in written.groups()))
            effective = date(publication.year, int(short[1]), int(short[2]))
        except ValueError:
            continue
        if 0 <= (effective - publication).days <= 60:
            dates.add(effective.isoformat())
    return next(iter(dates)) if len(dates) == 1 else None


def matched_fields(excerpts, fields):
    return {name for name, pattern in fields if any(
        e.get("effective_start") if name == "适用日期" else re.search(pattern, e["excerpt"]) for e in excerpts)}


def field_result(evidence, fields):
    return [{"field": name, "evidence_ids": [
        item["evidence_id"] for item in evidence[:5] if name in matched_fields([item], [(name, pattern)])],
        "values": [item["effective_start"] if name == "适用日期" else item["excerpt"]
                   for item in evidence[:5] if name in matched_fields([item], [(name, pattern)])]}
            for name, pattern in fields]


INDEX_TITLES = {
    "opening": r"开闭园|开放时间|营业时间|闭馆|闭园|导览|参观须知",
    "booking": r"预定中心|预约|购票须知|入园须知|参观须知|导览",
    "restriction": r"临时封闭|暂停|游览须知|限流|天气",
}


async def discover_index(reader, entity, topic, question, *, target_date=None):
    index = entity.discovery_index
    pattern = INDEX_TITLES.get(topic)
    if not index or not pattern:
        return [], None
    if target_date and topic == "opening":
        pattern += r"|(?:正常|暂缓|暂停|临时|恢复|停止)(?:开放|开园|入园)|停止检票"
    result = await reader(index)
    links = result.data.page_links if result.status == "success" else ()
    focus = next((name for name in ("天星桥", "水帘洞", "翠微园") if name in question), "")
    picked = [(url, title) for url, title in links if re.search(pattern, title)]

    def rank(entry):
        url, title = entry
        dated_path = re.search(r"/(20\d{6})(?!\d)|/(20\d{6})_", url)
        date_key = next((value for value in dated_path.groups() if value), "") if dated_path else ""
        period = notice_period(title) if target_date else None
        can_apply = bool(period and period[0] <= target_date and (not period[1] or target_date <= period[1]))
        return (can_apply, bool(focus and focus in title),
                bool(re.search(r"开闭园|开放时间|预定中心|参观须知|购票须知", title)), date_key)

    matches = sorted(picked, key=rank, reverse=True)[:2]
    return [{"url": url, "title": title, "provider": "authority_index"} for url, title in matches], {
        "stage": "discover", "provider": "authority_index", "url": index, "status": result.status,
        "returned": len(links), "accepted": len(matches),
    }


async def read_policy(verifier, entity, question, known_urls, clock, *, route=None, target_dates=(), topic=None):
    topic = topic or profile(question)
    hosts = frozenset(entity.authority_hosts)
    candidates, stages, documents = [], [], []
    fields = requested_fields(question, topic)
    if route and "公共交通" in question and topic == "transport":
        fields = [(name, pattern) for _, name, pattern in FIELD_RULES["transport"]]
    reader = (PublicOriginalReader(hosts, clock=clock, enabled=True, structured=True, allow_pdf=True)
              if verifier.evidence_mode != "offline" else None)
    attempted = set()

    async def read_urls(urls, limit):
        for link in dict.fromkeys(urls):
            if link in attempted or len(attempted) >= limit:
                continue
            attempted.add(link)
            result = await reader(link)
            event = {"stage": "read", "tool": "read_original", "status": result.status, "url": link}
            if result.reason:
                event["reason"] = result.reason
            stages.append(event)
            if result.status == "success":
                documents.append(result.data)

    def missing_fields():
        coverage = []
        for document in documents:
            blocks = select_blocks(document, question, entity, topic, route[2] if route else None)
            evidence = [{"excerpt": block["text"], "effective_start": scoped_start(document, block)}
                        for _, block in blocks]
            coverage.append(matched_fields(evidence, fields))
        best = max(coverage, key=len, default=set())
        return [name for name, _ in fields if name not in best]

    local = verifier.local_documents(entity, known_urls)
    def applicable(document):
        blocks = select_blocks(document, question, entity, topic, route[2] if route else None)
        targets = target_dates or (clock().date().isoformat(),)
        scoped = []
        for _, block in blocks:
            period = policy_period(block["text"])
            if period and all(period[0] <= target and (not period[1] or target <= period[1]) for target in targets):
                scoped.append({"excerpt": block["text"], "effective_start": period[0]})
        return bool(scoped) and all(name in matched_fields(scoped, fields) for name, _ in fields)

    local_only = verifier.prefer_local(question, local, applicable) and (
        verifier.evidence_mode == "offline" or not known_urls or set(known_urls) <= {doc.url for doc in local})
    if local_only and verifier.evidence_mode != "offline" and topic == "booking":
        local_blocks = [{"excerpt": block["text"]} for document in local
                        for _, block in select_blocks(document, question, entity, topic, route[2] if route else None)]
        local_only = not booking_hours_conflict(local_blocks)
    if local_only:
        documents.extend(local)
        candidates.extend({"url": doc.url, "provider": "official_corpus"} for doc in documents)
        stages.append({"stage": "discover", "provider": "official_corpus", "status": "success",
                       "accepted": len(documents), "version": getattr(verifier.official, "version", None)})
        stages.extend({"stage": "read", "tool": "read_original", "provider": "official_corpus",
                       "status": "success", "url": doc.url} for doc in documents)

    elif known_urls:
        await read_urls(known_urls, 4)
    elif hosts:
        if route and "公共交通" in question:
            transfers = [link["url"] for link in entity.links if link.get("kind") == "transfer"]
            candidates.extend({"url": url, "provider": "registered_transfer_source"} for url in transfers)
            await read_urls(transfers, 2)
        index_rows, index_stage = await discover_index(reader, entity, topic, question)
        if index_stage:
            stages.append(index_stage)
            candidates.extend(index_rows)
            if index_rows:
                await read_urls([row["url"] for row in index_rows], 2)
        missing = missing_fields()
        phases = () if documents and fields and not missing and topic != "booking" else (
            ("primary", min(len(attempted) + 2, 4)), ("fallback", 4))
        for phase, limit in phases:
            data = await verifier.search_originals(entity, POLICY_TOPICS[topic][1], query_context=question,
                                                   phase=phase, rejected_urls=sorted(attempted),
                                                   missing=missing)
            stages.extend({"stage": "discover", **attempt} for attempt in data["attempts"])
            for row in data["sources"]:
                raw = row.get("url")
                if not isinstance(raw, str):
                    continue
                link = public_url(raw.replace("http://", "https://", 1) if raw.startswith("http://") else raw)
                if link and urlsplit(link).hostname in hosts:
                    candidates.append({"url": link, "provider": row.get("provider"),
                                       "title": str(row.get("title", ""))[:120]})
            await read_urls([r["url"] for r in candidates if r["provider"] == "anysearch"] +
                            [r["url"] for r in candidates if r["provider"] != "anysearch"], limit)
            missing = missing_fields()
            if documents and not missing and topic != "booking":
                break
    if not local_only:
        seen_documents = {(doc.url, doc.content_hash) for doc in documents}
        for doc in local:
            if (doc.url, doc.content_hash) not in seen_documents:
                documents.append(doc)
                stages.append({"stage": "read", "tool": "read_original", "provider": "official_corpus",
                               "status": "success", "url": doc.url})
    sources = []
    for material, group in zip(documents, group_sources(documents)):
        excerpts = []
        selected = select_blocks(material, question, entity, topic, route[2] if route else None)
        for _, block in selected:
            excerpts.append({
                "source_url": material.url, "source_group_id": group,
                "publisher": urlsplit(material.url).hostname, "retrieved_at": material.retrieved_at,
                "published_at": material.published_at, "content_hash": material.content_hash,
                "evidence_id": "e-" + digest(material.url + str(block["block"]) + material.content_hash)[:18],
                "support": [block], "excerpt": block["text"], "data_mode": material.data_mode,
                "origin_url": material.origin_url, "file_sha256": material.file_sha256,
                "effective_start": scoped_start(material, block),
                "effective_end": (policy_period(block["text"]) or (None, None))[1],
            })
        coverage = len(matched_fields(excerpts, fields))
        sources.append(((coverage, sum(score for score, _ in selected)), excerpts))
    evidence = []
    seen = set()
    for _, excerpts in sorted(sources, key=lambda pair: pair[0], reverse=True):
        if not excerpts:
            continue
        signature = (excerpts[0]["source_group_id"], excerpts[0]["content_hash"])
        if signature in seen:
            continue
        seen.add(signature)
        evidence.extend(excerpts)
    scope = f"{entity.label}至{route[1].label}" if route else entity.label
    booking_conflict = booking_hours_conflict(evidence) if topic == "booking" else []
    field_results = field_result(evidence, fields)
    if booking_conflict:
        for result in field_results:
            if result["field"] == "预约时段或放票":
                result.update(evidence_ids=[], values=[])
    missing = [item["field"] for item in field_results if not item["evidence_ids"]]
    report = {"mode": "research", "claim": {
                "status": "conflicted" if booking_conflict else "unconfirmed", "subject_id": entity.id, "claim_type": topic, "evidence_ids": [],
                "subject_label": scope,
                "uncertainties": [*(f"{field}待核实。" for field in missing), "当日实际执行情况待核实。"],
            },
            "evidence": evidence, "fields": field_results, "booking_conflict": booking_conflict,
            "summary_candidates": candidates, "stages": stages, "write_count": 0}
    return verifier.source_report(report, local)


def booking_hours_conflict(evidence):
    windows = {}
    for item in evidence:
        text = item["excerpt"]
        if not re.search(r"可购当天|购买当日|购买当天", text):
            continue
        range_match = re.search(r"(\d{1,2})[:：](\d{2})\s*[时分]?\s*[至到—-]\s*(\d{1,2})[:：](\d{2})", text)
        if range_match:
            window = tuple(int(part) for part in range_match.groups())
            windows.setdefault(window, item)
    return list(windows.values())[:4] if len(windows) > 1 else []


def policy_reply(report, entity):
    label = report["claim"].get("subject_label", entity.label)
    if not report["evidence"]:
        missing = "、".join(f["field"] for f in report.get("fields", [])) or "这项规则"
        return f"{label}的{missing}待核实。本轮没有找到可引用的官方原文段落。"
    if report.get("data_mode") == "mixed":
        text = [f"{label}的在线原文与历史快照如下。当日实际执行情况待核实。"]
    elif any(item["data_mode"] == "snapshot" for item in report["evidence"]):
        text = [f"{label}的本地官方原文快照如下。当日实际执行情况待核实。"]
    else:
        text = [f"{label}的公告原文如下。当日实际执行情况待核实。"]
    rows = report.get("booking_conflict", [])
    if rows:
        text.append("公开资料列出的当天购票时段不一致，当前时段待核实。")
    shown = list(rows)
    for item in report["evidence"]:
        if len(shown) >= 5:
            break
        if item not in shown:
            shown.append(item)
    for evidence in shown:
        excerpt = evidence["excerpt"]
        effective = evidence.get("effective_start")
        end = evidence.get("effective_end")
        prefix = (f"公告适用期 {effective} 至 {end}。\n" if end else f"公告自 {effective} 起。\n") if effective else ""
        published = evidence.get("published_at")
        date_note = f"发布时间 {published}。\n" if published and evidence["data_mode"] == "snapshot" else ""
        captured = f"历史快照采集于 {evidence['retrieved_at']}。\n" if evidence["data_mode"] == "snapshot" else ""
        text.append(f"{date_note}{captured}{prefix}原文「{excerpt}」\n来源 {evidence['source_url']}")
    missing = [f["field"] for f in report.get("fields", []) if not f["evidence_ids"]]
    if missing:
        text.append("仍待核实：" + "、".join(missing) + "。")
    return "\n\n".join(text)
