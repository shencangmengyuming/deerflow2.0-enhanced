"""Application-owned dependencies and truthful health, without provider calls."""

import asyncio
import importlib
import logging
import sqlite3
from dataclasses import FrozenInstanceError, replace
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessageChunk

from app.offerpilot.chat import ChatService
from app.offerpilot.config.settings import OfferPilotSettings
from app.offerpilot.infrastructure.knowledge import KnowledgeIndex
from app.offerpilot.model_gateway import OfferPilotModelGateway


@pytest.fixture
def lifecycle_setup(tmp_path, monkeypatch):
    app_module = importlib.import_module("app.offerpilot.api.app")
    gateway_module = importlib.import_module("app.offerpilot.model_gateway.gateway")
    middleware_module = importlib.import_module("app.offerpilot.api.middleware.middleware")
    settings = OfferPilotSettings(
        _env_file=None,
        offerpilot_db_path=str(tmp_path / "offerpilot.db"),
        offerpilot_default_model="private-alias",
        offerpilot_api_key="",
        offerpilot_require_auth=False,
        offerpilot_speech_provider="mimo",
        mimo_api_key="",
        xunfei_app_id="",
        xunfei_api_key="",
        xunfei_api_secret="",
    )
    corpus = tmp_path / "knowledge"
    corpus.mkdir()
    monkeypatch.setattr(app_module, "get_settings", lambda: settings)
    monkeypatch.setattr(middleware_module, "get_settings", lambda: settings)
    monkeypatch.setattr(app_module, "KNOWLEDGE_DIR", corpus, raising=False)
    monkeypatch.setattr(gateway_module, "get_tracing_config", lambda: SimpleNamespace(enabled=False))
    initialized = []
    constructed = []
    closed = []

    class LocalModel:
        async def ainvoke(self, *args, **kwargs):
            pytest.fail("startup or health invoked a paid model operation")

    class RecordingGateway(OfferPilotModelGateway):
        def __init__(self, **kwargs):
            super().__init__(factory=lambda alias: LocalModel(), model_config_resolver=lambda alias: SimpleNamespace(supports_vision=False), **kwargs)
            constructed.append(self)

        async def initialize(self):
            initialized.append(self)
            await super().initialize()

        async def aclose(self):
            closed.append(self)
            await super().aclose()

    monkeypatch.setattr(app_module, "OfferPilotModelGateway", RecordingGateway, raising=False)

    def forbid_legacy(*args, **kwargs):
        pytest.fail("lifespan constructed a legacy model client")

    if hasattr(app_module, "DeerFlowModelClient"):
        monkeypatch.setattr(app_module, "DeerFlowModelClient", forbid_legacy)
    return SimpleNamespace(module=app_module, settings=settings, corpus=corpus, initialized=initialized, constructed=constructed, closed=closed)


def test_readiness_uses_real_component_state(offerpilot_client):
    response = offerpilot_client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["ready"] is False


def test_health_does_not_claim_missing_agents(offerpilot_client):
    offerpilot_client.app.state.offerpilot_services = SimpleNamespace(model_gateway=object(), knowledge_index=KnowledgeIndex(), speech_service=None, crawler=None, matcher=None, resume_diagnostician=None, ready=False)
    body = offerpilot_client.get("/health").json()
    assert body["modelConfigured"] is True
    assert body["resumeDiagnosticianConfigured"] is False
    assert body["matcherConfigured"] is False
    assert body["ready"] is False


def test_health_uses_authoritative_container_over_legacy_state(offerpilot_client):
    offerpilot_client.app.state.model_client = object()
    offerpilot_client.app.state.speech_service = object()
    offerpilot_client.app.state.offerpilot_services = SimpleNamespace(model_gateway=None, knowledge_index=None, speech_service=None, crawler=None, matcher=None, resume_diagnostician=None, ready=False)
    response = offerpilot_client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["modelConfigured"] is False
    assert body["speechConfigured"] is False
    assert body["knowledgeEntries"] == 0


