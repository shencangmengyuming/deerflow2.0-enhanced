"""Final-review interview regressions using SQLite and the real model adapters."""

import asyncio
from dataclasses import asdict

import pytest

from app.offerpilot.application.dto import ReportRequest, StartRequest
from app.offerpilot.application.use_cases import InterviewUseCases
from app.offerpilot.domain.interview.entities import Report
from app.offerpilot.domain.interview.errors import DomainError
from app.offerpilot.domain.interview.ports import AssessmentContext, MaterialsInput, QuestionContext
from app.offerpilot.domain.interview.service import InterviewService
from app.offerpilot.infrastructure.knowledge import InterviewKnowledgeRetriever, KnowledgeIndex
from app.offerpilot.interview import AnswerAssessor, ProfileBuilder, QuestionGenerator
from app.offerpilot.interview.ids import IDGenerator

from .test_answer_idempotency import answer_request, fixture_at
from .test_interview_agents import gateway, profile_response


def test_report_is_persisted_once_and_survives_repository_rebuild(tmp_path):
    async def run():
        path = tmp_path / "reports.db"
        use_cases, _ = await fixture_at(path)
        await use_cases.answer(answer_request())
        calls = 0

        class Reports:
            async def generate(self, session):
                nonlocal calls
                calls += 1
                return Report(session.profile, 80, f"Report generation {calls}", ["Strength"], ["Gap"], session.answers, [])

        use_cases.service.report_generator = Reports()
        request = ReportRequest("report", "interview-1")
        first = await use_cases.report(request)
        assert await use_cases.report(request) == first
        rebuilt, _ = await fixture_at(path, create=False)
        rebuilt.service.report_generator = Reports()
        assert await rebuilt.report(request) == first
        assert (await rebuilt.repository.load("interview-1")).version == 3
        assert calls == 1

    asyncio.run(run())


def test_report_race_returns_cas_winner_for_both_instances(tmp_path):
    async def run():
        path = tmp_path / "race.db"
        first, _ = await fixture_at(path)
        await first.answer(answer_request())
        second, _ = await fixture_at(path, create=False)
        entered = 0
        barrier = asyncio.Event()

        class Reports:
            async def generate(self, session):
                nonlocal entered
                entered += 1
                number = entered
                if entered == 2:
                    barrier.set()
                await barrier.wait()
                return Report(session.profile, 80, f"Concurrent generation {number}", [], [], session.answers, [])

        first.service.report_generator = second.service.report_generator = Reports()
        request = ReportRequest("report", "interview-1")
        results = await asyncio.wait_for(asyncio.gather(first.report(request), second.report(request)), 2)
        assert results[0] == results[1]
        saved = await first.repository.load("interview-1")
        assert saved.version == 3 and saved.report == results[0].report

    asyncio.run(run())


def test_failed_report_save_does_not_publish_or_increment_snapshot(tmp_path):
    import sqlite3

    async def run():
        path = tmp_path / "rollback.db"
        cases, _ = await fixture_at(path)
        await cases.answer(answer_request())

        class Reports:
            async def generate(self, session):
                return Report(session.profile, 80, "Grounded report", [], [], session.answers, [])

        cases.service.report_generator = Reports()
        with sqlite3.connect(path) as connection:
            connection.execute("CREATE TRIGGER fail_report BEFORE UPDATE ON interview_sessions BEGIN SELECT RAISE(ABORT, 'PRIVATE_FAILURE'); END")
        with pytest.raises(DomainError) as error:
            await cases.report(ReportRequest("report", "interview-1"))
        assert "PRIVATE_FAILURE" not in str(error.value)
        saved = await cases.repository.load("interview-1")
        assert saved.version == 2 and saved.report is None

    asyncio.run(run())


def test_semantic_advance_uses_planned_target_after_cursor_exhaustion():
    from dataclasses import replace
    from types import SimpleNamespace

    from app.offerpilot.domain.interview.entities import AnswerPayload, CoveragePoint
    from app.offerpilot.domain.interview.value_objects import InputMode

    from .test_interview_policy import assessment, session

    current = session()
    current.profile.coverage.append(CoveragePoint("coverage-2", "Transactions", 3, []))
    current.current_question.coverage_point_id = "coverage-2"
    current.coverage_cursor = 99
    contexts = []

    class Assessor:
        async def assess(self, context):
            return assessment()

    class Planner:
        async def plan(self, candidate):
            assert len(candidate.answers) == 1
            return SimpleNamespace(coverage_point_id="coverage-1", reason="Probe remaining gap")

    class Questions:
        async def generate(self, context):
            contexts.append(context)
            return replace(current.current_question, id="new-question", coverage_point_id=context.coverage_point_id)

    service = InterviewService(None, Questions(), Assessor(), None, IDGenerator(), Planner())
    updated, question = asyncio.run(service.answer(current, "question-1", AnswerPayload("Concrete answer", InputMode.TEXT)))
    assert question.coverage_point_id == "coverage-1"
    assert updated.coverage_cursor == 1
    assert contexts[0].decision.reason == "Probe remaining gap"


