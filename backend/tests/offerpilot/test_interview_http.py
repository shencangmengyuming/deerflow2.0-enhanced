"""Go HTTP public projections and shared action validation, without provider I/O."""

import asyncio
from dataclasses import replace

import pytest

from app.offerpilot.api.dependencies import OfferPilotServices
from app.offerpilot.application.dto import StartResponse, map_assessment_to_feedback, map_profile_to_dict, map_progress_to_dict, map_question_to_dict
from app.offerpilot.domain.interview.entities import ProfilePoint, Progress
from app.offerpilot.domain.interview.value_objects import PolicyAction
from app.offerpilot.domain.shared.types import EvidenceRef, SourceKind

from .test_interview_policy import assessment, session


class Actions:
    async def start(self, request):
        return StartResponse("interview-1", "questioning", {"topics": [], "projects": []}, {"id": "question-1", "text": "中文问题"}, {"answered": 0, "target": 1, "current": 1, "percent": 0})


def install(app, use_cases, **settings):
    config = app.state.settings.model_copy(update=settings)
    app.state.offerpilot_services = OfferPilotServices(settings=config, interview_use_cases=use_cases, session_store=app.state.session_store)
    app.state.interview_use_cases = use_cases


@pytest.mark.parametrize("path", ["/api/interview", "/api/v1/interview"])
def test_go_post_aliases(offerpilot_app, offerpilot_client, path):
    install(offerpilot_app, Actions())
    response = offerpilot_client.post(path, json={"action": "start", "materials": {"resume": {"text": "private"}}})
    assert response.status_code == 200
    assert response.json() == {
        "interviewId": "interview-1",
        "state": "questioning",
        "profile": {"topics": [], "projects": []},
        "question": {"id": "question-1", "text": "中文问题"},
        "progress": {"answered": 0, "target": 1, "current": 1, "percent": 0},
    }


def test_go_question_omits_empty_fields_and_uses_public_topic():
    current = session()
    question = current.current_question
    question.evidence_refs = [EvidenceRef("jd", SourceKind.JD, "jd-1", "segment:1", "Explain queue ordering")]
    actual = map_question_to_dict(question, 0)
    assert actual == {
        "id": "question-1",
        "index": 1,
        "text": question.text,
        "kind": "opening",
        "focus": "knowledge",
        "topic": "Explain queue ordering",
        "difficulty": "medium",
        "depth": 0,
        "maxDepth": 2,
        "evidenceRefs": [{"id": "jd-1", "source": "jd", "label": "JD 要求 · jd", "excerpt": "Explain queue ordering", "locator": "segment:1"}],
    }


@pytest.mark.parametrize(
    "topic,expected",
    [("  Queue \t\n", "Queue"), ("x" * 90, "x" * 90), ("x" * 91, "x" * 90 + "..."), ("界🙂" * 45, "界🙂" * 45), ("界🙂" * 45 + "尾", "界🙂" * 45 + "...")],
)
def test_question_topic_matches_go_trimmed_rune_truncation(topic, expected):
    current = session()
    current.profile.coverage[0].label = topic
    assert map_question_to_dict(current.current_question, 1, current.profile)["topic"] == expected


def test_adaptation_reason_is_fixed_public_text_not_internal_reason():
    question = session().current_question
    question.adaptation = replace(question.adaptation, trigger=PolicyAction.FOLLOW_UP, reason="PRIVATE_REASON", follow_up_axis="ownership")
    actual = map_question_to_dict(question, 2)
    assert actual["adaptation"] == {"strategy": "deepen", "basedOn": "上一轮没有讲清个人职责边界，继续核对本人贡献。"}


def test_go_feedback_score_rounding_and_summary_priority():
    value = assessment(correctness=3, depth=2, specificity=2, tradeoffs=2, strengths=["strength"], gaps=["gap"], factual_errors=["wrong"])
    actual = map_assessment_to_feedback("q", value, "knowledge")
    assert actual == {
        "questionId": "q",
        "score": 45,
        "verdict": "weak",
        "summary": "本轮存在需要纠正的事实或前置理解。",
        "strengths": ["strength"],
        "gaps": ["gap"],
        "claimChecks": [],
        "coachTip": "gap",
        "knowledgeVerdict": "partial",
        "correction": "wrong",
    }
    assert map_progress_to_dict(Progress(1, 8, 2))["percent"] == 13


def test_go_deferred_feedback_includes_zero_score():
    actual = map_assessment_to_feedback("q", assessment(), "knowledge", True)
    assert actual == {"questionId": "q", "deferred": True, "score": 0, "verdict": "deferred", "summary": "本轮反馈已延迟至最终报告。", "strengths": [], "gaps": [], "claimChecks": [], "coachTip": "", "knowledgeVerdict": "deferred"}