def test_liveness_needs_no_dependencies(offerpilot_client):
    response = offerpilot_client.get("/health/live")
    assert response.status_code == 200
    assert response.json()["live"] is True


def test_lifespan_initializes_one_gateway_and_real_local_services(lifecycle_setup):
    setup = lifecycle_setup
    with TestClient(setup.module.create_app()) as client:
        services = client.app.state.offerpilot_services
        assert len(setup.constructed) == 1
        assert setup.initialized == [services.model_gateway]
        assert services.database.db_path == setup.settings.offerpilot_db_path
        assert services.command_repository.db_path == services.database.db_path
        with sqlite3.connect(services.database.db_path) as connection:
            assert connection.execute("SELECT COUNT(*) FROM interview_store_migrations").fetchone()[0] == 3
        assert services.session_store is client.app.state.session_store
        assert services.chat_memory is client.app.state.chat_memory
        assert services.model_gateway is client.app.state.model_client
        assert isinstance(services.chat_service, ChatService)
        from app.offerpilot.interview import AnswerAssessor, ProfileBuilder, QuestionGenerator, ReportGenerator

        assert services.interview_service is not None
        assert services.interview_use_cases.service is services.interview_service
        for name, adapter in (("profile_builder", ProfileBuilder), ("question_generator", QuestionGenerator), ("answer_assessor", AnswerAssessor), ("report_generator", ReportGenerator)):
            assert isinstance(getattr(services, name), adapter)
            assert getattr(services, name)._gateway is services.model_gateway
        assert services.report_generator._repository is services.database
        from app.offerpilot.resume_diagnosis import ResumeDiagnostician

        assert isinstance(services.resume_diagnostician, ResumeDiagnostician)
        assert services.resume_diagnostician._gateway is services.model_gateway
        from app.offerpilot.infrastructure.knowledge import InterviewKnowledgeRetriever
        from app.offerpilot.job_match import ResumeMatcher

        assert isinstance(services.matcher, ResumeMatcher)
        assert services.matcher._gateway is services.model_gateway
        assert isinstance(services.knowledge_retriever, InterviewKnowledgeRetriever)
        assert services.knowledge_retriever._index is services.knowledge_index
        from app.offerpilot.crawler import WebCrawler

        assert isinstance(services.crawler, WebCrawler)
        assert services.crawler._gateway is services.model_gateway
        assert services.speech_service is None
        assert client.get("/health/ready").status_code == 503
        assert client.post("/api/session").status_code == 200
        assert client.get("/api/knowledge/entries").json() == {"entries": [], "total": 0}
        assert client.get("/health").json()["speechConfigured"] is False
        assert client.get("/health").json()["resumeDiagnosticianConfigured"] is True
        assert client.get("/health").json()["matcherConfigured"] is True
        assert client.get("/health").json()["crawlerConfigured"] is True
        assert setup.initialized == [services.model_gateway]
        with pytest.raises(FrozenInstanceError):
            services.matcher = object()


