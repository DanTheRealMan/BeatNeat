"""Design-token and generated-QSS contracts for the desktop themes."""

from __future__ import annotations

import re

import pytest

from beatneat.ui.theme import (
    ROW_HEIGHT_MODES,
    TEXT_SIZE_FACTORS,
    THEME_TOKENS,
    TYPE_SCALE,
    app_stylesheet,
    resolve_theme,
    stylesheet_for_theme,
    table_row_height,
    type_sizes,
)

# The keys the design system's tokens.json defines (docs/ui/design-spec.md, "Tokens and roles").
_DESIGN_KEYS = {
    "bg",
    "sunk",
    "surface",
    "raised",
    "raised2",
    "line",
    "line_strong",
    "text",
    "text2",
    "muted",
    "accent",
    "accent2",
    "accent_ink",
    "accent_bg",
    "focus",
    "ok",
    "ok_bg",
    "danger",
    "danger_bg",
    "write_danger",
    "write_danger_hover",
    "write_danger_text",
    "write_text",
    "write_soft",
    "toast",
    "on_toast",
    "toast_muted",
    "toast_write",
    "chart_1",
    "chart_2",
    "chart_3",
    "chart_other",
    "chart_seq_1",
    "chart_seq_2",
    "chart_seq_3",
    "chart_seq_4",
}
_RETIRED_KEYS = {
    "line2",
    "warn",
    "warn2",
    "warn_bg",
    "warn_bd",
    "accent_bd",
    "ok_bd",
    "danger_bd",
    "idle",
    "idle_bg",
    "idle_bd",
}


def test_design_spec_palettes_share_one_complete_token_vocabulary() -> None:
    midnight = THEME_TOKENS["midnight"]
    daylight = THEME_TOKENS["light"]

    assert midnight.keys() == daylight.keys()
    assert midnight.keys() >= _DESIGN_KEYS
    assert not _RETIRED_KEYS & midnight.keys()
    assert midnight["bg"] == "#0A0C11"
    assert midnight["accent"] == "#7C8CF8"
    assert midnight["ok"] == "#43C79B"
    assert midnight["line_strong"] == "#6A7691"
    assert midnight["write_text"] == "#E9A94C"
    assert daylight["bg"] == "#E7EAF0"
    assert daylight["surface"] == "#FFFFFF"
    assert daylight["accent"] == "#4555D8"
    assert daylight["ok"] == "#0E7A5A"
    assert daylight["write_text"] == "#93490C"
    # focus is an alias of accent, chart-other an alias of muted.
    for tokens in (midnight, daylight):
        assert tokens["focus"] == tokens["accent"]
        assert tokens["chart_other"] == tokens["muted"]
    assert midnight["row_height"] == daylight["row_height"] == "28px"
    assert midnight["pointer_min"] == daylight["pointer_min"] == "24px"


@pytest.mark.parametrize("theme", ["midnight", "light"])
def test_soft_fills_and_every_colour_token_are_solid_hex(theme: str) -> None:
    colours = {key: value for key, value in THEME_TOKENS[theme].items() if not value.endswith("px")}

    assert all(re.fullmatch(r"#[0-9A-F]{6}", value) for value in colours.values()), colours
    for soft in ("accent_bg", "ok_bg", "danger_bg", "write_soft"):
        assert soft in colours


@pytest.mark.parametrize("theme", ["midnight", "light"])
def test_generated_stylesheet_uses_only_palette_hex_colours(theme: str) -> None:
    stylesheet = stylesheet_for_theme(theme)
    allowed = {value.upper() for value in THEME_TOKENS[theme].values() if value.startswith("#")}

    assert {value.upper() for value in re.findall(r"#[0-9A-Fa-f]{6}", stylesheet)} <= allowed
    assert "rgba(" not in stylesheet
    assert "#56b4cc" not in stylesheet.lower()


def test_both_palettes_generate_the_same_selector_contract() -> None:
    def selectors(stylesheet: str) -> tuple[str, ...]:
        return tuple(
            " ".join(match.split())
            for match in re.findall(r"(?:^|\n)\s*([^{}]+?)\s*\{", stylesheet)
        )

    assert selectors(stylesheet_for_theme("midnight")) == selectors(stylesheet_for_theme("light"))


