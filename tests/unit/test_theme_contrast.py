"""WCAG contrast of the design tokens' text and control pairs, in both themes.

A regression guard: the pairs are the ones the design system's usage notes name
(docs/ui/design-spec.md, "Tokens and roles"). A token change that drops a pair below its
threshold fails here before it reaches a screen.
"""

from __future__ import annotations

import pytest

from beatneat.ui.theme import THEME_TOKENS

_TEXT = 4.5  # WCAG 2.2 SC 1.4.3, normal text
_NON_TEXT = 3.0  # WCAG 2.2 SC 1.4.11, user-interface components


def _channel(value: int) -> float:
    srgb = value / 255
    return srgb / 12.92 if srgb <= 0.04045 else ((srgb + 0.055) / 1.055) ** 2.4


def _luminance(colour: str) -> float:
    red, green, blue = (int(colour[index : index + 2], 16) for index in (1, 3, 5))
    return 0.2126 * _channel(red) + 0.7152 * _channel(green) + 0.0722 * _channel(blue)


def contrast(foreground: str, background: str) -> float:
    lighter, darker = sorted((_luminance(foreground), _luminance(background)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


def test_the_formula_matches_the_reference_values() -> None:
    assert contrast("#000000", "#FFFFFF") == pytest.approx(21.0)
    assert contrast("#FFFFFF", "#FFFFFF") == pytest.approx(1.0)
    assert contrast("#767676", "#FFFFFF") == pytest.approx(4.54, abs=0.01)


_PAIRS: tuple[tuple[str, str, float], ...] = (
    *(
        (text, ground, _TEXT)
        for text in ("text", "text2", "muted")
        for ground in ("surface", "raised", "raised2")
    ),
    *((tone, "surface", _TEXT) for tone in ("accent", "ok", "danger")),
    ("accent_ink", "accent", _TEXT),
    ("accent_ink", "accent2", _TEXT),
    ("write_danger_text", "write_danger", _TEXT),
    ("write_danger_text", "write_danger_hover", _TEXT),
    ("line_strong", "surface", _NON_TEXT),
    # The soft fills carry their tone's word (badges, chips, banners, write summaries).
    ("accent", "accent_bg", _TEXT),
    ("ok", "ok_bg", _TEXT),
    ("danger", "danger_bg", _TEXT),
    ("write_text", "write_soft", _TEXT),
    ("write_text", "surface", _TEXT),
    ("text", "write_soft", _TEXT),
    # Completion messages.
    ("on_toast", "toast", _TEXT),
    ("toast_muted", "toast", _TEXT),
    ("toast_write", "toast", _TEXT),
)


@pytest.mark.parametrize("theme", ["midnight", "light"])
@pytest.mark.parametrize(("foreground", "background", "minimum"), _PAIRS)
def test_token_pairs_meet_their_contrast_minimum(
    theme: str, foreground: str, background: str, minimum: float
) -> None:
    tokens = THEME_TOKENS[theme]
    ratio = contrast(tokens[foreground], tokens[background])

    assert ratio >= minimum, f"{theme}: {foreground} on {background} is {ratio:.2f}:1"
