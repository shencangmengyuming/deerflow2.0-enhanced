"""Recovery projections survive rebuilding all application and SQLite objects."""

import asyncio
import json
import sqlite3
from dataclasses import replace

import pytest

from app.offerpilot.api.dependencies import OfferPilotServices
from app.offerpilot.application.dto import StartRequest
from app.offerpilot.domain.interview.errors import DomainError
from app.offerpilot.domain.interview.value_objects import FeedbackMode
from app.offerpilot.infrastructure.knowledge.index import Entry, KnowledgeIndex
from app.offerpilot.infrastructure.knowledge.references import public_knowledge_ref
from app.offerpilot.infrastructure.knowledge.retriever import InterviewKnowledgeRetriever

from .test_answer_idempotency import answer_request, fixture_at


def test_restart_recovery_replays_result_and_projects_answered_turn(tmp_path):
    async def run():
        path = tmp_path / "recovery.db"
        use_cases, _ = await fixture_at(path)
        response = await use_cases.answer(answer_request())
        rebuilt, assessor = await fixture_at(path, create=False)
        assert await rebuilt.answer(answer_request()) == response
        assert assessor.calls == 0
        snapshot = await rebuilt.snapshot("interview-1")
        assert set(snapshot) == {"interviewId", "state", "profile", "currentQuestion", "turns", "progress", "reportReady"}
        assert snapshot["state"] == "completed" and snapshot["reportReady"] is True
        assert snapshot["currentQuestion"] is None
        assert snapshot["turns"][0]["answer"] == "candidate private answer"
        assert snapshot["turns"][0]["question"]["id"] == "question-1"
        assert snapshot["progress"] == {"answered": 1, "target": 1, "current": 0, "percent": 100}
        review = await rebuilt.review("interview-1")
        assert set(review) == {"schemaVersion", "interviewId", "state", "startedAt", "generatedAt", "turns"}
        assert review["schemaVersion"] == "1.0.0"
        turn = review["turns"][0]
        assert turn["inputMode"] == "text" and turn["durationMs"] == 123
        assert turn["references"] == [] and turn["answeredAt"].endswith("Z")
        page = await rebuilt.events("interview-1", after=0, limit=1)
        assert page["nextSequence"] == 1
        assert set(page["events"][0]) == {"eventId", "sequence", "commandId", "type", "createdAt"}
        assert "candidate private answer" not in json.dumps(page)
        rest = await rebuilt.events("interview-1", after=1, limit=1000)
        assert [event["type"] for event in page["events"] + rest["events"]] == ["answer.started", "answer.committed"]
        assert rest["nextSequence"] == 2
        assert await rebuilt.events("interview-1", after=2) == {"interviewId": "interview-1", "events": [], "nextSequence": 2}

    asyncio.run(run())


@pytest.mark.parametrize("after,limit,field", [(-1, 100, "after"), (0, 0, "limit"), (0, 1001, "limit")])
def test_event_bounds_are_application_validation_errors(tmp_path, after, limit, field):
    async def run():
        use_cases, _ = await fixture_at(tmp_path / "recovery.db")
        with pytest.raises(DomainError) as error:
            await use_cases.events("interview-1", after, limit)
        assert error.value.http_status == 400 and error.value.field == field

    asyncio.run(run())


@pytest.mark.parametrize("method", ["snapshot", "review", "events"])
def test_unknown_interview_recovery_is_not_found(tmp_path, method):
    async def run():
        use_cases, _ = await fixture_at(tmp_path / "recovery.db")
        with pytest.raises(DomainError) as error:
            await getattr(use_cases, method)("missing")
        assert error.value.http_status == 404

    asyncio.run(run())


def test_completed_snapshot_reveals_deferred_feedback(tmp_path):
    async def run():
        use_cases, _ = await fixture_at(tmp_path / "recovery.db")
        current = await use_cases.repository.load("interview-1")
        current.config.feedback_mode = FeedbackMode.DEFERRED
        current.version += 1
        await use_cases.repository.save(current, 1)
        response = await use_cases.answer(answer_request())
        assert response.feedback["deferred"] is True
        assert (await use_cases.snapshot("interview-1"))["turns"][0]["feedback"]["score"] == 80

    asyncio.run(run())