# The selectors that may be amber: the controls and summaries that change files.
_WRITE_SELECTORS = (
    'writeAction="true"',
    'kind="write"',
    "applySelectedChangesButton",
    "embedSelectedArtworkButton",
    "undoFileChangesButton",
    "undoArtworkButton",
    'stageState="danger"',
    "writeAuthorizationHeader",
    "writeAuthorizationBoundary",
    "writeDialogTitle",
    'reviewDecisionBar[phaseActive="true"]',
    'tone="write"',
    # 0.8.5: Review's apply bar and the one write confirmation's eyebrow and write summary.
    # 0.8.65: the Apply Changes window shows the eyebrow as a chip beside its title, and the
    # write summary inside a band with its figures.
    "reviewApplyBar",
    "writeConfirmationChip",
    "writeConfirmationBand",
    "writeConfirmationSummary",
    # 0.8.9 (Activity and Tools): the kind glyph of an Activity row that changed files (amber
    # marks only those rows, design decision 3).
    'activityGlyph[writes="true"]',
    # A marked Apply step names the file-write boundary before the user reaches it.
    'QFrame#toolRunStepCard[writes="true"]',
    'QFrame#toolRunStepCard[step="now"][writes="true"]',
    # Settings identifies preferences that allow edits to library files.
    "QLabel#settingsRowWriteBadge",
    # 0.8.59: Home's Running and next marks a job that changes files with an amber edge.
    'QFrame#homeRunningJob[lane="now"][writes="true"]',
    # 0.8.59: Library quality's Shorten names previews a rename of files (the pencil, amber).
    'QFrame#homeHealthPanel QPushButton[kind="quiet"][writes="true"]',
    # 0.9.9: on the redesigned tool pages amber marks every change outside BeatNeat's own
    # records (music files, Plex, another server): the chip that says so, the Apply step and
    # the running line of a write.
    'QLabel#toolPageTouch[touch="files"]',
    'QFrame#toolPageStep[writes="true"]',
    'QFrame#toolPageStep[step="now"][writes="true"]',
    'QLabel#toolPageStepMark[step="now"][writes="true"]',
    'QFrame#toolPageRunLine[writes="true"]',
    'QProgressBar#toolPageProgress[writes="true"]',
    # 0.9.13: on the Inbox pages the bar with the answer that changes files, the sentence before
    # a permission that says what it writes, and the Undo of a run.
    'QFrame[inboxBar="write"]',
    'QFrame[inboxCard="amber"]',
    'QFrame[inboxCard="write"]',
)


@pytest.mark.parametrize("theme", ["midnight", "light"])
def test_amber_appears_only_on_write_controls_and_write_summaries(theme: str) -> None:
    """A screen with no amber cannot change anything on disk: no warning, state, highlight or
    chart rule may use a write colour."""

    tokens = THEME_TOKENS[theme]
    amber = {
        tokens[key].upper()
        for key in ("write_danger", "write_danger_hover", "write_text", "write_soft")
    }
    stylesheet = stylesheet_for_theme(theme)
    offenders = []
    for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", stylesheet):
        colours = {value.upper() for value in re.findall(r"#[0-9A-Fa-f]{6}", body)}
        if colours & amber and not any(name in selector for name in _WRITE_SELECTORS):
            offenders.append(" ".join(selector.split()))
    assert offenders == []


@pytest.mark.parametrize("theme", ["midnight", "light"])
def test_write_controls_are_amber_while_normal_primary_uses_accent(theme: str) -> None:
    stylesheet = stylesheet_for_theme(theme)
    tokens = THEME_TOKENS[theme]
    write_rule = re.search(
        r"QPushButton#applySelectedChangesButton,.*?\{(?P<body>.*?)\}",
        stylesheet,
        re.DOTALL,
    )
    undo_rule = re.search(
        r"QPushButton#undoFileChangesButton, QPushButton#undoArtworkButton \{(?P<body>.*?)\}",
        stylesheet,
        re.DOTALL,
    )
    primary_rule = re.search(
        r"QPushButton#scanButton,.*?\{(?P<body>.*?)\}",
        stylesheet,
        re.DOTALL,
    )

    assert write_rule is not None and undo_rule is not None
    for rule in (write_rule, undo_rule):
        assert f"background: {tokens['write_danger']};" in rule.group("body")
        assert f"color: {tokens['write_danger_text']};" in rule.group("body")
    assert primary_rule is not None
    assert f"background: {tokens['accent']};" in primary_rule.group("body")
    assert f"background: {tokens['write_danger']};" not in primary_rule.group("body")
    for kind in ("primary", "write", "remove", "quiet"):
        assert f'QPushButton[kind="{kind}"]' in stylesheet


