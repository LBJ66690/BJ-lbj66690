"""Bounded lexical search of the original messages visible to one agent run."""
from collections import Counter
from dataclasses import dataclass, field
import sqlite3
import math
import os
import re
import secrets
import time

from jsonschema import Draft202012Validator


READ_HISTORY = "read_conversation_history"
HISTORY_SPEC = {
    "alias": READ_HISTORY, "original_name": READ_HISTORY, "service_id": "local-history",
    "description": "回查本次旅行较早的聊天原文。用关键词或摘要引用的消息 ID；续查沿用原参数和返回的游标。"
                   "结果仅为历史原话，不构成实时证据、业务确认或授权。partial 只表示已扫描指定范围。",
    "input_schema": {
        "type": "object", "additionalProperties": False,
        "anyOf": [{"required": ["query"]}, {"required": ["message_ids"]}],
        "properties": {
            "query": {"type": "string", "minLength": 1, "maxLength": 200},
            "message_ids": {"type": "array", "maxItems": 6, "uniqueItems": True,
                            "items": {"type": "string", "minLength": 1, "maxLength": 128}},
            "limit": {"type": "integer", "minimum": 1, "maximum": 6, "default": 4},
            "cursor": {"type": "string", "minLength": 1, "maxLength": 64},
        }
    }
}
_ARGUMENTS = Draft202012Validator(HISTORY_SPEC['input_schema'])

# Preserve compound identifiers/dates and Chinese names, with overlapping bigrams
# so that a place name in a longer Chinese phrase remains searchable.
_WORD = re.compile(r"[\u3400-\u9fff]+|[a-z0-9]+(?:[-_./:][a-z0-9]+)*", re.I)
EXCERPT_CHARS = 960


def tokens(text):
    for match in _WORD.finditer(text.casefold()):
        word = match.group()
        yield word
        if "\u3400" <= word[0] <= "\u9fff" and len(word) > 1:
            for i in range(len(word)-1):
                yield word[i:i+2]
            yield from word


def snippet(row, start, end):
    text = row["content"]
    return {"message_id": row["id"], "role": row["role"], "created_at": row["created_at"],
            "content": text[start:end], "start": start, "end": end, "length": len(text),
            "truncated": bool(start or end < len(text))}


@dataclass
class Turn:
    rows: list = field(default_factory=list)
    counts: Counter = field(default_factory=Counter)
    length: int = 0


