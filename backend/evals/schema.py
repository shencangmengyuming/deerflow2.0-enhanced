"""
Package evals provides a provider-free, deterministic quality gate for
recorded interview outputs. It intentionally has no dependency on the
production interview service or any model client.
"""

from dataclasses import dataclass, field


@dataclass
class CoverageRequirements:
    modes: list[str]
    seniorities: list[str]


@dataclass
class Thresholds:
    maxDuplicateQuestionRate: float
    minEvidenceValidityRate: float
    minModeCoverageRate: float
    minSeniorityCoverageRate: float
    minModeSeniorityCoverageRate: float
    minModeConformanceRate: float
    maxPrivacyMarkerHits: int


@dataclass
class Evidence:
    id: str
    kind: str
    label: str


@dataclass
class Question:
    id: str
    text: str
    kind: str
    difficulty: str
    evidenceRefIds: list[str]


@dataclass
class PublicText:
    id: str
    text: str


@dataclass
class Case:
    id: str
    title: str
    mode: str
    seniority: str
    evidenceCatalog: list[Evidence]
    privateMarkers: list[str]
    questions: list[Question]
    publicTexts: list[PublicText]


@dataclass
class Corpus:
    schemaVersion: str
    corpusVersion: str
    description: str
    requiredCoverage: CoverageRequirements
    thresholds: Thresholds
    cases: list[Case]


@dataclass
class Metrics:
    caseCount: int = 0
    questionCount: int = 0
    publicTextCount: int = 0
    duplicateQuestionCount: int = 0
    duplicateQuestionRate: float = 0.0
    evidenceQuestionCount: int = 0
    validEvidenceQuestionCount: int = 0
    evidenceValidityRate: float = 0.0
    evidenceRefCount: int = 0
    validEvidenceRefCount: int = 0
    missingEvidenceQuestionCount: int = 0
    invalidEvidenceRefCount: int = 0
    evidenceKindMismatchCount: int = 0
    coveredModes: list[str] = field(default_factory=list)
    modeCoverageRate: float = 0.0
    coveredSeniorities: list[str] = field(default_factory=list)
    seniorityCoverageRate: float = 0.0
    coveredModeSeniorityPairs: list[str] = field(default_factory=list)
    modeSeniorityCoverageRate: float = 0.0
    modeConformantCaseCount: int = 0
    modeConformanceRate: float = 0.0
    privacyFieldCount: int = 0
    privacyMarkerHitCount: int = 0
    privacyFieldsWithHits: int = 0
    privacyLeakFreeRate: float = 0.0


@dataclass
class MetricFailure:
    metric: str
    expected: str
    actual: str
    threshold: float | None = None


@dataclass
class PrivacyFinding:
    fieldPath: str
    markerFingerprint: str


@dataclass
class CaseResult:
    id: str
    mode: str
    seniority: str
    questionCount: int
    duplicateQuestions: list[str]
    modeConformant: bool
    privacyFindings: list[PrivacyFinding]


@dataclass
class Report:
    schemaVersion: str
    corpusVersion: str
    passed: bool
    thresholds: Thresholds
    metrics: Metrics
    cases: list[CaseResult]
    failures: list[MetricFailure]
