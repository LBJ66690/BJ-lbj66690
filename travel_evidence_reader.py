"""HTTPS original reader. Constrain the host and the IP actually connected."""
import asyncio
import http.client
from hashlib import sha256
from html.parser import HTMLParser
import ipaddress
import os
from pathlib import Path
import re
import socket
import ssl
import subprocess
from urllib.parse import quote, urlencode, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, build_opener
import json

from time import monotonic

from backend.dispatch_budget import DispatchLimit, batch_mcp_http_hooks, bounded_timeout, dispatch
from travel_evidence import Material, ToolResult, parse_document, public_url
from travel_evidence_structure import blocks_from_html

MAX_ORIGINAL = 600_000
MAX_PDF = 5_000_000


SYNTHETIC_RANGE = ipaddress.ip_network("198.18.0.0/15")
# Keep names with percent-encoded UTF-8 while rejecting malformed and ambiguous path escapes.
UNSAFE_ESCAPE = re.compile(r"%(?![0-9a-f]{2})|%(?:[01][0-9a-f]|7f|25|5c)", re.I)
AMBIGUOUS_PATH_ESCAPE = re.compile(r"%(?:2e|2f|3b|3f|23)", re.I)


def original_url(reference, *, base=None):
    if (not isinstance(reference, str) or not reference
            or any(ch.isspace() or ch == "\\" or ord(ch) < 32 or ord(ch) == 127 for ch in reference)
            or UNSAFE_ESCAPE.search(reference)):
        return None
    try:
        url = urljoin(base, reference) if base else reference
        if AMBIGUOUS_PATH_ESCAPE.search(urlsplit(url).path):
            return None
    except ValueError:
        return None
    url = public_url(url)
    if url is None:
        return None
    host = urlsplit(url).hostname
    if (host.endswith((".localhost", ".localdomain", ".lan", ".")) or
            all(re.fullmatch(r"0x[0-9a-f]+|[0-9]+", label) for label in host.split("."))):
        return None
    # http.client emits an ASCII request target. Preserve existing escapes and encode Unicode.
    return re.sub(r"[^\x00-\x7f]+", lambda match: quote(match[0]), url)


def request_timeout(cutoff):
    remaining = cutoff - monotonic()
    if remaining <= 0:
        raise TimeoutError
    return bounded_timeout(min(remaining, 5))


class _NoDNSRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def dns_public_addresses(host):
    """Resolve allowlisted website names when the local tunnel returns only placeholder IPs."""
    query = urlencode({"name": host, "type": "A"})
    opener = build_opener(_NoDNSRedirect())
    with dispatch("dns_http"):
        with opener.open("https://dns.google/resolve?" + query, timeout=bounded_timeout(3)) as response:
            data = json.loads(response.read(8192))
    if data.get("Status") != 0:
        raise ValueError("public DNS unavailable")
    return {item["data"] for item in data.get("Answer", ()) if item.get("type") == 1}


def public_addresses(host, *, resolve_synthetic=False):
    addresses = {item[4][0] for item in socket.getaddrinfo(host,443,type=socket.SOCK_STREAM)}
    if resolve_synthetic and addresses and all(ipaddress.ip_address(value) in SYNTHETIC_RANGE for value in addresses):
        addresses = dns_public_addresses(host)
    if not addresses or any(not address_allowed(value) for value in addresses):
        raise ValueError("正文地址不是公开地址")
    return sorted(addresses, key=lambda value: (":" in value,value))


def address_allowed(value):
    ip = ipaddress.ip_address(value)
    return ip.is_global and not ip.is_multicast and not ip.is_reserved


class PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self, host, address, *, timeout=5):
        super().__init__(host, timeout=timeout, context=ssl.create_default_context())
        self.address = address

    def connect(self):
        raw = socket.create_connection((self.address,443),self.timeout)
        try:
            self.sock = self._context.wrap_socket(raw,server_hostname=self.host)
        except BaseException:
            raw.close()
            raise


class OriginalLinks(HTMLParser):
    def __init__(self, origin):
        super().__init__(convert_charrefs=True)
        self.origin = origin
        self.host = urlsplit(origin).hostname
        self.links = {}
        self.href = None
        self.parts = []
        self.ignored = None

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "template"} and self.ignored is None:
            self.ignored = tag
        if tag == "a" and self.ignored is None:
            attrs = dict(attrs)
            try:
                href = public_url(urljoin(self.origin, attrs.get("href") or ""))
            except ValueError:
                href = None
            self.href = href if href and urlsplit(href).hostname == self.host else None
            self.parts = [attrs.get("title") or ""]

    def handle_data(self, value):
        if self.href:
            self.parts.append(value)

    def handle_endtag(self, tag):
        if tag == self.ignored:
            self.ignored = None
        if tag != "a" or not self.href:
            return
        title = " ".join("".join(self.parts).split())[:140]
        if title and self.href != self.origin and len(self.links) < 256:
            self.links.setdefault(self.href, title)
        self.href = None
        self.parts = []


