"""The colors of the explorer page, read from the tokens of its stylesheet.

A text needs a contrast of 4.5 to 1 with the ground behind it, and a line that carries meaning
needs 3 to 1 (WCAG 2.2, success criteria 1.4.3 and 1.4.11). Each pair is computed here for the
light and for the dark theme, so that a new value of a token cannot make the page hard to read.
"""

from __future__ import annotations

import re
import unittest
from itertools import combinations, product
from pathlib import Path

import pv_bess

STYLESHEET = Path(pv_bess.__file__).resolve().parent / "web" / "styles.css"

THEMES = ("light", "dark")
GROUNDS = {
    "color-plane",
    "color-surface",
    "color-raised",
    "color-accent-soft",
    "color-warning-soft",
    "color-danger-soft",
}

# What a color writes on.
TEXTS = {
    "color-text": GROUNDS,
    "color-text-soft": {"color-plane", "color-surface", "color-raised", "color-accent-soft"},
    "color-accent": {"color-surface"},
    "color-accent-strong": {"color-accent-soft"},
    "color-on-accent": {"color-accent", "color-accent-strong"},
    "color-warning": {"color-surface", "color-warning-soft"},
    "color-danger": {"color-danger-soft"},
}
# What a color has beside it as the edge of a control, a mark of a chart or a ring of focus.
LINES = {
    "color-outline": {"color-surface", "color-raised"},
    "color-accent": {"color-surface", "color-accent-soft"},
    "color-focus": {"color-plane", "color-surface", "color-raised"},
    "color-warning": {"color-plane", "color-surface", "color-warning-soft"},
    "color-danger": {"color-surface", "color-danger-soft"},
    "series-1": {"color-surface"},
    "series-2": {"color-surface"},
    "series-3": {"color-surface"},
    "series-4": {"color-surface"},
}
# Between the parts of the page and behind a chart. Nothing is lost for who does not see them.
DECORATION = {"color-hairline"}

# How a color looks without the cones for red (protanopia) or for green (deuteranopia), as a
# matrix for linear RGB: Machado, Oliveira and Fernandes, 2009, at full severity.
VISION = {
    "without red": (
        (0.152286, 1.052583, -0.204868),
        (0.114503, 0.786281, 0.099216),
        (-0.003882, -0.048116, 1.051998),
    ),
    "without green": (
        (0.367322, 0.860646, -0.227968),
        (0.280085, 0.672501, 0.047413),
        (-0.011820, 0.042940, 0.968881),
    ),
}

Color = tuple[float, ...]


def read_tokens() -> dict[str, dict[str, Color]]:
    """The two values of each color token, as linear RGB."""

    pattern = r"--((?:color|series)-[\w-]+):\s*light-dark\((#[0-9a-f]{6}),\s*(#[0-9a-f]{6})\);"
    found = re.findall(pattern, STYLESHEET.read_text(encoding="utf-8"))
    return {name: dict(zip(THEMES, map(linear, values), strict=True)) for name, *values in found}


def linear(color: str) -> Color:
    channels = [int(color[start : start + 2], 16) / 255 for start in (1, 3, 5)]
    return tuple(
        value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
        for value in channels
    )


def contrast(one: Color, other: Color) -> float:
    luminances = [
        0.2126 * red + 0.7152 * green + 0.0722 * blue for red, green, blue in (one, other)
    ]
    return (max(luminances) + 0.05) / (min(luminances) + 0.05)


def times(matrix: tuple[Color, ...], color: Color) -> Color:
    return tuple(sum(a * b for a, b in zip(row, color, strict=True)) for row in matrix)


def difference(one: Color, other: Color) -> float:
    """The distance of two colors in OKLab, where white and black are 100 apart."""

    def oklab(color: Color) -> Color:
        cones = times(
            (
                (0.4122214708, 0.5363325363, 0.0514459929),
                (0.2119034982, 0.6806995451, 0.1073969566),
                (0.0883024619, 0.2817188376, 0.6299787005),
            ),
            tuple(min(max(value, 0.0), 1.0) for value in color),
        )
        return times(
            (
                (0.2104542553, 0.7936177850, -0.0040720468),
                (1.9779984951, -2.4285922050, 0.4505937099),
                (0.0259040371, 0.7827717662, -0.8086757660),
            ),
            tuple(value ** (1 / 3) for value in cones),
        )

    pairs = zip(oklab(one), oklab(other), strict=True)
    return 100 * sum((a - b) ** 2 for a, b in pairs) ** 0.5


class PageColorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tokens = read_tokens()

    def test_each_color_has_its_place(self) -> None:
        grounds = {
            ground for pairs in (TEXTS, LINES) for beside in pairs.values() for ground in beside
        }
        self.assertEqual(set(self.tokens), {*TEXTS, *LINES, *grounds, *DECORATION})

    def test_the_stylesheet_uses_the_tokens_and_no_other_color(self) -> None:
        css = re.sub(r"/\*.*?\*/", "", STYLESHEET.read_text(encoding="utf-8"), flags=re.DOTALL)
        used = set(re.findall(r"var\(--((?:color|series)-[\w-]+)\)", css))
        self.assertEqual(used, set(self.tokens))
        self.assertEqual(len(re.findall(r"#[0-9a-fA-F]{3,8}\b(?=[,);\s])", css)), 2 * len(used))

    def test_texts_and_lines_stand_out(self) -> None:
        for pairs, needed in ((TEXTS, 4.5), (LINES, 3.0)):
            for name, grounds in pairs.items():
                for ground, theme in product(sorted(grounds), THEMES):
                    with self.subTest(f"{name} on {ground}, {theme}"):
                        found = contrast(self.tokens[name][theme], self.tokens[ground][theme])
                        self.assertGreaterEqual(found, needed)

    def test_series_are_told_apart_without_red_or_green(self) -> None:
        series = [name for name in self.tokens if name.startswith("series-")]
        for theme, (one, other) in product(THEMES, combinations(series, 2)):
            colors = [self.tokens[name][theme] for name in (one, other)]
            with self.subTest(f"{one} and {other}, {theme}"):
                self.assertGreaterEqual(difference(*colors), 15)
                for vision, matrix in VISION.items():
                    seen = [times(matrix, color) for color in colors]
                    self.assertGreaterEqual(difference(*seen), 8, vision)


if __name__ == "__main__":
    unittest.main()