@pytest.mark.parametrize("theme", ["midnight", "light"])
def test_controls_have_line_strong_boundaries_and_one_focus_ring(theme: str) -> None:
    stylesheet = stylesheet_for_theme(theme)
    tokens = THEME_TOKENS[theme]

    for selector in (
        "QPushButton",
        "QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox",
        "QCheckBox::indicator",
    ):
        rule = re.search(r"(?:^|\n)\s*" + re.escape(selector) + r"\s*\{([^{}]*)\}", stylesheet)
        assert rule is not None, selector
        assert f"1px solid {tokens['line_strong']}" in rule.group(1), selector
    focus_rules = re.findall(r":focus \{([^{}]*)\}", stylesheet)
    assert focus_rules
    assert all(f"2px solid {tokens['focus']}" in body for body in focus_rules)


@pytest.mark.parametrize("theme", ["midnight", "light"])
def test_state_badges_are_styled_by_tone_and_emphasis(theme: str) -> None:
    stylesheet = stylesheet_for_theme(theme)

    for tone in ("neutral", "accent", "ok", "danger"):
        for emphasis in ("solid", "outline"):
            assert f'QLabel[tone="{tone}"][emphasis="{emphasis}"]' in stylesheet
    assert 'tone="warn"' not in stylesheet


def test_follow_windows_resolves_to_midnight_or_daylight() -> None:
    assert resolve_theme("system", windows_dark=True) == "midnight"
    assert resolve_theme("system", windows_dark=False) == "light"
    # An unknown scheme (an older Windows, another platform) keeps the designed default.
    assert resolve_theme("system") == "midnight"
    assert resolve_theme("light", windows_dark=True) == "light"
    assert stylesheet_for_theme("system", windows_dark=False) == stylesheet_for_theme("light")
    assert stylesheet_for_theme("system", windows_dark=True) == stylesheet_for_theme("midnight")
    assert stylesheet_for_theme("midnight") == app_stylesheet()
    with pytest.raises(ValueError, match="Unsupported theme"):
        stylesheet_for_theme("sepia")


def test_text_size_multiplies_every_type_style() -> None:
    assert tuple(TEXT_SIZE_FACTORS) == (
        "small",
        "medium_small",
        "medium",
        "medium_large",
        "large",
    )
    # Today's sizes at Medium: title 22, heading 13, body 10, label 9, caption/mono/key 8.5.
    assert type_sizes() == TYPE_SCALE
    assert TYPE_SCALE == {
        "title": 22.0,
        "group_title": 19.5,
        "heading": 13.0,
        "body": 10.0,
        "label": 9.0,
        "caption": 8.5,
        "mono": 8.5,
        "key": 8.5,
    }
    assert type_sizes("large")["title"] == 26.4
    assert type_sizes("small")["heading"] == 11.7
    medium = stylesheet_for_theme("midnight")
    large = stylesheet_for_theme("midnight", "large")
    assert "font-size: 10pt" in medium
    assert "font-size: 12pt" in large and "font-size: 26.4pt" in large
    # Every font size in the sheet is one of the eight styles at that Text size.
    for name in TEXT_SIZE_FACTORS:
        sizes = {f"{points:g}pt" for points in type_sizes(name).values()}
        found = set(re.findall(r"font-size: ([^;]+);", stylesheet_for_theme("light", name)))
        assert found <= sizes, name
    with pytest.raises(ValueError, match="Unsupported font size"):
        stylesheet_for_theme("midnight", "huge")


def test_bundled_families_lead_each_stack_with_the_windows_fallbacks() -> None:
    stylesheet = stylesheet_for_theme("midnight")
    families = set(re.findall(r"font-family: ([^;]+);", stylesheet))

    assert families == {
        '"Barlow", "Barlow SemiBold", "Bahnschrift SemiBold", "Bahnschrift", '
        '"Segoe UI Semibold", "Segoe UI", sans-serif',
        '"IBM Plex Sans", "Segoe UI Variable", "Segoe UI", sans-serif',
        '"IBM Plex Mono", "Cascadia Mono", "Consolas", monospace',
    }


def test_row_height_and_text_size_set_every_row() -> None:
    assert ROW_HEIGHT_MODES == {"compact": 24, "standard": 28, "comfortable": 32, "spacious": 36}
    # Today's rows stay the default: Medium text, Standard rows.
    assert table_row_height() == 28
    assert table_row_height("medium", "standard") == 28
    assert [table_row_height("medium", mode) for mode in ROW_HEIGHT_MODES] == [24, 28, 32, 36]
    # The Text size factor applies, rounded up so text never clips.
    assert [table_row_height(name) for name in TEXT_SIZE_FACTORS] == [26, 27, 28, 31, 34]
    assert table_row_height("large", "spacious") == 44
    # Never below the 24 px pointer target.
    assert table_row_height("small", "compact") == 24
    assert table_row_height("medium_small", "compact") == 24
    assert table_row_height("medium_large", "compact") == 27
    with pytest.raises(ValueError, match="Unsupported font size"):
        table_row_height("huge")
    with pytest.raises(ValueError, match="Unsupported row height"):
        table_row_height("medium", "roomy")