def test_lifespan_interview_uses_configured_alias_and_persisted_turns(lifecycle_setup, monkeypatch):
    import json

    from app.offerpilot.application.dto import AnswerRequest, ReportRequest, StartRequest
    from app.offerpilot.interview.tracing import ExecutionTrace

    setup = lifecycle_setup
    roles, events = [], []
    with TestClient(setup.module.create_app()) as client:
        services = client.app.state.offerpilot_services
        provider = next(iter(services.model_gateway._models.values()))

        def structured(self, schema):
            class Operation:
                async def ainvoke(self, messages):
                    context = json.loads(messages[-1].content)
                    roles.append(schema.__name__)
                    refs = context["anchors"]
                    if schema.__name__ == "ProfileDraft":
                        return {
                            "jd": {"title": "Engineer", "requirements": [{"id": "jd-1", "label": "Queue", "evidence_refs": refs}], "responsibilities": []},
                            "resume": {"skills": [], "projects": []},
                            "coverage": [{"id": "coverage-1", "label": "Queue", "priority": 1, "area": "knowledge", "evidence_refs": refs}],
                        }
                    if schema.__name__ == "QuestionDraft":
                        return {"text": "Explain queue boundaries", "evidence_refs": refs}
                    if schema.__name__ == "AssessmentDraft":
                        return dict(correctness=4, depth=4, specificity=4, ownership=1, metrics=1, tradeoffs=4, evidence_refs=refs)
                    assert len(context["answers"]) == 1
                    return dict(summary="Persisted performance", strengths=[], gaps=[], evidence_refs=refs)

            return Operation()

        monkeypatch.setattr(type(provider), "with_structured_output", structured, raising=False)

        async def run():
            with ExecutionTrace(events.append):
                started = await services.interview_use_cases.start(StartRequest("start", "client", None, {"focus": "knowledge", "questionCount": 1}, {"jd": "Queue requirements"}))
                assert (await services.database.load(started.interview_id)).model == "private-alias"
                answered = await services.interview_use_cases.answer(AnswerRequest("answer", started.interview_id, started.question["id"], "answer-1", {"text": "Mechanism", "inputMode": "text"}))
                assert answered.report_ready
                report = await services.interview_use_cases.report(ReportRequest("report", started.interview_id))
                assert report.report["overallScore"] == 80

        client.portal.call(run)
        assert roles == ["ProfileDraft", "QuestionDraft", "AssessmentDraft", "ReportDraft"]
        assert len(setup.constructed) == 1 and list(services.model_gateway._models) == ["private-alias"]
        assert any(event.stage == "persist" and event.status == "completed" for event in events)


def test_health_counts_loaded_corpus_and_actual_optional_capabilities(lifecycle_setup):
    setup = lifecycle_setup
    (setup.corpus / "topic.md").write_text("# Topic\n## Q: What is a queue?\nAn ordered collection.\n", encoding="utf-8")
    with TestClient(setup.module.create_app()) as client:
        services = client.app.state.offerpilot_services
        body = client.get("/health").json()
        assert body["knowledgeEntries"] == 1
        assert client.get("/health/ready").status_code == 200
        client.app.state.offerpilot_services = replace(services, crawler=object(), matcher=object(), resume_diagnostician=object(), speech_service=object())
        body = client.get("/health").json()
        assert body["crawlerConfigured"] is True
        assert body["matcherConfigured"] is True
        assert body["resumeDiagnosticianConfigured"] is True
        assert body["speechConfigured"] is True


def test_lifespan_chat_reuses_one_gateway_and_real_session_memory(lifecycle_setup, monkeypatch):
    setup = lifecycle_setup
    calls = []

    async def provider_stream(self, messages):
        calls.append(messages)
        yield AIMessageChunk(content="真实服务组合的测试输出")

    with TestClient(setup.module.create_app()) as client:
        services = client.app.state.offerpilot_services
        provider = next(iter(services.model_gateway._models.values()))
        monkeypatch.setattr(type(provider), "astream", provider_stream, raising=False)
        session_id = client.post("/api/session").json()["sessionId"]
        for message in ("第一轮", "第二轮"):
            response = client.post("/api/chat", json={"sessionId": session_id, "message": message})
            assert response.status_code == 200
            assert '"content":"真实服务组合的测试输出"' in response.text
            assert response.text.endswith("data: [DONE]\n\n")
        assert [(m.type, m.content) for m in calls[1]][1:] == [("human", "第一轮"), ("ai", "真实服务组合的测试输出"), ("human", "第二轮")]
        assert len(services.chat_memory.get_messages(session_id)) == 4
        assert setup.constructed == [services.model_gateway]
        assert setup.initialized == [services.model_gateway]
        assert len(services.model_gateway._models) == 1
        assert client.get("/health/ready").status_code == 503


