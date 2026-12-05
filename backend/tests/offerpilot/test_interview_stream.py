"""ASGI regression: consume request before streaming; detach bounded commands."""

import asyncio
import json

import httpx
import pytest

from app.offerpilot.domain.interview.errors import DomainError, ErrorCode

from .test_interview_http import Actions, install


async def post(app, payload=None, content=None):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        return await asyncio.wait_for(client.post("/api/interview/stream", json=payload, content=content), 1)


def envelopes(response):
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/x-ndjson; charset=utf-8"
    assert response.content.endswith(b"\n")
    lines = [json.loads(line) for line in response.content.splitlines()]
    assert sum(line["type"] == "result" for line in lines) == 1
    assert lines[-1]["type"] == "result"
    for raw, value in zip(response.content.splitlines(), lines):
        assert raw == json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
    return lines


def test_interview_stream_reads_body_before_streaming(offerpilot_app):
    install(offerpilot_app, Actions())
    response = asyncio.run(post(offerpilot_app, {"action": "start", "materials": {"resume": {"text": "PRIVATE_RESUME"}}}))
    lines = envelopes(response)
    assert lines[-1]["status"] == 200
    assert "中文".encode() in response.content
    traces = [item["trace"] for item in lines if item["type"] == "trace"]
    assert [trace["status"] for trace in traces] == ["queued", "running", "completed"]
    assert all({"id", "stage", "label", "status", "at"} <= trace.keys() for trace in traces)


def test_stream_includes_safe_semantic_planner_progress(offerpilot_app):
    from app.offerpilot.interview.tracing import span

    class Planned(Actions):
        async def start(self, request):
            with span("planner"):
                return await super().start(request)

    install(offerpilot_app, Planned())
    lines = envelopes(asyncio.run(post(offerpilot_app, {"action": "start"})))
    traces = [item["trace"] for item in lines if item["type"] == "trace" and item["trace"]["stage"] == "planner"]
    assert [trace["status"] for trace in traces] == ["queued", "running", "completed"]
    assert all(trace["label"] == "Plan interview coverage" for trace in traces)


@pytest.mark.parametrize(
    "code,status", [(ErrorCode.VALIDATION, 400), (ErrorCode.NOT_FOUND, 404), (ErrorCode.CONFLICT, 409), (ErrorCode.INVALID_STATE, 409), (ErrorCode.GROUNDING, 422), (ErrorCode.UNAVAILABLE, 503), (ErrorCode.INTERNAL, 500)]
)
def test_stream_business_errors_match_json_once(offerpilot_app, code, status):
    class Failed(Actions):
        async def start(self, request):
            raise DomainError(code, "Stable public failure")

    install(offerpilot_app, Failed())

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=offerpilot_app), base_url="http://test") as client:
            ordinary = await client.post("/api/interview", json={"action": "start"})
        streamed = await post(offerpilot_app, {"action": "start"})
        final = envelopes(streamed)[-1]
        assert ordinary.status_code == status == final["status"]
        assert final["data"] == ordinary.json()

    asyncio.run(run())


@pytest.mark.parametrize("content,status", [(b"{", 400), (b"[]", 400), (b'{"action":"unknown"}', 400), (b"x" * 257, 413)])
def test_invalid_stream_request_has_one_result_before_business_execution(offerpilot_app, content, status):
    install(offerpilot_app, Actions(), offerpilot_max_interview_bytes=256)
    final = envelopes(asyncio.run(post(offerpilot_app, content=content)))[-1]
    assert final["status"] == status


def test_stream_exception_is_sanitized_and_traces_do_not_include_payload(offerpilot_app, caplog):
    class Failed(Actions):
        async def start(self, request):
            raise RuntimeError("PRIVATE_RESUME PRIVATE_ANSWER /private/knowledge.md provider_secret")

    install(offerpilot_app, Failed())
    lines = envelopes(asyncio.run(post(offerpilot_app, {"action": "start", "materials": {"resume": {"text": "PRIVATE_RESUME"}}})))
    assert lines[-1]["status"] == 500
    assert lines[-1]["data"] == {"error": {"code": "internal", "message": "Interview service failed", "retryable": True}}
    assert "PRIVATE" not in json.dumps(lines) + caplog.text
    assert "/private/" not in json.dumps(lines) + caplog.text