def test_review_recovers_only_answered_question_reference_without_persisting_private_body(tmp_path, caplog):
    async def run():
        path = tmp_path / "review.db"
        use_cases, _ = await fixture_at(path)
        index = KnowledgeIndex()
        index._build_index(
            [
                Entry("allowed", "/private/allowed.md", "Queue", "Explain Queue", "PRIVATE_ALLOWED_BODY", "PRIVATE_ALLOWED_BODY"),
                Entry("unrelated", "/private/other.md", "Cache", "Explain Cache", "PRIVATE_UNRELATED_BODY", "PRIVATE_UNRELATED_BODY"),
            ]
        )
        retriever = InterviewKnowledgeRetriever(index)
        ref = public_knowledge_ref(retriever.retrieve("Queue")[0])
        current = await use_cases.repository.load("interview-1")
        current.current_question.evidence_refs = [ref, ref]
        current.version += 1
        await use_cases.repository.save(current, 1)
        await use_cases.answer(answer_request())
        rebuilt, _ = await fixture_at(path, create=False)
        rebuilt.knowledge_retriever = retriever
        review = await rebuilt.review("interview-1")
        assert review["turns"][0]["references"] == [{"evidenceId": ref.anchor_id, "title": "Explain Queue", "answer": "PRIVATE_ALLOWED_BODY", "locator": ref.locator}]
        ordinary = json.dumps([await rebuilt.snapshot("interview-1"), await rebuilt.events("interview-1")])
        assert "PRIVATE_ALLOWED_BODY" not in ordinary and "/private/" not in ordinary
        with sqlite3.connect(path) as conn:
            persisted = (
                repr(conn.execute("SELECT snapshot_json FROM interview_sessions").fetchall())
                + repr(conn.execute("SELECT result_json, error_json FROM interview_commands").fetchall())
                + repr(conn.execute("SELECT payload_json FROM interview_session_events").fetchall())
            )
        assert "PRIVATE_ALLOWED_BODY" not in persisted and "PRIVATE_UNRELATED_BODY" not in persisted and "/private/" not in persisted
        assert "PRIVATE_ALLOWED_BODY" not in caplog.text and "candidate private answer" not in caplog.text
        assert "PRIVATE_UNRELATED_BODY" not in json.dumps(review)
        rebuilt.knowledge_retriever = InterviewKnowledgeRetriever(KnowledgeIndex())
        with pytest.raises(DomainError) as error:
            await rebuilt.review("interview-1")
        assert error.value.http_status == 503

    asyncio.run(run())


@pytest.mark.parametrize("query,field", [("after=-1", "after"), ("after=oops", "after"), ("limit=0", "limit"), ("limit=1001", "limit"), ("limit=2.5", "limit")])
def test_recovery_routes_validate_event_query(offerpilot_app, offerpilot_client, tmp_path, query, field):
    use_cases, _ = asyncio.run(fixture_at(tmp_path / "http.db"))
    offerpilot_app.state.interview_use_cases = use_cases
    offerpilot_app.state.offerpilot_services = OfferPilotServices(settings=offerpilot_app.state.settings, interview_use_cases=use_cases)
    response = offerpilot_client.get("/api/v1/interviews/interview-1/events?" + query)
    assert response.status_code == 400
    assert response.json()["error"]["field"] == field


def test_recovery_routes_call_application_projection(offerpilot_app, offerpilot_client, tmp_path):
    async def setup():
        use_cases, _ = await fixture_at(tmp_path / "http.db")
        await use_cases.answer(answer_request())
        return use_cases

    offerpilot_app.state.interview_use_cases = asyncio.run(setup())
    offerpilot_app.state.offerpilot_services = OfferPilotServices(settings=offerpilot_app.state.settings, interview_use_cases=offerpilot_app.state.interview_use_cases)
    snapshot = offerpilot_client.get("/api/v1/interviews/interview-1").json()
    assert snapshot["reportReady"] is True and snapshot["currentQuestion"] is None
    assert offerpilot_client.get("/api/v1/interviews/interview-1/review").json()["schemaVersion"] == "1.0.0"
    page = offerpilot_client.get("/api/v1/interviews/interview-1/events?after=1&limit=1").json()
    assert page["nextSequence"] == 2 and page["events"][0]["type"] == "answer.committed"


