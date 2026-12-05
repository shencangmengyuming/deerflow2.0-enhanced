"""Data Transfer Objects for API requests and responses."""

from dataclasses import dataclass, replace
from math import floor
from typing import Any

from app.offerpilot.domain.interview.entities import (
    Assessment,
    Progress,
    Question,
)
from app.offerpilot.domain.interview.errors import DomainError
from app.offerpilot.domain.shared.types import EvidenceRef, SourceKind
from app.offerpilot.interview.evidence import _MARKERS, public_ref, validate_narrative


@dataclass
class StartRequest:
    """Start interview request."""

    action: str
    client_session_id: str | None
    model: str | None
    config: dict
    materials: dict


@dataclass
class StartResponse:
    """Start interview response."""

    interview_id: str
    state: str
    profile: dict
    question: dict
    progress: dict


@dataclass
class AnswerRequest:
    """Answer question request."""

    action: str
    interview_id: str
    question_id: str
    client_answer_id: str
    answer: dict


@dataclass
class AnswerResponse:
    """Answer question response."""

    interview_id: str
    state: str
    feedback: dict
    next_question: dict | None
    progress: dict
    report_ready: bool


@dataclass
class ReportRequest:
    """Generate report request."""

    action: str
    interview_id: str


@dataclass
class ReportResponse:
    """Generate report response."""

    interview_id: str
    state: str
    report: dict


def question_focus(question: Question) -> str:
    return "project" if question.kind.value == "project" or any(ref.kind.value == "resume" for ref in question.evidence_refs) else "knowledge"


def _unique(values) -> list[str]:
    return list(dict.fromkeys(value.strip() for value in values if value.strip()))


def _public_text(value, refs) -> str:
    try:
        private_context = [ref.quote + "\n来源：" + ref.locator for ref in refs if ref.kind.value == "knowledge" and any(marker in ref.quote.lower() for marker in _MARKERS)]
        validate_narrative([value], private_context)
    except DomainError:
        return ""
    return value.strip()


def _public_narratives(values, refs) -> list[str]:
    return _unique(_public_text(value, refs) for value in values or [])


def _reason(adaptation) -> str:
    if adaptation.trigger.value == "prerequisite":
        return "上一轮存在事实或前置理解问题，先核对基础原理。"
    if adaptation.trigger.value == "advance":
        return "当前覆盖点已完成，切换到尚未覆盖的岗位或项目能力。"
    return {
        "ownership": "上一轮没有讲清个人职责边界，继续核对本人贡献。",
        "metrics": "上一轮缺少指标、基线或测量口径，继续追问可验证数据。",
        "tradeoff": "上一轮缺少备选方案与代价分析，继续追问技术取舍。",
        "verification": "上一轮回答与简历材料存在冲突，继续核对陈述和证据边界。",
        "principle": "上一轮没有讲清核心机制，继续追问原理与因果链。",
        "boundary": "上一轮缺少适用前提或失效边界，继续追问约束条件。",
        "example": "上一轮缺少具体场景，继续追问输入、过程、输出与验证方式。",
    }.get(adaptation.follow_up_axis, "上一轮回答仍不够具体，继续追问可核验细节。")


def map_evidence_refs(refs) -> list[dict]:
    labels = {"jd": "JD 要求", "resume": "简历项目", "knowledge": "知识库"}
    result = []
    for ref in map(public_ref, refs):
        value = {"id": ref.anchor_id, "source": ref.kind.value, "label": f"{labels.get(ref.kind.value, ref.kind.value)} · {ref.source_id}"}
        if ref.quote:
            value["excerpt"] = ref.quote
        if ref.locator:
            value["locator"] = ref.locator
        result.append(value)
    return result


def map_question_to_dict(question: Question, index: int, profile=None, privacy_refs=()) -> dict:
    """Map Question entity to API response dict."""
    focus = question_focus(question)
    kind = "opening"

    if question.adaptation.trigger.value == "follow_up":
        kind = "follow_up"
    elif question.adaptation.trigger.value == "prerequisite":
        kind = "verification"

    adaptation = None
    if question.adaptation.trigger.value != "initial":
        strategy = "switch_topic"
        if question.adaptation.trigger.value == "follow_up":
            strategy = "deepen"
            if focus == "project" and question.adaptation.follow_up_axis == "ownership":
                strategy = "verify_resume"
        elif question.adaptation.trigger.value == "prerequisite":
            strategy = "challenge"

        adaptation = {
            "strategy": strategy,
            "basedOn": _reason(question.adaptation),
        }

    topic = question.coverage_point_id
    if profile:
        point = next((point for point in profile.coverage if point.id == question.coverage_point_id), None)
        if point:
            topic = public_ref(point.evidence_refs[0]).quote if point.evidence_refs and point.evidence_refs[0].kind.value == "knowledge" else point.label
            if not _public_text(topic, ()):
                topic = public_ref(EvidenceRef("", SourceKind.KNOWLEDGE, "", "", topic)).quote
    if (not topic or topic == question.coverage_point_id) and question.evidence_refs:
        topic = public_ref(question.evidence_refs[0]).quote
    topic = topic.strip()
    refs = [*privacy_refs, *question.evidence_refs]
    text = _public_text(question.text, refs)
    if not text:
        text = next((public_ref(ref).quote for ref in question.evidence_refs if ref.kind.value == "knowledge"), "当前问题内容已隐藏。")
    result = {
        "id": question.id,
        "index": max(1, index),
        "text": text,
        "kind": kind,
        "focus": focus,
        "topic": topic if len(topic) <= 90 else topic[:90] + "...",
        "difficulty": question.difficulty.value,
        "depth": question.adaptation.depth,
        "maxDepth": 2,
        "evidenceRefs": map_evidence_refs(question.evidence_refs),
    }
    if question.adaptation.based_on_question_id:
        result["parentQuestionId"] = question.adaptation.based_on_question_id
    if adaptation:
        result["adaptation"] = adaptation
    return result


