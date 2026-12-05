"""Conversation-scoped authorization for locally reading public web originals."""
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
import re
from urllib.parse import urlsplit

from backend.tools.model_probe import ProbeError, _question_urls
from travel_evidence_reader import original_url as normalize_url

MAX_SOURCES = 40
VALID_FOR = timedelta(minutes=15)
OPEN_VERB = r"(?:打开|访问|读取|抓取|点开|阅读|查看)"
SEARCH_RESULT = (
    r"(?:刚才|上述|当前)?(?:的)?"
    r"(?:搜索|检索|搜到的|查到的)(?:到的)?(?:结果|网页|链接)"
)
NO_WEB_READ = re.compile(
    r"(?:不要|请勿|别|禁止|无需|不用|不必|不需要|不)\s*(?:再|直接|真的|实际)?\s*"
    + OPEN_VERB + r"\s*(?:" + SEARCH_RESULT
    + r"|(?:这个|该|这些|任何|此)?\s*(?:网址|链接|网页|页面|https?://))"
)
NO_WEB_SEARCH = re.compile(
    r"(?:不要|请勿|别|禁止|无需|不用|不必|不需要|不)\s*(?:再\s*)?(?:联网|上网|网络搜索|搜索网络)"
    r"|(?:只|仅)\s*(?:用|看|查|参考|基于)?\s*(?:本地|团队|贵州)\s*(?:的)?\s*(?:知识库|资料)"
)
READ_SEARCH_RESULT = re.compile(OPEN_VERB + r"\s*" + SEARCH_RESULT)


def web_read_declined(text):
    return bool(NO_WEB_READ.search(text) or NO_WEB_SEARCH.search(text))


def search_result_read_requested(text):
    return bool(READ_SEARCH_RESULT.search(text) and not web_read_declined(text))


FETCH = "web_fetch"
FETCH_SPEC = {
    "alias": FETCH, "original_name": FETCH, "service_id": "local-web",
    "description": "读取用户明确给出或本会话已登记的公开网页原文。",
    "input_schema": {
        "type": "object", "additionalProperties": False, "required": ["urls"],
        "properties": {
            "urls": {"type": "array", "items": {"type": "string", "maxLength": 1400},
                     "minItems": 1, "maxItems": 2, "uniqueItems": True},
            "objective": {"type": "string", "maxLength": 300},
        },
    },
}


def clock():
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class UrlProvenance:
    url: str
    source_kind: str
    source_tool_call_id: str | None
    run_id: str
    conversation_id: str | None
    observed_at: str
    expires_at: str
    parent_url: str | None = None

    def current(self, now):
        return datetime.fromisoformat(self.observed_at) <= now < datetime.fromisoformat(self.expires_at)


class UrlSources:
    def __init__(self, question, run_id, conversation_id=None, previous=()):
        self.run_id = run_id
        self.conversation_id = conversation_id
        self.entries = {}
        self.added = {}
        now = clock()
        for value in previous:
            try:
                row = UrlProvenance(**value)
                if (row.conversation_id == conversation_id and row.source_kind in {"search_result", "page_link"}
                        and row.source_tool_call_id and normalize_url(row.url) == row.url and row.current(now)):
                    self.entries[row.url] = row
            except (TypeError, ValueError):
                continue
        self.register(_question_urls(question), "user_provided")

    def register(self, urls, kind, call_id=None, parent_url=None):
        now = clock()
        for raw in urls:
            url = normalize_url(raw)
            if not url or (url not in self.added and len(self.added) >= MAX_SOURCES):
                continue
            if parent_url and urlsplit(url).hostname != urlsplit(parent_url).hostname:
                continue
            existing = self.added.get(url)
            if existing and (existing.source_kind == "user_provided" or kind == "page_link"):
                continue
            row = UrlProvenance(url, kind, call_id, self.run_id, self.conversation_id,
                                now.isoformat(), (now + VALID_FOR).isoformat(), parent_url)
            self.entries[url] = row
            self.added[url] = row

    def authorize(self, urls, readback_ids):
        accepted = []
        for raw in urls:
            url = normalize_url(raw)
            if url is None:
                raise ProbeError("invalid_public_url", "url_policy")
            entry = self.entries.get(url)
            if (not entry or not entry.current(clock()) or
                    (entry.run_id == self.run_id and entry.source_tool_call_id
                     and entry.source_tool_call_id not in readback_ids)):
                raise ProbeError("url_source_not_authorized", "url_policy")
            accepted.append(entry)
        return list(dict.fromkeys(accepted))

    def saved_records(self):
        records = sorted(self.entries.values(), key=lambda row: row.observed_at)
        return [asdict(row) for row in records if row.source_kind != "user_provided" and row.current(clock())]

    def new_records(self):
        return [asdict(row) for row in self.added.values()]