def test_stream_disconnect_preserves_atomic_result_and_replay(offerpilot_app, tmp_path):
    from .test_answer_idempotency import answer_request, fixture_at

    async def run():
        use_cases, assessor = await fixture_at(tmp_path / "disconnect.db")
        assessor.release = asyncio.Event()
        install(offerpilot_app, use_cases, offerpilot_interview_timeout=1)
        request = answer_request()
        body = json.dumps({"action": "answer", "interviewId": request.interview_id, "questionId": request.question_id, "clientAnswerId": request.client_answer_id, "answer": request.answer}).encode()
        receive_queue = asyncio.Queue()
        await receive_queue.put({"type": "http.request", "body": body, "more_body": False})
        messages = []

        async def send(message):
            messages.append(message)

        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": "POST",
            "path": "/api/interview/stream",
            "raw_path": b"/api/interview/stream",
            "query_string": b"",
            "scheme": "http",
            "headers": [(b"content-type", b"application/json")],
            "server": ("test", 80),
            "client": ("test", 1),
        }
        serving = asyncio.create_task(offerpilot_app(scope, receive_queue.get, send))
        try:
            await asyncio.wait_for(assessor.started.wait(), 1)
            await receive_queue.put({"type": "http.disconnect"})
            await asyncio.wait_for(serving, 1)
            assert (await use_cases.repository.load("interview-1")).answers == []
            written = len(messages)
            assessor.release.set()
            await asyncio.wait_for(asyncio.gather(*offerpilot_app.state.interview_tasks), 1)
            await asyncio.sleep(0)
            assert len(messages) == written
            rebuilt, other = await fixture_at(tmp_path / "disconnect.db", create=False)
            assert (await rebuilt.answer(request)).state == "completed"
            assert other.calls == 0 and assessor.calls == 1
            assert [event["type"] for event in (await rebuilt.events("interview-1"))["events"]] == ["answer.started", "answer.committed"]
            assert not offerpilot_app.state.interview_tasks
        finally:
            assessor.release.set()
            serving.cancel()
            await asyncio.gather(serving, *offerpilot_app.state.interview_tasks, return_exceptions=True)

    asyncio.run(run())


def test_timeout_cancels_command_records_failure_and_releases_tasks(offerpilot_app, tmp_path):
    from .test_answer_idempotency import fixture_at

    async def run():
        use_cases, assessor = await fixture_at(tmp_path / "timeout.db")
        assessor.release = asyncio.Event()
        install(offerpilot_app, use_cases, offerpilot_interview_timeout=0.03)
        response = await post(offerpilot_app, {"action": "answer", "interviewId": "interview-1", "questionId": "question-1", "clientAnswerId": "a", "answer": {"text": "PRIVATE_ANSWER"}})
        lines = envelopes(response)
        final = lines[-1]
        assert final["status"] == 500
        terminal = [line["trace"] for line in lines if line["type"] == "trace" and line["trace"]["stage"] == "request" and line["trace"]["status"] in {"failed", "completed"}]
        assert len(terminal) == 1
        assert terminal[0]["status"] == "failed" and terminal[0]["detail"] == "timeout"
        assert not (await use_cases.repository.load("interview-1")).answers
        assert [event["type"] for event in (await use_cases.events("interview-1"))["events"]] == ["answer.started", "answer.failed"]
        assert not offerpilot_app.state.interview_tasks
        assert not [task for task in asyncio.all_tasks() if task is not asyncio.current_task() and task.get_name() == "offerpilot-interview-command"]

    asyncio.run(run())


def test_true_command_cancellation_is_not_deadline_timeout(offerpilot_app):
    from starlette.requests import Request

    from app.offerpilot.api.routers.interview import InterviewPayload, _start_command

    async def run():
        started = asyncio.Event()

        class Waiting(Actions):
            async def start(self, request):
                started.set()
                await asyncio.Event().wait()

        install(offerpilot_app, Waiting(), offerpilot_interview_timeout=1)
        traces = []
        command = _start_command(Request({"type": "http", "app": offerpilot_app}), InterviewPayload(action="start"), offerpilot_app.state.offerpilot_services, traces.append)
        await asyncio.wait_for(started.wait(), 1)
        command.cancel()
        with pytest.raises(asyncio.CancelledError):
            await command
        terminal = [event for event in traces if event.stage == "request" and event.status in {"completed", "failed"}]
        assert len(terminal) == 1
        assert terminal[0].status == "failed" and terminal[0].failure == "canceled"
        await asyncio.sleep(0)
        assert not offerpilot_app.state.interview_tasks

    asyncio.run(run())


def test_route_consumes_all_chunks_before_constructing_stream(offerpilot_app):
    from starlette.requests import Request

    from app.offerpilot.api.routers.interview import handle_interview_stream

    install(offerpilot_app, Actions())

    async def run():
        received = []
        chunks = iter([b'{"action":', b'"start"}'])

        async def receive():
            value = next(chunks)
            received.append(value)
            return {"type": "http.request", "body": value, "more_body": len(received) < 2}

        request = Request({"type": "http", "app": offerpilot_app, "headers": []}, receive)
        response = await handle_interview_stream(request, offerpilot_app.state.offerpilot_services)
        assert received == [b'{"action":', b'"start"}']
        data = [json.loads(chunk) async for chunk in response.body_iterator]
        assert data[-1]["status"] == 200

    asyncio.run(run())


