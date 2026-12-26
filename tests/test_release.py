"""The version is stated in several places, and all of them have to agree."""

from __future__ import annotations

import json
import re
import tomllib
import unittest
from itertools import pairwise
from pathlib import Path

from pv_bess.models import MODEL_VERSION

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "https://github.com/NishikawaButterfly/pv-bess-hybrid"


def _read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


class ReleaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.version = tomllib.loads(_read("pyproject.toml"))["project"]["version"]

    def test_the_newest_release_of_the_changelog_is_this_version(self) -> None:
        sections = re.findall(r"^## \[(.+?)\](.*)$", _read("CHANGELOG.md"), re.MULTILINE)
        self.assertEqual(sections[0], ("Unreleased", ""))
        self.assertEqual(sections[1][0], self.version)
        for version, date in sections[1:]:
            with self.subTest(version):
                self.assertRegex(date, r"^ - \d{4}-\d{2}-\d{2}$")

    def test_the_changelog_links_each_release_to_its_changes(self) -> None:
        changelog = _read("CHANGELOG.md")
        versions = re.findall(r"^## \[(\d.*?)\]", changelog, re.MULTILINE)
        expected = {"Unreleased": f"{REPOSITORY}/compare/v{self.version}...HEAD"}
        for version, earlier in pairwise(versions):
            expected[version] = f"{REPOSITORY}/compare/v{earlier}...v{version}"
        expected[versions[-1]] = f"{REPOSITORY}/releases/tag/v{versions[-1]}"
        self.assertEqual(dict(re.findall(r"^\[(.+?)\]: (\S+)$", changelog, re.MULTILINE)), expected)

    def test_the_guide_shows_this_version(self) -> None:
        introduction = _read("docs/user-guide/01-introduction-and-scope.md")
        table = dict(re.findall(r"^\| (.+?) \| (.+?) \|$", introduction, re.MULTILINE))
        self.assertEqual(table["Package"], f"`pv-bess-hybrid` {self.version}")
        self.assertEqual(table["Model version"], f"`{MODEL_VERSION}`")

        chapter = _read("docs/user-guide/10-running-api.md").split("## GET /health")[1]
        health = json.loads(chapter.split("```json")[1].split("```")[0])
        self.assertEqual(health["kernel_version"], self.version)
        self.assertEqual(health["model_version"], MODEL_VERSION)
        self.assertEqual(health["solver_interface_version"], table["SciPy"])
        self.assertEqual(health["solver_backend_version"], table["HiGHS backend"])

    def test_the_install_command_names_the_file_of_this_version(self) -> None:
        wheel = f"pv_bess_hybrid-{self.version}-py3-none-any.whl"
        for name in ("README.md", "docs/releases.md"):
            with self.subTest(name):
                linked = re.findall(rf"{REPOSITORY}/releases/download/(\S+?\.whl)", _read(name))
                self.assertEqual(set(linked), {f"v{self.version}/{wheel}"})


if __name__ == "__main__":
    unittest.main()
