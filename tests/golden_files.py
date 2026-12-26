"""The files that the command line writes for the bundled samples, byte for byte.

``python -m tests.golden_files`` writes them again under ``tests/golden``, for a change that is
meant to alter them. Read the difference before you commit it.
"""

from __future__ import annotations

import re
import tempfile
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

from pv_bess.cli import main

GOLDEN = Path(__file__).with_name("golden")
_SAMPLES = Path(__file__).resolve().parents[1] / "sample-data"

# Every run has another moment, and every computer can have other versions of the libraries,
# other last digits in the figures of the solver, and other words from it.
_VARIES = re.compile(
    r'"(generated_at_utc|interface_version|backend_version|numpy_version|numpy_blas_name'
    r"|numpy_blas_version|message|achieved_relative_mip_gap|objective_value)"
    r'": ("(?:[^"\\]|\\.)*"|[^,\n]+)'
)
_MOMENTS = re.compile(r"^(run,generated_at_utc,),.*$", re.MULTILINE)


def rendered() -> dict[str, str]:
    """Run the commands on the samples and return their files, without what varies."""

    with tempfile.TemporaryDirectory() as temporary, redirect_stdout(StringIO()):
        root = Path(temporary)
        day, month = (str(root / name) for name in ("day", "month"))
        scenario = str(_SAMPLES / "scenario.json")
        main(["run", "--scenario", scenario, "--output", day])
        main(["run", "--scenario", str(_SAMPLES / "monthly/scenario.json"), "--output", month])
        spec = str(_SAMPLES / "sensitivity-spec.json")
        table = str(root / "sensitivity")
        main(["sensitivity", "--scenario", scenario, "--spec", spec, "--output", table])
        main(["compare", "--input", day, month, "--output", str(root / "comparison")])
        # The schedule of the month has 744 rows of what the day's has 24 of.
        (root / "month/dispatch.csv").unlink()
        files = {}
        for path in sorted(root.rglob("*.*")):
            text = _VARIES.sub(r'"\1": "varies"', path.read_bytes().decode("utf-8"))
            files[path.relative_to(root).as_posix()] = _MOMENTS.sub(r"\1,varies", text)
        return files


if __name__ == "__main__":
    for name, text in rendered().items():
        target = GOLDEN / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode("utf-8"))
        print(target.relative_to(Path.cwd()).as_posix())