def test_assessment_uses_only_frozen_question_evidence():
    captured = []

    def respond(role, context):
        if role == "ProfileDraft":
            result = profile_response(context)
            result["coverage"][0]["evidence_refs"] = context["anchors"]
            return result
        if role == "QuestionDraft":
            return {"text": "Explain queue ordering", "evidence_refs": context["anchors"][:1]}
        captured.extend(context["anchors"])
        return dict(correctness=4, depth=4, specificity=4, ownership=4, metrics=4, tradeoffs=4, evidence_refs=context["anchors"])

    async def run():
        provider = gateway(respond)
        retriever = InterviewKnowledgeRetriever(KnowledgeIndex())
        profile = await ProfileBuilder(provider, retriever).build(MaterialsInput(jd_text="Queue" * 500), "knowledge")
        question = await QuestionGenerator(provider, retriever).generate(QuestionContext("private-alias", profile, [], "initial", "coverage-1", "medium"))
        result = await AnswerAssessor(provider, retriever).assess(AssessmentContext("private-alias", profile, question, "answer"))
        assert result.evidence_refs == question.evidence_refs
        assert captured == [asdict(ref) for ref in question.evidence_refs]

    asyncio.run(run())


def test_assessment_does_not_reretrieve_after_question_issued():
    from app.offerpilot.infrastructure.knowledge.index import Entry

    index = KnowledgeIndex()
    index._build_index([Entry("queue", "private/queue.md", "Queue", "Explain Queue", "private reference", "private reference")])
    retriever = InterviewKnowledgeRetriever(index)
    observed = []

    def respond(role, context):
        if role == "ProfileDraft":
            return profile_response(context)
        if role == "QuestionDraft":
            return {"text": "Explain queue ordering", "evidence_refs": context["anchors"]}
        observed.extend(context["knowledge"])
        return dict(correctness=4, depth=4, specificity=4, ownership=4, metrics=4, tradeoffs=4, evidence_refs=context["anchors"])

    async def run():
        provider = gateway(respond)
        profile = await ProfileBuilder(provider, retriever).build(MaterialsInput(jd_text="Queue"), "knowledge")
        question = await QuestionGenerator(provider, retriever).generate(QuestionContext("private-alias", profile, [], "initial", "coverage-1", "medium"))
        assert any(ref.kind.value == "knowledge" for ref in question.evidence_refs)

        def changed_ranking(*args, **kwargs):
            raise AssertionError("Assessment must not run BM25 after publication")

        retriever.retrieve = changed_ranking
        assessment = await AnswerAssessor(provider, retriever).assess(AssessmentContext("private-alias", profile, question, "candidate answer"))
        assert assessment.evidence_refs == question.evidence_refs
        assert observed == [{"title": "Explain Queue", "reference": "private reference"}]

    asyncio.run(run())


def test_knowledge_only_start_reaches_grounded_profile_and_first_question(tmp_path):
    from app.offerpilot.infrastructure.knowledge.index import Entry

    async def run():
        index = KnowledgeIndex()
        index._build_index([Entry("entry", "source.md", "Agent RAG", "Agent RAG architecture?", "private answer", "private answer")])
        retriever = InterviewKnowledgeRetriever(index)

        def respond(role, context):
            if role == "ProfileDraft":
                result = profile_response(context)
                result["jd"]["requirements"] = []
                return result
            return {"text": "Explain retrieval architecture", "evidence_refs": context["anchors"]}

        provider = gateway(respond)
        service = InterviewService(ProfileBuilder(provider, retriever), QuestionGenerator(provider, retriever), None, None, IDGenerator())
        from app.offerpilot.infrastructure.persistence.sqlite_store import SQLiteInterviewStore

        cases = InterviewUseCases(service, SQLiteInterviewStore(str(tmp_path / "knowledge.db")))
        result = await cases.start(StartRequest("start", "client", "private-alias", {"focus": "knowledge"}, {}))
        assert result.state == "questioning"
        assert result.question["text"] == "Explain retrieval architecture"

    asyncio.run(run())


@pytest.mark.parametrize("selection", ["coverage-1", "unknown", "coverage-2"])
def test_semantic_planner_validates_selection_and_uses_assessment_signals(selection):
    from datetime import datetime

    from app.offerpilot.domain.interview.entities import AnswerPayload, AnswerRecord, CoveragePoint
    from app.offerpilot.domain.interview.value_objects import InputMode
    from app.offerpilot.interview import agents

    from .test_interview_policy import assessment, session

    current = session()
    current.profile.coverage.append(CoveragePoint("coverage-2", "Transactions", 3, []))
    current.answers.append(AnswerRecord(current.current_question, AnswerPayload("answer", InputMode.TEXT), assessment(gaps=["atomicity"]), datetime.now()))
    contexts = []

    def respond(role, context):
        contexts.append(context)
        return {"coverage_point_id": selection, "reason": "Probe untested transaction isolation", "signals": ["atomicity"]}

    planner_type = getattr(agents, "CoveragePlanner", None)
    assert planner_type is not None, "semantic coverage planning is missing"
    planner = planner_type(gateway(respond))
    if selection != "coverage-2":
        with pytest.raises(DomainError):
            asyncio.run(planner.plan(current))
    else:
        assert asyncio.run(planner.plan(current)).coverage_point_id == "coverage-2"
        assert contexts[0]["history"][0]["assessment"]["gaps"] == ["atomicity"]
        assert contexts[0]["candidates"][0]["question_count"] == 1
