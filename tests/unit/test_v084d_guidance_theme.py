"""0.8.4: Help, the tour, the first-run setup and the shell are styled from the theme tokens."""

from __future__ import annotations

import re
from pathlib import Path
from types import ModuleType

import pytest

from beatneat.ui import guidance_theme, shell_styles
from beatneat.ui.theme import (
    TEXT_SIZE_FACTORS,
    THEME_TOKENS,
    stylesheet_for_theme,
    type_sizes,
)


@pytest.mark.parametrize("theme", [*THEME_TOKENS, "system"])
@pytest.mark.parametrize("font_size", list(TEXT_SIZE_FACTORS))
def test_every_theme_and_text_size_styles_help_the_tour_and_setup(
    theme: str, font_size: str
) -> None:
    stylesheet = stylesheet_for_theme(theme, font_size)

    assert "$" not in stylesheet
    for selector in (
        "QFrame#helpPanel",
        "QLabel#keyCap",
        "QFrame#tourStep",
        "QFrame#tourTargetRing",
        "QFrame#tourResumeOffer",
        'QPushButton[kind="quiet"]',
        "QDialog#firstRunDialog",
        "QFrame#toast",
        "QFrame#homeNextStepCard",
    ):
        assert selector in stylesheet, selector
    # The type scale's heading at this Text size (type_sizes), not a fixed point size.
    heading = type_sizes(font_size)["heading"]
    title = re.search(
        r"QLabel#helpTopicTitle, QLabel#tourStepTitle[^{]*\{(?P<body>[^}]*)\}", stylesheet
    )
    assert title is not None
    assert f"font-size: {heading:g}pt;" in title.group("body")


@pytest.mark.parametrize("theme", list(THEME_TOKENS))
def test_the_ring_and_the_step_popover_use_the_accent(theme: str) -> None:
    tokens = THEME_TOKENS[theme]
    stylesheet = stylesheet_for_theme(theme)

    ring = re.search(r"QFrame#tourTargetRing \{(?P<body>[^}]*)\}", stylesheet)
    assert ring is not None
    assert f"border: 2px solid {tokens['accent']};" in ring.group("body")
    step = re.search(r"QFrame#tourStep, QFrame#tourResumeOffer \{(?P<body>[^}]*)\}", stylesheet)
    assert step is not None
    assert f"border: 1px solid {tokens['accent']};" in step.group("body")
    guidance = guidance_theme.guidance_stylesheet({**tokens, **_type_tokens()})
    # The step's primary and quiet buttons are the theme's generic kinds (no global copies).
    assert 'QPushButton[kind="primary"]' not in guidance
    assert re.search(r'^\s*QPushButton\[kind="quiet"\]', guidance, re.MULTILINE) is None
    # Amber means writes: no write token anywhere in Help, the tour or the setup.
    assert tokens["write_danger"] not in guidance
    assert tokens["write_text"] not in guidance


def _type_tokens() -> dict[str, str]:
    return {
        **{f"font_{style}": f"{points:g}pt" for style, points in type_sizes().items()},
        "family_display": '"Barlow", sans-serif',
        "family_text": '"IBM Plex Sans", sans-serif',
        "family_mono": '"IBM Plex Mono", monospace',
    }


@pytest.mark.parametrize("module", [guidance_theme, shell_styles])
def test_the_modules_name_no_raw_colour_face_or_size(module: ModuleType) -> None:
    source = Path(str(module.__file__)).read_text(encoding="utf-8")
    assert not re.search(r"#[0-9A-Fa-f]{3,8}\b", source)
    assert "rgb" not in source
    assert "palette(" not in source
    # The bundled families and their fallbacks come from the type scale.
    for face in ("Bahnschrift", "Cascadia", "Segoe", '"Barlow"', "Consolas"):
        assert face not in source, face
    assert re.search(r"font-size: \d", source) is None
