"""Preserve original block boundaries and inherit only explicit, scoped notice conditions."""
import re
from html.parser import HTMLParser

from travel_evidence import DATE, INDEFINITE, INJECTION, PublicHTML, date_value

HEADINGS = {f"h{i}" for i in range(1, 7)}
BLOCKS = HEADINGS | {"title", "p", "li", "tr"}
BLOCK_KINDS = {"title": "title", "p": "paragraph", "li": "list_item", "tr": "table_row"}
RANGE = re.compile(r"(?:(?:每天|每日)\s*)?([01]?\d|2[0-3])\s*[:：]\s*([0-5]\d)\s*(?:至|到|[-—–~～])\s*([01]?\d|2[0-3])\s*[:：]\s*([0-5]\d)")
EAST = r"东(?:山?门|线)|江口县?(?:方向)?"
WEST = r"西(?:山?门|线)|印江县?(?:方向)?"
SIDES = re.compile(rf"{EAST}|{WEST}")
LIMITED_FEATURE = re.compile(r"登山步道|木栈道|索道|部分景点|红云金顶|老金顶|水帘洞|天星桥")
CLOSED = re.compile(r"暂停开放|暂缓开放|暂缓开园|停止开放|停止检票入园|不开放|暂时封闭|关闭|闭园|闭馆")
OPEN = re.compile(r"正常开放|对外开放|开放时间|开园时间|入园时间|营业时间|恢复开放")


