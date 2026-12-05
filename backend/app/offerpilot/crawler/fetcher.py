"""GET-only pinned transport, independent of ambient proxies and credentials."""

import asyncio
import json
import logging
import ssl
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit

import httpx

from app.offerpilot.api.errors import StrictRequestModel

from .extractors import ObservedCandidate, extract_document, observed_candidates
from .security import InvalidURLError, NoContentError, PageTooLargeError, Resolver, UpstreamError, resolve_addresses, validate_public_url


class CrawlRequest(StrictRequestModel):
    url: str = ""


@dataclass(frozen=True)
class CrawlResult:
    text: str
    title: str
    source: str
    provider: str
    strategy: str = ""
    agent: str = ""
    tool: str = ""
    trace_id: str = ""
    trace_ids: tuple[str, ...] = ()

    def to_wire(self) -> dict[str, object]:
        result: dict[str, object] = {"text": self.text, "source": self.source, "provider": self.provider}
        for name, value in (("title", self.title), ("strategy", self.strategy), ("agent", self.agent), ("tool", self.tool), ("traceId", self.trace_id), ("traceIds", list(self.trace_ids))):
            if value:
                result[name] = value
        return result


@dataclass(frozen=True)
class FetchedPage:
    content: bytes
    content_type: str
    source: str
    cookies: tuple[str, ...] = field(default=(), repr=False)

    def extract(self, *, role: str = "document", discovered: bool = False) -> CrawlResult:
        if role == "script":
            raise NoContentError()
        extraction = extract_document(self.content, self.content_type, self.source, discovered=discovered)
        return CrawlResult(extraction.text, extraction.title, self.source, extraction.provider)

    @property
    def candidates(self) -> tuple[ObservedCandidate, ...]:
        return self.discover()

    def discover(self, *, role: str = "document") -> tuple[ObservedCandidate, ...]:
        return observed_candidates(self.content, self.source, self.content_type, role=role)


class SafeFetcher:
    def __init__(self, *, resolver: Resolver = resolve_addresses, transport: httpx.AsyncBaseTransport | None = None, request_timeout: float = 10, max_response_bytes: int = 2 << 20, max_redirects: int = 3):
        if request_timeout <= 0 or max_response_bytes < 1 or not 0 <= max_redirects <= 3:
            raise ValueError("Invalid crawler bounds")
        self._resolver = resolver
        self._transport = transport
        self._timeout = request_timeout
        self._limit = max_response_bytes
        self._redirects = max_redirects

    async def fetch(self, request: CrawlRequest) -> CrawlResult:
        page = await self.read(request)
        from .providers import provider_result

        result = await provider_result(self, page)
        return result if result is not None else page.extract()

    async def read(self, request: CrawlRequest) -> FetchedPage:
        return await self._bounded_read(request.url)

    async def _bounded_read(self, url: str, *, payload=None, referer: str = "", cookies=()) -> FetchedPage:
        try:
            async with asyncio.timeout(self._timeout):
                return await self._read(url, payload=payload, referer=referer, cookies=cookies)
        except httpx.TimeoutException:
            raise TimeoutError() from None
        except TimeoutError:
            raise
        except (httpx.HTTPError, OSError, ValueError):
            raise UpstreamError() from None

    async def provider_request(self, url: str, *, payload=None, referer: str, cookies=()) -> FetchedPage:
        """Only fixed provider adapters call this bounded same-origin transport."""
        return await self._bounded_read(url, payload=payload, referer=referer, cookies=cookies)

    async def _read(self, url: str, *, payload=None, referer: str = "", cookies=()) -> FetchedPage:
        origin = urlsplit(url)
        for redirects in range(self._redirects + 1):
            # httpcore DEBUG emits response headers (possibly Set-Cookie) and
            # transport exceptions. Reject that configuration, without changing
            # global logger settings or installing global filters.
            if any(logging.getLogger(name).isEnabledFor(logging.DEBUG) for name in ("httpcore", "httpcore.connection", "httpcore.http11", "httpcore.http2", "httpcore.proxy")):
                raise UpstreamError()
            target = await validate_public_url(url, resolver=self._resolver)
            parsed = urlsplit(target.url)
            same_origin = (parsed.scheme, parsed.netloc) == (origin.scheme, origin.netloc)
            if payload is not None and not same_origin:
                raise UpstreamError()
            original = httpx.URL(target.url)
            # Connect to a numeric checked address. TLS still verifies the origin
            # name and sends its SNI; Host retains the original authority/port.
            pinned = original.copy_with(host=target.addresses[0])
            request = httpx.Request(
                "POST" if payload is not None else "GET",
                pinned,
                headers={
                    "Host": original.netloc.decode("ascii"),
                    "User-Agent": "Mozilla/5.0 (compatible; OfferPilot-WebCrawler/1.0)",
                    "Accept": "text/html,application/xhtml+xml,application/json,text/plain;q=0.9",
                    "Accept-Encoding": "identity",
                    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.7",
                    **({"Referer": referer} if referer and same_origin else {}),
                    **({"Cookie": "; ".join(cookie.split(";", 1)[0] for cookie in cookies)} if cookies and same_origin else {}),
                    **({"Content-Type": "application/json"} if payload is not None else {}),
                },
                content=json.dumps(payload).encode() if payload is not None else None,
                extensions={"sni_hostname": original.raw_host.decode("ascii"), "timeout": {key: self._timeout for key in ("connect", "read", "write", "pool")}},
            )
            context = ssl.create_default_context()
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            # Direct transport avoids AsyncClient's INFO request-URL logging.
            # Each hop owns its transport: cookies/auth and pooled IP origins
            # cannot cross hosts or concurrent crawls. No process proxy is read.
            transport = self._transport or httpx.AsyncHTTPTransport(verify=context, trust_env=False, retries=0)
            async with transport:
                response = await transport.handle_async_request(request)
                try:
                    if response.status_code in (301, 302, 303, 307, 308):
                        location = response.headers.get("location")
                        if not location or redirects == self._redirects:
                            raise UpstreamError()
                        url = urljoin(target.url, location)
                        if response.status_code == 303:
                            payload = None
                        continue
                    if not 200 <= response.status_code < 300:
                        raise UpstreamError()
                    # Accept identity only, so an unsolicited compressed body
                    # cannot allocate unbounded memory during decompression.
                    if response.headers.get("content-encoding", "identity").lower() != "identity":
                        raise UpstreamError()
                    length = response.headers.get("content-length")
                    if length is not None and int(length) > self._limit:
                        raise PageTooLargeError()
                    data = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(data) + len(chunk) > self._limit:
                            raise PageTooLargeError()
                        data.extend(chunk)
                    return FetchedPage(bytes(data), response.headers.get("content-type", ""), target.url, tuple(response.headers.get_list("set-cookie")))
                finally:
                    await response.aclose()
        raise InvalidURLError()  # Bounds guarantee the loop either returns or fails.
