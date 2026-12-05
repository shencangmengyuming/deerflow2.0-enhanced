"""Go chat HTTP/SSE contract with the real gateway and fake provider I/O."""

import asyncio
import json
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage, AIMessageChunk

from app.offerpilot.api.dependencies import OfferPilotServices
from app.offerpilot.model_gateway import OfferPilotModelGateway


class RecordingModel:
    def __init__(self):
        self.calls = []
        self.chunks = [AIMessageChunk(content="请介绍一个你做过的 RAG 项目。")]
        self.error = None

    async def astream(self, messages):
        self.calls.append(messages)
        for chunk in self.chunks:
            yield chunk
        if self.error:
            raise self.error

    async def ainvoke(self, messages):
        self.calls.append(messages)
        return AIMessage(content="capacity restored")


@pytest.fixture
def chat_setup(offerpilot_client, offerpilot_dependencies, monkeypatch):
    # Keep gateway normalization/cache/privacy/semaphore real; replace provider I/O.
    monkeypatch.setattr("app.offerpilot.model_gateway.gateway.get_tracing_config", lambda: SimpleNamespace(enabled=False))
    model = RecordingModel()
    gateway = OfferPilotModelGateway(
        factory=lambda alias: model,
        model_config_resolver=lambda alias: SimpleNamespace(supports_vision=False) if alias == "primary" else None,
        default_model="primary",
        max_concurrent=1,
    )
    memory = offerpilot_dependencies["chat_memory"]
    store = offerpilot_dependencies["session_store"]
    from app.offerpilot.chat import ChatService

    service = ChatService(gateway, store, memory)
    services = OfferPilotServices(settings=offerpilot_dependencies["settings"], session_store=store, chat_memory=memory, model_gateway=gateway, chat_service=service)
    offerpilot_client.app.state.offerpilot_services = services
    return SimpleNamespace(client=offerpilot_client, model=model, gateway=gateway, memory=memory, store=store, services=services)


def collect(setup, message="开始面试", session="browser-session", **kwargs):
    response = setup.client.post("/api/chat", json={"sessionId": session, "message": message, **kwargs})
    assert response.status_code == 200, response.text
    frames = response.text.split("\n\n")
    assert frames.pop() == ""
    events = []
    for frame in frames:
        assert frame.startswith("data: ")
        data = frame[6:]
        events.append(data if data == "[DONE]" else json.loads(data))
    return response, events


def test_chat_keeps_history_for_client_session(chat_setup):
    setup = chat_setup
    _, first = collect(setup)
    _, second = collect(setup, "这是我的 RAG 项目回答")
    assert first[0] == {"type": "session", "sessionId": "browser-session"}
    assert len(setup.model.calls) == 2
    assert [(item.type, item.content) for item in setup.model.calls[1]][1:] == [
        ("human", "开始面试"),
        ("ai", "请介绍一个你做过的 RAG 项目。"),
        ("human", "这是我的 RAG 项目回答"),
    ]
    assert setup.model.calls[1][0].type == "system"
    assert setup.model.calls[1][0].content == (
        "你是 OfferPilot，一名严谨的 AI Agent / LLM 工程面试教练。基于用户实际提供的问题和材料作答；区分事实、候选人陈述与推断，不编造简历经历。诊断回答时关注原理、个人职责、量化口径、方案取舍和边界条件，并给出可执行改进。"
    )
    assert second[-1] == "[DONE]"


def test_default_chat_never_returns_mock_text(chat_setup):
    response, events = collect(chat_setup)
    rendered = "".join(event.get("content", "") for event in events if isinstance(event, dict))
    assert "这是一个模拟回复" not in rendered
    assert {"type": "text_delta", "content": "请介绍一个你做过的 RAG 项目。"} in events


