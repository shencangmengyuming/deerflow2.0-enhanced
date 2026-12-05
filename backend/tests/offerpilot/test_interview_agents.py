"""Typed interview behavior through real gateway and local storage."""

import asyncio
import inspect
import json
from dataclasses import asdict
from types import SimpleNamespace

import pytest

from app.offerpilot.domain.interview.ports import AssessmentContext, MaterialsInput, QuestionContext
from app.offerpilot.domain.interview.value_objects import Focus
from app.offerpilot.infrastructure.knowledge import InterviewKnowledgeRetriever, KnowledgeIndex
from app.offerpilot.infrastructure.persistence.sqlite_store import SQLiteInterviewStore
from app.offerpilot.model_gateway import OfferPilotModelGateway

PRIVATE = "PRIVATE_RESUME_ANSWER_ALIAS_CREDENTIAL"


class ResolvingFixtureRetriever:
    def resolve_public_reference(self, ref):
        from app.offerpilot.interview.evidence import public_knowledge_ref

        for entry in self.retrieve(None):
            if public_knowledge_ref(entry) == ref:
                return entry
        raise ValueError("Knowledge reference cannot be resolved")


def gateway(respond):
    class Provider:
        def with_structured_output(self, schema):
            class Operation:
                async def ainvoke(self, messages):
                    context = json.loads(messages[-1].content)
                    result = respond(schema.__name__, context)
                    if inspect.isawaitable(result):
                        result = await result
                    if isinstance(result, Exception):
                        raise result
                    return result

            return Operation()

    return OfferPilotModelGateway(default_model="private-alias", factory=lambda alias: Provider(), model_config_resolver=lambda alias: SimpleNamespace(supports_vision=False))


def profile_response(context):
    ref = context["anchors"][0]
    return {
        "jd": {"title": "Engineer", "requirements": [{"id": "requirement-1", "label": "Queue", "evidence_refs": [ref]}], "responsibilities": []},
        "resume": {"skills": [], "projects": []},
        "coverage": [{"id": "coverage-1", "label": "Queue", "priority": 5, "area": "knowledge", "evidence_refs": [ref]}],
    }


def test_profile_uses_real_structured_gateway_and_canonical_source_index():
    from app.offerpilot.interview import ProfileBuilder

    async def run():
        builder = ProfileBuilder(gateway(lambda role, context: profile_response(context)), InterviewKnowledgeRetriever(KnowledgeIndex()))
        result = await builder.build(MaterialsInput(jd_text="Queue requirements"), "knowledge")
        assert result.jd.title == "Engineer"
        ref = result.coverage[0].evidence_refs[0]
        assert result.sources.anchors[ref.anchor_id].text == "Queue requirements"
        assert result.sources.anchors[ref.anchor_id].source_id == ref.source_id

    asyncio.run(run())


@pytest.mark.parametrize("field", ["source_id", "anchor_id", "kind", "locator", "quote"])
def test_profile_rejects_forged_evidence_fields(field):
    from app.offerpilot.domain.interview.errors import DomainError
    from app.offerpilot.interview import ProfileBuilder

    def respond(role, context):
        result = profile_response(context)
        result["coverage"][0]["evidence_refs"][0][field] = "resume" if field == "kind" else PRIVATE
        return result

    async def run():
        with pytest.raises(DomainError) as raised:
            await ProfileBuilder(gateway(respond), InterviewKnowledgeRetriever(KnowledgeIndex())).build(MaterialsInput(jd_text="Queue"), "knowledge")
        assert PRIVATE not in str(raised.value)

    asyncio.run(run())


def test_question_accepts_only_selected_coverage_evidence_and_policy_metadata():
    from app.offerpilot.domain.interview.errors import DomainError
    from app.offerpilot.interview import ProfileBuilder, QuestionGenerator

    async def run():
        provider = gateway(lambda role, context: profile_response(context) if role == "ProfileDraft" else {"text": "Explain queue boundaries", "evidence_refs": context["anchors"]})
        retriever = InterviewKnowledgeRetriever(KnowledgeIndex())
        profile = await ProfileBuilder(provider, retriever).build(MaterialsInput(jd_text="Queue"), "knowledge")
        context = QuestionContext("private-alias", profile, [], "initial", "coverage-1", "medium")
        generated = await QuestionGenerator(provider, retriever).generate(context)
        assert generated.text == "Explain queue boundaries"
        assert generated.coverage_point_id == "coverage-1"
        assert generated.difficulty.value == "medium"
        assert generated.root_id == generated.id
        profile.coverage[0].evidence_refs = []
        with pytest.raises(DomainError):
            await QuestionGenerator(provider, retriever).generate(context)

    asyncio.run(run())


