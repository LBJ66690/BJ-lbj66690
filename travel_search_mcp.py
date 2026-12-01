"""Read-only source discovery for the Guizhou travel assistant (MCP over stdio)."""
import asyncio
from contextvars import ContextVar
from datetime import date, datetime, timezone
import os
import re
from typing import Annotated, Literal
from urllib.parse import urlsplit

import httpx2
from backend.dispatch_budget import batch_mcp_http_hooks, dispatch
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.server.mcpserver import MCPServer
from pydantic import Field


server = MCPServer("guizhou-travel-search", log_level="WARNING")
Short = Annotated[str, Field(min_length=1, max_length=120)]
TextList = Annotated[list[Short], Field(max_length=12)]
UrlList = Annotated[list[str], Field(max_length=24)]
TIMEOUT = 20
BEFORE_SEARCH_ATTEMPT = ContextVar("before_search_attempt", default=None)


def host(url):
    try:
        parts = urlsplit(url)
        if parts.scheme in {"http", "https"} and not parts.username and not parts.password:
            return (parts.hostname or "").lower().rstrip(".")
    except ValueError:
        pass
    return ""


def date_in_text(text, day):
    # Require the year. A page's publication date is deliberately kept out of text.
    y, m, d = day.year, day.month, day.day
    return bool(re.search(
        rf"(?<!\d){y}(?:年0?{m}月0?{d}(?:日|号)?|[-/.]0?{m}[-/.]0?{d})(?!\d)",
        text,
    ))


class ProviderRows(list):
    def __init__(self, rows, wire_rows):
        super().__init__(rows)
        self.wire_rows = wire_rows


def exa_rows(result):
    if result.is_error:
        raise ValueError("provider_tool_error")
    rows = []
    wire_rows = 0
    for part in result.content:
        if part.type != "text":
            continue
        sections = re.split(r"(?m)^Title:[ \t]*", part.text)[1:]
        wire_rows += len(sections)
        if not sections and re.search(r"https?://", part.text):
            wire_rows += 1
        for section in sections:
            title = section.splitlines()[0] if section.splitlines() else ""
            url = re.search(r"(?m)^URL:[ \t]*(https?://\S+)", section)
            if not url:
                continue
            published = re.search(r"(?m)^Published:[ \t]*(.+)$", section)
            excerpt = re.split(r"(?m)^(?:Highlights|Text|Summary|Snippet):[ \t]*", section, maxsplit=1)
            rows.append({
                "title": title.strip(), "url": url[1],
                "excerpt": excerpt[1].strip() if len(excerpt) == 2 else "",
                "published_at": published[1].strip() if published and published[1].strip() != "N/A" else None,
            })
    if wire_rows and not rows:
        raise ValueError("invalid_provider_response")
    return ProviderRows(rows, wire_rows)


async def search_exa(query, count):
    async with httpx2.AsyncClient(timeout=TIMEOUT, follow_redirects=False,
                                  event_hooks=batch_mcp_http_hooks()) as http:
        async with streamable_http_client("https://mcp.exa.ai/mcp", http_client=http) as streams:
            async with ClientSession(*streams) as session:
                with dispatch("control", remote_mcp=True):
                    await session.initialize()
                with dispatch("exa_mcp", remote_mcp=True):
                    result = await session.call_tool("web_search_exa", {"query": query, "numResults": count})
                return exa_rows(result)


async def search_anysearch(query, count):
    headers = {}
    if os.getenv("ANYSEARCH_AUTH_MODE", "").lower() == "key":
        key = os.getenv("ANYSEARCH_API_KEY")
        if not key:
            raise ValueError("missing_api_key")
        headers["Authorization"] = f"Bearer {key}"
    async with httpx2.AsyncClient(timeout=TIMEOUT, follow_redirects=False) as http:
        with dispatch("anysearch_http"):
            reply = await http.post("https://api.anysearch.com/v1/search", headers=headers,
                                    json={"query": query, "max_results": count})
        reply.raise_for_status()
        payload = reply.json()
        if payload.get("code") != 0 or not isinstance((payload.get("data") or {}).get("results"), list):
            raise ValueError("invalid_provider_response")
        raw = payload["data"]["results"]
        return ProviderRows([{"title": str(r.get("title") or ""), "url": str(r.get("url") or ""),
                              "excerpt": str(r.get("snippet") or ""), "published_at": r.get("published_at")}
                             for r in raw if isinstance(r, dict)], len(raw))


