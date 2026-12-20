"""0.8.62: the documentation's callout icons are small and unboxed.

"The informational icons in the documentation are overly large, and don't need a box around
them." Each callout showed the left menu's boxed 26 px icon; it shows a 16 px one-colour glyph
in its tone's colour, centred on the title's first line, in both themes and at every Text size.
"""

from __future__ import annotations

from typing import Any

import pytest
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QVBoxLayout

from beatneat.ui.documentation_model import CalloutTone, DocCallout
from beatneat.ui.documentation_rendering import CalloutIcon, callout_widget
from beatneat.ui.theme import THEME_TOKENS, stylesheet_for_theme

# Each tone's colour token (theme.py: QLabel#documentationCalloutIcon); amber is for file-changing
# controls only, never a callout.
TONE_TOKENS: dict[str, str] = {
    "info": "accent",
    "warning": "danger",
    "safety": "ok",
    "tip": "text2",
}
TONES: tuple[CalloutTone, ...] = ("info", "warning", "safety", "tip")
OTHER_THEME = {"midnight": "light", "light": "midnight"}


def _callouts() -> list[DocCallout]:
    blocks = [DocCallout(tone, f"A {tone} note", "Words that explain it.") for tone in TONES]
    # A callout that names its own glyph (the Using BeatNeat with AI chapter's two), and one
    # that names an icon the vocabulary does not draw (the tone's glyph shows).
    blocks.append(DocCallout("info", "Looking is free", "Reads are free.", icon_name="research"))
    blocks.append(DocCallout("tip", "Undo", "Every batch has an Undo.", icon_name="history"))
    blocks.append(DocCallout("safety", "Fallback", "The tone's glyph.", icon_name="kind-disc"))
    return blocks


def _section(qtbot: Any) -> tuple[QFrame, list[QFrame]]:
    section = QFrame()
    section.setObjectName("documentationSection")
    layout = QVBoxLayout(section)
    frames: list[QFrame] = []
    for block in _callouts():
        frame = callout_widget(block, lambda _href: None)
        assert isinstance(frame, QFrame)
        layout.addWidget(frame)
        frames.append(frame)
    qtbot.addWidget(section)
    section.resize(900, 700)
    section.show()
    qtbot.waitExposed(section)
    return section, frames


def _opaque_colours(image: QImage) -> set[str]:
    return {
        image.pixelColor(x, y).name()
        for y in range(image.height())
        for x in range(image.width())
        if image.pixelColor(x, y).alpha() == 255
    }


def _coverage(image: QImage) -> float:
    """The share of the square the glyph mostly covers (a glyph about 0.3, a boxed menu icon
    0.75)."""

    covered = sum(
        1
        for y in range(image.height())
        for x in range(image.width())
        if image.pixelColor(x, y).alpha() >= 128
    )
    return covered / (image.width() * image.height())


def _border_alpha(image: QImage) -> int:
    width, height = image.width(), image.height()
    ring = [(x, 0) for x in range(width)] + [(x, height - 1) for x in range(width)]
    ring += [(0, y) for y in range(height)] + [(width - 1, y) for y in range(height)]
    return max(image.pixelColor(x, y).alpha() for x, y in ring)


def _icon(frame: QFrame) -> CalloutIcon:
    icon = frame.findChild(CalloutIcon, "documentationCalloutIcon")
    assert icon is not None
    return icon


def _tone_colour(theme: str, tone: str) -> str:
    return QColor(THEME_TOKENS[theme][TONE_TOKENS[tone]]).name()


def _tinted(frames: list[QFrame], theme: str) -> bool:
    """Every glyph is drawn in its tone's colour (a glyph is drawn again once its label has its
    colours: action_icons' tint filter, an event-loop turn later)."""

    return all(
        _opaque_colours(_icon(frame).pixmap().toImage())
        == {_tone_colour(theme, str(frame.property("tone")))}
        for frame in frames
    )