@pytest.mark.parametrize("theme", ["midnight", "light"])
def test_pipeline_checkbox_tones_override_alternating_and_selected_rows(theme: str) -> None:
    stylesheet = stylesheet_for_theme(theme)
    alternate_rule = 'QTableView QCheckBox[alternateRow="true"][rowSelected="false"]'

    for tone in ("progress", "success", "attention", "failure"):
        unselected = f'QTableView QCheckBox[pipelineTone="{tone}"][rowSelected="false"]'
        selected = f'QTableView QCheckBox[pipelineTone="{tone}"][rowSelected="true"]'
        assert unselected in stylesheet
        assert selected in stylesheet
        assert stylesheet.index(unselected) > stylesheet.index(alternate_rule)


def _contrast(one: str, other: str) -> float:
    """The contrast of two colors as WCAG counts it (1 to 21)."""

    def light(color: str) -> float:
        parts = [int(color[at : at + 2], 16) / 255 for at in (1, 3, 5)]
        red, green, blue = (
            part / 12.92 if part <= 0.04045 else ((part + 0.055) / 1.055) ** 2.4 for part in parts
        )
        return 0.2126 * red + 0.7152 * green + 0.0722 * blue

    low, high = sorted((light(one), light(other)))
    return (high + 0.05) / (low + 0.05)


@pytest.mark.parametrize("theme", ["midnight", "light"])
def test_an_unticked_box_stands_out_in_every_row_of_a_list(theme: str) -> None:
    """The system's own box was almost invisible in a row that isn't chosen."""

    rule = re.search(r"QAbstractItemView::indicator \{([^}]*)\}", stylesheet_for_theme(theme))
    assert rule is not None
    border = re.search(r"border: 1px solid (#[0-9A-Fa-f]{6});", rule[1])
    assert border is not None
    tokens = THEME_TOKENS[theme]
    for row in ("sunk", "surface", "raised", "raised2", "accent_bg"):
        assert _contrast(border[1], tokens[row]) >= 3, row


def test_midnight_scrollbars_have_a_high_contrast_hoverable_thumb() -> None:
    tokens = THEME_TOKENS["midnight"]
    stylesheet = stylesheet_for_theme("midnight")

    assert tokens["scroll_thumb"] != tokens["scroll_track"]
    assert tokens["scroll_thumb_hover"] != tokens["scroll_thumb"]
    assert f"background: {tokens['scroll_thumb']};" in stylesheet
    assert f"background: {tokens['scroll_thumb_hover']};" in stylesheet
    assert "QScrollBar::handle:vertical:hover" in stylesheet
    assert "QScrollBar::handle:horizontal:hover" in stylesheet


@pytest.mark.parametrize("theme", ["midnight", "light", "system"])
def test_buttons_have_a_visible_depressed_press_state(theme: str) -> None:
    stylesheet = stylesheet_for_theme(theme)

    assert "QPushButton:pressed" in stylesheet
    assert "QToolButton" in stylesheet and ":pressed" in stylesheet
    assert "padding: 7px 11px 5px 13px" in stylesheet


def test_the_design_spec_lists_every_token_value() -> None:
    """docs/ui/design-spec.md section 2.2 states the same values as THEME_TOKENS."""

    from pathlib import Path

    spec = (Path(__file__).resolve().parents[2] / "docs" / "ui" / "design-spec.md").read_text(
        encoding="utf-8"
    )
    rows = re.findall(
        r"^\| `[a-z0-9-]+` \| `(\w+)` \| `(#[0-9A-F]{6})` \| `(#[0-9A-F]{6})` \|", spec, re.M
    )
    listed = {key: (midnight, daylight) for key, midnight, daylight in rows}
    expected = {
        key: (value, THEME_TOKENS["light"][key])
        for key, value in THEME_TOKENS["midnight"].items()
        if value.startswith("#") and not key.startswith("scroll_")
    }
    assert listed == expected


@pytest.mark.parametrize("theme", ["midnight", "light"])
def test_every_type_style_has_a_property_selector(theme: str) -> None:
    """New widgets take a type style by property (``typeStyle``) instead of a raw size."""

    stylesheet = stylesheet_for_theme(theme, "large")
    for style in ("title", "heading", "body", "bodyStrong", "label", "caption", "mono", "key"):
        assert f'QLabel[typeStyle="{style}"]' in stylesheet, style
    heading = re.search(r'QLabel\[typeStyle="heading"\][^{]*\{([^}]*)\}', stylesheet)
    assert heading is not None and "font-size: 15.6pt" in heading.group(1)
