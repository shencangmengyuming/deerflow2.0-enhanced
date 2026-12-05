"""Go provider adapters and inert script discovery, with pinned fake HTTP."""

import asyncio
import json

import httpx
import pytest

from app.offerpilot.crawler import CrawlRequest, SafeFetcher, WebCrawler
from app.offerpilot.crawler.security import BlockedURLError, NoContentError, PageTooLargeError, UpstreamError

from .test_crawler_security import public_resolver

DESCRIPTION = "Design reliable distributed services with transactional persistence. " * 3


@pytest.mark.parametrize("provider", ["alibaba", "bytedance"])
def test_provider_api_extraction_uses_go_requests(provider):
    calls = []
    host = "campus-talent.alibaba.com" if provider == "alibaba" else "jobs.bytedance.com"
    path = "/campus/position/123" + ("/detail" if provider == "bytedance" else "")

    def handler(request):
        calls.append(request)
        assert request.headers["host"] == host
        assert request.url.host == "1.1.1.1"
        if request.url.path == path:
            return httpx.Response(200, text="<script>window.config={__token__:'csrf',channelCodeMap:{campus:'channel'}}</script>", headers={"content-type": "text/html"})
        if provider == "alibaba":
            assert request.method == "POST"
            assert request.url.path == "/position/detail"
            assert request.url.params["_csrf"] == "csrf"
            assert json.loads(request.content) == {"id": "123", "channel": "channel", "language": "zh"}
            return httpx.Response(200, json={"success": True, "content": {"id": 123, "name": "Engineer", "description": DESCRIPTION, "requirement": "Python", "workLocations": ["Hangzhou"]}})
        assert request.url.path == "/api/v1/job/posts/123"
        return httpx.Response(200, json={"code": 0, "data": {"job_post_detail": {"id": "123", "title": "Engineer", "description": DESCRIPTION, "requirement": "Python", "city_info": {"name": "Beijing"}}}})

    service = WebCrawler(SafeFetcher(resolver=public_resolver, transport=httpx.MockTransport(handler)))
    result = asyncio.run(service.crawl(CrawlRequest(url=f"https://{host}{path}")))
    assert result.provider == provider + "-campus"
    assert result.title == "Engineer"
    assert "Python" in result.text
    assert "csrf" not in result.text
    assert len(calls) == 2


def test_static_js_composes_only_observed_api_fragments_and_extracts_job():
    calls = []

    def handler(request):
        calls.append(request.url.path)
        if request.url.path == "/job/42":
            return httpx.Response(200, text='<script src="/app.js"></script>', headers={"content-type": "text/html"})
        if request.url.path == "/app.js":
            return httpx.Response(200, text='const base="/api/v1"; const detail="/position/42";', headers={"content-type": "application/javascript"})
        if request.url.path == "/api/v1/position/42":
            return httpx.Response(200, json={"title": "Engineer", "description": DESCRIPTION, "requirements": "Python and distributed transaction experience required"})
        return httpx.Response(404)

    service = WebCrawler(SafeFetcher(resolver=public_resolver, transport=httpx.MockTransport(handler)))
    result = asyncio.run(service.crawl(CrawlRequest(url="https://jobs.example/job/42")))
    assert result.title == "Engineer"
    assert "/api/v1/position/42" in calls
    assert len(calls) <= 8


def test_provider_post_redirect_to_private_is_blocked():
    def handler(request):
        if request.method == "POST":
            return httpx.Response(307, headers={"location": "http://127.0.0.1/private"})
        return httpx.Response(200, text="<script>const c={__token__:'csrf'}</script>", headers={"content-type": "text/html"})

    service = WebCrawler(SafeFetcher(resolver=public_resolver, transport=httpx.MockTransport(handler)))
    with pytest.raises(BlockedURLError):
        asyncio.run(service.crawl(CrawlRequest(url="https://campus-talent.alibaba.com/campus/position/123")))


def test_alibaba_cookie_is_scoped_to_same_origin_api_and_never_public():
    seen = []

    def handler(request):
        seen.append(request)
        if request.method == "GET":
            assert "cookie" not in request.headers
            return httpx.Response(200, text="<script>const c={__token__:'csrf'}</script>", headers={"content-type": "text/html", "set-cookie": "session=private-cookie; Secure; HttpOnly"})
        assert request.headers["cookie"] == "session=private-cookie"
        return httpx.Response(200, json={"success": True, "content": {"name": "Engineer", "description": DESCRIPTION}})

    service = WebCrawler(SafeFetcher(resolver=public_resolver, transport=httpx.MockTransport(handler)))
    result = asyncio.run(service.crawl(CrawlRequest(url="https://campus-talent.alibaba.com/campus/position/123")))
    assert len(seen) == 2
    assert "private-cookie" not in str(result.to_wire())


def test_alibaba_cross_origin_post_redirect_never_forwards_cookie():
    seen = []

    def handler(request):
        seen.append(request)
        assert request.headers["host"] == "campus-talent.alibaba.com"
        if request.method == "POST":
            return httpx.Response(307, headers={"location": "https://another.example/detail"})
        return httpx.Response(200, text="<script>const c={__token__:'csrf'}</script>", headers={"content-type": "text/html", "set-cookie": "session=private-cookie"})

    service = WebCrawler(SafeFetcher(resolver=public_resolver, transport=httpx.MockTransport(handler)))
    with pytest.raises(UpstreamError):
        asyncio.run(service.crawl(CrawlRequest(url="https://campus-talent.alibaba.com/campus/position/123")))
    assert len(seen) == 2