def test_assessment_clamps_scores_and_rejects_unknown_claim_evidence():
    from app.offerpilot.domain.interview.errors import DomainError
    from app.offerpilot.interview import AnswerAssessor, ProfileBuilder, QuestionGenerator

    bad = False

    def respond(role, context):
        if role == "ProfileDraft":
            return profile_response(context)
        if role == "QuestionDraft":
            return {"text": "Explain", "evidence_refs": context["anchors"]}
        refs = context["anchors"]
        if bad:
            refs = [{**refs[0], "anchor_id": PRIVATE}]
        return dict(
            correctness=0,
            depth=9,
            specificity=4,
            ownership=4,
            metrics=4,
            tradeoffs=4,
            strengths=None,
            gaps=None,
            factual_errors=None,
            evidence_refs=context["anchors"],
            claim_checks=[dict(claim="candidate claim", verdict="supported", evidence_refs=refs)],
        )

    async def run():
        nonlocal bad
        provider = gateway(respond)
        retriever = InterviewKnowledgeRetriever(KnowledgeIndex())
        profile = await ProfileBuilder(provider, retriever).build(MaterialsInput(jd_text="Queue"), "knowledge")
        question = await QuestionGenerator(provider, retriever).generate(QuestionContext("private-alias", profile, [], "initial", "coverage-1", "medium"))
        context = AssessmentContext("private-alias", profile, question, PRIVATE)
        result = await AnswerAssessor(provider, retriever).assess(context)
        assert (result.correctness, result.depth, result.strengths) == (1, 5, [])
        bad = True
        with pytest.raises(DomainError) as raised:
            await AnswerAssessor(provider, retriever).assess(context)
        assert PRIVATE not in str(raised.value)

    asyncio.run(run())


def test_all_agents_fail_explicitly_without_canned_results(caplog, capsys):
    from app.offerpilot.domain.interview.errors import DomainError
    from app.offerpilot.interview import ProfileBuilder

    async def run():
        with pytest.raises(DomainError) as raised:
            await ProfileBuilder(gateway(lambda role, context: RuntimeError(PRIVATE)), InterviewKnowledgeRetriever(KnowledgeIndex())).build(MaterialsInput(jd_text=PRIVATE), "knowledge")
        assert raised.value.http_status == 503
        assert PRIVATE not in str(raised.value)

    asyncio.run(run())
    assert PRIVATE not in caplog.text + capsys.readouterr().out


def test_report_uses_repository_turns_not_uncommitted_session(tmp_path):
    from datetime import datetime

    from app.offerpilot.domain.interview.entities import AnswerPayload, AnswerRecord, Assessment, CoveragePoint, InterviewConfig, InterviewSession, JDProfile, Profile, Question, QuestionAdaptation, ResumeProfile
    from app.offerpilot.domain.interview.value_objects import Difficulty, FeedbackMode, InputMode, InterviewState, PolicyAction, QuestionKind
    from app.offerpilot.domain.shared.types import SourceCollection
    from app.offerpilot.interview import ReportGenerator

    async def run():
        store = SQLiteInterviewStore(str(tmp_path / "report.db"))
        config = InterviewConfig(Focus.KNOWLEDGE, Difficulty.MEDIUM, 1, "zh", FeedbackMode.IMMEDIATE)
        from app.offerpilot.domain.shared.types import EvidenceRef, SourceKind

        refs = [EvidenceRef("jd-1", SourceKind.JD, "anchor-1", "chars:0-5", "Queue")]
        profile = Profile(JDProfile("Engineer", [], []), ResumeProfile([], []), [CoveragePoint("coverage-1", "Queue", 5, refs)])
        question = Question("question-1", "Explain", QuestionKind.KNOWLEDGE, Difficulty.MEDIUM, "coverage-1", refs, QuestionAdaptation(PolicyAction.INITIAL, "initial", Difficulty.MEDIUM))
        persisted = InterviewSession("interview-1", "", "private-alias", config, InterviewState.COMPLETED, profile, SourceCollection({}, {}), [], question, 1, datetime.now(), None, 1)
        persisted.answers = [AnswerRecord(question, AnswerPayload("persisted", InputMode.TEXT), Assessment(4, 4, 4, 1, 1, 4), datetime.now())]
        persisted.current_question = None
        persisted.state = InterviewState.COMPLETED
        await store.create(persisted)
        persisted.answers[0].answer.text = PRIVATE

        def respond(role, context):
            assert context["answers"][0]["answer"]["text"] == "persisted"
            assert PRIVATE not in json.dumps(context)
            return {"summary": "Observed performance", "strengths": ["Clear explanation"], "gaps": ["Needs practice"], "evidence_refs": context["anchors"]}

        result = await ReportGenerator(gateway(respond), store).generate(persisted)
        assert result.turns[0].answer.text == "persisted"
        assert result.overall_score == 80

    asyncio.run(run())


def test_safe_trace_contains_only_fixed_stages_counts_and_timings(caplog):
    from app.offerpilot.interview import ProfileBuilder
    from app.offerpilot.interview.tracing import ExecutionTrace

    events = []

    async def run():
        with ExecutionTrace(events.append):
            await ProfileBuilder(gateway(lambda role, context: profile_response(context)), InterviewKnowledgeRetriever(KnowledgeIndex())).build(MaterialsInput(jd_text=PRIVATE), "knowledge")

    asyncio.run(run())
    assert {e.stage for e in events} >= {"materials", "profile"}
    assert {e.status for e in events} >= {"running", "completed"}
    assert PRIVATE not in json.dumps([asdict(e) for e in events]) + caplog.text


