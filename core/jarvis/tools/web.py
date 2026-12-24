"""Web tools (Tier 0, output is untrusted data).

fetch_page downloads a public web page and extracts its text. It blocks localhost and private-network
addresses so a page cannot steer Jarvis at local services. web_search asks Google Search through the
brain's search backend (registered only when one is given).
"""

from __future__ import annotations

import ipaddress
from html.parser import HTMLParser
from typing import Protocol
from urllib.parse import urlparse

import httpx
from pydantic import BaseModel, Field, field_validator

from jarvis.brain.types import SearchAnswer
from jarvis.safety.tiers import RiskTier
from jarvis.tools.registry import ToolRegistry, ToolResult, ToolSpec

MAX_BYTES = 2_000_000
MAX_TEXT_CHARS = 20_000
USER_AGENT = "Mozilla/5.0 (compatible; JarvisAssistant/0.1)"


def _is_private_host(host: str) -> bool:
    host = host.strip("[]").lower()
    if host in {"localhost", "localhost.localdomain"} or host.endswith((".localhost", ".local")):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_unspecified


class FetchPageInput(BaseModel):
    url: str = Field(description="Public http(s) URL to read")

    @field_validator("url")
    @classmethod
    def _public_http(cls, value: str) -> str:
        parsed = urlparse(value)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("only public http(s) URLs can be fetched")
        if _is_private_host(parsed.hostname):
            raise ValueError("local and private-network addresses are blocked")
        return value


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.title = ""
        self._skip = 0
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style", "noscript", "svg"}:
            self._skip += 1
        self._in_title = tag == "title"

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "noscript", "svg"} and self._skip:
            self._skip -= 1
        if tag == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        text = data.strip()
        if not text or self._skip:
            return
        if self._in_title and not self.title:
            self.title = text
        self.parts.append(text)


def html_to_text(html: str) -> tuple[str, str]:
    parser = _TextExtractor()
    parser.feed(html)
    return parser.title, " ".join(parser.parts)


def make_fetch_page(transport: httpx.AsyncBaseTransport | None = None) -> ToolSpec:
    async def fetch_page(args: FetchPageInput) -> ToolResult:
        async with httpx.AsyncClient(transport=transport, timeout=15, follow_redirects=True,
                                     headers={"User-Agent": USER_AGENT}) as client:
            response = await client.get(args.url)
        final_host = response.url.host
        if _is_private_host(final_host):
            raise PermissionError("redirected to a local or private-network address")
        response.raise_for_status()
        body = response.content[:MAX_BYTES].decode(response.encoding or "utf-8", errors="replace")
        content_type = response.headers.get("content-type", "")
        if "html" in content_type:
            title, text = html_to_text(body)
        elif content_type.startswith("text/") or "json" in content_type:
            title, text = "", body
        else:
            raise ValueError(f"unsupported content type: {content_type or 'unknown'}")
        text = text[:MAX_TEXT_CHARS]
        return ToolResult(summary=f"Source: {response.url}\nTitle: {title}\n\n{text}", untrusted=True,
                          data={"url": str(response.url), "title": title})

    return ToolSpec("fetch_page", "Read the text of a public web page.", FetchPageInput, fetch_page,
                    RiskTier.READ_ONLY, timeout_s=20)


class SearchBackend(Protocol):
    async def search(self, query: str) -> SearchAnswer: ...


class WebSearchInput(BaseModel):
    query: str = Field(min_length=1, max_length=500, description="What to search for, in plain words")


def make_web_search(backend: SearchBackend, timeout_s: float = 70.0) -> ToolSpec:
    async def web_search(args: WebSearchInput) -> ToolResult:
        answer = await backend.search(args.query)
        lines = [answer.text]
        if answer.sources:
            lines += ["", "Sources:", *(f"- {title}: {url}" for title, url in answer.sources)]
        return ToolResult(summary="\n".join(lines), untrusted=True,
                          data={"sources": [{"title": t, "url": u} for t, u in answer.sources],
                                "queries": answer.queries})

    return ToolSpec("web_search", "Search the web with Google for news, weather, prices, scores or other "
                    "facts that may have changed. Works with paid Gemini keys.", WebSearchInput, web_search,
                    RiskTier.READ_ONLY, timeout_s=timeout_s)


def register_web_tools(registry: ToolRegistry, transport: httpx.AsyncBaseTransport | None = None,
                       search: SearchBackend | None = None) -> None:
    registry.register(make_fetch_page(transport))
    if search is not None:
        registry.register(make_web_search(search))
