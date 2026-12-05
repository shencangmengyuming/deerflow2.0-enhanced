"""Repository and agent protocols (ports)."""

from dataclasses import dataclass, field
from typing import Protocol

from app.offerpilot.domain.interview.entities import (
    AnswerRecord,
    Assessment,
    InterviewSession,
    PolicyDecision,
    Profile,
    Question,
    Report,
)


class InterviewRepository(Protocol):
    """Repository for interview sessions."""

    async def create(self, session: InterviewSession) -> None:
        """Create new interview session. Raises ConflictError if ID exists."""
        ...

    async def load(self, interview_id: str) -> InterviewSession:
        """Load session by ID. Raises NotFoundError if missing."""
        ...

    async def save(self, session: InterviewSession, expected_version: int) -> None:
        """Save session with optimistic locking. Raises ConflictError on version mismatch."""
        ...

    async def commit_answer(self, session: InterviewSession, expected_version: int, command_id: str, result: dict) -> None:
        """Atomically publish the versioned session, event and command result."""
        ...

    async def append_answer_event(self, session_id: str, command_id: str, event_type: str, question_id: str) -> None:
        """Append only safe answer lifecycle metadata."""
        ...

    async def list_session_events(self, session_id: str, after: int, limit: int) -> list[dict]:
        """Return ordered public event summaries after the cursor."""
        ...


@dataclass
class MaterialsInput:
    """Input materials for interview."""

    jd_text: str | None = None
    jd_name: str | None = None
    resume_text: str | None = None
    resume_name: str | None = None
    model: str | None = None


@dataclass
class QuestionContext:
    """Context for question generation."""

    model: str
    profile: Profile
    previous_questions: list[Question]
    policy_decision: str
    coverage_point_id: str
    difficulty: str
    decision: PolicyDecision | None = None
    language: str = "zh"
    history: list[AnswerRecord] = field(default_factory=list)


@dataclass
class AssessmentContext:
    """Context for answer assessment."""

    model: str
    profile: Profile
    question: Question
    answer: str
    history: list[AnswerRecord] = field(default_factory=list)


class ProfileBuilder(Protocol):
    """Profile extraction from materials."""

    async def build(self, materials: MaterialsInput, focus: str) -> Profile:
        """Extract profile from JD/resume materials."""
        ...


class QuestionGenerator(Protocol):
    """Question generation agent."""

    async def generate(self, context: QuestionContext) -> Question:
        """Generate next interview question."""
        ...


class AnswerAssessor(Protocol):
    """Answer assessment agent."""

    async def assess(self, context: AssessmentContext) -> Assessment:
        """Assess answer quality."""
        ...


class ReportGenerator(Protocol):
    """Report generation agent."""

    async def generate(self, session: InterviewSession) -> Report:
        """Generate final interview report."""
        ...
