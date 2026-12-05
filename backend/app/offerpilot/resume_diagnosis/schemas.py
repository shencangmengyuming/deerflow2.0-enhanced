"""Typed resume inputs and Go-compatible structured diagnosis results."""

from pydantic import BaseModel, ConfigDict, Field

from app.offerpilot.api.errors import StrictRequestModel


class ResumeDiagnosisRequest(StrictRequestModel):
    content: str = ""
    images: list[str] = Field(default_factory=list)


class DiagnosisModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, populate_by_name=True)


class SectionDiagnosis(DiagnosisModel):
    section: str
    score: int
    evidence: list[str]
    issues: list[str]
    suggestions: list[str]
    rewrite: str


class LayoutAssessment(DiagnosisModel):
    score: int
    summary: str
    issues: list[str]
    suggestions: list[str]


class ResumeDiagnosisResult(DiagnosisModel):
    # Ranges and cross-field rules run after parsing so a typed invalid result
    # can be included verbatim in the single repair context, as in Go.
    overall_score: int = Field(alias="overallScore")
    summary: str
    strengths: list[str]
    risks: list[str]
    diagnosis: list[SectionDiagnosis]
    layout: LayoutAssessment
    mode: str
    agent: str = ""
    trace_id: str = Field(default="", alias="traceId")
    trace_ids: list[str] = Field(default_factory=list, alias="traceIds")
