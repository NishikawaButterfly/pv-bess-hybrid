"""The benchmark of docs/benchmarks.md runs, and measures the plants that the page describes."""

from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def benchmark(*arguments: str) -> list[list[str]]:
    """Run the tool and return the cells of its table, without the two header rows."""

    printed = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "benchmark_dispatch.py"), *arguments],
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    ).stdout
    rows = [line.strip("|").split("|") for line in printed.splitlines() if line.startswith("|")]
    return [[cell.strip() for cell in row] for row in rows[2:]]


class BenchmarkToolTests(unittest.TestCase):
    def test_only_the_plant_that_is_paid_to_burn_energy_needs_the_integer_solve(self) -> None:
        rows = benchmark("--hours", "24")

        self.assertEqual([row[0] for row in rows], ["24"] * 3)
        self.assertEqual([row[1] for row in rows], ["PV only", "Grid charging", "Paid to burn"])
        integer_solves = [int(row[2].split(" + ")[1]) for row in rows]
        self.assertEqual(integer_solves[:2], [0, 0])
        self.assertGreater(integer_solves[2], 0)
        self.assertEqual([row[5] for row in rows], ["optimal"] * 3)

    def test_an_hour_can_be_split_in_four(self) -> None:
        rows = benchmark("--hours", "24", "--quarter-hours", "--time-limit", "5")

        self.assertEqual([row[0] for row in rows], ["96"] * 3)
        self.assertEqual([row[5:] for row in rows[:2]], [["optimal", "optimal"]] * 2)

    def test_a_time_limit_that_is_too_short_is_a_row_and_not_a_crash(self) -> None:
        for row in benchmark("--hours", "744", "--time-limit", "0.000001"):
            self.assertEqual(row[5:], ["no schedule", "not run"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
