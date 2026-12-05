"""LLM agents implementation (stub for now, to be integrated with DeerFlow)."""

import hashlib
import json
from datetime import datetime

from app.offerpilot.domain.interview.entities import (
    Assessment,
    ClaimCheck,
    CoveragePoint,
    InterviewSession,
    JDProfile,
    Profile,
    ProfilePoint,
    Question,
    QuestionAdaptation,
    Report,
    ResumeProfile,
)
from app.offerpilot.domain.interview.ports import (
    AnswerAssessor,
    AssessmentContext,
    MaterialsInput,
    ProfileBuilder,
    QuestionContext,
    QuestionGenerator,
    ReportGenerator,
)
from app.offerpilot.domain.interview.value_objects import (
    ClaimVerdict,
    Difficulty,
    PolicyAction,
    QuestionKind,
)
from app.offerpilot.domain.shared.types import (
    EvidenceRef,
    SourceAnchor,
    SourceCollection,
    SourceDocument,
    SourceKind,
)


class StubProfileBuilder:
    """Stub profile builder (to be replaced with DeerFlow LLM call)."""

    async def build(self, materials: MaterialsInput, focus: str) -> Profile:
        """Extract profile from materials."""
        # Stub implementation - in production, call LLM to extract structured profile
        jd_profile = JDProfile(
            title="Backend Engineer",
            requirements=[
                ProfilePoint(
                    id="req_1",
                    label="Distributed Systems",
                    evidence_refs=[
                        EvidenceRef(
                            source_id="jd_001",
                            kind=SourceKind.JD,
                            anchor_id="anchor_jd_1",
                            locator="requirements[0]",
                            quote=materials.jd_text[:100] if materials.jd_text else "",
                        )
                    ],
                )
            ],
            responsibilities=[],
        )

        resume_profile = ResumeProfile(
            skills=["Go", "Python", "PostgreSQL"],
            projects=[
                ProfilePoint(
                    id="proj_1",
                    label="Payment Gateway",
                    evidence_refs=[
                        EvidenceRef(
                            source_id="resume_001",
                            kind=SourceKind.RESUME,
                            anchor_id="anchor_resume_1",
                            locator="projects[0]",
                            quote=materials.resume_text[:100] if materials.resume_text else "",
                        )
                    ],
                )
            ],
        )

        coverage = [
            CoveragePoint(
                id="coverage_1",
                label="Distributed Systems Experience",
                priority=1,
                evidence_refs=jd_profile.requirements[0].evidence_refs,
            )
        ]

        # Create source collection
        documents = {}
        anchors = {}

        if materials.jd_text:
            doc_id = "jd_001"
            documents[doc_id] = SourceDocument(
                id=doc_id,
                kind=SourceKind.JD,
                name=materials.jd_name or "job_description.txt",
                content=materials.jd_text,
            )
            anchors["anchor_jd_1"] = SourceAnchor(
                id="anchor_jd_1",
                source_id=doc_id,
                kind=SourceKind.JD,
                locator="requirements[0]",
                text=materials.jd_text[:200],
            )

        if materials.resume_text:
            doc_id = "resume_001"
            documents[doc_id] = SourceDocument(
                id=doc_id,
                kind=SourceKind.RESUME,
                name=materials.resume_name or "resume.txt",
                content=materials.resume_text,
            )
            anchors["anchor_resume_1"] = SourceAnchor(
                id="anchor_resume_1",
                source_id=doc_id,
                kind=SourceKind.RESUME,
                locator="projects[0]",
                text=materials.resume_text[:200],
            )

        profile = Profile(
            jd=jd_profile,
            resume=resume_profile,
            coverage=coverage,
        )

        # Attach sources
        profile.sources = SourceCollection(documents=documents, anchors=anchors)

        return profile


