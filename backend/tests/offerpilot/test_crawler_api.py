"""Both HTTP aliases exercise real deterministic crawling and Go wire fields."""

import asyncio
from dataclasses import replace

import httpx
import pytest

from app.offerpilot.api.dependencies import OfferPilotServices
from app.offerpilot.crawler import CrawlRequest, SafeFetcher, WebCrawler
from app.offerpilot.crawler.security import BlockedURLError, InvalidURLError, NoContentError, PageTooLargeError, UpstreamError

TEXT = "Build reliable distributed services and own production observability. Experience with Go and Kubernetes is required."


@pytest.fixture
def crawler(offerpilot_app):
    async def resolver(host):
        return ["1.1.1.1"]

    transport = httpx.MockTransport(lambda request: httpx.Response(200, text=f"<title>Backend Engineer</title><p>{TEXT}</p>", headers={"content-type": "text/html"}))
    service = WebCrawler(SafeFetcher(resolver=resolver, transport=transport))
    offerpilot_app.state.offerpilot_services = OfferPilotServices(settings=offerpilot_app.state.settings, crawler=service)
    return service


@pytest.mark.parametrize("path", ["/api/crawl", "/api/v1/crawl"])
def test_crawl_returns_go_wire_result(path, crawler, offerpilot_client):
    response = offerpilot_client.post(path, json={"url": "  https://jobs.example/42#fragment  "})
    assert response.status_code == 200
    result = response.json()
    trace = result.pop("traceId")
    assert len(trace) > 10
    assert result == {
        "text": "Backend Engineer " + TEXT,
        "title": "Backend Engineer",
        "source": "https://jobs.example/42",
        "provider": "generic-html",
        "strategy": "fast_path",
        "agent": "web_crawler",
        "tool": "fetch_web_content",
        "traceIds": [trace],
    }


def test_crawler_unavailable_is_explicit(offerpilot_client):
    response = offerpilot_client.post("/api/crawl", json={"url": "https://jobs.example"})
    assert response.status_code == 503
    assert response.json() == {"error": {"code": "crawler_unavailable", "message": "Web crawler Agent is not configured", "retryable": True}}


@pytest.mark.parametrize("body", [{"url": 123}, {"url": None}, {"url": "https://jobs.example", "secret": "PRIVATE"}, [], "text"])
def test_crawler_strict_request_schema(body, crawler, offerpilot_client):
    response = offerpilot_client.post("/api/v1/crawl", json=body)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_json"


@pytest.mark.parametrize("body", [{}, {"url": "  "}])
def test_crawler_requires_url(body, crawler, offerpilot_client):
    response = offerpilot_client.post("/api/crawl", json=body)
    assert response.status_code == 400
    assert response.json() == {"error": {"code": "validation_error", "message": "url is required", "retryable": False, "field": "url"}}


def test_url_rune_and_json_body_limits(crawler, offerpilot_client):
    response = offerpilot_client.post("/api/crawl", json={"url": "https://jobs.example/" + "字" * 4096})
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "url_too_large"
    services = offerpilot_client.app.state.offerpilot_services
    offerpilot_client.app.state.offerpilot_services = replace(services, settings=services.settings.model_copy(update={"offerpilot_max_json_bytes": 32}))
    response = offerpilot_client.post("/api/crawl", json={"url": "https://jobs.example/" + "x" * 32})
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "body_too_large"


@pytest.mark.parametrize(
    "error,status,code,retryable,field",
    [
        (InvalidURLError(), 400, "invalid_url", False, "url"),
        (BlockedURLError(), 400, "url_not_allowed", False, "url"),
        (PageTooLargeError(), 413, "page_too_large", False, None),
        (NoContentError(), 422, "page_content_missing", False, None),
        (TimeoutError(), 408, "crawl_timeout", True, None),
        (asyncio.CancelledError(), 408, "crawl_canceled", True, None),
        (UpstreamError(), 502, "crawl_failed", True, None),
        (RuntimeError("PRIVATE_CREDENTIAL_AND_CONTENT"), 502, "crawl_failed", True, None),
    ],
)
def test_crawler_error_contract(error, status, code, retryable, field, crawler, offerpilot_client, monkeypatch, caplog):
    async def fail(request):
        raise error

    monkeypatch.setattr(crawler, "crawl", fail)
    response = offerpilot_client.post("/api/crawl", json={"url": "https://jobs.example"})
    assert response.status_code == status
    result = response.json()["error"]
    assert result["code"] == code
    assert result["retryable"] is retryable
    assert result.get("field") == field
    assert "PRIVATE" not in response.text + caplog.text