def test_service_uses_typed_context_policy_and_persisted_report(tmp_path):
    from uuid import uuid4

    from app.offerpilot.domain.interview.entities import AnswerPayload, InterviewConfig
    from app.offerpilot.domain.interview.service import InterviewService
    from app.offerpilot.domain.interview.value_objects import Difficulty, FeedbackMode, InputMode, InterviewState
    from app.offerpilot.interview import AnswerAssessor, ProfileBuilder, QuestionGenerator, ReportGenerator
    from app.offerpilot.interview.tracing import ExecutionTrace

    events = []
    calls = []

    def respond(role, context):
        calls.append((role, context))
        if role == "ProfileDraft":
            return profile_response(context)
        if role == "QuestionDraft":
            return {"text": "Explain " + str(len(calls)), "evidence_refs": context["anchors"]}
        if role == "AssessmentDraft":
            return dict(correctness=4, depth=2, specificity=4, ownership=1, metrics=1, tradeoffs=4, strengths=[], gaps=["Boundary"], factual_errors=[], claim_checks=[], evidence_refs=context["anchors"])
        return {"summary": "Persisted report", "strengths": [], "gaps": ["Boundary"], "evidence_refs": context["anchors"]}

    async def run():
        provider = gateway(respond)
        retriever = InterviewKnowledgeRetriever(KnowledgeIndex())
        store = SQLiteInterviewStore(str(tmp_path / "service.db"))
        service = InterviewService(
            ProfileBuilder(provider, retriever), QuestionGenerator(provider, retriever), AnswerAssessor(provider, retriever), ReportGenerator(provider, store), SimpleNamespace(new_id=lambda prefix: prefix + uuid4().hex)
        )
        config = InterviewConfig(Focus.KNOWLEDGE, Difficulty.MEDIUM, 2, "zh", FeedbackMode.IMMEDIATE)
        with ExecutionTrace(events.append):
            current, question = await service.start("", "private-alias", config, MaterialsInput(jd_text="Queue"))
            await store.create(current)
            current, next_question = await service.answer(await store.load(current.id), question.id, AnswerPayload(PRIVATE, InputMode.TEXT))
            assert next_question.adaptation.follow_up_axis == "boundary"
            assert next_question.adaptation.depth == 1
            assert next_question.root_id == question.root_id
            assert len(calls[-1][1]["history"]) == 1
            await store.save(current, 1)
            current, next_question = await service.answer(await store.load(current.id), next_question.id, AnswerPayload("Second", InputMode.TEXT))
            assert next_question is None and current.state == InterviewState.COMPLETED
            await store.save(current, 2)
            report = await service.report(current)
            assert len(report.turns) == 2

    asyncio.run(run())
    assert {e.stage for e in events} >= {"materials", "profile", "question", "assessment", "report", "policy"}
    assert PRIVATE not in json.dumps([asdict(e) for e in events])


@pytest.mark.parametrize("invalid", ["repeat", "forged", "empty"])
def test_question_repairs_semantics_once_and_fails_closed(invalid):
    from app.offerpilot.domain.interview.errors import DomainError
    from app.offerpilot.interview import ProfileBuilder, QuestionGenerator

    async def run():
        calls = []

        def respond(role, context):
            if role == "ProfileDraft":
                return profile_response(context)
            calls.append(context)
            refs = context["anchors"]
            if invalid == "forged":
                refs = [{**refs[0], "locator": PRIVATE}]
            text = " EXPLAIN queue boundaries!!! " if invalid == "repeat" else "Explain another topic"
            return {"text": text, "evidence_refs": [] if invalid == "empty" else refs}

        provider = gateway(respond)
        retriever = InterviewKnowledgeRetriever(KnowledgeIndex())
        profile = await ProfileBuilder(provider, retriever).build(MaterialsInput(jd_text="Queue"), "knowledge")
        generator = QuestionGenerator(provider, retriever)
        context = QuestionContext("private-alias", profile, [], "initial", "coverage-1", "medium")
        if invalid == "repeat":
            previous = await QuestionGenerator(gateway(lambda role, ctx: {"text": "Explain queue boundaries", "evidence_refs": ctx["anchors"]}), retriever).generate(context)
            context.previous_questions = [previous]
        with pytest.raises(DomainError) as raised:
            await generator.generate(context)
        assert raised.value.http_status == 503
        assert PRIVATE not in str(raised.value)
        assert len(calls) == 2

    asyncio.run(run())


def test_knowledge_public_domain_and_dto_do_not_expose_answer_or_locator(tmp_path):
    from app.offerpilot.application.dto import map_assessment_to_feedback, map_question_to_dict
    from app.offerpilot.infrastructure.knowledge.retriever import KnowledgeEvidence
    from app.offerpilot.interview import AnswerAssessor, ProfileBuilder, QuestionGenerator

    private_path = str(tmp_path / "private-knowledge-root" / "answers.md")

    class Retriever(ResolvingFixtureRetriever):
        def retrieve(self, query):
            return [KnowledgeEvidence("internal-1", "Explain queues", "问题：Explain queues\n参考内容：" + PRIVATE, private_path, PRIVATE)]

    def respond(role, context):
        if role == "ProfileDraft":
            result = profile_response(context)
            result["coverage"][0]["evidence_refs"] = [context["anchors"][-1]]
            return result
        if role == "QuestionDraft":
            return {"text": "Explain queue boundaries", "evidence_refs": context["anchors"]}
        return dict(correctness=4, depth=4, specificity=4, ownership=1, metrics=1, tradeoffs=4, evidence_refs=context["anchors"])

    async def run():
        provider = gateway(respond)
        profile = await ProfileBuilder(provider, Retriever()).build(MaterialsInput(jd_text="Queue"), "knowledge")
        question = await QuestionGenerator(provider, Retriever()).generate(QuestionContext("private-alias", profile, [], "initial", "coverage-1", "medium"))
        assessment = await AnswerAssessor(provider, Retriever()).assess(AssessmentContext("private-alias", profile, question, "answer"))
        encoded = json.dumps([asdict(profile), asdict(question), asdict(assessment), map_question_to_dict(question, 1), map_assessment_to_feedback(question.id, assessment, "knowledge")])
        assert PRIVATE not in encoded
        assert private_path not in encoded
        assert "private-knowledge-root" not in encoded
        assert question.evidence_refs[0].locator.startswith("knowledge:")

    asyncio.run(run())