@pytest.mark.parametrize("response", [httpx.Response(200, json={"success": True, "content": []}), httpx.Response(200, content=b"x" * ((2 << 20) + 1))])
def test_provider_rejects_malformed_or_oversized_api_body(response):
    def handler(request):
        if request.method == "POST":
            return response
        return httpx.Response(200, text="<script>const c={__token__:'csrf'}</script>", headers={"content-type": "text/html"})

    service = WebCrawler(SafeFetcher(resolver=public_resolver, transport=httpx.MockTransport(handler)))
    with pytest.raises((UpstreamError, PageTooLargeError)):
        asyncio.run(service.crawl(CrawlRequest(url="https://campus-talent.alibaba.com/campus/position/123")))


def test_static_discovery_caps_combined_html_and_script_candidates():
    from app.offerpilot.crawler.extractors import observed_urls

    content = "".join(f'<a href="/jobs/{number}">Job</a>' for number in range(32))
    content += '<script>const api="/api/v1/position/999";</script>'
    candidates = observed_urls(content.encode(), "https://jobs.example/index", "text/html")
    assert len(candidates) == 32
    assert all(url.startswith("https://jobs.example/jobs/") for url in candidates)


@pytest.mark.parametrize("with_gateway", [False, True])
@pytest.mark.parametrize("has_job", [False, True])
@pytest.mark.parametrize("script_type", ["text/plain", "text/html", "application/octet-stream"])
def test_plain_text_script_is_scanned_but_never_published(with_gateway, has_job, script_type):
    calls = []

    def handler(request):
        calls.append(request.url.path)
        if request.url.path == "/job/42":
            return httpx.Response(200, text='<script src="/app.js"></script>', headers={"content-type": "text/html"})
        if request.url.path == "/app.js":
            return httpx.Response(200, text='const base="/api/v1"; const detail="/position/42"; const marker="javascript-not-job";', headers={"content-type": script_type})
        if has_job and request.url.path == "/api/v1/position/42":
            return httpx.Response(200, json={"title": "Engineer", "description": DESCRIPTION, "requirements": "Python and distributed transaction experience required"})
        return httpx.Response(200, json={"status": "no job"})

    class Gateway:
        async def generate_structured(self, messages, schema):
            return schema(action="fail", url="")

    service = WebCrawler(SafeFetcher(resolver=public_resolver, transport=httpx.MockTransport(handler)), gateway=Gateway() if with_gateway else None)
    if has_job:
        result = asyncio.run(service.crawl(CrawlRequest(url="https://jobs.example/job/42")))
        assert result.title == "Engineer"
        assert result.provider == "embedded-json"
        assert result.strategy == "static_discovery"
        assert "javascript-not-job" not in result.text
    else:
        with pytest.raises(NoContentError):
            asyncio.run(service.crawl(CrawlRequest(url="https://jobs.example/job/42")))
    assert "/api/v1/position/42" in calls
    assert len(calls) <= 10  # initial fetch + shell reread + eight bounded discovery reads


@pytest.mark.parametrize("kind", ["transport", "wall_clock"])
def test_provider_timeout_has_same_safe_http_contract(kind, offerpilot_app, offerpilot_client, caplog):
    from app.offerpilot.api.dependencies import OfferPilotServices

    async def handler(request):
        if request.method == "POST":
            if kind == "transport":
                raise httpx.ReadTimeout("PRIVATE_PROVIDER_SENTINEL")
            await asyncio.sleep(1)
        return httpx.Response(200, text="<script>const c={__token__:'csrf'}</script>", headers={"content-type": "text/html"})

    service = WebCrawler(SafeFetcher(resolver=public_resolver, transport=httpx.MockTransport(handler), request_timeout=0.1))
    offerpilot_app.state.offerpilot_services = OfferPilotServices(settings=offerpilot_app.state.settings, crawler=service)
    response = offerpilot_client.post("/api/crawl", json={"url": "https://campus-talent.alibaba.com/campus/position/123"})
    assert response.status_code == 408
    assert response.json() == {"error": {"code": "crawl_timeout", "message": "Web crawl timed out", "retryable": True}}
    assert "PRIVATE_PROVIDER_SENTINEL" not in response.text + caplog.text


@pytest.mark.parametrize("path", ["/api/position/42", "/detail/42"])
@pytest.mark.parametrize("media", ["text/plain", "text/html"])
def test_discovered_resource_needs_document_or_job_evidence(path, media):
    def handler(request):
        if request.url.path == "/job/42":
            return httpx.Response(200, text=f'<a href="{path}"></a>', headers={"content-type": "text/html"})
        return httpx.Response(200, text='const marker="javascript-not-job"; const config="this is not a job document";', headers={"content-type": media})

    service = WebCrawler(SafeFetcher(resolver=public_resolver, transport=httpx.MockTransport(handler)))
    with pytest.raises(NoContentError):
        asyncio.run(service.crawl(CrawlRequest(url="https://jobs.example/job/42")))


def test_discovered_html_document_remains_usable():
    def handler(request):
        body = '<a href="/detail/42"></a>' if request.url.path == "/job/42" else f"<main><h1>Engineer</h1><p>{DESCRIPTION}</p></main>"
        return httpx.Response(200, text=body, headers={"content-type": "text/html"})

    service = WebCrawler(SafeFetcher(resolver=public_resolver, transport=httpx.MockTransport(handler)))
    result = asyncio.run(service.crawl(CrawlRequest(url="https://jobs.example/job/42")))
    assert DESCRIPTION.strip() in result.text
    assert result.strategy == "static_discovery"