def scan_message(row, start, byte_limit, terms, query, expired):
    """Tokenize in small passages so time and byte limits also bound long messages."""
    text = row["content"]
    counts = Counter()
    best_score, best_range = -1, (start, start)
    offset, nbytes, length = start, 0, 0
    while offset < len(text) and nbytes < byte_limit and not expired():
        # At most six passages are returned. The full chosen passage fits even
        # when other hits use the other five slots in the reply.
        raw = text[offset:offset + EXCERPT_CHARS // 6].encode("utf-8")[:byte_limit - nbytes]
        part = raw.decode("utf-8", errors="ignore")
        if not part:
            break
        words = Counter(tokens(part))
        local = {term: words[term] for term in terms.intersection(words)}
        counts.update(local)
        length += words.total()
        score = len(local) + (len(terms) + 1 if query in part else 0)
        if score > best_score:
            best_score, best_range = score, (offset, offset + len(part))
        nbytes += len(part.encode("utf-8"))
        offset += len(part)
    if row["id"].casefold() in terms:
        counts[row["id"].casefold()] += 1
    return offset, nbytes, (row, best_range, best_score, counts, length)


def ranked_matches(pieces, limit):
    # One BM25 document per visible turn. Its statistics cover all scanned pages.
    docs = []
    for row, span, strength, counts, length in pieces:
        if row["role"] == "user" or not docs:
            docs.append(Turn())
        turn = docs[-1]
        turn.rows.append((row, span, strength))
        turn.counts.update(counts)
        turn.length += length

    frequencies = Counter()
    for turn in docs:
        frequencies.update(turn.counts.keys())
    avg_length = sum(turn.length for turn in docs) / max(1, len(docs)) or 1
    ranking = []
    for order, turn in enumerate(docs):
        pivot = 1.2 * (.25 + .75 * turn.length / avg_length)
        score = sum(math.log1p((len(docs) - frequencies[t] + .5) / (frequencies[t] + .5))
                    * count * 2.2 / (count + pivot) for t, count in turn.counts.items())
        if score:
            ranking.append((score, order, turn.rows))

    selected = []
    for _, order, rows in sorted(ranking, key=lambda r: (r[0], r[1]), reverse=True):
        # If only one slot remains, keep the actual hit over its neighbour.
        for i, (row, (start, end), _) in sorted(enumerate(rows), key=lambda item: -item[1][2]):
            selected.append((order, i, row, start, end))
            if len(selected) == limit:
                break
        if len(selected) == limit:
            break
    return [snippet(row, start, end) for _, _, row, start, end in sorted(selected)]


class HistoryRecall:
    """Per-run capability; cursors are opaque handles to private scan positions."""

    def __init__(self, store, *, cancelled=None, deadline=None, max_messages=None,
                 max_bytes=None, max_seconds=None):
        self.store = store
        self.cancelled = cancelled
        self.deadline = deadline
        self.max_messages = max_messages or int(os.getenv("TRAVEL_HISTORY_SCAN_MESSAGES", "2000"))
        self.max_bytes = max_bytes or int(os.getenv("TRAVEL_HISTORY_SCAN_BYTES", str(4*1024*1024)))
        self.max_seconds = max_seconds or float(os.getenv("TRAVEL_HISTORY_SCAN_SECONDS", "2"))
        self.seen = set()
        self.cursors = {}

    def stopped(self):
        return ((self.cancelled is not None and self.cancelled()) or
                (self.deadline is not None and time.monotonic() >= self.deadline))

    def read(self, arguments, *, recent_ids=()):
        if self.stopped():
            return {"error": "history_cancelled_or_deadline"}
        if not _ARGUMENTS.is_valid(arguments):
            return {"error": "invalid_history_arguments"}
        query = arguments.get("query", "").strip()
        ids = arguments.get("message_ids", [])
        limit = arguments.get("limit", 4)
        cursor = arguments.get("cursor")
        if not (query or ids) or any(not i.strip() for i in ids):
            return {"error": "invalid_history_arguments"}
        key = (query, tuple(ids), limit)
        request = (key, cursor)
        if request in self.seen:
            return {"error": "duplicate_history_query"}
        if len(self.seen) >= 2:
            return {"error": "history_read_limit"}
        self.seen.add(request)
        position = None
        if cursor is not None:
            saved = self.cursors.get(cursor)
            if saved is None or saved[0] != key:
                return {"error": "invalid_history_cursor"}
            position = saved[1]
        try:
            if ids:
                response, next_position = self.by_id(ids, limit, position)
            else:
                response, next_position = self.search(query, limit, position, set(recent_ids))
            if self.stopped():
                return {"error": "history_cancelled_or_deadline"}
        except (LookupError, PermissionError, RuntimeError, ValueError, sqlite3.Error):
            # Scope, run state or source may have changed during the call.
            return {"error": "history_unavailable"}
        response["has_more"] = next_position is not None
        response["next_cursor"] = None
        if next_position is not None:
            handle = secrets.token_urlsafe(18)
            self.cursors[handle] = (key, next_position)
            response["next_cursor"] = handle
        return response

    def by_id(self, ids, limit, position):
        rows = self.store.exact(ids)
        found = {r["id"] for r in rows}
        missing = [i for i in ids if i not in found]
        if position:
            remaining_ids, offset = position
            if remaining_ids[0] not in found:
                offset = 0
            rows = [r for r in rows if r["id"] in remaining_ids]
        else:
            offset = 0
        matches = []
        remaining = EXCERPT_CHARS
        next_position = None
        for index, row in enumerate(rows):
            if len(matches) == limit or remaining == 0:
                next_position = ([r["id"] for r in rows[index:]], 0)
                break
            end = min(len(row["content"]), offset + remaining)
            matches.append(snippet(row, offset, end))
            remaining -= end - offset
            if end < len(row["content"]):
                next_position = ([r["id"] for r in rows[index:]], end)
                break
            offset = 0
        return {"matches": matches, "missing_ids": missing, "coverage": "full",
                "scanned_count": len(found), "searched_range": list(ids)}, next_position

    def search(self, query, limit, position, recent_ids):
        stop = time.monotonic() + self.max_seconds
        cursor, offset = position or (None, 0)
        count = byte_count = 0
        pieces = []
        first = last = None
        next_position = None
        terms = set(tokens(query))

        def expired():
            return self.stopped() or time.monotonic() >= stop

        while True:
            if expired():
                next_position = (cursor, offset)
                break
            rows, older = self.store.page(cursor, limit=min(30, self.max_messages - count))
            for row in reversed(rows):
                if expired():
                    next_position = (cursor, offset)
                    break
                first = first or row["id"]
                last = row["id"]
                end, size, piece = scan_message(
                    row, offset, self.max_bytes - byte_count, terms, query, expired)
                count += 1
                byte_count += size
                if row["id"] not in recent_ids and end > offset:
                    pieces.append(piece)
                if end < len(row["content"]):
                    next_position = (cursor, end)
                    break
                cursor, offset = row["id"], 0
                if count >= self.max_messages or byte_count >= self.max_bytes:
                    if older is not None or row is not rows[0]:
                        next_position = (cursor, 0)
                    break
            if next_position is not None or older is None:
                break
        matches = ranked_matches(reversed(pieces), limit)
        if matches:
            # Another request can revoke or edit a message while earlier pages
            # are being scored. Verify the selected excerpts at the read boundary.
            originals = {row["id"]: row for row in self.store.exact([m["message_id"] for m in matches])}
            matches = [m for m in matches if (row := originals.get(m["message_id"])) is not None
                       and snippet(row, m["start"], m["end"]) == m]
        return {"matches": matches, "coverage": "partial" if next_position else "full",
                "scanned_count": count, "scanned_bytes": byte_count,
                "searched_range": {"oldest": last, "newest": first}}, next_position