def _assert_glyphs(frames: list[QFrame], theme: str) -> None:
    for frame in frames:
        tone = str(frame.property("tone"))
        icon = _icon(frame)
        pixmap = icon.pixmap()
        assert not pixmap.isNull(), tone
        size = pixmap.deviceIndependentSize()
        assert size.width() <= 18 and size.height() <= 18, (tone, size)
        assert icon.width() <= 18, tone
        image = pixmap.toImage()
        # No box: the edge of the glyph's square is empty and most of it is (a boxed menu
        # icon fills its square), and the glyph is one colour, its tone's.
        assert _border_alpha(image) == 0, tone
        assert _coverage(image) < 0.4, tone
        assert _opaque_colours(image) == {_tone_colour(theme, tone)}, (tone, theme)


@pytest.mark.parametrize("theme", ["midnight", "light"])
def test_callout_icons_are_small_unboxed_glyphs_in_their_tone_colour(
    qtbot: Any, theme: str
) -> None:
    application = QApplication.instance()
    assert isinstance(application, QApplication)
    application.setStyleSheet(stylesheet_for_theme(theme))
    _section_widget, frames = _section(qtbot)

    qtbot.waitUntil(lambda: _tinted(frames, theme))
    _assert_glyphs(frames, theme)
    keys = [_icon(frame).property("actionIconKey") for frame in frames]
    assert keys == ["info", "warning", "shield", "tip", "research", "history", "shield"]
    # The callout still names itself for a screen reader.
    assert frames[1].accessibleName() == "Warning note: A warning note"

    # A theme switch draws each glyph again in the new theme's tone colour.
    other = OTHER_THEME[theme]
    application.setStyleSheet(stylesheet_for_theme(other))
    qtbot.waitUntil(lambda: _tinted(frames, other))
    _assert_glyphs(frames, other)


def _misplaced(frames: list[QFrame]) -> list[str]:
    """The callouts whose glyph is not on its title's first line, or whose title is not where
    its words start."""

    problems: list[str] = []
    for frame in frames:
        tone = str(frame.property("tone"))
        icon = _icon(frame)
        title = frame.findChild(QLabel, "documentationCalloutTitle")
        text = frame.findChild(QLabel, "documentationCalloutText")
        assert title is not None and text is not None
        # The title starts where the words below it do (no badge padding on an info title).
        if title.geometry().left() != text.geometry().left():
            problems.append(f"{tone}: title at {title.geometry().left()}")
        if title.contentsRect().topLeft().toTuple() != (0, 0):
            problems.append(f"{tone}: title padded")
        # The glyph's middle meets the middle of the title's first line, 8 px before it (a line
        # shorter than the glyph: the glyph starts with it; the bundled IBM Plex Sans at Small
        # text is 15 px, so at most half a pixel off).
        line = title.fontMetrics().height()
        if line >= CalloutIcon.SIZE:
            middle = title.geometry().top() + line / 2
            if abs(icon.geometry().center().y() + 0.5 - middle) > 1:
                problems.append(f"{tone}: glyph middle {icon.geometry()} for line {middle}")
        elif icon.geometry().top() != title.geometry().top():
            problems.append(f"{tone}: glyph top {icon.geometry().top()}")
        if title.geometry().left() - icon.geometry().right() - 1 != 8:
            problems.append(f"{tone}: gap {title.geometry().left() - icon.geometry().right()}")
        if icon.height() != max(CalloutIcon.SIZE, line):
            problems.append(f"{tone}: glyph {icon.height()} px tall for a {line} px line")
    return problems


@pytest.mark.parametrize("text_size", ["small", "medium", "large"])
def test_callout_icon_sits_on_the_titles_first_line(qtbot: Any, text_size: str) -> None:
    application = QApplication.instance()
    assert isinstance(application, QApplication)
    application.setStyleSheet(stylesheet_for_theme("midnight", text_size))
    _section_widget, frames = _section(qtbot)
    application.processEvents()

    assert _misplaced(frames) == []

    # A new Text size while the guide is open: the glyph follows the title's new line.
    other = "small" if text_size == "large" else "large"
    application.setStyleSheet(stylesheet_for_theme("midnight", other))
    qtbot.waitUntil(lambda: _misplaced(frames) == [])
