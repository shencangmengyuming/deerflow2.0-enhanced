"""Crawler policy and real fetch/extraction behavior with only network I/O replaced."""

import asyncio
import gzip
import json

import httpx
import pytest

from app.offerpilot.crawler import CrawlRequest, SafeFetcher
from app.offerpilot.crawler.security import BlockedURLError, InvalidURLError, NoContentError, PageTooLargeError, UpstreamError, validate_public_url

TEXT = "Build reliable distributed services and own production observability. Experience with Go, SQL and Kubernetes is required."
HTML = f"<html><head><title>Backend Engineer</title></head><body><main>{TEXT}</main></body></html>"


async def public_resolver(host):
    return ["1.1.1.1", "2606:4700:4700::1111"]


def validate(url, resolver=public_resolver):
    return asyncio.run(validate_public_url(url, resolver=resolver))


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.0.0.1",
        "172.16.0.1",
        "192.168.0.1",
        "169.254.169.254",
        "0.0.0.0",
        "100.64.0.1",
        "192.0.0.9",
        "192.0.2.1",
        "192.88.99.1",
        "198.18.0.1",
        "198.51.100.1",
        "203.0.113.1",
        "224.0.0.1",
        "240.0.0.1",
        "255.255.255.255",
        "::",
        "::1",
        "fc00::1",
        "fe80::1",
        "ff02::1",
        "::ffff:127.0.0.1",
        "64:ff9b::808:808",
        "64:ff9b:1::1",
        "100::1",
        "2001::1",
        "2001:db8::1",
        "2002::1",
        "fec0::1",
        "4000::1",
    ],
)
def test_private_and_reserved_literals_are_rejected(address):
    host = f"[{address}]" if ":" in address else address
    with pytest.raises(BlockedURLError):
        validate(f"http://{host}/")


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://jobs.example/a",
        "https://user:pass@jobs.example",
        "http://@jobs.example",
        "https://jobs.example:0",
        "https://jobs.example:65536",
        "https://jobs.example:bad",
        "https://[fe80::1%25eth0]/",
        "https://jobs.example\\@127.0.0.1/",
        "https://jobs.example/\nsecret",
        "http://",
        "",
    ],
)
def test_invalid_schemes_credentials_ports_and_ambiguous_urls_fail(url):
    with pytest.raises(InvalidURLError):
        validate(url)


def test_normalization_defaults_https_and_strips_fragment():
    result = validate("  JOBS.example:8443/path?q=1#secret  ")
    assert result.url == "https://jobs.example:8443/path?q=1"
    assert result.host == "jobs.example"
    assert result.addresses == ("1.1.1.1", "2606:4700:4700::1111")


@pytest.mark.parametrize("addresses", [["1.1.1.1", "127.0.0.1"], ["2606:4700::1111", "::ffff:10.0.0.1"], ["192.0.0.9"]])
def test_any_blocked_dns_answer_rejects_entire_target(addresses):
    async def resolver(host):
        return addresses

    with pytest.raises(BlockedURLError):
        validate("https://jobs.example", resolver)


def test_dns_failure_is_upstream_error():
    async def resolver(host):
        return []

    with pytest.raises(UpstreamError):
        validate("https://jobs.example", resolver)


def fetch(handler, url="https://jobs.example/42", **options):
    async def run():
        return await SafeFetcher(resolver=public_resolver, transport=httpx.MockTransport(handler), **options).fetch(CrawlRequest(url=url))

    return asyncio.run(run())


def test_fetch_pins_ip_preserves_host_sni_and_strips_invisible_text():
    def handler(request):
        assert request.url.host == "1.1.1.1"
        assert request.headers["host"] == "jobs.example:8443"
        assert request.extensions["sni_hostname"] == "jobs.example"
        assert request.headers["accept-encoding"] == "identity"
        return httpx.Response(
            200,
            text=HTML.replace("<main>", "<script>SECRET_SCRIPT</script><style>SECRET_STYLE</style><noscript>SECRET_NOSCRIPT</noscript><template>SECRET_TEMPLATE</template><nav>SECRET_NAV</nav><main>"),
            headers={"Content-Type": "text/html"},
        )

    result = fetch(handler, "https://jobs.example:8443/42#fragment")
    assert result.title == "Backend Engineer"
    assert result.text == "Backend Engineer " + TEXT
    assert result.source == "https://jobs.example:8443/42"
    assert result.provider == "generic-html"


