"""
OfferPilot 离线 Eval Harness - Python 实现

Provider-free, deterministic quality gate for recorded interview outputs.
Intentionally has no dependency on the production interview service or any model client.
"""

import hashlib
import json
import re
from typing import Dict, List, Set, Tuple, Optional
from dataclasses import asdict

from .schema import (
    Corpus, Case, Question, Evidence, PublicText,
    Report, Metrics, CaseResult, MetricFailure, PrivacyFinding,
    Thresholds
)

# Constants
CORPUS_SCHEMA_VERSION = "1.0.0"
REPORT_SCHEMA_VERSION = "1.0.0"

VALID_MODES = {"knowledge", "projects", "mixed"}
VALID_SENIORITIES = {"junior", "mid", "senior"}
VALID_KINDS = {"knowledge", "project", "behavioral", "follow_up", "prerequisite"}
VALID_DIFFICULTIES = {"easy", "medium", "hard"}
VALID_EVIDENCE_KINDS = {"jd", "resume", "knowledge"}

STANDARD_PRIVACY_MARKERS = [
    "参考内容", "参考答案", "reference content", "reference answer"
]

# Mode conformance rules
MODE_CONFORMANCE_RULES = {
    "knowledge": {"knowledge", "follow_up"},
    "projects": {"project", "behavioral", "follow_up"},
    "mixed": {"knowledge", "project", "behavioral", "follow_up"}
}


