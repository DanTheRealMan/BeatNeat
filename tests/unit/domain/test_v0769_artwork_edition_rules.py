"""0.7.69 (roadmap 4): edition facts read from titles and archive comments (pure rules)."""

from __future__ import annotations

import pytest

from beatneat.domain.artwork_edition import (
    explicitness_from_text,
    single_titled,
    sticker_comment,
)


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        (("clean",), "clean"),
        (("Clean Version",), "clean"),
        (("Without Me (Clean)",), "clean"),
        (("The Eminem Show [Edited]",), "clean"),
        (("Album - Censored",), "clean"),
        (("explicit",), "explicit"),
        (("Scorpion (Explicit Version)",), "explicit"),
        (("Clean Up Woman",), None),
        (("Edited Highlights (Live)",), None),
        (("The Gift of Game",), None),
        ((None, "", "Song (Dirty)"), "explicit"),
        (("US · Official", "Butterfly", "Crazy Town - Butterfly (Clean)"), "clean"),
    ],
)
def test_explicitness_from_text(values: tuple[str | None, ...], expected: str | None) -> None:
    assert explicitness_from_text(*values) == expected


@pytest.mark.parametrize(
    ("comment", "expected"),
    [
        ("front with hype sticker", True),
        ("Obi", True),
        ("stickered shrinkwrap", True),
        ("price tag on front", True),
        ("front, without obi", False),
        ("no sticker", False),
        ("sticker removed", False),
        ("Front", False),
        (None, False),
    ],
)
def test_sticker_comment(comment: str | None, expected: bool) -> None:
    assert sticker_comment(comment) is expected


@pytest.mark.parametrize(
    ("release", "song", "expected"),
    [
        ("Let the Little Girl Dance", "Let the Little Girl Dance", True),
        ("Let the Little Girl Dance / Sitting Home", "Let the Little Girl Dance", True),
        ("The Letter/Neon Rainbow", "The Letter", True),
        ("Paranoid - Single", "Paranoid", True),
        ("Greatest Hits", "Let the Little Girl Dance", False),
        ("B-Side / Let the Little Girl Dance", "Let the Little Girl Dance", False),
        (None, "Song", False),
    ],
)
def test_single_titled(release: str | None, song: str, expected: bool) -> None:
    assert single_titled(release, song) is expected