@pytest.mark.parametrize("ignored_tag", ["script", "style", "noscript", "template", "svg", "nav", "header", "footer"])
@pytest.mark.parametrize("visible_title", ["", "Backend Engineer"])
def test_hidden_title_is_removed_before_selecting_visible_title(ignored_tag, visible_title):
    markup = f"<{ignored_tag}><title>HIDDEN_TITLE</title></{ignored_tag}>"
    if visible_title:
        markup += f"<title>{visible_title}</title>"
    markup += f"<p>{TEXT}</p>"
    result = fetch(lambda request: httpx.Response(200, text=markup, headers={"content-type": "text/html"}))
    assert result.title == visible_title
    assert result.text == ("Backend Engineer " if visible_title else "") + TEXT
    assert "HIDDEN_TITLE" not in result.to_wire().values()


def test_redirects_revalidate_dns_before_sending_to_new_host():
    sent = []

    async def resolver(host):
        return ["1.1.1.1"] if host == "jobs.example" else ["10.0.0.1"]

    async def run():
        def handler(request):
            sent.append(request.headers["host"])
            return httpx.Response(302, headers={"location": "https://private.example/secret"})

        return await SafeFetcher(resolver=resolver, transport=httpx.MockTransport(handler)).fetch(CrawlRequest(url="https://jobs.example"))

    with pytest.raises(BlockedURLError):
        asyncio.run(run())
    assert sent == ["jobs.example"]


def test_same_host_redirect_cannot_rebind_dns():
    resolutions = 0

    async def resolver(host):
        nonlocal resolutions
        resolutions += 1
        return ["1.1.1.1"] if resolutions == 1 else ["127.0.0.1"]

    async def run():
        return await SafeFetcher(resolver=resolver, transport=httpx.MockTransport(lambda request: httpx.Response(302, headers={"location": "/next"}))).fetch(CrawlRequest(url="https://jobs.example"))

    with pytest.raises(BlockedURLError):
        asyncio.run(run())


def test_three_redirects_are_allowed_and_final_source_is_public_url():
    count = 0

    def handler(request):
        nonlocal count
        count += 1
        if count <= 3:
            return httpx.Response(302, headers={"location": f"/hop{count}#fragment"})
        return httpx.Response(200, text=HTML)

    assert fetch(handler).source == "https://jobs.example/hop3"
    assert count == 4


def test_fourth_redirect_is_rejected():
    with pytest.raises(UpstreamError):
        fetch(lambda request: httpx.Response(302, headers={"location": "/loop"}))


class Chunks(httpx.AsyncByteStream):
    def __init__(self, chunks):
        self.chunks = chunks
        self.closed = False

    async def __aiter__(self):
        for chunk in self.chunks:
            yield chunk

    async def aclose(self):
        self.closed = True


@pytest.mark.parametrize("length", [None, "8", "1000"])
def test_content_length_and_actual_stream_are_bounded_and_closed(length):
    stream = Chunks([b"a" * 40, b"b" * 40])
    headers = {"content-length": length} if length else {}
    with pytest.raises(PageTooLargeError):
        fetch(lambda request: httpx.Response(200, stream=stream, headers=headers), max_response_bytes=64)
    assert stream.closed


def test_encoded_responses_do_not_allow_decompression_bombs():
    stream = Chunks([gzip.compress(b"x" * 1000000)])
    with pytest.raises(UpstreamError):
        fetch(lambda request: httpx.Response(200, stream=stream, headers={"content-encoding": "gzip"}))
    assert stream.closed


@pytest.mark.parametrize("body,content_type", [("<title>Careers</title><div id='app'></div>", "text/html"), ("too short", "text/plain"), ("", "text/html"), ("%PDF " + "x" * 100, "application/pdf")])
def test_empty_shell_short_text_and_unsupported_content_fail(body, content_type):
    with pytest.raises(NoContentError):
        fetch(lambda request: httpx.Response(200, text=body, headers={"content-type": content_type}))


def test_plain_text_normalizes_whitespace():
    result = fetch(lambda request: httpx.Response(200, text="  " + TEXT.replace(" ", "\n  ") + " ", headers={"content-type": "text/plain"}))
    assert result.text == TEXT
    assert result.title == ""


def test_embedded_job_data_is_extracted_without_executing_scripts():
    job = {
        "@type": "JobPosting",
        "title": "Platform Engineer",
        "description": "<p>" + TEXT + "</p>",
        "qualifications": "Kubernetes experience",
        "hiringOrganization": {"name": "Example Cloud"},
        "jobLocation": {"address": {"addressLocality": "Shanghai", "addressCountry": "CN"}},
        "identifier": {"value": "JOB-42"},
    }
    markup = '<script type="application/ld+json">' + json.dumps({"@graph": [job]}) + '</script><div id="app"></div>'
    result = fetch(lambda request: httpx.Response(200, text=markup, headers={"content-type": "text/html"}))
    assert result.provider == "embedded-json"
    assert result.title == "Platform Engineer"
    for expected in (TEXT, "Kubernetes experience", "Example Cloud", "Shanghai CN", "JOB-42"):
        assert expected in result.text