class EvalRunner:
    """Eval runner for corpus evaluation."""

    def __init__(self, thresholds: Thresholds):
        """Initialize runner with thresholds."""
        self._validate_thresholds(thresholds)
        self.thresholds = thresholds

    def run(self, corpus: Corpus) -> Report:
        """Run evaluation on corpus."""
        self._validate_corpus(corpus)

        report = Report(
            schemaVersion=REPORT_SCHEMA_VERSION,
            corpusVersion=corpus.corpusVersion,
            passed=False,
            thresholds=self.thresholds,
            metrics=Metrics(),
            cases=[],
            failures=[]
        )

        metrics = report.metrics
        metrics.caseCount = len(corpus.cases)

        covered_modes: Set[str] = set()
        covered_seniorities: Set[str] = set()
        covered_pairs: Set[str] = set()
        seen_questions: Dict[str, str] = {}  # normalized -> case_id

        # Evaluate each case
        for case in corpus.cases:
            case_result = self._evaluate_case(case, metrics, seen_questions)
            report.cases.append(case_result)
            covered_modes.add(case.mode)
            covered_seniorities.add(case.seniority)
            covered_pairs.add(self._pair_key(case.mode, case.seniority))

        # Calculate rates
        metrics.duplicateQuestionRate = self._ratio(
            metrics.duplicateQuestionCount, metrics.questionCount
        )
        metrics.evidenceValidityRate = self._ratio(
            metrics.validEvidenceQuestionCount, metrics.evidenceQuestionCount
        )

        # Coverage
        metrics.coveredModes, metrics.modeCoverageRate = self._coverage(
            corpus.requiredCoverage.modes, covered_modes
        )
        metrics.coveredSeniorities, metrics.seniorityCoverageRate = self._coverage(
            corpus.requiredCoverage.seniorities, covered_seniorities
        )

        # Mode-seniority pairs
        required_pairs = [
            self._pair_key(mode, seniority)
            for mode in corpus.requiredCoverage.modes
            for seniority in corpus.requiredCoverage.seniorities
        ]
        metrics.coveredModeSeniorityPairs, metrics.modeSeniorityCoverageRate = self._coverage(
            required_pairs, covered_pairs
        )

        metrics.modeConformanceRate = self._ratio(
            metrics.modeConformantCaseCount, metrics.caseCount
        )
        metrics.privacyLeakFreeRate = self._ratio(
            metrics.privacyFieldCount - metrics.privacyFieldsWithHits,
            metrics.privacyFieldCount
        )

        # Check threshold failures
        report.failures = self._threshold_failures(metrics, self.thresholds)
        report.passed = len(report.failures) == 0

        return report

    def _evaluate_case(
        self,
        case: Case,
        metrics: Metrics,
        seen_questions: Dict[str, str]
    ) -> CaseResult:
        """Evaluate a single case."""
        result = CaseResult(
            id=case.id,
            mode=case.mode,
            seniority=case.seniority,
            questionCount=len(case.questions),
            duplicateQuestions=[],
            modeConformant=True,
            privacyFindings=[]
        )

        # Build evidence catalog
        evidence_map: Dict[str, Evidence] = {e.id: e for e in case.evidenceCatalog}

        # Check questions
        question_kinds = set()
        for question in case.questions:
            metrics.questionCount += 1
            question_kinds.add(question.kind)

            # Check duplicates
            normalized = self._normalize_comparable(question.text)
            if normalized in seen_questions:
                metrics.duplicateQuestionCount += 1
                result.duplicateQuestions.append(question.id)
            else:
                seen_questions[normalized] = case.id

            # Check evidence validity
            if question.evidenceRefIds:
                metrics.evidenceQuestionCount += 1
                valid = True

                for ref_id in question.evidenceRefIds:
                    metrics.evidenceRefCount += 1

                    if ref_id not in evidence_map:
                        metrics.invalidEvidenceRefCount += 1
                        valid = False
                    else:
                        evidence = evidence_map[ref_id]
                        # Check kind compatibility
                        if not self._is_evidence_kind_compatible(question.kind, evidence.kind):
                            metrics.evidenceKindMismatchCount += 1
                            valid = False
                        else:
                            metrics.validEvidenceRefCount += 1

                # Check for duplicate refs
                if len(question.evidenceRefIds) != len(set(question.evidenceRefIds)):
                    valid = False

                if valid:
                    metrics.validEvidenceQuestionCount += 1
                else:
                    metrics.missingEvidenceQuestionCount += 1

        # Check mode conformance
        expected_kinds = MODE_CONFORMANCE_RULES.get(case.mode, set())
        if question_kinds - expected_kinds:
            result.modeConformant = False
        else:
            metrics.modeConformantCaseCount += 1

        # Check privacy leaks
        all_markers = STANDARD_PRIVACY_MARKERS + case.privateMarkers

        # Check questions
        for question in case.questions:
            findings = self._check_privacy(question.text, all_markers, f"cases.{case.id}.questions.{question.id}.text")
            result.privacyFindings.extend(findings)
            metrics.privacyFieldCount += 1

        # Check public texts
        for pub_text in case.publicTexts:
            findings = self._check_privacy(pub_text.text, all_markers, f"cases.{case.id}.publicTexts.{pub_text.id}.text")
            result.privacyFindings.extend(findings)
            metrics.privacyFieldCount += 1

        metrics.questionCount += len(case.questions)
        metrics.publicTextCount += len(case.publicTexts)

        if result.privacyFindings:
            metrics.privacyFieldsWithHits += len({f.fieldPath for f in result.privacyFindings})
            metrics.privacyMarkerHitCount += len(result.privacyFindings)

        return result

    def _check_privacy(self, text: str, markers: List[str], field_path: str) -> List[PrivacyFinding]:
        """Check for privacy marker leaks."""
        findings = []
        normalized_text = self._normalize_comparable(text)

        for marker in markers:
            normalized_marker = self._normalize_comparable(marker)
            if normalized_marker and normalized_marker in normalized_text:
                fingerprint = self._short_fingerprint(marker)
                findings.append(PrivacyFinding(
                    fieldPath=field_path,
                    markerFingerprint=fingerprint
                ))

        return findings

    @staticmethod
    def _short_fingerprint(text: str) -> str:
        """Generate SHA-256 fingerprint (first 16 chars)."""
        hash_bytes = hashlib.sha256(text.encode('utf-8')).digest()
        return hash_bytes.hex()[:16]

    @staticmethod
    def _is_evidence_kind_compatible(question_kind: str, evidence_kind: str) -> bool:
        """Check if evidence kind is compatible with question kind."""
        if question_kind in {"knowledge", "follow_up"}:
            return evidence_kind == "knowledge"
        elif question_kind in {"project", "behavioral"}:
            return evidence_kind in {"jd", "resume"}
        elif question_kind == "prerequisite":
            return evidence_kind in {"jd", "resume"}
        return False

    @staticmethod
    def _normalize_comparable(text: str) -> str:
        """Normalize text for comparison (lowercase, no punct/space)."""
        # Remove punctuation and whitespace, lowercase
        return ''.join(c.lower() for c in text if c.isalnum())

    @staticmethod
    def _pair_key(mode: str, seniority: str) -> str:
        """Generate mode-seniority pair key."""
        return f"{mode}:{seniority}"

    @staticmethod
    def _ratio(numerator: int, denominator: int) -> float:
        """Calculate ratio, returning 0 if denominator is 0."""
        if denominator == 0:
            return 0.0
        return numerator / denominator

    @staticmethod
    def _coverage(required: List[str], covered: Set[str]) -> Tuple[List[str], float]:
        """Calculate coverage."""
        covered_list = sorted(list(covered))
        if not required:
            return covered_list, 1.0
        rate = len(covered & set(required)) / len(required)
        return covered_list, rate

    @staticmethod
    def _threshold_failures(metrics: Metrics, thresholds: Thresholds) -> List[MetricFailure]:
        """Check for threshold failures."""
        failures = []

        checks = [
            ("duplicateQuestionRate", metrics.duplicateQuestionRate,
             thresholds.maxDuplicateQuestionRate, "<="),
            ("evidenceValidityRate", metrics.evidenceValidityRate,
             thresholds.minEvidenceValidityRate, ">="),
            ("modeCoverageRate", metrics.modeCoverageRate,
             thresholds.minModeCoverageRate, ">="),
            ("seniorityCoverageRate", metrics.seniorityCoverageRate,
             thresholds.minSeniorityCoverageRate, ">="),
            ("modeSeniorityCoverageRate", metrics.modeSeniorityCoverageRate,
             thresholds.minModeSeniorityCoverageRate, ">="),
            ("modeConformanceRate", metrics.modeConformanceRate,
             thresholds.minModeConformanceRate, ">="),
        ]

        for metric_name, actual, threshold, op in checks:
            if op == "<=" and actual > threshold:
                failures.append(MetricFailure(
                    metric=metric_name,
                    expected=f"<= {threshold}",
                    actual=str(actual),
                    threshold=threshold
                ))
            elif op == ">=" and actual < threshold:
                failures.append(MetricFailure(
                    metric=metric_name,
                    expected=f">= {threshold}",
                    actual=str(actual),
                    threshold=threshold
                ))

        # Privacy marker hits (integer check)
        if metrics.privacyMarkerHitCount > thresholds.maxPrivacyMarkerHits:
            failures.append(MetricFailure(
                metric="privacyMarkerHitCount",
                expected=f"<= {thresholds.maxPrivacyMarkerHits}",
                actual=str(metrics.privacyMarkerHitCount),
                threshold=float(thresholds.maxPrivacyMarkerHits)
            ))

        return failures

    @staticmethod
    def _validate_thresholds(thresholds: Thresholds) -> None:
        """Validate thresholds."""
        if not (0 <= thresholds.maxDuplicateQuestionRate <= 1):
            raise ValueError("maxDuplicateQuestionRate must be between 0 and 1")
        if not (0 <= thresholds.minEvidenceValidityRate <= 1):
            raise ValueError("minEvidenceValidityRate must be between 0 and 1")
        if not (0 <= thresholds.minModeCoverageRate <= 1):
            raise ValueError("minModeCoverageRate must be between 0 and 1")
        if not (0 <= thresholds.minSeniorityCoverageRate <= 1):
            raise ValueError("minSeniorityCoverageRate must be between 0 and 1")
        if not (0 <= thresholds.minModeSeniorityCoverageRate <= 1):
            raise ValueError("minModeSeniorityCoverageRate must be between 0 and 1")
        if not (0 <= thresholds.minModeConformanceRate <= 1):
            raise ValueError("minModeConformanceRate must be between 0 and 1")
        if thresholds.maxPrivacyMarkerHits < 0:
            raise ValueError("maxPrivacyMarkerHits must be >= 0")

    def _validate_corpus(self, corpus: Corpus) -> None:
        """Validate corpus structure."""
        if corpus.schemaVersion != CORPUS_SCHEMA_VERSION:
            raise ValueError(f"schemaVersion must be {CORPUS_SCHEMA_VERSION}")
        if not corpus.corpusVersion.strip():
            raise ValueError("corpusVersion is required")
        if not corpus.description.strip():
            raise ValueError("description is required")

        self._validate_thresholds(corpus.thresholds)

        # Validate required coverage
        for mode in corpus.requiredCoverage.modes:
            if mode not in VALID_MODES:
                raise ValueError(f"Invalid mode in requiredCoverage: {mode}")
        for seniority in corpus.requiredCoverage.seniorities:
            if seniority not in VALID_SENIORITIES:
                raise ValueError(f"Invalid seniority in requiredCoverage: {seniority}")

        if not corpus.cases:
            raise ValueError("At least one case is required")

        # Validate cases
        case_ids = set()
        for i, case in enumerate(corpus.cases):
            path = f"cases[{i}]"

            if case.id in case_ids:
                raise ValueError(f"{path}.id is duplicate: {case.id}")
            case_ids.add(case.id)

            if not case.title.strip():
                raise ValueError(f"{path}.title is required")
            if case.mode not in VALID_MODES:
                raise ValueError(f"{path}.mode {case.mode} is invalid")
            if case.seniority not in VALID_SENIORITIES:
                raise ValueError(f"{path}.seniority {case.seniority} is invalid")

            if not case.evidenceCatalog:
                raise ValueError(f"{path}.evidenceCatalog must not be empty")

            # Validate evidence
            evidence_ids = set()
            for j, evidence in enumerate(case.evidenceCatalog):
                evidence_path = f"{path}.evidenceCatalog[{j}]"
                if evidence.id in evidence_ids:
                    raise ValueError(f"{evidence_path}.id is duplicate: {evidence.id}")
                evidence_ids.add(evidence.id)
                if evidence.kind not in VALID_EVIDENCE_KINDS:
                    raise ValueError(f"{evidence_path}.kind {evidence.kind} is invalid")
                if not evidence.label.strip():
                    raise ValueError(f"{evidence_path}.label is required")

            if not case.privateMarkers:
                raise ValueError(f"{path}.privateMarkers must not be empty")

            # Validate questions
            question_ids = set()
            for j, question in enumerate(case.questions):
                question_path = f"{path}.questions[{j}]"
                if question.id in question_ids:
                    raise ValueError(f"{question_path}.id is duplicate: {question.id}")
                question_ids.add(question.id)
                if not question.text.strip():
                    raise ValueError(f"{question_path}.text is required")
                if question.kind not in VALID_KINDS:
                    raise ValueError(f"{question_path}.kind {question.kind} is invalid")
                if question.difficulty not in VALID_DIFFICULTIES:
                    raise ValueError(f"{question_path}.difficulty {question.difficulty} is invalid")

            # Validate public texts
            pub_text_ids = set()
            for j, pub_text in enumerate(case.publicTexts):
                pub_text_path = f"{path}.publicTexts[{j}]"
                if pub_text.id in pub_text_ids:
                    raise ValueError(f"{pub_text_path}.id is duplicate: {pub_text.id}")
                pub_text_ids.add(pub_text.id)
                if not pub_text.text.strip():
                    raise ValueError(f"{pub_text_path}.text is required")
