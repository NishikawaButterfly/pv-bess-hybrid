"""The security policy states limits, and they have to be those of the software."""

from __future__ import annotations

import tomllib
import unittest
from pathlib import Path

from pv_bess.io import _MAX_INTERVALS, _MAX_SCENARIO_BYTES, _MAX_TIME_SERIES_BYTES

ROOT = Path(__file__).resolve().parents[1]
MEGABYTE = 1_000_000


class SecurityPolicyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.policy = " ".join((ROOT / "SECURITY.md").read_text(encoding="utf-8").split())

    def test_the_limits_are_those_of_the_software(self) -> None:
        scenario, series = _MAX_SCENARIO_BYTES // MEGABYTE, _MAX_TIME_SERIES_BYTES // MEGABYTE

        self.assertIn(
            f"limited to {scenario} MB, and a time series to {series} MB and "
            f"{_MAX_INTERVALS:,} rows",
            self.policy,
        )
        self.assertIn(f"a request ({scenario + series} MB for both files)", self.policy)
        self.assertIn(f"the intervals of a run ({_MAX_INTERVALS:,} by default)", self.policy)

    def test_the_live_explorer_is_described_as_it_is_configured(self) -> None:
        fly = tomllib.loads((ROOT / "fly.toml").read_text(encoding="utf-8"))

        self.assertIn(f"https://{fly['app']}.fly.dev/", self.policy)
        self.assertIn(
            f"of up to {int(fly['env']['PV_BESS_MAX_INTERVALS']):,} intervals", self.policy
        )
        self.assertNotIn("PV_BESS_MAX_CONCURRENT_RUNS", fly["env"], "it takes one run at a time")
        self.assertTrue(fly["http_service"]["force_https"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