def test_started_interview_recovers_current_question_pending_coverage_and_deferred_feedback(tmp_path):
    from copy import deepcopy

    from .test_interview_policy import session

    class ProfileBuilder:
        async def build(self, materials, focus):
            profile = session().profile
            profile.sources = session().sources
            return profile

    class QuestionGenerator:
        calls = 0

        async def generate(self, context):
            self.calls += 1
            question = deepcopy(session().current_question)
            question.id = "generated-" + str(self.calls)
            question.text = "Question " + str(self.calls)
            return question

    async def run():
        path = tmp_path / "start-recovery.db"
        use_cases, _ = await fixture_at(path, create=False)
        use_cases.service.profile_builder = ProfileBuilder()
        use_cases.service.question_generator = QuestionGenerator()
        started = await use_cases.start(StartRequest("start", "client-1", "private-alias", {"questionCount": 2, "feedbackMode": "deferred"}, {"jd": "Engineer"}))
        request = answer_request(interview_id=started.interview_id, question_id=started.question["id"])
        answered = await use_cases.answer(request)
        assert answered.next_question is not None and answered.feedback["deferred"] is True
        rebuilt, assessor = await fixture_at(path, create=False)
        snapshot = await rebuilt.snapshot(started.interview_id)
        assert snapshot["state"] == "questioning" and snapshot["reportReady"] is False
        # Go snapshot resolves the coverage label; answer has no profile projection.
        assert snapshot["currentQuestion"] == {**answered.next_question, "topic": "Queue"}
        assert snapshot["progress"] == {"answered": 1, "target": 2, "current": 2, "percent": 50}
        assert snapshot["turns"][0]["feedback"]["deferred"] is True
        assert (await rebuilt.review(started.interview_id))["turns"][0]["feedback"]["score"] == 80
        assert await rebuilt.answer(request) == answered and assessor.calls == 0
        loaded = await rebuilt.repository.load(started.interview_id)
        assert loaded.answers[0].decision is not None and loaded.current_question.root_id

    asyncio.run(run())


@pytest.mark.parametrize("tamper", ["missing", "quote", "locator", "duplicate"])
def test_review_fails_closed_for_unrecoverable_or_altered_knowledge_reference(tmp_path, tamper):
    async def run():
        path = tmp_path / "review.db"
        use_cases, _ = await fixture_at(path)
        index = KnowledgeIndex()
        index._build_index([Entry("known", "private.md", "Queue", "Queue?", "SECRET_REFERENCE_BODY", "SECRET_REFERENCE_BODY")])
        retriever = InterviewKnowledgeRetriever(index)
        ref = public_knowledge_ref(retriever.retrieve("Queue")[0])
        current = await use_cases.repository.load("interview-1")
        current.current_question.evidence_refs = [ref, replace(ref, quote="altered")] if tamper == "duplicate" else [replace(ref, **({"anchor_id": "missing"} if tamper == "missing" else {tamper: "altered"}))]
        current.version += 1
        await use_cases.repository.save(current, 1)
        await use_cases.answer(answer_request())
        use_cases.knowledge_retriever = retriever
        with pytest.raises(DomainError) as error:
            await use_cases.review(current.id)
        assert error.value.http_status == 503
        assert "SECRET_REFERENCE_BODY" not in str(error.value)

    asyncio.run(run())


def test_recovery_timestamps_preserve_utc_under_non_utc_process_timezone(tmp_path, monkeypatch):
    import time
    from datetime import UTC, datetime

    async def run():
        use_cases, _ = await fixture_at(tmp_path / "timezone.db", create=False)
        from .test_interview_policy import session

        current = session()
        current.started_at = datetime(2026, 1, 2, 3, 4, 5)
        await use_cases.repository.create(current)
        loaded = await use_cases.repository.load(current.id)
        assert loaded.started_at == datetime(2026, 1, 2, 3, 4, 5)
        assert (await use_cases.review(current.id))["startedAt"] == "2026-01-02T03:04:05Z"
        current.started_at = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
        current.version += 1
        await use_cases.repository.save(current, 1)
        assert (await use_cases.review(current.id))["startedAt"] == "2026-01-02T03:04:05Z"

    try:
        with monkeypatch.context() as scoped:
            scoped.setenv("TZ", "Asia/Shanghai")
            time.tzset()
            asyncio.run(run())
    finally:
        time.tzset()