def test_profile_deduplicates_without_arbitrary_truncation_or_empty_optionals():
    profile = session().profile
    profile.jd.title = ""
    profile.jd.requirements = [ProfilePoint(str(i), f" Topic {i} ", []) for i in range(12)]
    profile.resume.skills = ["Topic 0", " extra ", ""]
    profile.resume.projects = [ProfilePoint(str(i), f"Project {i}", []) for i in range(6)]
    assert map_profile_to_dict(profile) == {"topics": [*[f"Topic {i}" for i in range(12)], "extra"], "projects": [f"Project {i}" for i in range(6)]}


@pytest.mark.parametrize("payload", [{"action": "PRIVATE_ACTION"}, {"action": "start", "unexpected": "secret"}, {"action": "start", "config": {"focus": "invalid"}}, {"action": "answer", "answer": []}])
def test_invalid_request_has_stable_public_error(offerpilot_app, offerpilot_client, payload):
    install(offerpilot_app, Actions())
    response = offerpilot_client.post("/api/interview", json=payload)
    assert response.status_code == 400
    assert set(response.json()) == {"error"}
    assert "PRIVATE_ACTION" not in response.text


def test_body_limit_applies_before_decode(offerpilot_app, offerpilot_client):
    install(offerpilot_app, Actions(), offerpilot_max_interview_bytes=32)
    response = offerpilot_client.post("/api/interview", content=b"x" * 33)
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "body_too_large"


def test_missing_canonical_services_returns_unavailable(offerpilot_app, offerpilot_client):
    offerpilot_app.state.offerpilot_services = OfferPilotServices()
    response = offerpilot_client.post("/api/interview", json={"action": "start"})
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "unavailable"


def test_report_public_aggregates_real_completed_turns(tmp_path):
    from app.offerpilot.application.dto import ReportRequest
    from app.offerpilot.domain.interview.entities import Report

    from .test_answer_idempotency import answer_request, fixture_at

    async def run():
        use_cases, _ = await fixture_at(tmp_path / "report.db")
        current = await use_cases.repository.load("interview-1")
        ref = EvidenceRef("jd", SourceKind.JD, "jd-1", "segment:1", "Queue")
        current.profile.jd.requirements = [ProfilePoint("req-1", "Queue", [ref])]
        current.current_question.evidence_refs = [ref]
        current.version += 1
        await use_cases.repository.save(current, 1)
        await use_cases.answer(answer_request())

        class Reports:
            async def generate(self, current):
                return Report(current.profile, 80, "Summary", ["Strength"], ["Drill"], current.answers, [])

        use_cases.service.report_generator = Reports()
        report = (await use_cases.report(ReportRequest("report", "interview-1"))).report
        assert report["readiness"] == "borderline"
        assert report["nextDrills"] == ["Drill"]
        assert len(report["dimensions"]) == 6
        assert report["dimensions"][0] == {"key": "knowledge_depth", "label": "知识深度", "score": 80, "assessed": True, "sampleCount": 1, "summary": "基于 1 轮对应题型的结构化评估聚合，得分 80/100。", "evidence": ["Explained tradeoffs"]}
        assert report["dimensions"][1]["assessed"] is False
        assert report["jdCoverage"] == [{"requirement": "Queue", "status": "covered", "evidence": ["question-1"]}]

    asyncio.run(run())


def test_legacy_question_and_feedback_hide_private_knowledge_narrative():
    ref = EvidenceRef("knowledge", SourceKind.KNOWLEDGE, "legacy", "/private/notes.md", "问题：Explain Queue\n参考答案：PRIVATE_KNOWLEDGE_REFERENCE")
    question = session().current_question
    question.evidence_refs = [ref]
    question.text = "PRIVATE_KNOWLEDGE_REFERENCE"
    value = assessment(strengths=["PRIVATE_KNOWLEDGE_REFERENCE", "Safe"], gaps=["PRIVATE_KNOWLEDGE_REFERENCE"], evidence_refs=[ref])
    actual = [map_question_to_dict(question, 1), map_assessment_to_feedback("q", value, "knowledge")]
    import json

    assert "PRIVATE_KNOWLEDGE_REFERENCE" not in json.dumps(actual)
    assert "/private/" not in json.dumps(actual)
    assert actual[0]["text"] == "问题：Explain Queue"
    assert actual[1]["strengths"] == ["Safe"]