@pytest.mark.parametrize("role", ["assessment", "report"])
def test_required_evidence_has_one_repair_then_unavailable(role):
    from datetime import datetime

    from app.offerpilot.domain.interview.entities import AnswerPayload, AnswerRecord, Assessment
    from app.offerpilot.domain.interview.errors import DomainError
    from app.offerpilot.domain.interview.value_objects import InputMode, InterviewState
    from app.offerpilot.interview import AnswerAssessor, ProfileBuilder, QuestionGenerator, ReportGenerator

    calls = []

    async def run():
        retriever = InterviewKnowledgeRetriever(KnowledgeIndex())
        provider = gateway(lambda name, ctx: profile_response(ctx) if name == "ProfileDraft" else {"text": "Explain", "evidence_refs": ctx["anchors"]})
        profile = await ProfileBuilder(provider, retriever).build(MaterialsInput(jd_text="Queue"), "knowledge")
        question = await QuestionGenerator(provider, retriever).generate(QuestionContext("private-alias", profile, [], "initial", "coverage-1", "medium"))

        def invalid(name, context):
            calls.append(context)
            if role == "assessment":
                return dict(correctness=4, depth=4, specificity=4, ownership=1, metrics=1, tradeoffs=4, evidence_refs=[])
            return dict(summary="Observed performance", strengths=[], gaps=[], evidence_refs=[])

        async def load(identifier):
            return SimpleNamespace(state=InterviewState.COMPLETED, profile=profile, model="private-alias", answers=[AnswerRecord(question, AnswerPayload("answer", InputMode.TEXT), Assessment(4, 4, 4, 1, 1, 4), datetime.now())])

        with pytest.raises(DomainError) as raised:
            if role == "assessment":
                await AnswerAssessor(gateway(invalid), retriever).assess(AssessmentContext("private-alias", profile, question, "answer"))
            else:
                await ReportGenerator(gateway(invalid), SimpleNamespace(load=load)).generate(SimpleNamespace(id="interview-1"))
        assert raised.value.http_status == 503
        assert len(calls) == 2

    asyncio.run(run())


def test_question_returns_only_valid_repair_and_completed_trace():
    from app.offerpilot.interview import ProfileBuilder, QuestionGenerator
    from app.offerpilot.interview.tracing import ExecutionTrace

    events, calls = [], []

    async def run():
        retriever = InterviewKnowledgeRetriever(KnowledgeIndex())

        def respond(role, context):
            if role == "ProfileDraft":
                return profile_response(context)
            calls.append(context)
            return {"text": "Correct question", "evidence_refs": [] if len(calls) == 1 else context["anchors"]}

        provider = gateway(respond)
        profile = await ProfileBuilder(provider, retriever).build(MaterialsInput(jd_text="Queue"), "knowledge")
        with ExecutionTrace(events.append):
            question = await QuestionGenerator(provider, retriever).generate(QuestionContext("private-alias", profile, [], "initial", "coverage-1", "medium"))
        assert question.text == "Correct question"
        assert len(calls) == 2 and "repair" in calls[1]

    asyncio.run(run())
    assert [event.status for event in events] == ["queued", "running", "completed"]


@pytest.mark.parametrize("stage", ["profile", "question", "assessment", "report"])
@pytest.mark.parametrize("failure", ["provider", "timeout", "cancel"])
def test_role_failures_are_private_and_trace_terminal(stage, failure):
    from app.offerpilot.domain.interview.errors import DomainError
    from app.offerpilot.interview.agents import QuestionDraft, _Agent
    from app.offerpilot.interview.tracing import ExecutionTrace

    events = []

    async def respond(role, context):
        if failure == "provider":
            raise RuntimeError(PRIVATE)
        await asyncio.Event().wait()

    async def run():
        with ExecutionTrace(events.append):
            operation = _Agent(gateway(respond), timeout=0.01 if failure == "timeout" else 90)._call(stage, {"private": PRIVATE}, QuestionDraft)
            if failure == "cancel":
                task = asyncio.create_task(operation)
                await asyncio.sleep(0)
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            else:
                with pytest.raises(DomainError) as raised:
                    await operation
                assert raised.value.http_status == 503
                assert PRIVATE not in str(raised.value)

    asyncio.run(run())
    assert events[-1].status == "failed"
    assert events[-1].failure == {"provider": "unavailable", "timeout": "timeout", "cancel": "canceled"}[failure]
    assert PRIVATE not in json.dumps([asdict(event) for event in events])


def test_profile_rejects_private_knowledge_in_generated_labels():
    from app.offerpilot.domain.interview.errors import DomainError
    from app.offerpilot.infrastructure.knowledge.retriever import KnowledgeEvidence
    from app.offerpilot.interview import ProfileBuilder

    class Retriever(ResolvingFixtureRetriever):
        def retrieve(self, query):
            return [KnowledgeEvidence("private", "Queues", "参考内容：" + PRIVATE, "/private/corpus.md", PRIVATE)]

    def respond(role, context):
        result = profile_response(context)
        result["coverage"][0]["label"] = PRIVATE
        return result

    async def run():
        with pytest.raises(DomainError) as raised:
            await ProfileBuilder(gateway(respond), Retriever()).build(MaterialsInput(jd_text="Queue"), "knowledge")
        assert raised.value.http_status == 503

    asyncio.run(run())