def test_readiness_requires_all_core_services_but_not_speech_or_crawler(lifecycle_setup):
    setup = lifecycle_setup
    required = (
        "database",
        "command_repository",
        "session_store",
        "chat_memory",
        "knowledge_index",
        "knowledge_retriever",
        "model_gateway",
        "chat_service",
        "interview_service",
        "interview_use_cases",
        "profile_builder",
        "question_generator",
        "answer_assessor",
        "report_generator",
        "resume_diagnostician",
        "matcher",
    )
    (setup.corpus / "topic.md").write_text("# Topic\n## Q: RAG\nRetrieval evidence.\n", encoding="utf-8")
    with TestClient(setup.module.create_app()) as client:
        services = replace(client.app.state.offerpilot_services, **{name: object() for name in required if name != "knowledge_index"})
        client.app.state.offerpilot_services = services
        assert client.get("/health/ready").status_code == 200
        for field in required:
            client.app.state.offerpilot_services = replace(services, **{field: None})
            response = client.get("/health/ready")
            assert response.status_code == 503, field
            assert response.json()["ready"] is False


def test_empty_required_index_never_reports_ready(lifecycle_setup):
    setup = lifecycle_setup
    with TestClient(setup.module.create_app()) as client:
        services = client.app.state.offerpilot_services
        required = ("profile_builder", "question_generator", "answer_assessor", "report_generator", "interview_service", "interview_use_cases", "matcher")
        client.app.state.offerpilot_services = replace(services, **{name: object() for name in required})
        assert client.get("/health/ready").status_code == 503
        assert client.get("/health").json()["knowledgeEntries"] == 0


def test_lifespan_match_http_uses_the_same_initialized_gateway(lifecycle_setup, monkeypatch):
    from .test_job_match import JD, RESUME, valid_result

    setup = lifecycle_setup
    calls = []

    class Structured:
        async def ainvoke(self, messages):
            calls.append(messages)
            return valid_result()

    with TestClient(setup.module.create_app()) as client:
        services = client.app.state.offerpilot_services
        provider = next(iter(services.model_gateway._models.values()))
        monkeypatch.setattr(type(provider), "with_structured_output", lambda self, schema: Structured(), raising=False)
        for path in ("/api/match", "/api/v1/match"):
            response = client.post(path, json={"jd": JD, "resume": RESUME})
            assert response.status_code == 200
            assert response.json()["score"] == 72
            assert response.json()["agent"] == "resume_matcher"
        assert len(calls) == 2
        assert setup.constructed == [services.model_gateway]
        assert setup.initialized == [services.model_gateway]
        assert len(services.model_gateway._models) == 1
        assert client.get("/health").json()["matcherConfigured"] is True
        assert client.get("/health/ready").status_code == 503


def test_lifespan_resume_http_uses_the_same_initialized_gateway(lifecycle_setup, monkeypatch):
    from .test_resume_diagnosis import valid_result

    setup = lifecycle_setup
    calls = []

    def structured(self, schema):
        class Structured:
            async def ainvoke(self, messages):
                calls.append(messages)
                return valid_result(score=87)

        return Structured()

    with TestClient(setup.module.create_app()) as client:
        services = client.app.state.offerpilot_services
        provider = next(iter(services.model_gateway._models.values()))
        monkeypatch.setattr(type(provider), "with_structured_output", structured, raising=False)
        for path in ("/api/resume/diagnose", "/api/v1/resume/diagnose"):
            result = client.post(path, json={"content": "Python engineer with measurable project results", "images": []})
            assert result.status_code == 200
            assert result.json()["overallScore"] == 87
            assert result.json()["diagnosis"] and result.json()["layout"] and result.json()["risks"]
        assert len(calls) == 2
        assert setup.constructed == setup.initialized == [services.model_gateway]
        assert len(services.model_gateway._models) == 1
        assert client.get("/health").json()["resumeDiagnosticianConfigured"] is True
        assert client.get("/health/ready").status_code == 503


