#!/usr/bin/env python3
"""Analyze verifier-owned GPU samples without printing process identifiers."""

from __future__ import annotations

import csv
import sys
from pathlib import Path


def read_gpu_rows(path: Path) -> dict[int, int]:
    rows: dict[int, int] = {}
    with path.open(encoding="utf-8", newline="") as source:
        for row in csv.reader(source):
            if not row or not row[0].strip():
                continue
            if len(row) != 2:
                raise ValueError("invalid GPU sample shape")
            pid, memory = (int(value.strip()) for value in row)
            if pid <= 0 or memory < 0 or pid in rows:
                raise ValueError("invalid GPU sample value")
            rows[pid] = memory
    return rows


def read_owned(path: Path) -> set[int]:
    values = {int(line.strip()) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()}
    if any(pid <= 0 for pid in values):
        raise ValueError("invalid owned-process inventory")
    return values


def analyze(baseline_path: Path, owned_path: Path, tolerance: int, sample_paths: list[Path]) -> str:
    if tolerance < 0 or len(sample_paths) < 2:
        raise ValueError("invalid analyzer arguments")
    baseline_pids = set(read_gpu_rows(baseline_path))
    owned_pids = read_owned(owned_path)
    samples = [{pid: memory for pid, memory in read_gpu_rows(path).items() if pid not in baseline_pids} for path in sample_paths]

    if any(set(sample) - owned_pids for sample in samples):
        raise RuntimeError("an unowned GPU compute process appeared after startup")

    expected = set(samples[0])
    if not expected:
        raise RuntimeError("no verifier-owned GPU compute process was observed after initialization")
    if any(set(sample) != expected for sample in samples[1:]):
        raise RuntimeError("verifier-owned GPU PID set changed after initialization")

    memories = [sum(sample.values()) for sample in samples]
    non_decreasing = all(later >= earlier for earlier, later in zip(memories, memories[1:]))
    grew = any(later > earlier for earlier, later in zip(memories, memories[1:]))
    growth = memories[-1] - memories[0]
    if non_decreasing and grew and growth > tolerance:
        raise RuntimeError(f"GPU memory grew monotonically by {growth} MiB (tolerance {tolerance} MiB)")
    return (
        f"GPU soak passed: owned_process_count={len(expected)}, "
        f"aggregate_memory_mib={','.join(map(str, memories))}, tolerance_mib={tolerance}"
    )


def main(argv: list[str]) -> int:
    try:
        if len(argv) < 6:
            raise ValueError("usage: analyzer BASELINE OWNED TOLERANCE SAMPLE...")
        message = analyze(Path(argv[1]), Path(argv[2]), int(argv[3]), [Path(value) for value in argv[4:]])
    except (OSError, ValueError, RuntimeError) as error:
        print(f"GPU soak failed: {error}", file=sys.stderr)
        return 1
    print(message)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