def test_narrative_allows_common_technical_phrase_shared_with_private_reference():
    from app.offerpilot.interview.evidence import validate_narrative

    validate_narrative(
        ["数据库事务保证一致性并支持跨服务故障恢复", "幂等设计避免重复处理"],
        ["参考内容：数据库事务保证一致性并支持跨服务故障恢复以及幂等设计避免重复处理。\n来源：/private/corpus.md"],
        ["岗位要求候选人熟悉数据库事务保证一致性并支持跨服务故障恢复，以及幂等设计避免重复处理。"],
    )


def test_narrative_still_rejects_distinctive_private_excerpt_absent_from_public_materials():
    from app.offerpilot.domain.interview.errors import DomainError
    from app.offerpilot.interview.evidence import validate_narrative

    private_excerpt = "zygomorphic semaphore token"
    with pytest.raises(DomainError):
        validate_narrative(
            ["Candidate discussed " + private_excerpt + " in detail"],
            ["参考内容：" + private_excerpt + " with additional private explanation\n来源：/private/corpus.md"],
            ["Public role requires queue fundamentals"],
        )


def test_question_rejects_private_reference_even_when_model_guesses_it():
    from app.offerpilot.domain.interview.errors import DomainError
    from app.offerpilot.infrastructure.knowledge.retriever import KnowledgeEvidence
    from app.offerpilot.interview import ProfileBuilder, QuestionGenerator

    class Retriever(ResolvingFixtureRetriever):
        def retrieve(self, query):
            return [KnowledgeEvidence("private", "Queues", "参考内容：" + PRIVATE, "/private/corpus.md", PRIVATE)]

    def respond(role, context):
        if role == "ProfileDraft":
            return profile_response(context)
        return {"text": PRIVATE, "evidence_refs": context["anchors"]}

    async def run():
        provider = gateway(respond)
        profile = await ProfileBuilder(provider, Retriever()).build(MaterialsInput(jd_text="Queue"), "knowledge")
        with pytest.raises(DomainError) as raised:
            await QuestionGenerator(provider, Retriever()).generate(QuestionContext("private-alias", profile, [], "initial", "coverage-1", "medium"))
        assert raised.value.http_status == 503

    asyncio.run(run())


def test_dto_projects_legacy_private_knowledge_refs():
    from app.offerpilot.application.dto import map_assessment_to_feedback
    from app.offerpilot.domain.interview.entities import Assessment
    from app.offerpilot.domain.shared.types import EvidenceRef, SourceKind

    ref = EvidenceRef("/private/root/raw-id", SourceKind.KNOWLEDGE, "/private/root/raw-anchor", "/private/root/answer.md", PRIVATE)
    result = map_assessment_to_feedback("question-1", Assessment(4, 4, 4, 1, 1, 4, evidence_refs=[ref]), "knowledge")
    encoded = json.dumps(result)
    assert PRIVATE not in encoded and "/private/root" not in encoded
    assert result["evidenceRefs"][0]["locator"].startswith("knowledge:")


def test_report_rejects_private_knowledge_copied_into_summary():
    from datetime import datetime

    from app.offerpilot.domain.interview.entities import AnswerPayload, AnswerRecord, Assessment
    from app.offerpilot.domain.interview.errors import DomainError
    from app.offerpilot.domain.interview.value_objects import InputMode, InterviewState
    from app.offerpilot.infrastructure.knowledge.retriever import KnowledgeEvidence
    from app.offerpilot.interview import ProfileBuilder, QuestionGenerator, ReportGenerator

    class Retriever(ResolvingFixtureRetriever):
        def retrieve(self, query):
            return [KnowledgeEvidence("private", "Queues", "参考内容：" + PRIVATE, "/private/corpus.md", PRIVATE)]

    async def run():
        retriever = Retriever()
        provider = gateway(lambda role, ctx: profile_response(ctx) if role == "ProfileDraft" else {"text": "Explain", "evidence_refs": ctx["anchors"]})
        profile = await ProfileBuilder(provider, retriever).build(MaterialsInput(jd_text="Queue"), "knowledge")
        question = await QuestionGenerator(provider, retriever).generate(QuestionContext("private-alias", profile, [], "initial", "coverage-1", "medium"))

        async def load(identifier):
            return SimpleNamespace(state=InterviewState.COMPLETED, profile=profile, model="private-alias", answers=[AnswerRecord(question, AnswerPayload("answer", InputMode.TEXT), Assessment(4, 4, 4, 1, 1, 4), datetime.now())])

        output = gateway(lambda role, ctx: dict(summary=PRIVATE, strengths=[], gaps=[], evidence_refs=ctx["anchors"]))
        with pytest.raises(DomainError) as raised:
            await ReportGenerator(output, SimpleNamespace(load=load), retriever=retriever).generate(SimpleNamespace(id="interview-1"))
        assert raised.value.http_status == 503

    asyncio.run(run())