class Blocks(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.ignore = []
        self.tag = None
        self.parts = []
        self.cells = []
        self.rows = []

    def finish(self):
        text = " ".join("".join(self.parts).split())
        if self.tag and text:
            kind = BLOCK_KINDS.get(self.tag, "heading")
            row = {"block": len(self.rows) + 1, "kind": kind, "text": text}
            if self.tag in HEADINGS:
                row["level"] = int(self.tag[1])
            if self.tag == "tr":
                row["cells"] = [cell for cell in self.cells if cell]
            self.rows.append(row)
        self.tag = None
        self.parts = []
        self.cells = []

    def handle_starttag(self, tag, attrs):
        if tag in PublicHTML.IGNORED:
            self.ignore.append(tag)
        if self.ignore:
            return
        if self.tag == "tr" and tag in {"td", "th"}:
            self.cells.append("")
            self.parts.append(" | " if len(self.cells) > 1 else "")
        elif tag in BLOCKS and self.tag != "tr":
            self.finish()
            self.tag = tag
        elif tag == "br" and self.tag:
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if self.ignore:
            if tag == self.ignore[-1]:
                self.ignore.pop()
            return
        if self.tag == tag:
            if tag == "tr":
                self.cells = [" ".join(cell.split()) for cell in self.cells]
            self.finish()

    def handle_data(self, data):
        if self.tag and not self.ignore:
            self.parts.append(data)
            if self.tag == "tr" and self.cells:
                self.cells[-1] += data


def blocks_from_html(html):
    parser = Blocks()
    parser.feed(html[:600_000])
    parser.finish()
    return tuple(parser.rows)


def notice_period(text):
    """Recognize a dated rule, including a shortened end date inside its range."""
    publication = r"(?:发布时间|发布日期|发布于|更新时间|发稿时间)\s*[:：]?\s*"
    text = re.sub(publication + DATE, "", text)
    text = re.sub(DATE + r"\s*(?=(?:发布|印发|公布|刊发|转载|更新))", "", text)
    first = re.search(DATE, text)
    if not first:
        return None
    start = date_value(first.groups())
    rest = text[first.end():]
    connector = re.match(r"\s*(?:起\s*)?(?:至|到|[~～—–-])\s*", rest)
    if connector:
        end_match = re.match(r"(?:(20\d{2})[-年])?(\d{1,2})[-月](\d{1,2})日?", rest[connector.end():])
        if not end_match:
            return None
        end = date_value((end_match[1] or first[1], end_match[2], end_match[3]))
        return (start, end) if start and end and start <= end else None
    if start and re.match(r"\s*(?:起|施行|执行|生效)", rest):
        return start, None
    if start and (CLOSED.search(text) or OPEN.search(text)):
        return start, start
    return None


def direction_side(text):
    east, west = re.search(EAST, text), re.search(WEST, text)
    return "east" if east and not west else "west" if west and not east else None


def value_for(text, kind, *, table=False):
    if kind == "opening":
        if LIMITED_FEATURE.search(text):
            return None
        closure = re.sub(r"(?:开闭园|闭园|闭馆)(?:时间|时刻)", "", text)
        if CLOSED.search(closure):
            return "closed"
        match = RANGE.search(text)
        if match and (OPEN.search(text) or table):
            return f"{int(match[1]):02}:{match[2]}–{int(match[3]):02}:{match[4]}"
        if OPEN.search(text) and re.search(r"恢复开放|正常开放|正常营业", text):
            return "open"
    elif kind == "booking":
        if re.search(r"无需预约|不需预约|免预约", text):
            return "not_required"
        if re.search(r"须.*?预约|需提前预约|实行(?:实名制)?(?:分时)?预约", text):
            return "required"
    elif kind == "ticket_price":
        match = re.search(r"(?:成人门票|普通成人票)\s*(?:为|[:：])?\s*(\d{1,5})(?:\.(\d{1,2}))?\s*元", text)
        if match:
            return {"amount_fen": int(match[1]) * 100 + int((match[2] or "").ljust(2, "0")), "currency": "CNY"}
    elif kind == "shuttle_price" and table:
        price = re.search(r"单程票价\s*\|\s*(\d{1,5})(?:\.(\d{1,2}))?元/人[·・]次", text)
        if price:
            return {"amount_fen": int(price[1]) * 100 + int((price[2] or "").ljust(2, "0")), "currency": "CNY"}
    elif kind == "last_service":
        match = re.search(r"末班(?:车)?\s*(?:为|[:：])?\s*((?:[01]\d|2[0-3]):[0-5]\d)", text)
        if match:
            return match[1]
    return None


OPENING_CLOCK = re.compile(
    r"(?:[（(][一二三四五六七八九十\d]+[）)]\s*)?"
    r"(?P<schedule>景区开园(?:时间|时刻)\s*[:：]\s*"
    r"(?:[一-鿿]{2,12}(?:[、及和][一-鿿]{2,12}){1,6}\s*统一为\s*)?"
    r"(?:早上|上午)?\s*(?:[01]?\d|2[0-3])[:：][0-5]\d)[。；;]?"
)


def opening_clock_facts(material, names, target):
    # Some authority pages put the entire body in div/span/br, leaving only
    # navigation paragraphs and the title in the structured HTML projection.
    condition = None
    facts = []
    for index, line in enumerate(material.text.splitlines(), 1):
        text = line.strip()
        if re.match(r"(?:上一篇|下一篇|相关阅读|相关链接)\s*[:：]", text):
            condition = None
            continue
        if len(text) > 2600 or INJECTION.search(text) or INDEFINITE.search(text):
            condition = None
            continue
        period = notice_period(text)
        row = {"block": index, "kind": "paragraph", "text": text}
        if period:
            notice_scope = (any(name in text for name in names)
                            and re.search(r"(?:开闭园|开园)(?:时间|时刻)", text)
                            and re.search(r"以下|如下|下列|具体安排", text))
            condition = (row, period) if notice_scope else None
            continue
        if not condition or index - condition[0]["block"] > 6:
            continue
        match = OPENING_CLOCK.fullmatch(text)
        if match:
            start, end = condition[1]
            value = " ".join(match["schedule"].split())
            facts.append({"value": value, "excerpt": text, "effective_from": start, "effective_to": end,
                          "applicable": start <= target and (end is None or target <= end),
                          "support": [condition[0], row]})
    return facts


def scoped_facts(material, entity, kind, direction, target):
    if material.blocks:
        blocks = material.blocks
    else:
        blocks = tuple({"block": i, "kind": "paragraph", "text": text}
                       for i, text in enumerate(material.text.splitlines(), 1) if text.strip())
    facts, headings = [], []
    title = None
    condition = None
    table_header = None
    names = (entity.label, *entity.aliases)
    side = direction_side(direction or "")
    for block in blocks:
        text = block["text"]
        if len(text) > 2600 or INJECTION.search(text) or INDEFINITE.search(text):
            continue
        if block["kind"] == "title":
            title = block
            continue
        if block["kind"] == "heading":
            headings = [row for row in headings if row["level"] < block["level"]] + [block]
            # A heading starts a new decision scope. Old notices do not leak.
            condition = None
            table_header = None
        elif block["kind"] != "table_row":
            table_header = None
        elif block.get("cells") and all(not re.search(r"\d", cell) for cell in block["cells"]):
            table_header = block
        context = [*headings]
        if title and not any(any(name in row["text"] for name in names) for row in context):
            context.insert(0, title)
        named = next((row for row in reversed(context) if any(name in row["text"] for name in names)), None)
        is_named = any(name in text for name in names) or named is not None
        period = notice_period(text)
        common_closure = kind == "opening" and bool(CLOSED.search(text)) and len(SIDES.findall(text)) > 1
        # Only a shared closure with no feature-level wording may cover both entrances.
        if common_closure and LIMITED_FEATURE.search(text):
            common_closure = False
        segments = re.split(rf"[；;。]|[，,]\s*(?=(?:{EAST}|{WEST}))", text)
        for segment in [text] if common_closure else segments:
            segment = segment.strip()
            if not segment:
                continue
            if direction:
                scoped_direction = direction_side(segment)
                if not SIDES.search(segment):
                    scoped_direction = next((direction_side(h["text"]) for h in reversed(headings)
                                             if SIDES.search(h["text"])), None)
                matches = ((scoped_direction == side and (not LIMITED_FEATURE.search(segment)))
                           if side else direction in segment)
                if not matches and not (common_closure and side):
                    continue
            elif SIDES.search(segment):
                continue
            table = block["kind"] == "table_row" and (
                (table_header is not None and bool(OPEN.search(table_header["text"])))
                or (kind == "shuttle_price" and named is not None and "观光车票价" in named["text"])
            )
            value = value_for(segment, kind, table=table)
            if not is_named or value is None:
                continue
            current = notice_period(segment) or period
            use_prior = not current and condition and block["block"] - condition[0]["block"] <= 6
            start, end = current or (condition[1] if use_prior else (None, None))
            support = [row for row in (named, condition[0] if use_prior else None,
                                       table_header if table else None, block) if row]
            support = list({row["block"]: row for row in support}.values())
            excerpt = segment if block["kind"] != "table_row" else block["text"]
            facts.append({"value": value, "excerpt": excerpt[:380], "effective_from": start, "effective_to": end,
                          "applicable": bool(start and start <= target and (end is None or target <= end)),
                          "support": support})
        if period and not SIDES.search(text) and (re.search(r"以下|如下|下列|具体安排|具体如下", text)
                    or (block["kind"] == "table_row" and text.startswith(("执行时间", "生效日期")))):
            condition = (block, period)
    if kind == "opening" and not direction and not any(fact["applicable"] for fact in facts):
        facts.extend(opening_clock_facts(material, names, target))
    # Keep bounded relevant evidence without suppressing genuine contradictory values.
    facts.sort(key=lambda item: item["applicable"], reverse=True)
    unique = {}
    for fact in facts:
        key = (repr(fact["value"]), fact["effective_from"], fact["effective_to"], fact["excerpt"])
        unique.setdefault(key, fact)
    return list(unique.values())[:6]
