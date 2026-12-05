"""Strict Go matcher fields; semantic bounds are checked before one repair."""

from pydantic import BaseModel, ConfigDict, Field

from app.offerpilot.api.errors import StrictRequestModel


class MatchRequest(StrictRequestModel):
    jd: str = ""
    resume: str = ""


class MatchModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, populate_by_name=True)


class ScoreBreakdown(MatchModel):
    must_have: int = Field(alias="mustHave")
    responsibilities: int
    evidence_quality: int = Field(alias="evidenceQuality")
    bonus: int


class MatchEvidence(MatchModel):
    requirement: str
    resume_evidence: str = Field(alias="resumeEvidence")
    verdict: str


class MatchResult(MatchModel):
    score: int
    matched: list[str]
    missing: list[str]
    suggestions: list[str]
    level: str
    focus: list[str]
    summary: str
    breakdown: ScoreBreakdown
    evidence: list[MatchEvidence]
    agent: str = ""
    trace_id: str = Field(default="", alias="traceId")
    trace_ids: list[str] = Field(default_factory=list, alias="traceIds")