def test_real_security_failure_passes_through_route(crawler, offerpilot_client):
    for url, code in (("http://127.0.0.1/", "url_not_allowed"), ("file:///etc/passwd", "invalid_url")):
        response = offerpilot_client.post("/api/v1/crawl", json={"url": url})
        assert response.status_code == 400
        assert response.json()["error"]["code"] == code


def test_fast_path_does_not_invoke_gateway():
    class Gateway:
        async def generate_structured(self, *args, **kwargs):
            pytest.fail("useful deterministic content must not invoke a model")

    async def run():
        async def resolver(host):
            return ["1.1.1.1"]

        fetcher = SafeFetcher(resolver=resolver, transport=httpx.MockTransport(lambda request: httpx.Response(200, text=TEXT, headers={"content-type": "text/plain"})))
        return await WebCrawler(fetcher, gateway=Gateway()).crawl(CrawlRequest(url="https://jobs.example"))

    assert asyncio.run(run()).text == TEXT


@pytest.mark.parametrize("mode", ["success", "private", "invented", "fail", "exhausted", "provider", "timeout"])
def test_bounded_fallback_uses_only_observed_safely_fetched_evidence(mode):
    calls = []
    decisions = []

    async def resolver(host):
        return ["127.0.0.1"] if host == "private.example" else ["1.1.1.1"]

    def handler(request):
        calls.append(str(request.url))
        if request.url.path.startswith("/detail") and mode == "success":
            return httpx.Response(200, json={"title": "Platform Engineer", "description": TEXT, "requirements": "Strong Kubernetes experience required."})
        host = "private.example" if mode == "private" else "jobs.example"
        number = len(calls)
        return httpx.Response(200, text=f'<div id="app"></div><a href="https://{host}/detail{number}"></a>', headers={"content-type": "text/html"})

    class Gateway:
        async def generate_structured(self, messages, schema):
            import json

            payload = json.loads(messages[-1].content)
            decisions.append(payload)
            if mode == "provider":
                raise RuntimeError("PRIVATE_MODEL_DETAIL")
            if mode == "timeout":
                raise TimeoutError()
            return schema(action="fail" if mode == "fail" else "read", url="https://invented.example/" if mode == "invented" else payload["candidates"][0])

    async def run():
        fetcher = SafeFetcher(resolver=resolver, transport=httpx.MockTransport(handler))
        return await WebCrawler(fetcher, gateway=Gateway()).crawl(CrawlRequest(url="https://jobs.example/start"))

    if mode == "success":
        result = asyncio.run(run())
        assert result.title == "Platform Engineer"
        assert TEXT in result.text
        assert result.provider == "agent-fallback"
        assert result.strategy == "agent_fallback"
        assert result.source == "https://jobs.example/start"
        assert result.tool == "fetch_web_resource"
        assert len(result.trace_ids) == 3
        assert result.trace_id == result.trace_ids[-1]
    else:
        error = {"private": BlockedURLError, "invented": NoContentError, "fail": NoContentError, "exhausted": NoContentError, "provider": UpstreamError, "timeout": TimeoutError}[mode]
        with pytest.raises(error):
            asyncio.run(run())
        if mode != "exhausted":
            assert len(calls) == 2
        else:
            assert len(decisions) == 4
            assert len(calls) == 6


def test_fallback_does_not_run_on_blocked_or_large_pages():
    class Gateway:
        async def generate_structured(self, *args):
            pytest.fail("security and size errors must never invoke fallback")

    async def run():
        async def resolver(host):
            return ["1.1.1.1"]

        fetcher = SafeFetcher(resolver=resolver, max_response_bytes=10, transport=httpx.MockTransport(lambda request: httpx.Response(200, text="x" * 100)))
        with pytest.raises(BlockedURLError):
            await WebCrawler(fetcher, gateway=Gateway()).crawl(CrawlRequest(url="https://127.0.0.1"))
        with pytest.raises(PageTooLargeError):
            await WebCrawler(fetcher, gateway=Gateway()).crawl(CrawlRequest(url="https://jobs.example"))

    asyncio.run(run())