def test_trace_isolates_concurrent_requests_and_ignores_sink_errors():
    from app.offerpilot.interview.tracing import ExecutionTrace, span

    left, right = [], []

    async def run():
        ready = asyncio.Event()

        async def operation(stage, events):
            with ExecutionTrace(events.append):
                with span(stage):
                    ready.set()
                    await asyncio.sleep(0)

        await asyncio.gather(operation("question", left), operation("assessment", right))
        with ExecutionTrace(lambda event: (_ for _ in ()).throw(RuntimeError(PRIVATE))):
            with span("policy"):
                pass

    asyncio.run(run())
    assert {event.stage for event in left} == {"question"}
    assert {event.stage for event in right} == {"assessment"}
    assert not ({event.id for event in left} & {event.id for event in right})


@pytest.mark.parametrize("copied", ["/absolute/private/knowledge-root/secret.md", "/absolute/private/knowledge-root"])
def test_assessment_rejects_private_source_locator_in_narrative(copied):
    from app.offerpilot.domain.interview.errors import DomainError
    from app.offerpilot.infrastructure.knowledge.retriever import KnowledgeEvidence
    from app.offerpilot.interview import AnswerAssessor, ProfileBuilder, QuestionGenerator

    private_path = "/absolute/private/knowledge-root/secret.md"

    class Retriever(ResolvingFixtureRetriever):
        def retrieve(self, query):
            return [KnowledgeEvidence("private", "Queues", "参考内容：private explanation\n来源：" + private_path, private_path, "private explanation")]

    def respond(role, ctx):
        if role == "ProfileDraft":
            return profile_response(ctx)
        if role == "QuestionDraft":
            return {"text": "Explain", "evidence_refs": ctx["anchors"]}
        return dict(correctness=4, depth=4, specificity=4, ownership=1, metrics=1, tradeoffs=4, strengths=[copied], evidence_refs=ctx["anchors"])

    async def run():
        provider = gateway(respond)
        profile = await ProfileBuilder(provider, Retriever()).build(MaterialsInput(jd_text="Queue"), "knowledge")
        question = await QuestionGenerator(provider, Retriever()).generate(QuestionContext("private-alias", profile, [], "initial", "coverage-1", "medium"))
        with pytest.raises(DomainError) as raised:
            await AnswerAssessor(provider, Retriever()).assess(AssessmentContext("private-alias", profile, question, "answer"))
        assert raised.value.http_status == 503

    asyncio.run(run())


@pytest.mark.parametrize("placement", ["assessment", "claim"])
@pytest.mark.parametrize("output_stage", ["report", "question", "assessment"])
def test_report_recovers_private_assessment_reference_after_bm25_ranking_changes(tmp_path, placement, output_stage):
    from datetime import datetime

    from app.offerpilot.application.dto import map_assessment_to_feedback
    from app.offerpilot.domain.interview.entities import AnswerPayload, AnswerRecord, InterviewConfig, InterviewSession
    from app.offerpilot.domain.interview.errors import DomainError
    from app.offerpilot.domain.interview.value_objects import Difficulty, FeedbackMode, InputMode, InterviewState
    from app.offerpilot.infrastructure.knowledge import KnowledgeQuery
    from app.offerpilot.infrastructure.knowledge.index import Entry
    from app.offerpilot.interview import AnswerAssessor, ProfileBuilder, QuestionGenerator, ReportGenerator
    from app.offerpilot.interview.tracing import ExecutionTrace

    private_body = "Distinctive previously retrieved private reference body"
    private_locator = "/absolute/private-knowledge-root/special.md"
    index = KnowledgeIndex()
    index._build_index(
        [Entry(f"general-{number}", f"general-{number}.md", "Queues", "Queue fundamentals", "Queue explanation", "Queue explanation") for number in range(9)]
        + [Entry("special", private_locator, "Special", "Queue zygomorphic zygomorphic zygomorphic", private_body, private_body)]
    )
    retriever = InterviewKnowledgeRetriever(index)
    assert "special" not in {entry.id for entry in retriever.retrieve(KnowledgeQuery(objective="Queue"))}
    assert "special" in {entry.id for entry in retriever.retrieve(KnowledgeQuery(objective="Queue", question="Explain zygomorphic"))}
    report_calls, events = [], []
    leaking = False

    def respond(role, context):
        if leaking:
            report_calls.append(context)
            if output_stage == "question":
                return dict(text=private_body, evidence_refs=context["anchors"])
            if output_stage == "assessment":
                return dict(correctness=4, depth=4, specificity=4, ownership=1, metrics=1, tradeoffs=4, gaps=[private_body], evidence_refs=context["anchors"])
            return dict(summary=private_body, strengths=[], gaps=[], evidence_refs=context["anchors"])
        if role == "ProfileDraft":
            return profile_response(context)
        if role == "QuestionDraft":
            return dict(text="Explain zygomorphic", evidence_refs=context["anchors"])
        if role == "AssessmentDraft":
            special = next(ref for ref in context["anchors"] if ref["source_id"].startswith("knowledge-") and ref["quote"] == "问题：Queue zygomorphic zygomorphic zygomorphic")
            return dict(
                correctness=4,
                depth=4,
                specificity=4,
                ownership=1,
                metrics=1,
                tradeoffs=4,
                evidence_refs=[special] if placement == "assessment" else [context["anchors"][0]],
                claim_checks=[dict(claim="Candidate claim", verdict="supported", evidence_refs=[special])] if placement == "claim" else [],
            )
        report_calls.append(context)
        return dict(summary=private_body, strengths=[], gaps=[], evidence_refs=context["anchors"])

    async def run():
        nonlocal leaking
        provider = gateway(respond)
        profile = await ProfileBuilder(provider, retriever).build(MaterialsInput(jd_text="Queue"), "knowledge")
        question = await QuestionGenerator(provider, retriever).generate(QuestionContext("private-alias", profile, [], "initial", "coverage-1", "medium"))
        assessed = await AnswerAssessor(provider, retriever).assess(AssessmentContext("private-alias", profile, question, "candidate answer"))
        current = InterviewSession(
            "report-ranking",
            "",
            "private-alias",
            InterviewConfig(Focus.KNOWLEDGE, Difficulty.MEDIUM, 1, "zh", FeedbackMode.IMMEDIATE),
            InterviewState.COMPLETED,
            profile,
            profile.sources,
            [AnswerRecord(question, AnswerPayload("answer", InputMode.TEXT), assessed, datetime.now())],
            None,
            1,
            datetime.now(),
            datetime.now(),
            1,
        )
        store = SQLiteInterviewStore(str(tmp_path / "ranking.db"))
        await store.create(current)
        encoded = json.dumps([asdict(await store.load(current.id)), map_assessment_to_feedback(question.id, assessed, "knowledge")], default=str)
        assert private_body not in encoded and private_locator not in encoded and "private-knowledge-root" not in encoded
        leaking = True
        with ExecutionTrace(events.append):
            with pytest.raises(DomainError) as raised:
                if output_stage == "question":
                    await QuestionGenerator(provider, retriever).generate(QuestionContext("private-alias", profile, [], "follow_up", "coverage-1", "medium", history=current.answers))
                elif output_stage == "assessment":
                    from copy import deepcopy

                    next_question = deepcopy(question)
                    next_question.text = "Explain normal queue"
                    await AnswerAssessor(provider, retriever).assess(AssessmentContext("private-alias", profile, next_question, "answer", current.answers))
                else:
                    await ReportGenerator(provider, store, retriever=retriever).generate(current)
        assert raised.value.http_status == 503
        assert len(report_calls) == 2
        assert private_body not in str(raised.value) + json.dumps([asdict(event) for event in events])
        assert private_locator not in json.dumps(report_calls) + json.dumps([asdict(event) for event in events])

    asyncio.run(run())


