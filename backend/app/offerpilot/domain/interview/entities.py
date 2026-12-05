"""Domain entities for interview."""

from dataclasses import dataclass, field
from datetime import datetime

from app.offerpilot.domain.interview.value_objects import (
    ClaimVerdict,
    Difficulty,
    FeedbackMode,
    Focus,
    InputMode,
    InterviewState,
    PolicyAction,
    QuestionKind,
)
from app.offerpilot.domain.shared.types import EvidenceRef, SourceCollection


@dataclass
class InterviewConfig:
    """Interview configuration."""

    focus: Focus
    difficulty: Difficulty
    question_count: int
    language: str
    feedback_mode: FeedbackMode


@dataclass
class QuestionAdaptation:
    """Question adaptation metadata."""

    trigger: PolicyAction
    reason: str
    difficulty: Difficulty
    based_on_question_id: str = ""
    follow_up_axis: str = ""
    depth: int = 0


@dataclass
class Question:
    """Interview question."""

    id: str
    text: str
    kind: QuestionKind
    difficulty: Difficulty
    coverage_point_id: str
    evidence_refs: list[EvidenceRef]
    adaptation: QuestionAdaptation
    root_id: str = ""


@dataclass
class ClaimCheck:
    """Claim verification."""

    claim: str
    verdict: ClaimVerdict
    evidence_refs: list[EvidenceRef]


@dataclass
class Assessment:
    """Answer assessment."""

    correctness: int  # 0-5
    depth: int  # 0-5
    specificity: int  # 0-5
    ownership: int  # 0-5
    metrics: int  # 0-5
    tradeoffs: int  # 0-5
    strengths: list[str] = field(default_factory=list)
    gaps: list[str] = field(default_factory=list)
    factual_errors: list[str] = field(default_factory=list)
    claim_checks: list[ClaimCheck] = field(default_factory=list)
    evidence_refs: list[EvidenceRef] = field(default_factory=list)


@dataclass
class AnswerPayload:
    """Answer submission payload."""

    text: str
    input_mode: InputMode
    duration_ms: int = 0


@dataclass
class AnswerRecord:
    """Completed question-answer-assessment record."""

    question: Question
    answer: AnswerPayload
    assessment: Assessment
    assessed_at: datetime
    decision: "PolicyDecision | None" = None


@dataclass
class ProfilePoint:
    """JD/Resume profile point."""

    id: str
    label: str
    evidence_refs: list[EvidenceRef]


@dataclass
class JDProfile:
    """Job description profile."""

    title: str
    requirements: list[ProfilePoint]
    responsibilities: list[ProfilePoint]


@dataclass
class ResumeProfile:
    """Resume profile."""

    skills: list[str]
    projects: list[ProfilePoint]


@dataclass
class CoveragePoint:
    """Coverage point to be explored."""

    id: str
    label: str
    priority: int
    evidence_refs: list[EvidenceRef]
    area: Focus | None = None


@dataclass
class Profile:
    """Candidate profile."""

    jd: JDProfile
    resume: ResumeProfile
    coverage: list[CoveragePoint]
    sources: SourceCollection | None = None


@dataclass
class PolicyDecision:
    action: PolicyAction
    reason: str
    difficulty: Difficulty
    coverage_point_id: str
    root_id: str = ""
    follow_up_axis: str = ""
    follow_up_depth: int = 0


@dataclass
class Progress:
    """Interview progress."""

    answered: int
    total: int
    current: int


@dataclass
class Report:
    """Interview final report."""

    profile: Profile
    overall_score: int
    summary: str
    strengths: list[str]
    gaps: list[str]
    turns: list[AnswerRecord]
    evidence_refs: list[EvidenceRef]


@dataclass
class InterviewSession:
    """Interview aggregate root."""

    id: str
    client_session_id: str
    model: str
    config: InterviewConfig
    state: InterviewState
    profile: Profile
    sources: SourceCollection
    answers: list[AnswerRecord]
    current_question: Question | None
    coverage_cursor: int
    started_at: datetime
    completed_at: datetime | None
    version: int
    report: dict | None = None

    def apply_answer(
        self,
        answer: AnswerPayload,
        assessment: Assessment,
        next_question: Question | None,
    ) -> None:
        """Apply answer, update state, increment version."""
        if self.current_question is None:
            raise ValueError("No current question")

        self.answers.append(
            AnswerRecord(
                question=self.current_question,
                answer=answer,
                assessment=assessment,
                assessed_at=datetime.utcnow(),
            )
        )
        self.current_question = next_question

        if next_question is None:
            self.state = InterviewState.COMPLETED
            self.completed_at = datetime.utcnow()

        self.version += 1

    def progress(self) -> Progress:
        """Calculate current progress."""
        return Progress(
            answered=len(self.answers),
            total=self.config.question_count,
            current=len(self.answers) + 1,
        )
