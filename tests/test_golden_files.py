"""The published files keep their exact bytes, until somebody means to change them."""

from __future__ import annotations

import unittest

from tests.golden_files import GOLDEN, rendered


class GoldenFileTests(unittest.TestCase):
    maxDiff = 4_000

    def test_the_files_of_the_samples_have_the_pinned_bytes(self) -> None:
        files = rendered()
        pinned = {path.relative_to(GOLDEN).as_posix() for path in GOLDEN.rglob("*.*")}
        self.assertEqual(files.keys(), pinned)
        for name, text in files.items():
            with self.subTest(name):
                self.assertEqual(
                    (GOLDEN / name).read_bytes().decode("utf-8"),
                    text,
                    "if the change is meant, run: python -m tests.golden_files",
                )


if __name__ == "__main__":
    unittest.main()
