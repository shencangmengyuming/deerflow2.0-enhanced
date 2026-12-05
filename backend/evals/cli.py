#!/usr/bin/env python
"""
OfferPilot Eval CLI

Runs deterministic quality gate on corpus.

Usage:
    python -m evals.cli
    python -m evals.cli --corpus corpus/v0.3.0-alpha.1.json
    python -m evals.cli --pretty
    python -m evals.cli --schema
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict

from .runner import EvalRunner, CORPUS_SCHEMA_VERSION, REPORT_SCHEMA_VERSION
from .schema import Corpus, Thresholds, CoverageRequirements, Case, Evidence, Question, PublicText
from dataclasses import asdict


def load_corpus(corpus_path: str) -> Corpus:
    """Load and parse corpus from JSON file."""
    with open(corpus_path, 'r', encoding='utf-8') as f:
        data = json.load(f)

    # Parse corpus
    corpus = Corpus(
        schemaVersion=data['schemaVersion'],
        corpusVersion=data['corpusVersion'],
        description=data['description'],
        requiredCoverage=CoverageRequirements(
            modes=data['requiredCoverage']['modes'],
            seniorities=data['requiredCoverage']['seniorities']
        ),
        thresholds=Thresholds(**data['thresholds']),
        cases=[
            Case(
                id=case_data['id'],
                title=case_data['title'],
                mode=case_data['mode'],
                seniority=case_data['seniority'],
                evidenceCatalog=[
                    Evidence(**ev) for ev in case_data['evidenceCatalog']
                ],
                privateMarkers=case_data['privateMarkers'],
                questions=[
                    Question(**q) for q in case_data['questions']
                ],
                publicTexts=[
                    PublicText(**pt) for pt in case_data['publicTexts']
                ]
            )
            for case_data in data['cases']
        ]
    )

    return corpus


def print_schema_info():
    """Print schema version information."""
    info = {
        "corpusSchemaVersion": CORPUS_SCHEMA_VERSION,
        "reportSchemaVersion": REPORT_SCHEMA_VERSION
    }
    print(json.dumps(info, indent=2))


def report_to_dict(report: Any) -> Dict:
    """Convert report dataclass to dict recursively."""
    if hasattr(report, '__dataclass_fields__'):
        result = {}
        for key, value in asdict(report).items():
            result[key] = report_to_dict(value)
        return result
    elif isinstance(report, list):
        return [report_to_dict(item) for item in report]
    elif isinstance(report, dict):
        return {k: report_to_dict(v) for k, v in report.items()}
    else:
        return report


def main():
    """Main CLI entry point."""
    parser = argparse.ArgumentParser(
        description='OfferPilot Eval Harness - Run quality gate on corpus'
    )
    parser.add_argument(
        '--corpus',
        default='evals/corpus/v0.3.0-alpha.1.json',
        help='Path to corpus JSON file'
    )
    parser.add_argument(
        '--pretty',
        action='store_true',
        help='Pretty-print JSON output'
    )
    parser.add_argument(
        '--schema',
        action='store_true',
        help='Print schema version information and exit'
    )

    # Threshold overrides
    parser.add_argument('--max-duplicate-rate', type=float)
    parser.add_argument('--min-evidence-validity', type=float)
    parser.add_argument('--min-mode-coverage', type=float)
    parser.add_argument('--min-seniority-coverage', type=float)
    parser.add_argument('--min-matrix-coverage', type=float)
    parser.add_argument('--min-mode-conformance', type=float)
    parser.add_argument('--max-privacy-hits', type=int)

    args = parser.parse_args()

    # Print schema and exit
    if args.schema:
        print_schema_info()
        sys.exit(0)

    # Load corpus
    try:
        corpus = load_corpus(args.corpus)
    except FileNotFoundError:
        print(f"Error: Corpus file not found: {args.corpus}", file=sys.stderr)
        sys.exit(2)
    except json.JSONDecodeError as e:
        print(f"Error: Invalid JSON in corpus: {e}", file=sys.stderr)
        sys.exit(2)
    except Exception as e:
        print(f"Error: Failed to load corpus: {e}", file=sys.stderr)
        sys.exit(2)

    # Apply threshold overrides
    thresholds = corpus.thresholds
    if args.max_duplicate_rate is not None:
        thresholds.maxDuplicateQuestionRate = args.max_duplicate_rate
    if args.min_evidence_validity is not None:
        thresholds.minEvidenceValidityRate = args.min_evidence_validity
    if args.min_mode_coverage is not None:
        thresholds.minModeCoverageRate = args.min_mode_coverage
    if args.min_seniority_coverage is not None:
        thresholds.minSeniorityCoverageRate = args.min_seniority_coverage
    if args.min_matrix_coverage is not None:
        thresholds.minModeSeniorityCoverageRate = args.min_matrix_coverage
    if args.min_mode_conformance is not None:
        thresholds.minModeConformanceRate = args.min_mode_conformance
    if args.max_privacy_hits is not None:
        thresholds.maxPrivacyMarkerHits = args.max_privacy_hits

    # Run evaluation
    try:
        runner = EvalRunner(thresholds)
        report = runner.run(corpus)
    except ValueError as e:
        print(f"Error: Validation failed: {e}", file=sys.stderr)
        sys.exit(2)
    except Exception as e:
        print(f"Error: Evaluation failed: {e}", file=sys.stderr)
        sys.exit(2)

    # Output report
    report_dict = report_to_dict(report)

    if args.pretty:
        print(json.dumps(report_dict, indent=2, ensure_ascii=False))
    else:
        print(json.dumps(report_dict, ensure_ascii=False))

    # Exit code
    if report.passed:
        sys.exit(0)
    else:
        sys.exit(1)


if __name__ == '__main__':
    main()