@pytest.mark.parametrize(
    "config,field,message",
    [
        ({"focus": "bad"}, "config.focus", "must be mixed, knowledge, or projects"),
        ({"questionCount": -1}, "config.questionCount", "must be between 1 and 20"),
        ({"feedbackMode": "bad"}, "config.feedbackMode", "must be immediate or deferred"),
    ],
)
def test_go_semantic_validation_has_field_error(offerpilot_app, offerpilot_client, config, field, message):
    install(offerpilot_app, Actions())
    response = offerpilot_client.post("/api/interview", json={"action": "start", "config": config})
    assert response.status_code == 400
    assert response.json() == {"error": {"code": "validation_error", "message": message, "field": field, "retryable": False}}


def test_report_redacts_cross_anchor_content_without_dropping_readiness_risk():
    import json
    from datetime import datetime

    from app.offerpilot.application.dto import map_report_to_dict
    from app.offerpilot.domain.interview.entities import AnswerPayload, AnswerRecord, ClaimCheck, Report
    from app.offerpilot.domain.interview.value_objects import ClaimVerdict, InputMode, QuestionKind

    current = session()
    first = EvidenceRef("one", SourceKind.KNOWLEDGE, "one", "question-block", "问题：Explain Queue\n参考答案：FIRST_PRIVATE_REFERENCE")
    second = EvidenceRef("two", SourceKind.KNOWLEDGE, "two", "question-block", "问题：Explain Cache\n参考答案：SECOND_PRIVATE_REFERENCE")
    project = EvidenceRef("resume", SourceKind.RESUME, "project", "segment:1", "OfferPilot")
    current.profile.jd.requirements = [ProfilePoint("one", "Queue", [first]), ProfilePoint("two", "Cache", [second])]
    current.profile.resume.projects = [ProfilePoint("project", "OfferPilot", [project])]
    records = []
    for index, refs in enumerate(([first], [second], [project], [project])):
        q = replace(current.current_question, id=f"q{index}", evidence_refs=refs, text="SECOND_PRIVATE_REFERENCE" if index == 0 else "Safe", kind=QuestionKind.PROJECT if index > 1 else QuestionKind.KNOWLEDGE)
        a = assessment(
            strengths=["Safe strength"], claim_checks=[ClaimCheck("参考答案：FIRST_PRIVATE_REFERENCE", ClaimVerdict.CONTRADICTED, [first])] if index == 0 else [], gaps=["SECOND_PRIVATE_REFERENCE"] if index == 2 else [], evidence_refs=refs
        )
        records.append(AnswerRecord(q, AnswerPayload("Candidate", InputMode.TEXT), a, datetime.now()))
    report = Report(current.profile, 95, "参考答案：FIRST_PRIVATE_REFERENCE", ["SECOND_PRIVATE_REFERENCE"], ["FIRST_PRIVATE_REFERENCE"], records, [first])
    result = map_report_to_dict("i", report)
    encoded = json.dumps(result, ensure_ascii=False)
    assert "PRIVATE_REFERENCE" not in encoded and "参考答案" not in encoded
    assert result["readiness"] == "borderline"
    assert result["strengths"] == [] and result["risks"] == []
    assert result["turns"][0]["question"]["text"] == "问题：Explain Queue"


def test_completed_answer_progress_has_zero_current(offerpilot_app, offerpilot_client, tmp_path):
    from .test_answer_idempotency import fixture_at

    use_cases, _ = asyncio.run(fixture_at(tmp_path / "current.db"))
    install(offerpilot_app, use_cases)
    payload = {"action": "answer", "interviewId": "interview-1", "questionId": "question-1", "clientAnswerId": "a", "answer": {"text": "Answer"}}
    response = offerpilot_client.post("/api/interview", json=payload)
    assert response.status_code == 200
    assert response.json()["progress"] == {"answered": 1, "target": 1, "current": 0, "percent": 100}


def test_knowledge_coverage_label_cannot_expose_private_reference():
    current = session()
    current.profile.coverage[0].label = "问题：Queue\n参考答案：SECRET_LABEL_REFERENCE"
    assert map_question_to_dict(current.current_question, 1, current.profile)["topic"] == "问题：Queue"


def test_public_knowledge_question_is_usable_in_feedback_narrative():
    from app.offerpilot.interview.evidence import public_ref

    ref = public_ref(EvidenceRef("k", SourceKind.KNOWLEDGE, "k", "/private/k.md", "问题：Explain Queue ordering\n参考答案：private secret"))
    actual = map_assessment_to_feedback("q", assessment(strengths=["Explained Explain Queue ordering clearly"], evidence_refs=[ref]), "knowledge")
    assert actual["strengths"] == ["Explained Explain Queue ordering clearly"]