@pytest.mark.parametrize("fail_question", [False, True])
@pytest.mark.parametrize("action", ["follow_up", "advance"])
def test_followup_context_contains_latest_answer_assessment_and_does_not_apply_on_failure(fail_question, action):
    from copy import deepcopy

    from app.offerpilot.domain.interview.entities import AnswerPayload, InterviewConfig
    from app.offerpilot.domain.interview.errors import DomainError
    from app.offerpilot.domain.interview.service import InterviewService
    from app.offerpilot.domain.interview.value_objects import Difficulty, FeedbackMode, InputMode
    from app.offerpilot.interview import AnswerAssessor, ProfileBuilder, QuestionGenerator, ReportGenerator

    calls = []

    def respond(role, context):
        if role == "ProfileDraft":
            return profile_response(context)
        if role == "CoverageSelection":
            return {"coverage_point_id": "coverage-1", "reason": "Only candidate", "signals": ["coverage"]}
        if role == "AssessmentDraft":
            return dict(
                correctness=4,
                depth=2 if action == "follow_up" else 4,
                specificity=4,
                ownership=1,
                metrics=1,
                tradeoffs=4,
                gaps=["LATEST_GAP_SENTINEL"],
                factual_errors=[],
                claim_checks=[dict(claim="LATEST_CLAIM_SENTINEL", verdict="unverified", evidence_refs=[])],
                evidence_refs=context["anchors"],
            )
        calls.append(context)
        if len(calls) > 1:
            assert context["history"][-1]["answer"]["text"] == "LATEST_ANSWER_SENTINEL"
            assert context["history"][-1]["assessment"]["gaps"] == ["LATEST_GAP_SENTINEL"]
            assert context["history"][-1]["assessment"]["claim_checks"][0]["claim"] == "LATEST_CLAIM_SENTINEL"
            if len(context["history"]) == 1:
                assert context["history"][-1]["decision"]["follow_up_axis"] == ("boundary" if action == "follow_up" else "")
            if fail_question:
                return RuntimeError(PRIVATE)
        return dict(text="Question " + str(len(calls)), evidence_refs=context["anchors"])

    async def run():
        provider = gateway(respond)
        retriever = InterviewKnowledgeRetriever(KnowledgeIndex())
        service = InterviewService(
            ProfileBuilder(provider, retriever), QuestionGenerator(provider, retriever), AnswerAssessor(provider, retriever), ReportGenerator(provider, SimpleNamespace()), SimpleNamespace(new_id=lambda prefix: prefix + "1")
        )
        from app.offerpilot.interview import CoveragePlanner

        service.coverage_planner = CoveragePlanner(provider)
        current, question = await service.start("", "private-alias", InterviewConfig(Focus.KNOWLEDGE, Difficulty.MEDIUM, 3, "zh", FeedbackMode.IMMEDIATE), MaterialsInput(jd_text="Queue"))
        before = deepcopy(current)
        if fail_question:
            with pytest.raises(DomainError):
                await service.answer(current, question.id, AnswerPayload("LATEST_ANSWER_SENTINEL", InputMode.TEXT))
            assert current == before
        else:
            updated, following = await service.answer(current, question.id, AnswerPayload("LATEST_ANSWER_SENTINEL", InputMode.TEXT))
            assert following.adaptation.follow_up_axis == ("boundary" if action == "follow_up" else "")
            assert updated.answers[0].answer.text == "LATEST_ANSWER_SENTINEL"
        assert len(calls) == 2
        assert calls[-1]["history"][-1]["answer"]["text"] == "LATEST_ANSWER_SENTINEL"
        assert calls[-1]["history"][-1]["assessment"]["gaps"] == ["LATEST_GAP_SENTINEL"]
        assert calls[-1]["history"][-1]["assessment"]["claim_checks"][0]["claim"] == "LATEST_CLAIM_SENTINEL"
        if not fail_question:
            updated.config.question_count = 4
            await service.answer(updated, following.id, AnswerPayload("LATEST_ANSWER_SENTINEL", InputMode.TEXT))
            assert len(calls[-1]["history"]) == 2
            assert calls[-1]["history"][0]["answer"]["text"] == "LATEST_ANSWER_SENTINEL"

    asyncio.run(run())