def test_invalid_and_deep_embedded_json_fall_back_to_visible_text():
    markup = '<script type="application/json">' + "[" * 2000 + "0" + "]" * 2000 + "</script>" + HTML
    assert fetch(lambda request: httpx.Response(200, text=markup)).provider == "generic-html"


def test_json_resource_yields_evidenced_job_content():
    payload = {"data": {"title": "Platform Engineer", "description": TEXT, "requirements": "Go and Kubernetes experience required."}}
    result = fetch(lambda request: httpx.Response(200, json=payload))
    assert result.provider == "embedded-json"
    assert result.title == "Platform Engineer"
    assert TEXT in result.text


def test_network_timeout_and_total_deadline_are_bounded():
    def handler(request):
        raise httpx.ReadTimeout("PRIVATE_URL_AND_PROVIDER")

    with pytest.raises(TimeoutError):
        fetch(handler)

    async def resolver(host):
        await asyncio.Event().wait()

    async def run():
        return await SafeFetcher(resolver=resolver, request_timeout=0.01).fetch(CrawlRequest(url="https://jobs.example"))

    with pytest.raises(TimeoutError):
        asyncio.run(run())


def test_http_failure_is_sanitized():
    with pytest.raises(UpstreamError, match="^Web page fetch failed$"):
        fetch(lambda request: httpx.Response(503, text="PRIVATE_UPSTREAM"))


def test_real_transport_connects_only_validated_ip_and_verifies_origin_tls(monkeypatch, caplog):
    import logging
    import ssl

    from httpcore._backends.anyio import AnyIOBackend

    connections = []
    writes = []
    tls = []
    closed = []

    class SocketStream:
        def __init__(self):
            self.sent = False

        async def read(self, max_bytes, timeout=None):
            if self.sent:
                return b""
            self.sent = True
            content = TEXT.encode()
            return b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nContent-Length: " + str(len(content)).encode() + b"\r\n\r\n" + content

        async def write(self, buffer, timeout=None):
            writes.append(buffer)

        async def start_tls(self, ssl_context, server_hostname=None, timeout=None):
            tls.append((server_hostname, ssl_context.check_hostname, ssl_context.verify_mode, ssl_context.minimum_version))
            return self

        async def aclose(self):
            closed.append(True)

        def get_extra_info(self, name):
            return None

    async def connect(self, host, port, **kwargs):
        connections.append((host, port))
        return SocketStream()

    monkeypatch.setattr(AnyIOBackend, "connect_tcp", connect)
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9999")
    monkeypatch.setenv("ALL_PROXY", "http://127.0.0.1:9999")
    caplog.set_level(logging.INFO, logger="httpx")

    async def run():
        return await SafeFetcher(resolver=public_resolver).fetch(CrawlRequest(url="https://jobs.example:8443/PRIVATE_PATH?token=PRIVATE_TOKEN"))

    result = asyncio.run(run())
    assert result.text == TEXT
    assert connections == [("1.1.1.1", 8443)]
    assert tls == [("jobs.example", True, ssl.CERT_REQUIRED, ssl.TLSVersion.TLSv1_2)]
    assert b"Host: jobs.example:8443" in b"".join(writes)
    assert closed
    assert "PRIVATE_" not in caplog.text


def test_unsafe_transport_debug_logging_fails_before_private_upstream_headers(monkeypatch, caplog):
    import logging

    from httpcore._backends.anyio import AnyIOBackend

    async def connect(self, *args, **kwargs):
        pytest.fail("unsafe transport debugging must be rejected before network I/O")

    monkeypatch.setattr(AnyIOBackend, "connect_tcp", connect)
    caplog.set_level(logging.DEBUG, logger="httpcore.http11")

    async def run():
        return await SafeFetcher(resolver=public_resolver).fetch(CrawlRequest(url="https://jobs.example/PRIVATE_TOKEN"))

    with pytest.raises(UpstreamError):
        asyncio.run(run())
    assert "PRIVATE_" not in caplog.text


def test_default_two_mebibyte_limit_is_enforced():
    stream = Chunks([b"x" * (2 << 20), b"y"])
    with pytest.raises(PageTooLargeError):
        fetch(lambda request: httpx.Response(200, stream=stream))
    assert stream.closed
