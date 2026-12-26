"""An output that cannot take the results is refused before anything is solved."""

from __future__ import annotations

import json
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from pv_bess.cli import main

SAMPLE = Path(__file__).resolve().parents[1] / "sample-data" / "scenario.json"


class OccupiedOutputTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.output = self.root / "results"
        spec = self.root / "spec.json"
        spec.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "parameters": {"market_price_level": {"multipliers": [1.1]}},
                }
            ),
            encoding="utf-8",
        )
        self.commands = {
            "run": ["run", "--scenario", str(SAMPLE)],
            "sensitivity": ["sensitivity", "--scenario", str(SAMPLE), "--spec", str(spec)],
        }

    def refusal(self, command: str, *options: str) -> str:
        """The error of a command that must end without a call of the solver."""

        with (
            patch("pv_bess.dispatch.milp", side_effect=AssertionError("solved")) as solver,
            self.assertRaises(SystemExit) as stopped,
        ):
            main([*self.commands[command], "--output", str(self.output), *options])
        solver.assert_not_called()
        return str(stopped.exception)

    def test_results_are_not_overwritten_and_nothing_is_solved(self) -> None:
        for command, options, files, named in (
            ("run", (), ["summary.json", "dispatch.csv"], "summary.json, dispatch.csv"),
            ("run", (), ["dispatch.csv"], "dispatch.csv"),
            ("sensitivity", (), ["sensitivity.csv"], "sensitivity.csv"),
            ("sensitivity", ("--retain-schedules",), ["schedules"], "schedules/"),
        ):
            with self.subTest(command=command, files=files):
                self.output = Path(tempfile.mkdtemp(dir=self.root))
                for name in files:
                    (self.output / name).write_text("earlier", encoding="utf-8")
                self.assertEqual(
                    self.refusal(command, *options),
                    f"error: refusing to overwrite {named}; pass --force to replace them",
                )
                self.assertEqual(sorted(path.name for path in self.output.iterdir()), sorted(files))
                for name in files:
                    self.assertEqual((self.output / name).read_text(encoding="utf-8"), "earlier")

    def test_an_output_that_cannot_be_a_directory_is_refused(self) -> None:
        file = self.root / "file"
        file.write_text("not a directory", encoding="utf-8")
        for output in (file, file / "deeper" / "results"):
            for command in self.commands:
                for options in ((), ("--force",)):
                    with self.subTest(output=output.name, command=command, options=options):
                        self.output = output
                        self.assertEqual(
                            self.refusal(command, *options),
                            f"error: the output needs a directory, and {file.resolve()} is a file",
                        )

    def test_other_files_in_the_directory_do_not_matter(self) -> None:
        self.output.mkdir()
        (self.output / "notes.txt").write_text("mine", encoding="utf-8")
        (self.output / "schedules").mkdir()
        for command in self.commands:
            with self.subTest(command=command), redirect_stdout(StringIO()):
                self.assertEqual(main([*self.commands[command], "--output", str(self.output)]), 0)
        self.assertEqual((self.output / "notes.txt").read_text(encoding="utf-8"), "mine")


if __name__ == "__main__":
    unittest.main()