def test_sse_utf8_compact_frames_thinking_usage_and_headers(chat_setup):
    chat_setup.model.chunks = [
        AIMessageChunk(content="", additional_kwargs={"reasoning_content": "分析"}),
        AIMessageChunk(content="答\n案", usage_metadata={"input_tokens": 4, "output_tokens": 2, "total_tokens": 6}),
        AIMessageChunk(content="。", usage_metadata={"input_tokens": 1, "output_tokens": 1, "total_tokens": 2}),
    ]
    response, events = collect(chat_setup)
    assert events == [
        {"type": "session", "sessionId": "browser-session"},
        {"type": "thinking_delta", "content": "分析"},
        {"type": "text_delta", "content": "答\n案"},
        {"type": "text_delta", "content": "。"},
        {"type": "done", "usage": {"inputTokens": 5, "outputTokens": 3}},
        "[DONE]",
    ]
    assert b'data: {"type":"thinking_delta","content":"' + "分析".encode() + b'"}\n\n' in response.content
    assert response.headers["content-type"] == "text/event-stream; charset=utf-8"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["connection"] == "keep-alive"
    assert [(m.role, m.content) for m in chat_setup.memory.get_messages("browser-session")] == [("user", "开始面试"), ("assistant", "答\n案。")]


def test_history_is_bounded_and_isolated(chat_setup):
    for index in range(45):
        chat_setup.memory.add("browser-session", "user", str(index))
    chat_setup.memory.add("other-session", "user", "other private history")
    collect(chat_setup, "  当前问题  ")
    messages = chat_setup.model.calls[0]
    assert len(messages) == 41
    assert messages[1].content == "6"
    assert messages[-1].content == "当前问题"
    assert all(m.content != "other private history" for m in messages)


@pytest.mark.parametrize("payload", [{}, {"message": "  "}, {"message": "\n\t"}])
def test_empty_message_matches_go_validation(chat_setup, payload):
    response = chat_setup.client.post("/api/chat", json=payload)
    assert response.status_code == 400
    assert response.json() == {"error": {"code": "validation", "message": "message is required", "retryable": False, "field": "message"}}
    assert chat_setup.model.calls == []


@pytest.mark.parametrize("payload", [{"message": 7}, {"message": "ok", "sessionId": []}, {"message": "ok", "model": 8}, {"message": "ok", "secret": "private"}])
def test_chat_rejects_wrong_types_and_unknown_fields(chat_setup, payload):
    response = chat_setup.client.post("/api/chat", json=payload)
    assert response.status_code == 400
    assert response.json() == {"error": {"code": "invalid_json", "message": "Invalid JSON", "retryable": False}}


def test_message_unicode_character_limit_and_body_limit(chat_setup):
    setup = chat_setup
    settings = setup.services.settings
    settings.offerpilot_max_message_chars = 2
    response = setup.client.post("/api/chat", json={"message": "一二三"})
    assert response.status_code == 413
    assert response.json() == {"error": {"code": "message_too_large", "message": "message exceeds 2 characters", "retryable": False, "field": "message"}}
    _, events = collect(setup, "一二")
    assert events[-1] == "[DONE]"
    settings.offerpilot_max_json_bytes = 8
    response = setup.client.post("/api/chat", content=b'{"message":"private"}')
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "body_too_large"


def test_unknown_alias_is_sanitized_stream_error_and_does_not_fallback(chat_setup):
    _, events = collect(chat_setup, model="private-unknown-alias")
    assert events == [{"type": "session", "sessionId": "browser-session"}, {"type": "error", "message": "Model alias is not configured"}, "[DONE]"]
    assert chat_setup.model.calls == []
    assert [m.role for m in chat_setup.memory.get_messages("browser-session")] == ["user"]


def test_blank_model_uses_configured_default_and_blank_session_generates_id(chat_setup):
    _, events = collect(chat_setup, session="", model="  ")
    assert events[0]["sessionId"]
    assert len(chat_setup.model.calls) == 1


@pytest.mark.parametrize("chunks", [[], [AIMessageChunk(content=" ")], [AIMessageChunk(content="", additional_kwargs={"reasoning_content": "分析"})]])
def test_empty_completion_is_an_error_and_does_not_persist_assistant(chat_setup, chunks):
    chat_setup.model.chunks = chunks
    _, events = collect(chat_setup)
    assert events[-2] == {"type": "error", "message": "Model output is invalid"}
    assert events[-1] == "[DONE]"
    assert [m.role for m in chat_setup.memory.get_messages("browser-session")] == ["user"]


def test_provider_failure_is_sanitized_and_partial_text_is_not_persisted(chat_setup, caplog, capsys):
    chat_setup.model.error = RuntimeError("private provider credential")
    _, events = collect(chat_setup, "private prompt")
    assert events[-2:] == [{"type": "error", "message": "Model is unavailable"}, "[DONE]"]
    assert [m.role for m in chat_setup.memory.get_messages("browser-session")] == ["user"]
    captured = capsys.readouterr()
    assert "private provider credential" not in caplog.text + captured.out + captured.err
    assert "private prompt" not in caplog.text + captured.out + captured.err