def map_progress_to_dict(progress: Progress) -> dict:
    """Map Progress to API response dict."""
    percent = 0
    if progress.total > 0:
        percent = floor(progress.answered / progress.total * 100 + 0.5)
    return {
        "answered": progress.answered,
        "target": progress.total,
        "current": progress.current,
        "percent": min(percent, 100),
    }


def map_assessment_to_feedback(question_id: str, assessment: Assessment, focus: str, deferred: bool = False, privacy_refs=()) -> dict:
    """Map Assessment to feedback dict."""
    if deferred:
        return {
            "questionId": question_id,
            "deferred": True,
            "score": 0,
            "verdict": "deferred",
            "summary": "本轮反馈已延迟至最终报告。",
            "strengths": [],
            "gaps": [],
            "claimChecks": [],
            "coachTip": "",
            "knowledgeVerdict": "deferred",
        }

    refs = [*privacy_refs, *assessment.evidence_refs, *(ref for check in assessment.claim_checks for ref in check.evidence_refs)]
    assessment = replace(
        assessment,
        strengths=_public_narratives(assessment.strengths, refs),
        gaps=_public_narratives(assessment.gaps, refs),
        factual_errors=_public_narratives(assessment.factual_errors, refs),
        claim_checks=[check for check in assessment.claim_checks if _public_text(check.claim, refs)],
    )
    # Calculate score based on focus
    if focus == "knowledge":
        total = assessment.correctness + assessment.depth + assessment.specificity + assessment.tradeoffs
        score = floor(total / 20 * 100 + 0.5)
    else:
        total = assessment.correctness + assessment.depth + assessment.specificity + assessment.ownership + assessment.metrics + assessment.tradeoffs
        score = floor(total / 30 * 100 + 0.5)

    verdict = "weak"
    if score >= 80:
        verdict = "strong"
    elif score >= 55:
        verdict = "partial"

    knowledge_verdict = "not_applicable"
    if focus == "knowledge":
        if assessment.correctness >= 4:
            knowledge_verdict = "correct"
        elif assessment.correctness >= 2:
            knowledge_verdict = "partial"
        else:
            knowledge_verdict = "incorrect"

    coach_tip = "用结论、证据、个人动作、指标口径和方案取舍重新组织回答。"
    if assessment.gaps:
        coach_tip = assessment.gaps[0]

    summary = ""
    if assessment.factual_errors:
        summary = "本轮存在需要纠正的事实或前置理解。"
    elif assessment.gaps:
        summary = assessment.gaps[0]
    elif assessment.strengths:
        summary = assessment.strengths[0]
    if not summary:
        summary = "本轮评估已完成。"

    correction = ""
    if assessment.factual_errors:
        correction = "；".join(assessment.factual_errors)

    result = {
        "questionId": question_id,
        "score": score,
        "verdict": verdict,
        "summary": summary,
        "strengths": assessment.strengths or [],
        "gaps": assessment.gaps or [],
        "claimChecks": [
            {
                "claim": check.claim,
                "verdict": check.verdict.value,
                "evidenceRefs": [public_ref(ref).anchor_id for ref in check.evidence_refs],
            }
            for check in assessment.claim_checks
        ],
        "coachTip": coach_tip,
        "knowledgeVerdict": knowledge_verdict,
    }
    if correction:
        result["correction"] = correction
    if assessment.evidence_refs:
        result["evidenceRefs"] = map_evidence_refs(assessment.evidence_refs)
    return result


def map_profile_to_dict(profile: Any) -> dict:
    """Map Profile to API response dict."""
    result = {"topics": _unique([point.label for point in [*profile.jd.requirements, *profile.jd.responsibilities]] + profile.resume.skills), "projects": _unique(point.label for point in profile.resume.projects)}
    if profile.jd.title:
        result["targetRole"] = profile.jd.title
    return result


def _dimension_includes(key: str, question: Question) -> bool:
    if key == "knowledge_depth":
        return question_focus(question) == "knowledge"
    if key in {"project_depth", "ownership"}:
        return question_focus(question) == "project"
    if key == "jd_fit":
        return any(ref.kind.value == "jd" for ref in question.evidence_refs)
    return True