@pytest.mark.parametrize("provider,credentials", [("mimo", {"mimo_api_key": "secret"}), ("xunfei", {"xunfei_app_id": "app", "xunfei_api_key": "key", "xunfei_api_secret": "secret"})])
def test_configured_speech_is_available(lifecycle_setup, provider, credentials):
    setup = lifecycle_setup
    setup.settings.offerpilot_speech_provider = provider
    for name, value in credentials.items():
        setattr(setup.settings, name, value)
    with TestClient(setup.module.create_app()) as client:
        assert client.get("/health").json()["speechConfigured"] is True


def test_partial_speech_credentials_leave_service_unavailable(lifecycle_setup):
    setup = lifecycle_setup
    setup.settings.offerpilot_speech_provider = "xunfei"
    setup.settings.xunfei_app_id = "only-one-credential"
    with TestClient(setup.module.create_app()) as client:
        assert client.app.state.offerpilot_services.speech_service is None


@pytest.mark.parametrize("failure", ["database", "missing_corpus", "invalid_corpus", "model", "settings"])
def test_required_configuration_failures_abort_startup_without_private_details(lifecycle_setup, monkeypatch, caplog, capsys, failure):
    setup = lifecycle_setup
    secret = "private-provider-credential-and-resume"

    def fail(*args, **kwargs):
        raise RuntimeError(secret)

    if failure == "database":
        monkeypatch.setattr(setup.module, "SQLiteInterviewStore", fail)
    elif failure == "missing_corpus":
        setup.corpus.rmdir()
    elif failure == "invalid_corpus":
        (setup.corpus / "bad.md").write_bytes(b"\xff")
    elif failure == "settings":
        monkeypatch.setattr(setup.module, "get_settings", fail)
    else:
        monkeypatch.setattr(setup.module.OfferPilotModelGateway, "initialize", fail)

    async def run():
        # A plain app lets the settings failure exercise lifespan, not CORS setup.
        from fastapi import FastAPI

        app = FastAPI()
        with pytest.raises(RuntimeError, match="OfferPilot .* configuration failed") as error:
            async with setup.module.lifespan(app):
                pytest.fail("required configuration error was swallowed")
        assert secret not in str(error.value)
        assert error.value.__suppress_context__ is True
        assert getattr(app.state, "offerpilot_services", None) is None

    with caplog.at_level(logging.INFO):
        asyncio.run(run())
    captured = capsys.readouterr()
    assert secret not in caplog.text + captured.out + captured.err
    assert "private-alias" not in caplog.text + captured.out + captured.err


def test_shutdown_releases_owned_state_and_gateway_cache(lifecycle_setup):
    app = lifecycle_setup.module.create_app()
    with TestClient(app):
        gateway = app.state.offerpilot_services.model_gateway
        assert len(gateway._models) == 1
    assert gateway._models == {}
    assert lifecycle_setup.closed == [gateway]
    assert getattr(app.state, "offerpilot_services", None) is None
    for name in ("settings", "model_client", "interview_use_cases", "session_store", "chat_memory", "knowledge_index", "speech_service"):
        assert getattr(app.state, name, None) is None