def test_absent_authoritative_chat_service_returns_503(chat_setup):
    setup = chat_setup
    setup.client.app.state.chat_service = setup.services.chat_service
    setup.client.app.state.offerpilot_services = replace(setup.services, chat_service=None)
    response = setup.client.post("/api/chat", json={"message": "hello"})
    assert response.status_code == 503
    assert response.json() == {"error": {"code": "chat_unavailable", "message": "Text model is not configured", "retryable": True}}


@pytest.mark.parametrize("path", ["/api/chat", "/api/session"])
def test_session_creation_failure_happens_before_sse(chat_setup, monkeypatch, path):
    def fail(*args):
        raise RuntimeError("private session entropy")

    monkeypatch.setattr(chat_setup.store, "create", fail)
    response = chat_setup.client.post(path, json={"message": "hello"})
    assert response.status_code == 500
    assert response.json() == {"error": {"code": "session_create_failed", "message": "Could not create session", "retryable": True}}


@pytest.mark.parametrize("normal_cleanup", [False, True])
def test_http_disconnect_cancels_blocked_provider_and_recovers_gateway_capacity(chat_setup, normal_cleanup):
    async def run():
        setup = chat_setup
        started, closed, disconnected = asyncio.Event(), asyncio.Event(), asyncio.Event()
        bodies = []
        producers = []

        async def blocked_stream(messages):
            producers.append(asyncio.current_task())
            try:
                yield AIMessageChunk(content="partial")
                if not normal_cleanup:
                    started.set()
                    await asyncio.Event().wait()
            finally:
                if normal_cleanup:
                    started.set()
                await asyncio.sleep(0.05)
                closed.set()

        setup.model.astream = blocked_stream
        payload = b'{"message":"cancel me","sessionId":"blocked"}'
        first = True

        async def receive():
            nonlocal first
            if first:
                first = False
                return {"type": "http.request", "body": payload, "more_body": False}
            await disconnected.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            if message["type"] == "http.response.body":
                bodies.append(message.get("body", b""))

        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/api/chat",
            "raw_path": b"/api/chat",
            "query_string": b"",
            "root_path": "",
            "headers": [(b"content-type", b"application/json")],
            "server": ("test", 80),
            "client": ("test", 123),
        }
        serving = asyncio.create_task(setup.client.app(scope, receive, send))
        try:
            await asyncio.wait_for(started.wait(), 1)
            waiting = asyncio.create_task(setup.gateway.generate_text([]))
            await asyncio.sleep(0)
            assert not waiting.done()
            disconnected.set()
            disconnect_at = time.monotonic()
            await asyncio.wait_for(serving, 1)
            assert time.monotonic() - disconnect_at < 0.9
            assert closed.is_set()
            assert len(producers) == 1
            assert producers[0].done()
            assert producers[0].cancelling() == (0 if normal_cleanup else 1)
            assert (await asyncio.wait_for(waiting, 1)).text == "capacity restored"
            assert [m.role for m in setup.memory.get_messages("blocked")] == ["user"]
            assert b"[DONE]" not in b"".join(bodies)
        finally:
            serving.cancel()
            await asyncio.gather(serving, return_exceptions=True)

    asyncio.run(run())


def test_trimmed_session_collision_preserves_existing_session_and_history(chat_setup):
    setup = chat_setup
    original = setup.store.create("existing")
    setup.memory.add("existing", "user", "old user")
    setup.memory.add("existing", "assistant", "old assistant")
    before = setup.memory.get_messages("existing")
    response = setup.client.post("/api/chat", json={"message": "new user", "sessionId": " existing "})
    assert response.status_code == 500
    assert response.json() == {"error": {"code": "session_create_failed", "message": "Could not create session", "retryable": True}}
    assert setup.store.get("existing") is original
    assert setup.memory.get_messages("existing") == before
    assert setup.model.calls == []


@pytest.mark.parametrize("identifier", ["existing", " existing ", "\texisting\n"])
def test_session_store_rejects_normalized_duplicate_without_replacement(chat_setup, identifier):
    store = chat_setup.store
    original = store.create("existing")
    with pytest.raises(ValueError, match="Session ID already exists"):
        store.create(identifier)
    assert store.get("existing") is original