class StubQuestionGenerator:
    """Stub question generator (to be replaced with DeerFlow LLM call)."""

    def __init__(self):
        self.question_counter = 0

    async def generate(self, context: QuestionContext) -> Question:
        """Generate interview question."""
        self.question_counter += 1

        # Stub implementation - in production, call LLM with context
        question_id = f"q_{self.question_counter:03d}"

        # Determine question kind based on policy
        kind = QuestionKind.KNOWLEDGE
        if "project" in context.coverage_point_id.lower():
            kind = QuestionKind.PROJECT

        # Find coverage point
        coverage_point = None
        for point in context.profile.coverage:
            if point.id == context.coverage_point_id:
                coverage_point = point
                break

        evidence_refs = coverage_point.evidence_refs if coverage_point else []

        # Generate question text based on context
        if "initial" in context.policy_decision.lower():
            text = f"请描述一下你在 {coverage_point.label if coverage_point else '相关项目'} 方面的经验。"
        elif "prerequisite" in context.policy_decision.lower():
            text = f"让我们先确认一下基础概念：什么是 {coverage_point.label if coverage_point else '相关技术'}？"
        elif "follow_up" in context.policy_decision.lower():
            if "metrics" in context.policy_decision.lower():
                text = "具体的性能指标是多少？QPS 和延迟分别是什么水平？"
            elif "ownership" in context.policy_decision.lower():
                text = "在这个项目中，哪些部分是你个人负责完成的？"
            else:
                text = "能详细说明一下实现细节吗？"
        else:
            text = f"关于 {coverage_point.label if coverage_point else '下一个话题'}，能分享一下你的理解吗？"

        # Determine policy action from decision
        trigger = PolicyAction.INITIAL
        if "prerequisite" in context.policy_decision.lower():
            trigger = PolicyAction.PREREQUISITE
        elif "follow_up" in context.policy_decision.lower():
            trigger = PolicyAction.FOLLOW_UP
        elif "advance" in context.policy_decision.lower():
            trigger = PolicyAction.ADVANCE

        question = Question(
            id=question_id,
            text=text,
            kind=kind,
            difficulty=Difficulty(context.difficulty),
            coverage_point_id=context.coverage_point_id,
            evidence_refs=evidence_refs,
            adaptation=QuestionAdaptation(
                trigger=trigger,
                reason=context.policy_decision,
                difficulty=Difficulty(context.difficulty),
                based_on_question_id=context.previous_questions[-1].id if context.previous_questions else "",
                follow_up_axis="",
                depth=len(context.previous_questions),
            ),
        )

        return question


class StubAnswerAssessor:
    """Stub answer assessor (to be replaced with DeerFlow LLM call)."""

    async def assess(self, context: AssessmentContext) -> Assessment:
        """Assess answer quality."""
        # Stub implementation - in production, call LLM to assess answer
        answer_length = len(context["answer"])

        # Simple heuristic based on answer length
        if answer_length < 50:
            # Too short
            return Assessment(
                correctness=2,
                depth=1,
                specificity=1,
                ownership=1,
                metrics=1,
                tradeoffs=1,
                strengths=[],
                gaps=["回答过于简短，缺少具体细节。"],
                factual_errors=[],
                claim_checks=[],
                evidence_refs=[],
            )
        elif answer_length < 150:
            # Partial answer
            return Assessment(
                correctness=3,
                depth=2,
                specificity=2,
                ownership=2,
                metrics=1,
                tradeoffs=2,
                strengths=["回答了基本问题。"],
                gaps=["缺少量化指标。", "未提及技术决策过程。"],
                factual_errors=[],
                claim_checks=[],
                evidence_refs=[],
            )
        else:
            # Good answer
            return Assessment(
                correctness=4,
                depth=4,
                specificity=4,
                ownership=3,
                metrics=3,
                tradeoffs=3,
                strengths=["回答详细，包含具体案例。", "展现了技术深度。"],
                gaps=["可以补充更多量化数据。"],
                factual_errors=[],
                claim_checks=[
                    ClaimCheck(
                        claim="提到的技术栈与简历一致",
                        verdict=ClaimVerdict.SUPPORTED,
                        evidence_refs=[],
                    )
                ],
                evidence_refs=[],
            )


class StubReportGenerator:
    """Stub report generator (to be replaced with DeerFlow LLM call)."""

    async def generate(self, session: InterviewSession) -> Report:
        """Generate final report."""
        # Calculate overall score
        total_score = 0
        for record in session.answers:
            assessment = record.assessment
            score = (
                assessment.correctness
                + assessment.depth
                + assessment.specificity
                + assessment.ownership
                + assessment.metrics
                + assessment.tradeoffs
            ) / 30 * 100
            total_score += score

        overall_score = int(total_score / len(session.answers)) if session.answers else 0

        # Aggregate strengths and gaps
        all_strengths = []
        all_gaps = []
        for record in session.answers:
            all_strengths.extend(record.assessment.strengths)
            all_gaps.extend(record.assessment.gaps)

        # Deduplicate
        strengths = list(set(all_strengths))[:5]
        gaps = list(set(all_gaps))[:5]

        summary = f"候选人在 {len(session.answers)} 轮面试中展现了技术能力。整体评分 {overall_score}/100。"
        if overall_score >= 70:
            summary += "表现良好，建议进入下一轮。"
        else:
            summary += "建议针对薄弱环节继续练习。"

        return Report(
            profile=session.profile,
            overall_score=overall_score,
            summary=summary,
            strengths=strengths,
            gaps=gaps,
            turns=session.answers,
            evidence_refs=[],
        )


class SimpleIDGenerator:
    """Simple ID generator."""

    def __init__(self):
        self.counters = {}

    def new_id(self, prefix: str) -> str:
        """Generate new ID with prefix."""
        if prefix not in self.counters:
            self.counters[prefix] = 0
        self.counters[prefix] += 1

        # Add timestamp and hash for uniqueness
        timestamp = int(datetime.utcnow().timestamp() * 1000)
        data = f"{prefix}_{self.counters[prefix]}_{timestamp}"
        hash_suffix = hashlib.sha256(data.encode()).hexdigest()[:8]

        return f"{prefix}_{hash_suffix}"
