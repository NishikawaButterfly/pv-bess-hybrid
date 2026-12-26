"""What a command says when its results cannot be written, or an old one cannot be removed."""

from __future__ import annotations

import json
import os
import shutil
import stat
import tempfile
import unittest
import warnings
from collections.abc import Callable
from contextlib import redirect_stderr, redirect_stdout
from importlib.util import find_spec
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from pv_bess import io as io_module
from pv_bess.cli import main
from pv_bess.dispatch import optimize_dispatch
from pv_bess.finance import evaluate_financials
from pv_bess.io import write_results
from pv_bess.models import FinancialAssumptions
from tests.helpers import make_scenario

SAMPLE = Path(__file__).resolve().parents[1] / "sample-data" / "scenario.json"
ON_WINDOWS = os.name == "nt"


def snapshot(directory: Path) -> dict[str, bytes | None]:
    return {
        str(path.relative_to(directory)): path.read_bytes() if path.is_file() else None
        for path in directory.rglob("*")
    }


class PublicationErrorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.root, onexc=self._remove_read_only)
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
        self.run_command = ["run", "--scenario", str(SAMPLE), "--output", str(self.output)]
        self.sensitivity = ["sensitivity", "--scenario", str(SAMPLE), "--spec", str(spec)]
        self.sensitivity += ["--retain-schedules", "--output", str(self.output)]

    @staticmethod
    def _remove_read_only(remove: Callable[[str], None], path: str, error: BaseException) -> None:
        os.chmod(path, stat.S_IRWXU)
        remove(path)

    def main(self, arguments: list[str]) -> list[str]:
        """Run a command that must succeed, and return its lines."""

        with redirect_stdout(StringIO()) as printed, redirect_stderr(StringIO()) as errors:
            self.assertEqual(main(arguments), 0)
        self.assertEqual(errors.getvalue(), "")
        return printed.getvalue().splitlines()

    def test_a_file_that_another_program_holds_ends_in_one_line(self) -> None:
        self.main(self.run_command)
        self.main(self.sensitivity)
        compare = ["compare", "--input", str(self.output), str(self.output)]
        compare += ["--output", str(self.root / "comparison")]
        commands = [self.run_command, self.sensitivity, compare]
        if find_spec("openpyxl") is not None:
            commands.append(
                ["export-xlsx", "--input", str(self.output), "--output", str(self.root / "a.xlsx")]
            )
        before = snapshot(self.root)
        for arguments in commands:
            with (
                self.subTest(arguments[0]),
                patch.object(Path, "replace", side_effect=PermissionError(13, "In use", "a.csv")),
                redirect_stdout(StringIO()),
                self.assertRaises(SystemExit) as stopped,
            ):
                main([*arguments, "--force"])
            self.assertEqual(
                str(stopped.exception),
                "error: the results were not written: In use: a.csv",
            )
            shutil.rmtree(self.root / "comparison", ignore_errors=True)
            self.assertEqual(snapshot(self.root), before)

    def test_a_rollback_that_fails_as_well_ends_in_one_line(self) -> None:
        self.main(self.run_command)
        real_replace = Path.replace
        calls: list[Path] = []

        def first_two_only(source: Path, target: Path) -> Path:
            calls.append(source)
            if len(calls) > 2:
                raise PermissionError(13, "In use", str(source))
            return real_replace(source, target)

        with (
            patch.object(Path, "replace", autospec=True, side_effect=first_two_only),
            redirect_stdout(StringIO()),
            self.assertRaises(SystemExit) as stopped,
        ):
            main([*self.run_command, "--force"])
        self.assertEqual(
            str(stopped.exception),
            "error: result publication failed and rollback was incomplete; "
            "preserve hidden backup files for recovery",
        )
        self.assertEqual(len(list(self.output.glob(".*.bak.tmp"))), 2)

    def test_a_path_that_is_too_long_for_windows_says_so(self) -> None:
        from pv_bess.cli import _why_not_written

        long_path = "C:\\" + "x" * 257
        error = FileNotFoundError(2, "Not found", long_path)
        plain = f"Not found: {long_path}"
        self.assertEqual(_why_not_written(error, on_windows=False), plain)
        self.assertEqual(
            _why_not_written(error, on_windows=True),
            f"{plain}; the path has 260 characters, and Windows takes 259 by default",
        )
        longest = FileNotFoundError(2, "Not found", long_path[:259])
        self.assertEqual(
            _why_not_written(longest, on_windows=True), f"Not found: {long_path[:259]}"
        )

    def test_the_file_that_is_named_is_the_one_that_the_user_knows(self) -> None:
        from pv_bess.cli import _why_not_written

        known, hidden = str(Path("out", "a.csv")), str(Path("out", ".a.csv.x1.bak.tmp"))
        for error, expected in (
            (PermissionError(13, "In use", known, None, hidden), f"In use: {known}"),
            (PermissionError(13, "In use", hidden, None, known), f"In use: {known}"),
            (PermissionError(13, "In use", hidden), f"In use: {hidden}"),
            (OSError(28, "No space left on device"), "No space left on device"),
            (OSError("no number"), "no number"),
        ):
            with self.subTest(expected):
                self.assertEqual(_why_not_written(error), expected)

    def test_read_only_files_are_replaced_without_a_trace(self) -> None:
        self.main(self.run_command)
        (self.output / "schedules").write_text("a file, not a directory", encoding="utf-8")
        for path in self.output.iterdir():
            path.chmod(stat.S_IREAD)
        lines = self.main([*self.run_command, "--force"])
        lines += self.main([*self.sensitivity, "--force"])
        self.assertEqual([line for line in lines if line.startswith("warning:")], [])
        self.assertEqual(
            sorted(path.name for path in self.output.iterdir()),
            ["dispatch.csv", "schedules", "sensitivity.csv", "sensitivity.json", "summary.json"],
        )

    def test_a_backup_never_has_a_longer_path_than_what_was_staged(self) -> None:
        """Or a directory that could be written could not be removed at its longest path."""

        self.assertLessEqual(len(io_module._BACKUP_SUFFIX), len(io_module._STAGE_SUFFIX))
        self.main(self.sensitivity)
        self.main([*self.sensitivity, "--force"])
        self.assertEqual([path.name for path in self.output.glob(".*")], [])

    def test_the_command_names_what_it_could_not_remove(self) -> None:
        self.main(self.sensitivity)
        outside = self.root / "outside.csv"
        outside.write_text("outside", encoding="utf-8")
        os.link(outside, self.output / "schedules" / "linked.csv")
        outside.chmod(stat.S_IREAD)
        self.addCleanup(outside.chmod, stat.S_IREAD | stat.S_IWRITE)
        lines = self.main([*self.sensitivity, "--force"])
        left = list(self.output.glob(".schedules.*.bak.tmp"))
        warned = [line for line in lines if line.startswith("warning:")]
        if ON_WINDOWS:
            self.assertEqual(len(left), 1)
            self.assertEqual(
                warned,
                [f"warning: the previous schedules could not be removed and is now {left[0]}"],
            )
        else:
            # Where the attribute does not protect a file from removal, nothing stays.
            self.assertEqual((left, warned), ([], []))
        self.assertEqual(outside.read_text(encoding="utf-8"), "outside")
        self.assertFalse(outside.stat().st_mode & stat.S_IWRITE)

    def test_the_functions_warn_as_well(self) -> None:
        scenario = make_scenario([0, 0], [10, 20])
        assumptions = FinancialAssumptions(1_000, 0, 10, 0.05)
        dispatch = optimize_dispatch(scenario)
        financial = evaluate_financials(dispatch, scenario, assumptions)
        write_results(self.output, dispatch, financial)
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            write_results(self.output, dispatch, financial, force=True)
        # A directory in the place of a result is moved aside. It is never removed or changed.
        (self.output / "dispatch.csv").unlink()
        (self.output / "dispatch.csv").mkdir()
        (self.output / "dispatch.csv").chmod(stat.S_IREAD | stat.S_IEXEC)
        with self.assertWarnsRegex(
            io_module.LeftBehindWarning, "^the previous dispatch.csv could not be removed and is"
        ):
            write_results(self.output, dispatch, financial, force=True)
        left = [path for path in self.output.iterdir() if path.name.startswith(".dispatch.csv.")]
        self.assertEqual([path.is_dir() for path in left], [True])
        self.assertFalse(left[0].stat().st_mode & stat.S_IWRITE)


if __name__ == "__main__":
    unittest.main()