def test_session_store_normalizes_created_ids_and_generates_blank_ids(chat_setup):
    store = chat_setup.store
    normalized = store.create("  new-session \n")
    assert normalized.id == "new-session"
    assert store.get("new-session") is normalized
    for identifier in (None, "", " \n"):
        created = store.create(identifier)
        assert created.id.strip()
        assert store.get(created.id) is created


def test_explicit_service_close_releases_provider_and_never_persists_partial(chat_setup):
    async def run():
        from app.offerpilot.chat import ChatRequest

        setup = chat_setup
        stream = setup.services.chat_service.stream(ChatRequest(message="close", sessionId="close"))
        await anext(stream)  # session
        await anext(stream)  # text; gateway capacity remains held
        waiting = asyncio.create_task(setup.gateway.generate_text([]))
        await asyncio.sleep(0)
        assert not waiting.done()
        await stream.aclose()
        assert (await asyncio.wait_for(waiting, 1)).text == "capacity restored"
        assert [m.role for m in setup.memory.get_messages("close")] == ["user"]

    asyncio.run(run())


def test_cancelled_service_consumer_propagates_cancellation_without_assistant_memory(chat_setup):
    async def run():
        from app.offerpilot.chat import ChatRequest

        started, closed = asyncio.Event(), asyncio.Event()

        async def blocked(messages):
            try:
                yield AIMessageChunk(content="partial")
                started.set()
                await asyncio.Event().wait()
            finally:
                closed.set()

        chat_setup.model.astream = blocked

        async def consume():
            async for _ in chat_setup.services.chat_service.stream(ChatRequest(message="cancel", sessionId="cancel")):
                pass

        consuming = asyncio.create_task(consume())
        await asyncio.wait_for(started.wait(), 1)
        consuming.cancel()
        with pytest.raises(asyncio.CancelledError):
            await consuming
        assert closed.is_set()
        assert [m.role for m in chat_setup.memory.get_messages("cancel")] == ["user"]
        assert (await asyncio.wait_for(chat_setup.gateway.generate_text([]), 1)).text == "capacity restored"

    asyncio.run(run())


def test_transport_send_failure_closes_suspended_stream_before_return(chat_setup):
    async def run():
        from starlette.requests import ClientDisconnect, Request

        from app.offerpilot.api.routers.session import handle_chat

        setup = chat_setup
        closed = asyncio.Event()

        async def stream(messages):
            try:
                yield AIMessageChunk(content="partial")
                await asyncio.Event().wait()
            finally:
                await asyncio.sleep(0.01)
                closed.set()

        setup.model.astream = stream
        payload = b'{"message":"disconnect","sessionId":"send-fail"}'

        async def receive():
            return {"type": "http.request", "body": payload, "more_body": False}

        async def send(message):
            if message["type"] == "http.response.body" and b"text_delta" in message.get("body", b""):
                raise OSError("private transport details")

        scope = {"type": "http", "asgi": {"spec_version": "2.4"}, "headers": []}
        response = await handle_chat(Request(scope, receive), setup.services)
        with pytest.raises(ClientDisconnect):
            await response(scope, receive, send)
        # An error during send occurs while the generator is suspended at yield.
        # Cleanup must be synchronous with response exit, not left to GC.
        assert closed.is_set()
        assert [m.role for m in setup.memory.get_messages("send-fail")] == ["user"]
        assert (await asyncio.wait_for(setup.gateway.generate_text([]), 1)).text == "capacity restored"

    asyncio.run(run())


def test_response_producer_error_propagates_and_async_cleanup_finishes():
    async def run():
        from app.offerpilot.api.routers.session import _ChatStreamingResponse

        closed = asyncio.Event()
        producers = []

        async def body():
            producers.append(asyncio.current_task())
            try:
                yield "data: partial\n\n"
                raise RuntimeError("controlled producer failure")
            finally:
                await asyncio.sleep(0.01)
                closed.set()

        async def send(message):
            pass

        async def receive():
            raise AssertionError("ASGI 2.4 must not poll receive")

        response = _ChatStreamingResponse(body(), media_type="text/event-stream")
        with pytest.raises(RuntimeError, match="controlled producer failure"):
            await response({"type": "http", "asgi": {"spec_version": "2.4"}}, receive, send)
        assert closed.is_set()
        assert len(producers) == 1
        assert producers[0].done()

    asyncio.run(run())
