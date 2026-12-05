"""Value objects for interview domain."""

from enum import Enum


class InterviewState(str, Enum):
    """Interview state."""

    AWAITING_ANSWER = "awaiting_answer"
    COMPLETED = "completed"


class Focus(str, Enum):
    """Interview focus area."""

    MIXED = "mixed"
    KNOWLEDGE = "knowledge"
    PROJECTS = "projects"


class Difficulty(str, Enum):
    """Question difficulty level."""

    EASY = "easy"
    MEDIUM = "medium"
    HARD = "hard"


class FeedbackMode(str, Enum):
    """Feedback delivery mode."""

    IMMEDIATE = "immediate"
    DEFERRED = "deferred"


class InputMode(str, Enum):
    """Answer input mode."""

    TEXT = "text"
    VOICE = "voice"


class QuestionKind(str, Enum):
    """Question type."""

    KNOWLEDGE = "knowledge"
    PROJECT = "project"
    BEHAVIORAL = "behavioral"
    FOLLOW_UP = "follow_up"
    PREREQUISITE = "prerequisite"


class PolicyAction(str, Enum):
    """Policy decision for next question."""

    INITIAL = "initial"
    PREREQUISITE = "prerequisite"
    FOLLOW_UP = "follow_up"
    ADVANCE = "advance"
    COMPLETE = "complete"


class ClaimVerdict(str, Enum):
    """Claim verification verdict."""

    SUPPORTED = "supported"
    UNVERIFIED = "unverified"
    CONTRADICTED = "contradicted"
    NOT_IN_MATERIAL = "not_in_material"