class PublicOriginalReader:
    def __init__(self, hosts, *, clock, enabled=False, before_request=None, structured=False, allow_pdf=False):
        self.hosts = frozenset(hosts)
        self.clock = clock
        self.enabled = enabled
        self.before_request = before_request
        self.structured = structured
        self.allow_pdf = allow_pdf

    async def __call__(self, url):
        if not self.enabled:
            return ToolResult("provider_error")
        return await asyncio.to_thread(self.read,url)

    def read_pdf(self, content, url, request_url):
        executable = os.environ.get("TRAVEL_PDF_PYTHON")
        if not executable or not Path(executable).is_absolute() or not Path(executable).is_file():
            return ToolResult("invalid_response", reason="pdf_parser_unconfigured")
        if not content.startswith(b"%PDF-"):
            return ToolResult("invalid_response", reason="invalid_pdf_header")
        parser = Path(__file__).with_name("travel_pdf_extract.py")
        try:
            process = subprocess.run([executable, "-B", "-I", str(parser)], input=content,
                                     capture_output=True, timeout=12, check=False,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if process.returncode or len(process.stdout) > 4_000_000:
                return ToolResult("invalid_response", reason="pdf_parse_failed")
            blocks = tuple(json.loads(process.stdout))
        except subprocess.TimeoutExpired:
            return ToolResult("timeout", reason="pdf_parse_timeout")
        except (OSError, ValueError, TypeError):
            return ToolResult("invalid_response", reason="pdf_parse_failed")
        if not blocks:
            return ToolResult("empty", reason="pdf_no_text")
        return ToolResult("success", Material(
            url, "\n".join(row["text"] for row in blocks), self.clock().isoformat(), "live",
            origin_url=request_url if request_url != url else None, blocks=blocks,
            file_sha256=sha256(content).hexdigest()))

    def read(self, raw):
        url = original_url(raw)
        request_url = url
        cutoff = monotonic()+10
        for hop in range(2):
            if not url or urlsplit(url).hostname not in self.hosts:
                return ToolResult("invalid_response")
            parsed = urlsplit(url)
            try:
                request_timeout(cutoff)
                try:
                    addresses = (public_addresses(parsed.hostname, resolve_synthetic=True) if self.structured
                                 else public_addresses(parsed.hostname))
                except socket.gaierror:
                    return ToolResult("provider_error", reason="public_dns_lookup_failed")
                except (LookupError, ValueError):
                    return ToolResult("invalid_response", reason="public_dns_validation_failed")
                address = addresses[0]
                connection = PinnedHTTPS(parsed.hostname, address, timeout=request_timeout(cutoff))
                response = None
                try:
                    path = parsed.path + (f"?{parsed.query}" if parsed.query else "")
                    if self.before_request:
                        self.before_request()
                    accept = "text/html,text/plain" + (",application/pdf" if self.allow_pdf else "")
                    with dispatch("public_original_http"):
                        connection.request("GET",path,headers={"Accept":accept,"User-Agent":"GuizhouTravelEvidence/1.0"})
                        response = connection.getresponse()
                    if response.status in {301,302,303,307,308}:
                        location = response.getheader("Location")
                        if hop or not location:
                            return ToolResult("invalid_response")
                        url = original_url(location, base=url)
                        continue
                    if response.status in {401,403}:
                        return ToolResult("auth_failed" if response.status == 401 else "provider_error")
                    if response.status in {402,429}:
                        return ToolResult("quota_exhausted" if response.status == 402 else "rate_limited")
                    if response.status in {404,410}:
                        return ToolResult("empty")
                    if response.status != 200:
                        return ToolResult("provider_error")
                    kind = response.headers.get_content_type()
                    pdf = self.allow_pdf and (kind == "application/pdf" or
                                              kind == "application/octet-stream" and parsed.path.lower().endswith(".pdf"))
                    if not pdf and kind not in {"text/html","text/plain","application/xhtml+xml"}:
                        return ToolResult("invalid_response", reason="image_only" if kind.startswith("image/") else "unsupported_media")
                    limit = MAX_PDF if pdf else MAX_ORIGINAL
                    declared = getattr(response, "length", None)
                    if type(declared) is int and declared > limit:
                        return ToolResult("invalid_response", reason="file_too_large")
                    content = bytearray()
                    while len(content) <= limit:
                        timeout = request_timeout(cutoff)
                        if connection.sock is not None:
                            connection.sock.settimeout(timeout)
                        chunk = response.read1(min(16_384,limit+1-len(content)))
                        request_timeout(cutoff)
                        if not chunk:
                            break
                        content.extend(chunk)
                    if len(content) > limit:
                        return ToolResult("invalid_response", reason="file_too_large")
                    if pdf:
                        return self.read_pdf(bytes(content), url, request_url)
                    encoding = response.headers.get_content_charset()
                    if not encoding:
                        meta = re.search(rb'charset\s*=\s*["\']?([A-Za-z0-9_-]+)',content[:2048],re.I)
                        encoding = meta[1].decode("ascii") if meta else "utf-8"
                    raw_text = content.decode(encoding,errors="replace")
                    text, canonical, meta_date = parse_document(raw_text) if kind != "text/plain" else (raw_text.strip(),None,None)
                    canonical = public_url(urljoin(url,canonical)) if canonical else None
                    meta_date = meta_date[:40] if isinstance(meta_date,str) else None
                    if not text:
                        return ToolResult("empty", reason="no_body")
                    if re.match(r"^\s*(?:请登录|登录后查看|Just a moment|Access Denied)",text,re.I) or (
                            self.structured and re.search(r"<title[^>]*>\s*(?:登录|Just a moment|Access Denied|验证码)",
                                                          raw_text, re.I)):
                        return ToolResult("provider_error")
                    blocks = blocks_from_html(raw_text) if self.structured and kind != "text/plain" else ()
                    if self.allow_pdf and len(text) < 90 and not any(b["kind"] in {"paragraph", "table_row"} for b in blocks):
                        return ToolResult("empty", reason="page_shell")
                    published = re.search(r"(?:发布日期|发布时间|发稿时间)\s*[:：]?\s*(20\d{2}[-年]\d{1,2}[-月]\d{1,2}日?)",text)
                    links = OriginalLinks(url)
                    if self.structured and kind != "text/plain":
                        links.feed(raw_text)
                    return ToolResult("success",Material(url,text,self.clock().isoformat(),"live",
                                      published_at=published[1] if published else meta_date,canonical_url=canonical,
                                      origin_url=request_url if request_url != url else None,
                                      blocks=blocks, page_links=tuple(links.links.items())))
                finally:
                    try:
                        if response is not None:
                            response.close()
                    finally:
                        connection.close()
            except DispatchLimit as error:
                return ToolResult("timeout" if error.code == "deadline_exceeded" else "provider_error", reason=error.code)
            except TimeoutError:
                return ToolResult("timeout")
            except (LookupError, ValueError):
                return ToolResult("invalid_response", reason="original_response_invalid")
            except (OSError, http.client.HTTPException):
                return ToolResult("provider_error", reason="original_transport_failed")
        return ToolResult("invalid_response")


class KnowledgeBaseAdapter:
    """Old /v1/retrieve contract. An operator-supplied transport controls access."""
    def __init__(self, post):
        self.post = post

    async def __call__(self, query):
        result = await self.post("/v1/retrieve", {**query,"region":"贵州"})
        if not isinstance(result, ToolResult) or result.status != "success":
            return result
        payload = result.data
        if (not isinstance(payload,dict) or not isinstance(payload.get("corpus_version"), str)
                or not isinstance(payload.get("hits"),list)):
            return ToolResult("invalid_response",provider="kb")
        if not payload["hits"]:
            return ToolResult("empty",provider="kb")
        return ToolResult("success",payload,provider="kb")



class ParallelOriginalReader:
    """Opt-in independent original fetch for exact registered public pages."""
    def __init__(self, allowed_urls, *, clock):
        self.allowed_urls = {public_url(url) for url in allowed_urls}
        self.clock = clock

    async def __call__(self, url):
        import json
        import httpx2
        from mcp import ClientSession
        from mcp.client.streamable_http import streamable_http_client

        if public_url(url) not in self.allowed_urls or not public_url(url):
            return ToolResult("invalid_response",provider="parallel")
        try:
            async with httpx2.AsyncClient(timeout=10,follow_redirects=False,
                                          event_hooks=batch_mcp_http_hooks()) as http:
                async with streamable_http_client("https://search.parallel.ai/mcp",http_client=http) as channels:
                    async with ClientSession(*channels) as session:
                        with dispatch("control", remote_mcp=True):
                            await session.initialize()
                        with dispatch("parallel_fetch_mcp", remote_mcp=True):
                            result=await session.call_tool("web_fetch",{"urls":[url]})
            if result.is_error:
                return ToolResult("provider_error",provider="parallel")
            packet=result.structured_content
            if not isinstance(packet,dict):
                blocks=[part.text for part in result.content if part.type=="text"]
                packet=json.loads("\n".join(blocks))
            rows=packet.get("results",[]) if isinstance(packet,dict) else []
            for row in rows:
                if not isinstance(row,dict) or public_url(row.get("url")) != public_url(url):
                    continue
                excerpts=row.get("excerpts",[])
                body="\n".join(x for x in excerpts if isinstance(x,str) and x.strip())
                if body:
                    published=row.get("publish_date")
                    return ToolResult("success",Material(url,body[:12000],self.clock().isoformat(),
                                      "live",published_at=published if isinstance(published,str) else None),
                                      provider="parallel")
            return ToolResult("empty",provider="parallel")
        except (TypeError,ValueError):
            return ToolResult("invalid_response",provider="parallel")
        except TimeoutError:
            return ToolResult("timeout",provider="parallel")
        except (OSError,RuntimeError,ExceptionGroup,httpx2.HTTPError):
            return ToolResult("provider_error",provider="parallel")
