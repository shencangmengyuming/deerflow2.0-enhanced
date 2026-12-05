#!/usr/bin/env python3
"""Offline behavior tests for the GPU soak analyzer."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("offerpilot_gpu_analyze.py")


class AnalyzerTests(unittest.TestCase):
    def run_case(self, samples, *, baseline=(), owned=(101,), tolerance=512):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            baseline_path = root / "baseline.csv"
            owned_path = root / "owned.txt"
            baseline_path.write_text("".join(f"{pid}, {memory}\n" for pid, memory in baseline), encoding="utf-8")
            owned_path.write_text("".join(f"{pid}\n" for pid in owned), encoding="utf-8")
            paths = []
            for index, sample in enumerate(samples):
                path = root / f"sample-{index}.csv"
                path.write_text("".join(f"{pid}, {memory}\n" for pid, memory in sample), encoding="utf-8")
                paths.append(path)
            return subprocess.run(
                [sys.executable, str(SCRIPT), str(baseline_path), str(owned_path), str(tolerance), *map(str, paths)],
                capture_output=True,
                text=True,
                check=False,
            )

    def test_plateau_then_growth_over_tolerance_is_monotonic_leak(self):
        result = self.run_case([[(101, 100)], [(101, 200)], [(101, 200)], [(101, 700)]])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("monotonically", result.stderr)

    def test_a_decrease_is_not_classified_as_monotonic_leak(self):
        result = self.run_case([[(101, 100)], [(101, 300)], [(101, 250)], [(101, 700)]])
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_growth_within_tolerance_passes(self):
        result = self.run_case([[(101, 100)], [(101, 200)], [(101, 200)], [(101, 500)]])
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_same_count_pid_replacement_fails(self):
        result = self.run_case([[(101, 100)], [(102, 120)]], owned=(101, 102))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("PID set changed", result.stderr)

    def test_unowned_extra_pid_fails_even_when_count_changes(self):
        result = self.run_case([[(101, 100)], [(101, 120), (999, 50)]])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unowned", result.stderr)

    def test_expected_pid_disappearing_fails(self):
        result = self.run_case([[(101, 100), (102, 200)], [(101, 120)]], owned=(101, 102))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("PID set changed", result.stderr)

    def test_baseline_process_is_subtracted(self):
        result = self.run_case(
            [[(50, 900), (101, 100)], [(50, 950), (101, 120)]],
            baseline=((50, 900),),
        )
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