def map_report_to_dict(interview_id: str, report) -> dict:
    """Go's deterministic aggregate projection; no model-owned readiness."""
    turns = report.turns
    profile = report.profile
    privacy_refs = [*report.evidence_refs]
    for point in [*profile.jd.requirements, *profile.jd.responsibilities, *profile.resume.projects, *profile.coverage]:
        privacy_refs.extend(point.evidence_refs)
    for turn in turns:
        privacy_refs.extend([*turn.question.evidence_refs, *turn.assessment.evidence_refs, *(ref for check in turn.assessment.claim_checks for ref in check.evidence_refs)])
    specs = [
        ("knowledge_depth", "知识深度", lambda a: (a.correctness + a.depth) / 2),
        ("project_depth", "项目深度", lambda a: (a.depth + a.specificity) / 2),
        ("ownership", "个人贡献", lambda a: a.ownership),
        ("tradeoffs", "方案取舍", lambda a: a.tradeoffs),
        ("communication", "表达清晰度", lambda a: a.specificity),
        ("jd_fit", "岗位匹配", lambda a: (a.correctness + a.specificity) / 2),
    ]
    dimensions = []
    for key, label, value in specs:
        records = [turn for turn in turns if _dimension_includes(key, turn.question)]
        count = len(records)
        score = floor(sum(value(turn.assessment) for turn in records) / count * 20 + 0.5) if count else 0
        evidence = _unique(item for turn in records for item in turn.assessment.strengths + (turn.assessment.gaps if key in {"jd_fit", "project_depth"} else []))[:3]
        evidence = _public_narratives(evidence, privacy_refs)
        dimensions.append(
            {
                "key": key,
                "label": label,
                "score": score,
                "assessed": count > 0,
                "sampleCount": count,
                "summary": f"基于 {count} 轮对应题型的结构化评估聚合，得分 {score}/100。" if count else "本轮没有覆盖该能力，未评估，不计为 0 分。",
                "evidence": evidence,
            }
        )

    def records_for(refs):
        ids = {ref.anchor_id for ref in refs}
        return [turn for turn in turns if any(ref.anchor_id in ids for ref in turn.question.evidence_refs)]

    merged = {}
    for point in [*profile.jd.requirements, *profile.jd.responsibilities]:
        key = " ".join(point.label.lower().split())
        if key:
            label, refs = merged.setdefault(key, (point.label, []))
            refs.extend(point.evidence_refs)
    jd_coverage = []
    for label, refs in merged.values():
        records = records_for(refs)
        score = floor(sum(map_assessment_to_feedback("", turn.assessment, question_focus(turn.question))["score"] for turn in records) / len(records) + 0.5) if records else 0
        covered = score >= 70 and all(turn.assessment.correctness > 2 and not turn.assessment.factual_errors for turn in records)
        jd_coverage.append({"requirement": _public_text(label, privacy_refs) or "JD 要求", "status": "covered" if records and covered else "partial" if records else "missing", "evidence": [turn.question.id for turn in records]})
    project_coverage = []
    for project in profile.resume.projects:
        records = records_for(project.evidence_refs)
        project_coverage.append({"project": project.label, "depth": len(records), "risks": _public_narratives(_unique(gap for turn in records for gap in turn.assessment.gaps), privacy_refs)})
    has_jd, has_projects = bool(jd_coverage), bool(profile.resume.projects)
    knowledge_count = sum(question_focus(turn.question) == "knowledge" for turn in turns)
    project_count = len(turns) - knowledge_count
    complete = (not has_jd or sum(item["status"] == "covered" for item in jd_coverage) >= min(2, len(jd_coverage))) and (not has_projects or any(item["depth"] >= 2 for item in project_coverage))
    complete = complete and (knowledge_count >= 2 and project_count >= 2 if has_jd and has_projects else knowledge_count >= 3 if has_jd or not has_projects else project_count >= 3)
    critical = any(turn.assessment.factual_errors or any(check.verdict.value == "contradicted" for check in turn.assessment.claim_checks) for turn in turns)
    readiness = "not_ready" if report.overall_score < 55 or not turns else "ready" if len(turns) >= 4 and report.overall_score >= 75 and complete and not critical else "borderline"
    public_gaps = _public_narratives(report.gaps, privacy_refs)
    return {
        "interviewId": interview_id,
        "state": "completed",
        "overallScore": report.overall_score,
        "readiness": readiness,
        "summary": _public_text(report.summary, privacy_refs) or "本轮面试已完成，报告仅展示可公开且有证据支持的结论。",
        "dimensions": dimensions,
        "strengths": _public_narratives(report.strengths, privacy_refs),
        "risks": public_gaps,
        "jdCoverage": jd_coverage,
        "projectCoverage": project_coverage,
        "turns": [
            {
                "question": map_question_to_dict(turn.question, index + 1, profile, privacy_refs),
                "answer": turn.answer.text,
                "feedback": map_assessment_to_feedback(turn.question.id, turn.assessment, question_focus(turn.question), privacy_refs=privacy_refs),
            }
            for index, turn in enumerate(turns)
        ],
        "nextDrills": public_gaps or ["针对本轮证据重答一遍，并补足个人职责、测量口径与取舍。"],
    }