def failure_reason(error):
    if isinstance(error, BaseExceptionGroup):
        return failure_reason(error.exceptions[0])
    if isinstance(error, (TimeoutError, httpx2.TimeoutException)):
        return "timeout"
    if isinstance(error, httpx2.HTTPStatusError):
        return f"http_{error.response.status_code}"
    if isinstance(error, ValueError) and str(error) in {"missing_api_key", "invalid_provider_response"}:
        return str(error)
    return "provider_error"


@server.tool()
async def search_travel_sources(
    query: Annotated[str, Field(min_length=2, max_length=600)],
    subject: Short,
    required_terms: TextList | None = None,
    source_domains: TextList | None = None,
    target_date: date | None = None,
    rejected_urls: UrlList | None = None,
    limit: Annotated[int, Field(ge=1, le=5)] = 3,
    subject_aliases: TextList | None = None,
    discovery_phase: Literal["default", "primary", "fallback"] = "default",
) -> dict:
    """Search Exa first, then AnySearch only if no suitable leads or on error.
    Give one literal place/shop/route anchor in subject. All required_terms must occur;
    use trusted source_domains for official sources and target_date for date-specific
    notices. Omit target_date for standing fare policies. Pass rejected_urls when
    prior articles failed review. Returned leads still require checking the original.
    """
    query = query.strip()
    subject = subject.strip()
    if not subject or len(query) < 2:
        raise ValueError("请提供检索问题和明确地点或线路")
    domains = {s.lower().strip().strip(".") for s in source_domains or []}
    if any(not re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z0-9-]+", d) for d in domains):
        raise ValueError("source_domains 需要填写域名，例如 fanjingshan.gz.cn")
    anchors = {subject.casefold(), *(s.strip().casefold() for s in subject_aliases or [] if s.strip())}
    terms = [s.strip().casefold() for s in required_terms or [] if s.strip()]
    rejected = {u.split("#")[0].rstrip("/") for u in rejected_urls or []}
    attempts = []
    matches = []
    providers = (("exa", search_exa), ("anysearch", search_anysearch))
    if discovery_phase != "default":
        providers = providers[:1] if discovery_phase == "primary" else providers[1:]
    for provider, search in providers:
        if before := BEFORE_SEARCH_ATTEMPT.get():
            before(provider)
        try:
            async with asyncio.timeout(TIMEOUT):
                rows = await search(query, min(limit + 2, 7))
        except Exception as exc:
            attempts.append({"provider": provider, "status": "error", "reason": failure_reason(exc)})
            continue

        seen = set()
        decisions = []
        for row in rows:
            url = row["url"]
            hostname = host(url)
            canonical = url.split("#")[0].rstrip("/")
            safe_path = urlsplit(url).path if hostname else None
            excerpt = row["excerpt"][:2800]
            text = (row["title"] + "\n" + excerpt).casefold()
            reason = None
            if not hostname:
                reason = "invalid_url"
            elif canonical in rejected or canonical in seen:
                reason = "excluded_or_duplicate"
            elif hostname in {"exa.ai", "www.exa.ai"} and urlsplit(url).path.startswith("/library/places"):
                reason = "directory_listing"
            elif domains and not any(hostname == d or hostname.endswith("." + d) for d in domains):
                reason = "domain"
            elif not any(anchor in text for anchor in anchors):
                reason = "entity_alias"
            elif not all(t in text for t in terms):
                reason = "required_terms"
            elif target_date and not date_in_text(text, target_date):
                reason = "target_date"
            elif len(matches) == limit:
                reason = "result_limit"
            decisions.append({"host": hostname, "path": safe_path,
                              "reason": reason or "accepted"})
            if reason:
                continue
            seen.add(canonical)
            matches.append({**row, "excerpt": excerpt, "provider": provider})
        attempts.append({"provider": provider, "status": "matched" if matches else "no_match",
                         "wire_rows": getattr(rows, "wire_rows", None), "returned": len(rows),
                         "accepted": len(matches), "decisions": decisions})
        if matches:
            break
    status = "candidates" if matches else "unavailable" if all(a["status"] == "error" for a in attempts) else "unconfirmed"
    return {"status": status, "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "sources": matches, "attempts": attempts}


if __name__ == "__main__":
    server.run(transport="stdio")