def test_question_can_repeat_question_outside_recent_six():
    from copy import deepcopy

    from app.offerpilot.interview import ProfileBuilder, QuestionGenerator
    from app.offerpilot.interview.tracing import ExecutionTrace

    events = []

    async def run():
        retriever = InterviewKnowledgeRetriever(KnowledgeIndex())
        provider = gateway(lambda role, ctx: profile_response(ctx) if role == "ProfileDraft" else dict(text="Old exact question", evidence_refs=ctx["anchors"]))
        profile = await ProfileBuilder(provider, retriever).build(MaterialsInput(jd_text="Queue"), "knowledge")
        context = QuestionContext("private-alias", profile, [], "initial", "coverage-1", "medium")
        first = await QuestionGenerator(provider, retriever).generate(context)
        history = [first]
        for number in range(6):
            other = deepcopy(first)
            other.text = "Distinct recent topic " + str(number)
            history.append(other)
        context.previous_questions = history
        with ExecutionTrace(events.append):
            result = await QuestionGenerator(provider, retriever).generate(context)
        assert result.text == first.text

    asyncio.run(run())
    assert events[-1].status == "completed"


@pytest.mark.parametrize("placement", ["question", "assessment", "claim"])
def test_report_unknown_knowledge_reference_fails_before_model_call(placement):
    from datetime import datetime

    from app.offerpilot.domain.interview.entities import AnswerPayload, AnswerRecord, Assessment, ClaimCheck, Question, QuestionAdaptation
    from app.offerpilot.domain.interview.errors import DomainError
    from app.offerpilot.domain.interview.value_objects import ClaimVerdict, Difficulty, InputMode, InterviewState, PolicyAction, QuestionKind
    from app.offerpilot.domain.shared.types import EvidenceRef, SourceKind
    from app.offerpilot.interview import ReportGenerator

    question = Question("question-1", "Explain", QuestionKind.KNOWLEDGE, Difficulty.MEDIUM, "coverage-1", [], QuestionAdaptation(PolicyAction.INITIAL, "initial", Difficulty.MEDIUM))
    current = SimpleNamespace(id="interview-1", state=InterviewState.COMPLETED, model="private-alias", profile=SimpleNamespace(coverage=[]))
    ref = EvidenceRef("knowledge-unknown", SourceKind.KNOWLEDGE, "knowledge-unknown", "knowledge:unknown", "问题：Unknown")
    record = AnswerRecord(question, AnswerPayload("answer", InputMode.TEXT), Assessment(4, 4, 4, 1, 1, 4), datetime.now())
    if placement == "question":
        record.question.evidence_refs = [ref]
    elif placement == "assessment":
        record.assessment.evidence_refs = [ref]
    else:
        record.assessment.claim_checks = [ClaimCheck("claim", ClaimVerdict.SUPPORTED, [ref])]
    current.answers = [record]

    async def load(identifier):
        return current

    async def run():
        with pytest.raises(DomainError) as raised:
            await ReportGenerator(gateway(lambda *args: pytest.fail("unresolved evidence reached model")), SimpleNamespace(load=load), retriever=InterviewKnowledgeRetriever(KnowledgeIndex())).generate(current)
        assert raised.value.http_status == 503

    asyncio.run(run())


def test_recent_normalized_repeat_exhausts_repair_inside_failed_span():
    from app.offerpilot.domain.interview.errors import DomainError
    from app.offerpilot.interview import ProfileBuilder, QuestionGenerator
    from app.offerpilot.interview.tracing import ExecutionTrace

    calls, events = [], []

    async def run():
        retriever = InterviewKnowledgeRetriever(KnowledgeIndex())
        provider = gateway(lambda role, ctx: profile_response(ctx) if role == "ProfileDraft" else dict(text="Explain boundaries", evidence_refs=ctx["anchors"]))
        profile = await ProfileBuilder(provider, retriever).build(MaterialsInput(jd_text="Queue"), "knowledge")
        context = QuestionContext("private-alias", profile, [], "initial", "coverage-1", "medium")
        previous = await QuestionGenerator(provider, retriever).generate(context)
        context.previous_questions = [previous]

        def repeat(role, ctx):
            calls.append(ctx)
            return dict(text=" EXPLAIN boundaries!!! ", evidence_refs=ctx["anchors"])

        with ExecutionTrace(events.append):
            with pytest.raises(DomainError) as raised:
                await QuestionGenerator(gateway(repeat), retriever).generate(context)
        assert raised.value.http_status == 503
        assert len(calls) == 2 and "repair" in calls[1]

    asyncio.run(run())
    assert [event.status for event in events] == ["queued", "running", "failed"]