@pytest.mark.parametrize("cancel_parent,command_timeout", [(False, False), (True, False), (True, True)])
def test_shutdown_drains_real_registered_command_despite_parent_cancellation(lifecycle_setup, tmp_path, cancel_parent, command_timeout):
    from starlette.requests import Request

    from app.offerpilot.api.errors import APIError
    from app.offerpilot.api.routers.interview import InterviewPayload, _start_command

    from .test_answer_idempotency import answer_request, fixture_at

    setup = lifecycle_setup
    app = setup.module.create_app()

    async def run():
        use_cases, assessor = await fixture_at(tmp_path / "shutdown-command.db")
        assessor.release = asyncio.Event()
        stop = asyncio.Event()
        ready = asyncio.Event()
        traces = []
        command = None

        async def host():
            nonlocal command
            async with setup.module.lifespan(app):
                services = replace(app.state.offerpilot_services, interview_use_cases=use_cases, settings=setup.settings.model_copy(update={"offerpilot_interview_timeout": 0.1 if command_timeout else 1}))
                payload = InterviewPayload(action="answer", interviewId="interview-1", questionId="question-1", clientAnswerId="answer-1", answer={"text": "candidate private answer", "inputMode": "text", "durationMs": 123})
                command = _start_command(Request({"type": "http", "app": app}), payload, services, traces.append)
                ready.set()
                await stop.wait()

        parent = asyncio.create_task(host())
        try:
            await asyncio.wait_for(ready.wait(), 1)
            await asyncio.wait_for(assessor.started.wait(), 1)
            stop.set()
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            if cancel_parent:
                parent.cancel()
                await asyncio.sleep(0)
                await asyncio.sleep(0)
                assert not command.done(), "shutdown parent cancelled the accepted command"
                parent.cancel()
                await asyncio.sleep(0)
                assert not command.done(), "repeated parent cancellation reached the command"
            assert getattr(app.state, "interview_closing", False)
            with pytest.raises(APIError) as error:
                _start_command(Request({"type": "http", "app": app}), InterviewPayload(action="start"), app.state.offerpilot_services)
            assert error.value.status_code == 503
            if not command_timeout:
                assessor.release.set()
            if cancel_parent:
                with pytest.raises(asyncio.CancelledError):
                    await asyncio.wait_for(asyncio.shield(parent), 1)
            else:
                await asyncio.wait_for(parent, 1)
            assert command.done() and not command.cancelled()
            result = command.result()
            assert result[0] == (500 if command_timeout else 200)
            assert not app.state.interview_tasks
            assert app.state.offerpilot_services is None
            for name in (*setup.module._LEGACY_FIELDS, "model_client"):
                assert getattr(app.state, name, None) is None
            assert setup.closed == setup.constructed and len(setup.closed) == 1
            assert setup.closed[0]._models == {}
            assert not [task for task in asyncio.all_tasks() if task.get_name() in {"offerpilot-shutdown", "offerpilot-interview-command"}]
            terminal = [event for event in traces if event.stage == "request" and event.status in {"completed", "failed"}]
            assert len(terminal) == 1
            assert terminal[0].failure == ("timeout" if command_timeout else "")
            rebuilt, other = await fixture_at(tmp_path / "shutdown-command.db", create=False)
            assert len((await rebuilt.repository.load("interview-1")).answers) == (0 if command_timeout else 1)
            events = [event["type"] for event in (await rebuilt.events("interview-1"))["events"]]
            assert events == ["answer.started", "answer.failed" if command_timeout else "answer.committed"]
            if not command_timeout:
                assert (await rebuilt.answer(answer_request())).state == "completed"
                assert other.calls == 0 and assessor.calls == 1
        finally:
            assessor.release.set()
            stop.set()
            await asyncio.gather(parent, *app.state.interview_tasks, return_exceptions=True)

    asyncio.run(run())


def test_parent_cancellation_during_gateway_close_finishes_cleanup_once(lifecycle_setup):
    setup = lifecycle_setup
    app = setup.module.create_app()

    async def run():
        ready, stop, closing, release = (asyncio.Event() for _ in range(4))

        async def host():
            async with setup.module.lifespan(app):
                gateway = app.state.offerpilot_services.model_gateway
                close = gateway.aclose

                async def blocked_close():
                    closing.set()
                    await release.wait()
                    await close()

                gateway.aclose = blocked_close
                ready.set()
                await stop.wait()

        parent = asyncio.create_task(host())
        try:
            await asyncio.wait_for(ready.wait(), 1)
            stop.set()
            await asyncio.wait_for(closing.wait(), 1)
            parent.cancel()
            await asyncio.sleep(0)
            parent.cancel()
            await asyncio.sleep(0)
            assert not parent.done()
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(asyncio.shield(parent), 1)
            assert setup.closed == setup.constructed and len(setup.closed) == 1
            assert setup.closed[0]._models == {}
            assert app.state.offerpilot_services is None
            assert not app.state.interview_tasks
            for name in (*setup.module._LEGACY_FIELDS, "model_client"):
                assert getattr(app.state, name, None) is None
        finally:
            stop.set()
            release.set()
            await asyncio.gather(parent, return_exceptions=True)

    asyncio.run(run())


