"""0.8.4 part A: Follow Windows, the Row height setting and the state badges in the desktop."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QTableView

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui import appearance
from beatneat.ui.appearance import (
    ROW_HEIGHT_CHOICES,
    THEME_SWITCH_CHOICES,
    WindowsThemeFollower,
    windows_prefers_dark,
)
from beatneat.ui.design_system import (
    COVER_STATE_VOCABULARY,
    STATE_EMPHASES,
    STATE_TONES,
    STATE_VOCABULARY,
    LegendView,
    StateBadge,
    TopBar,
    state_badge_text,
)
from beatneat.ui.main_window import MainWindow
from beatneat.ui.rule_names import conflict_lines, conflict_status, plain_rule_text
from beatneat.ui.theme import stylesheet_for_theme

# The design's state table (docs/ui/design-spec.md, "State vocabulary").
_EXPECTED_STATES = {
    "not_started": ("Not started", "neutral", "outline", "○"),
    "read": ("Read", "neutral", "solid", "●"),
    "no_match": ("No match", "neutral", "outline", "∅"),
    "retryable": ("Retryable", "neutral", "outline", "↻"),
    "unresolved": ("Unresolved", "neutral", "outline", "?"),
    # 0.8.10: identified, its tags already match.
    "up_to_date": ("Up to date", "neutral", "solid", "✓"),
    "ready": ("Ready", "accent", "solid", "→"),
    "approved": ("Approved", "accent", "outline", "✓"),
    "applied": ("Applied", "ok", "solid", "✓"),
    "undone": ("Undone", "neutral", "solid", "↻"),
    "blocked": ("Blocked", "danger", "outline", "!"),
    "failed": ("Failed", "danger", "solid", "✕"),
}


_EXPECTED_SHAPES = {
    "not_started": "circle",
    "read": "dot",
    "no_match": "slashed_circle",
    "retryable": "cycle",
    "unresolved": "question",
    "up_to_date": "check",
    "ready": "arrow",
    "approved": "check",
    "applied": "check",
    "undone": "cycle",
    "blocked": "exclamation",
    "failed": "cross",
}


def _painted_glyph_pixels(badge: StateBadge) -> int:
    """How many pixels of the badge's glyph box are at least half covered by its text colour.

    Coverage is measured from the box's background (its most common colour) towards the text
    colour, so a thin antialiased stroke counts on a 1x screen as well as at high DPI.
    """

    image = badge.grab().toImage()
    ratio = image.devicePixelRatio()
    box = badge.glyph_rect()
    colour = badge.palette().color(badge.foregroundRole())
    text = (colour.red(), colour.green(), colour.blue())
    pixels = []
    for x in range(int(box.left() * ratio), int(box.right() * ratio) + 1):
        for y in range(int(box.top() * ratio), int(box.bottom() * ratio) + 1):
            pixel = image.pixelColor(x, y)
            pixels.append((pixel.red(), pixel.green(), pixel.blue()))
    background = Counter(pixels).most_common(1)[0][0]
    full = sum(abs(t - b) for t, b in zip(text, background, strict=True))
    assert full > 60, (text, background)  # the text colour stands out from the badge
    return sum(
        1
        for pixel in pixels
        if sum(abs(p - b) for p, b in zip(pixel, background, strict=True)) * 2 >= full
    )


@pytest.mark.parametrize("theme", ["midnight", "light"])
def test_each_badge_paints_its_glyph_in_its_text_colour_sized_from_the_type_scale(
    qtbot: Any, restore_stylesheet: Any, theme: str
) -> None:
    application = QApplication.instance()
    assert isinstance(application, QApplication)
    sizes: dict[str, int] = {}
    for font_size in ("small", "large"):
        application.setStyleSheet(stylesheet_for_theme(theme, font_size))
        for state in STATE_VOCABULARY:
            badge = StateBadge(state.key)
            qtbot.addWidget(badge)
            badge.show()
            badge.ensurePolished()
            QApplication.processEvents()
            box = badge.glyph_rect()
            # The glyph sits before the word, inside the badge, and is drawn (not a font glyph).
            assert box.left() >= 0 and box.right() < badge.contentsRect().left()
            assert box.width() == box.height() == badge.glyph_size()
            assert _painted_glyph_pixels(badge) > 4, (theme, font_size, state.key)
            sizes.setdefault(font_size, badge.glyph_size())
            assert badge.glyph_size() == sizes[font_size]
            badge.close()
    # The glyph grows with the Text size, like the word.
    assert sizes["large"] > sizes["small"]


@pytest.fixture
def restore_stylesheet() -> Any:
    application = QApplication.instance()
    assert isinstance(application, QApplication)
    original = application.styleSheet()
    yield application
    application.setStyleSheet(original)


def test_the_state_vocabulary_follows_the_design_table(qtbot: Any) -> None:
    assert [state.key for state in STATE_VOCABULARY] == list(_EXPECTED_STATES)
    for state in STATE_VOCABULARY:
        word, tone, emphasis, glyph = _EXPECTED_STATES[state.key]
        assert (state.word, state.tone, state.emphasis, state.glyph) == (
            word,
            tone,
            emphasis,
            glyph,
        )
        assert state.tone in STATE_TONES and state.emphasis in STATE_EMPHASES
        badge = StateBadge(state.key)
        qtbot.addWidget(badge)
        # The word always shows as text; the glyph is painted before it (a vector shape, the
        # same in every font). The accessible name is the word alone; state_badge_text keeps
        # "glyph word" for logs and plain-text places.
        assert badge.text() == word
        assert state_badge_text(state) == f"{glyph} {word}"
        assert badge.glyph_shape == _EXPECTED_SHAPES[state.key]
        assert badge.accessibleName() == word
        assert badge.property("tone") == tone
        assert badge.property("emphasis") == emphasis
        assert badge.toolTip() == state.meaning
    assert "warn" not in {state.tone for state in STATE_VOCABULARY}


def test_the_legend_is_generated_from_the_same_vocabulary(qtbot: Any) -> None:
    # 0.8.36 (V-19): the legend lives in Help (LegendView); its window of its own is gone.
    legend = LegendView()
    qtbot.addWidget(legend)

    badges = legend.findChildren(StateBadge)
    # The track states, then the Albums view's cover states (COVER_STATE_VOCABULARY).
    assert [badge.property("stateKey") for badge in badges] == [
        *_EXPECTED_STATES,
        *(state.key for state in COVER_STATE_VOCABULARY),
    ]
    cover_meanings = [
        label.text() for label in legend.findChildren(QLabel, "legendCoverStateMeaning")
    ]
    assert cover_meanings == [state.meaning for state in COVER_STATE_VOCABULARY]
    meanings = [label.text() for label in legend.findChildren(QLabel, "legendStateMeaning")]
    assert meanings == [state.meaning for state in STATE_VOCABULARY]
    texts = " ".join(label.text() for label in legend.findChildren(QLabel))
    assert "Yellow" not in texts and "amber" in texts.casefold()


def test_the_theme_switch_offers_follow_windows(qtbot: Any) -> None:
    bar = TopBar(theme="system")
    qtbot.addWidget(bar)
    switch = bar.theme_switch

    assert [switch.itemText(index) for index in range(switch.count())] == [
        label for label, _value in THEME_SWITCH_CHOICES
    ]
    assert [switch.itemData(index) for index in range(switch.count())] == [
        "midnight",
        "light",
        "system",
    ]
    assert switch.currentText() == "Follow Windows"
    # An unknown saved value shows Follow Windows rather than a wrong palette.
    other = TopBar(theme="sepia")
    qtbot.addWidget(other)
    assert other.theme_switch.currentData() == "system"


def test_the_read_only_chip_is_neutral_with_a_padlock(qtbot: Any) -> None:
    bar = TopBar(theme="midnight")
    qtbot.addWidget(bar)

    bar.set_writer_state("Read-only", detail="held", can_take_over=True, lock=True)
    chip = bar.writer_chip
    assert chip.property("tone") == "neutral"
    assert chip.has_lock() and not chip.icon().isNull()
    assert chip.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonTextBesideIcon
    bar.set_writer_state("Recovering", tone="accent")
    assert not chip.has_lock() and chip.icon().isNull()


def test_new_installations_follow_windows_and_saved_choices_are_kept(tmp_path: Path) -> None:
    assert UserSettings().theme == "system"
    assert UserSettings().table_row_height_mode == "standard"
    session_factory = create_session_factory(create_database(tmp_path / "theme.sqlite3"))
    with session_factory() as session:
        assert UserSettingsRepository(session).load().theme == "system"
        UserSettingsRepository(session).save(UserSettings(theme="midnight"))
        session.commit()
    with session_factory() as session:
        assert UserSettingsRepository(session).load().theme == "midnight"


def test_follow_windows_switches_with_the_windows_colour_scheme(
    qtbot: Any, restore_stylesheet: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    del qtbot
    application = restore_stylesheet
    scheme: dict[str, bool | None] = {"dark": True}
    monkeypatch.setattr(appearance, "windows_prefers_dark", lambda: scheme["dark"])
    saved = {"theme": "system", "font_size": "medium"}
    follower = WindowsThemeFollower(lambda: (saved["theme"], saved["font_size"]))
    application.setStyleSheet(stylesheet_for_theme("midnight"))
    assert follower.shown_theme == "midnight"

    scheme["dark"] = False
    assert follower.follow() is True
    assert application.styleSheet() == stylesheet_for_theme("light")
    assert follower.shown_theme == "light"
    # The same scheme again changes nothing (no needless re-polish).
    assert follower.follow() is False

    # A fixed theme ignores Windows.
    saved["theme"] = "midnight"
    scheme["dark"] = True
    assert follower.follow() is False
    assert application.styleSheet() == stylesheet_for_theme("light")


def test_the_colour_scheme_reads_unknown_offscreen(qtbot: Any) -> None:
    del qtbot
    assert windows_prefers_dark() in {True, False, None}


def test_row_height_is_a_setting_next_to_text_size_and_resizes_rows(
    qtbot: Any, tmp_path: Path, restore_stylesheet: QApplication
) -> None:
    del restore_stylesheet
    session_factory = create_session_factory(create_database(tmp_path / "rows.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    combo = window.findChild(QComboBox, "rowHeightComboBox")
    assert combo is window.settings_controls.row_height_setting
    assert [combo.itemData(index) for index in range(combo.count())] == [
        value for _label, value in ROW_HEIGHT_CHOICES
    ]
    assert combo.currentData() == "standard"
    theme = window.findChild(QComboBox, "themeComboBox")
    assert [theme.itemText(index) for index in range(theme.count())] == [
        "Midnight",
        "Daylight",
        "Follow Windows",
    ]
    # The row sits directly below Text size on the Appearance tab.
    form = window.settings_controls.font_size_setting.parentWidget().layout()
    rows = [form.itemAt(index).widget() for index in range(form.count())]
    assert rows.index(combo) > rows.index(window.settings_controls.font_size_setting)
    assert rows.index(combo) - rows.index(window.settings_controls.font_size_setting) <= 2
    tables = window.findChildren(QTableView)
    assert tables and all(table.verticalHeader().defaultSectionSize() == 28 for table in tables)

    combo.setCurrentIndex(combo.findData("spacious"))
    window.save_settings()
    assert all(table.verticalHeader().defaultSectionSize() == 36 for table in tables)
    with session_factory() as session:
        assert UserSettingsRepository(session).load().table_row_height_mode == "spacious"

    window.settings_controls.font_size_setting.setCurrentIndex(
        window.settings_controls.font_size_setting.findData("large")
    )
    combo.setCurrentIndex(combo.findData("compact"))
    window.save_settings()
    assert all(table.verticalHeader().defaultSectionSize() == 29 for table in tables)


def test_rule_conflict_evidence_and_settings_name_rules_by_their_labels() -> None:
    summary = plain_rule_text(
        "Rules (ce), (v), (ch) disagreed; (ch) won by precedence: the edition carries another "
        "recording"
    )
    assert summary == (
        "Rules “Song only on a foreign edition”, “Longer take” and "
        "“Ruled edition with another recording” disagreed; “Ruled edition with "
        "another recording” won by precedence: the edition carries another recording"
    )
    assert plain_rule_text("3 file(s) kept") == "3 file(s) kept"
    from beatneat.application import rule_conflicts

    conflicts = rule_conflicts.detect(UserSettings())
    for text in (conflict_status(conflicts), *conflict_lines(conflicts)):
        assert "(ce)" not in text and "(v)" not in text and "(ch)" not in text, text