@pytest.mark.parametrize("action", ["start", "answer", "report"])
def test_stream_and_json_execute_same_action_with_same_public_result(offerpilot_app, action):
    from app.offerpilot.application.dto import AnswerResponse, ReportResponse

    class Complete(Actions):
        async def answer(self, request):
            return AnswerResponse("i", "completed", {"score": 80}, None, {"current": 0}, True)

        async def report(self, request):
            return ReportResponse("i", "completed", {"interviewId": "i", "state": "completed", "summary": "报告"})

    install(offerpilot_app, Complete())

    async def run():
        payload = {"action": action, "interviewId": "i", "questionId": "q", "clientAnswerId": "a", "answer": {"text": "PRIVATE_ANSWER"}}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=offerpilot_app), base_url="http://test") as client:
            response = await client.post("/api/interview", json=payload)
        final = envelopes(await post(offerpilot_app, payload))[-1]
        assert final["status"] == response.status_code == 200
        assert final["data"] == response.json()

    asyncio.run(run())


def test_oversized_response_is_safe_in_both_transports(offerpilot_app):
    from dataclasses import replace

    class Large(Actions):
        async def start(self, request):
            return replace(await super().start(request), profile={"topics": ["PRIVATE_CONTENT" * 1000]})

    install(offerpilot_app, Large(), offerpilot_max_interview_bytes=1024)

    async def run():
        final = envelopes(await post(offerpilot_app, {"action": "start"}))[-1]
        assert final == {"type": "result", "status": 500, "data": {"error": {"code": "internal", "message": "Interview service returned an invalid response", "retryable": True}}}

    asyncio.run(run())


def test_send_failure_closes_trace_iterator_but_keeps_command(offerpilot_app):
    from starlette.requests import ClientDisconnect, Request

    from app.offerpilot.api.routers.interview import handle_interview_stream

    async def run():
        released = asyncio.Event()
        closed = asyncio.Event()

        class Blocked(Actions):
            async def start(self, request):
                await released.wait()
                return await super().start(request)

        install(offerpilot_app, Blocked())

        async def receive():
            return {"type": "http.request", "body": b'{"action":"start"}', "more_body": False}

        request = Request({"type": "http", "app": offerpilot_app, "headers": []}, receive)
        response = await handle_interview_stream(request, offerpilot_app.state.offerpilot_services)
        iterator = response.body_iterator

        async def tracked():
            try:
                async for value in iterator:
                    yield value
            finally:
                await iterator.aclose()
                closed.set()

        response.body_iterator = tracked()

        async def broken_send(message):
            if message["type"] == "http.response.body":
                raise OSError("private transport error")

        try:
            with pytest.raises(ClientDisconnect):
                await response({"type": "http", "asgi": {"spec_version": "2.4"}}, receive, broken_send)
            assert closed.is_set()
            assert offerpilot_app.state.interview_tasks
        finally:
            released.set()
            await asyncio.gather(*offerpilot_app.state.interview_tasks)
            await response.body_iterator.aclose()

    asyncio.run(run())


def test_oversized_business_error_is_bounded(offerpilot_app):
    class Failed(Actions):
        async def start(self, request):
            raise DomainError(ErrorCode.VALIDATION, "PRIVATE_ERROR_CONTENT" * 1000)

    install(offerpilot_app, Failed(), offerpilot_max_interview_bytes=1024)
    final = envelopes(asyncio.run(post(offerpilot_app, {"action": "start"})))[-1]
    assert final["status"] == 500
    assert "PRIVATE_ERROR_CONTENT" not in json.dumps(final)


def test_bounded_trace_queue_drops_excess_without_blocking_result(offerpilot_app):
    from app.offerpilot.interview.tracing import span

    class Many(Actions):
        async def start(self, request):
            for _ in range(1000):
                with span("materials", count=1):
                    pass
            return await super().start(request)

    install(offerpilot_app, Many())
    lines = envelopes(asyncio.run(post(offerpilot_app, {"action": "start"})))
    assert len(lines) <= 65 and lines[-1]["status"] == 200


def test_asgi23_shared_receive_channel_finishes_without_body_disconnect_race(offerpilot_app):
    from starlette.requests import Request

    from app.offerpilot.api.routers.interview import handle_interview_stream

    install(offerpilot_app, Actions())

    async def run():
        messages = asyncio.Queue()
        await messages.put({"type": "http.request", "body": b'{"action":"start"}', "more_body": False})
        scope = {"type": "http", "app": offerpilot_app, "headers": [], "asgi": {"version": "3.0", "spec_version": "2.3"}}
        response = await handle_interview_stream(Request(scope, messages.get), offerpilot_app.state.offerpilot_services)
        written = []

        async def send(message):
            if message["type"] == "http.response.body":
                written.append(message["body"])

        await asyncio.wait_for(response(scope, messages.get, send), 1)
        lines = [json.loads(line) for line in b"".join(written).splitlines()]
        assert lines[-1]["status"] == 200
        assert sum(line["type"] == "result" for line in lines) == 1

    asyncio.run(run())