def test_startup_failure_after_gateway_initialization_releases_its_cache(lifecycle_setup, monkeypatch):
    setup = lifecycle_setup

    def fail(*args, **kwargs):
        raise RuntimeError("private speech provider response")

    setup.settings.mimo_api_key = "configured"
    monkeypatch.setattr(setup.module.SpeechServiceFactory, "create", fail)
    app = setup.module.create_app()
    with pytest.raises(RuntimeError, match="OfferPilot speech configuration failed"):
        with TestClient(app):
            pytest.fail("broken speech configuration was ignored")
    assert setup.closed == setup.constructed
    assert len(setup.closed) == 1
    assert setup.closed[0]._models == {}
    assert app.state.offerpilot_services is None


def test_startup_rejects_unsafe_model_tracing(lifecycle_setup, monkeypatch):
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    with pytest.raises(RuntimeError, match="OfferPilot model configuration failed"):
        with TestClient(lifecycle_setup.module.create_app()):
            pytest.fail("tracing-enabled gateway was published")
    assert lifecycle_setup.closed == lifecycle_setup.constructed
    assert len(lifecycle_setup.closed) == 1


def test_shutdown_runs_when_lifespan_body_raises(lifecycle_setup):
    setup = lifecycle_setup
    app = setup.module.create_app()

    async def run():
        with pytest.raises(ValueError, match="application failure"):
            async with setup.module.lifespan(app):
                raise ValueError("application failure")

    asyncio.run(run())
    assert app.state.offerpilot_services is None
    assert setup.closed == setup.constructed
    assert len(setup.closed) == 1


def test_strict_knowledge_read_failure_is_sanitized(tmp_path, capsys):
    (tmp_path / "unreadable.md").write_bytes(b"\xff")
    with pytest.raises(ValueError, match="Knowledge configuration failed"):
        KnowledgeIndex.load(str(tmp_path), strict=True)
    assert capsys.readouterr().out == ""


def test_strict_knowledge_parse_failure_is_not_silently_skipped(tmp_path, monkeypatch):
    (tmp_path / "topic.md").write_text("content", encoding="utf-8")

    def fail(*args):
        raise ValueError("private content")

    monkeypatch.setattr(KnowledgeIndex, "_parse_markdown", fail)
    with pytest.raises(ValueError, match="Knowledge configuration failed") as error:
        KnowledgeIndex.load(str(tmp_path), strict=True)
    assert "private content" not in str(error.value)


def test_strict_knowledge_walk_failure_is_sanitized(tmp_path, monkeypatch):
    index_module = importlib.import_module("app.offerpilot.infrastructure.knowledge.index")

    def unreadable_walk(path, *, onerror):
        onerror(PermissionError("private corpus directory"))
        return iter(())

    monkeypatch.setattr(index_module.os, "walk", unreadable_walk)
    with pytest.raises(ValueError, match="Knowledge configuration failed") as error:
        KnowledgeIndex.load(str(tmp_path), strict=True)
    assert "private corpus directory" not in str(error.value)


def test_legacy_knowledge_loading_remains_permissive_without_raw_output(tmp_path, capsys):
    (tmp_path / "bad.md").write_bytes(b"\xff")
    assert len(KnowledgeIndex.load(str(tmp_path))) == 0
    assert len(KnowledgeIndex.load(str(tmp_path / "missing"))) == 0
    assert capsys.readouterr().out == ""


def test_runner_does_not_log_model_alias_or_credentials(lifecycle_setup, monkeypatch, caplog):
    runner = importlib.import_module("run_offerpilot")
    monkeypatch.setattr(runner, "get_settings", lambda: lifecycle_setup.settings)
    monkeypatch.setattr(runner.uvicorn, "run", lambda *args, **kwargs: None)
    with caplog.at_level(logging.INFO):
        runner.main()
    assert "private-alias" not in caplog.text
