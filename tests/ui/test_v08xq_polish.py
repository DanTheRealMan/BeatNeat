"""0.8.26 polish (found testing 0.8.25 at 4K / 150 %).

The design system's badge glyphs are painted, never typed (IBM Plex Sans' check mark reads as a
square root, and the bundled fonts lack the circle, the slashed circle and the cross); the Why
area's heading is never cut short (the state word wraps under it); a key cap keeps its compact
size beside a taller button; Review's pipeline ribbon folded away (remembered) to give the
proposal height; Review's cover status carries its Pause, Stop and Continue (tested with the job
controls); long Settings choice boxes give up width beside Help, and the ffmpeg path wraps at its
folders (tested with lossless conversion). The Why area's section summaries wrap instead of
being cut, and a precedence chip keeps the separator after it on its line. Review's proposal
keeps 420 px in a narrow window (tested with the split). A synthetic database only.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QRect, QRectF
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPalette
from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QPushButton
from tests.ui import test_v08xw_review_why_panel as why

from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.models import AppSettingModel
from beatneat.db.ui_state_repository import (
    REVIEW_SPLIT_KEY,
    ReviewSplitState,
    ReviewSplitStateRepository,
)
from beatneat.ui import albums_view
from beatneat.ui.design_system import GlyphLabel
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.settings_workspace import COMBO_SHRINK_CHARACTERS, _let_shrink

BADGE_GLYPHS = ("\u25cb", "\u25cf", "\u2205", "\u21bb", "?", "\u2192", "\u2713", "!", "\u2715")


@pytest.fixture
def factory(tmp_path: Path) -> SessionFactory:
    return why._library(tmp_path)


def _shown(qtbot: Any, factory: SessionFactory, width: int = 1500) -> MainWindow:
    window = MainWindow(factory, user_settings=UserSettings(review_why_pane_start="expanded"))
    qtbot.addWidget(window)
    window.resize(width, 900)
    window.show()
    qtbot.waitExposed(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    _settle(qtbot)
    return window


def _settle(qtbot: Any, ms: int = 60) -> None:
    QApplication.processEvents()
    qtbot.wait(ms)


def _ink(image: QImage, box: QRect, color: QColor) -> int:
    """Pixels inside ``box`` close to ``color`` (antialiased edges vary; the count does not)."""

    count = 0
    for x in range(max(0, box.left()), min(image.width(), box.right() + 1)):
        for y in range(max(0, box.top()), min(image.height(), box.bottom() + 1)):
            pixel = image.pixelColor(x, y)
            near = (
                abs(pixel.red() - color.red())
                + abs(pixel.green() - color.green())
                + abs(pixel.blue() - color.blue())
            )
            count += near < 120
    return count


def _grab(label: QLabel) -> QImage:
    label.resize(label.sizeHint())
    return label.grab().toImage()


def _coloured(label: QLabel, color: str) -> QLabel:
    palette = label.palette()
    palette.setColor(QPalette.ColorRole.WindowText, QColor(color))
    palette.setColor(QPalette.ColorRole.Window, QColor("#000000"))
    label.setPalette(palette)
    label.setAutoFillBackground(True)
    return label


@pytest.mark.parametrize("glyph", BADGE_GLYPHS)
def test_every_badge_glyph_is_painted_in_the_labels_colour(qtbot: Any, glyph: str) -> None:
    label = _coloured(GlyphLabel(glyph, "Kept"), "#ff2020")
    qtbot.addWidget(label)
    label.resize(label.sizeHint())
    assert label.glyph_shape is not None
    # The glyph is not text: the label reads its words alone; the glyph sits left of them.
    assert label.text() == "Kept" and glyph not in label.text()
    assert label.contentsMargins().left() >= label.glyph_size()
    box = label.glyph_rect()
    assert box.right() <= label.contentsRect().left()
    assert box.top() >= 0 and box.bottom() <= label.height()
    image = _grab(label)
    assert _ink(image, box.toAlignedRect(), QColor("#ff2020")) > 0
    # Another colour (another theme) paints the glyph in that colour instead.
    _coloured(label, "#20a0ff")
    image = _grab(label)
    assert _ink(image, box.toAlignedRect(), QColor("#20a0ff")) > 0
    assert _ink(image, box.toAlignedRect(), QColor("#ff2020")) == 0


def test_a_glyph_alone_is_centred_and_any_other_character_is_drawn_as_text(qtbot: Any) -> None:
    mark = _coloured(GlyphLabel("\u2713"), "#ff2020")
    qtbot.addWidget(mark)
    mark.setFixedSize(22, 22)
    box = mark.glyph_rect()
    assert abs(box.center().x() - mark.contentsRect().center().x()) <= 1
    assert mark.contentsMargins().left() == 0 and mark.glyph_words() == "Yes"
    assert _ink(mark.grab().toImage(), box.toAlignedRect(), QColor("#ff2020")) > 0
    alone = GlyphLabel("!")
    qtbot.addWidget(alone)
    # With no text the label still has room for its glyph on a text line.
    assert alone.sizeHint().width() >= alone.glyph_size()
    assert alone.sizeHint().height() >= alone.fontMetrics().height()
    dash = _coloured(GlyphLabel("\u2013"), "#ff2020")
    qtbot.addWidget(dash)
    assert dash.glyph_shape is None and dash.text() == ""
    dash.setFixedSize(30, 30)
    assert _ink(dash.grab().toImage(), dash.rect(), QColor("#ff2020")) > 0


def test_the_why_area_paints_its_checks_and_crosses(qtbot: Any, factory: SessionFactory) -> None:
    window = _shown(qtbot, factory)
    why._select(window, "Afterglow")
    _settle(qtbot)
    panel = window.review_page.review_why_panel
    panel.evidence_section.set_open(True)
    song = panel.step_rows[0]
    chips = [chip for chip in song.chips if isinstance(chip, GlyphLabel)]
    assert [chip.glyph for chip in chips] == ["\u2713", "\u2713", "\u2715"]
    assert song.chips[0].text() == "Fingerprint"
    assert song.chips[2].text() == "<s>File name</s>"
    lines = [line for step in panel.step_rows for line in step.checks]
    checks = [line for line in lines if isinstance(line, GlyphLabel)]
    assert checks and len(checks) == len(lines)
    assert {line.glyph for line in checks} == {"\u2713"}
    assert all("\u2713" not in line.text() for line in checks)
    glyphs = panel.findChildren(GlyphLabel, "reviewWhyEvidenceGlyph")
    assert {glyph.glyph for glyph in glyphs} >= {"\u2713", "!"}
    assert isinstance(panel.findChild(QLabel, "reviewWhyCheckMark"), GlyphLabel)
    settled = panel.findChild(QLabel, "reviewWhySettledMark")
    assert isinstance(settled, GlyphLabel) and settled.accessibleName() == "Settled"
    # No label of the area types a badge glyph any more: each one is painted.
    for label in panel.findChildren(QLabel):
        assert not any(glyph in label.text() for glyph in ("\u2713", "\u2715")), label.text()
    window.close()


def test_the_heading_is_never_cut_short_the_state_wraps_under_it(
    qtbot: Any, factory: SessionFactory
) -> None:
    window = _shown(qtbot, factory)
    why._select(window, "Afterglow")
    _settle(qtbot)
    panel = window.review_page.review_why_panel
    heading, state = panel.heading, panel.state_label
    assert state.text() == "Needs your review"
    layout = panel.heading_row.layout()
    assert layout is not None
    # Room for both: one line, the state word at the right end.
    wide = heading.sizeHint().width() + state.sizeHint().width() + 80
    layout.setGeometry(QRect(0, 0, wide, 60))
    assert heading.geometry().top() == pytest.approx(state.geometry().top(), abs=8)
    margins = layout.contentsMargins()
    assert state.geometry().right() == wide - margins.right() - 1
    # Room for the heading alone: the state word goes under it and the heading stays whole.
    title = layout.itemAt(0)
    assert title is not None
    narrow = title.sizeHint().width() + margins.left() + margins.right()
    layout.setGeometry(QRect(0, 0, narrow, layout.heightForWidth(narrow)))
    assert heading.geometry().width() >= heading.sizeHint().width()
    assert state.geometry().top() >= heading.geometry().bottom()
    assert panel.heading_row.heightForWidth(narrow) > panel.heading_row.heightForWidth(wide)
    window.close()


def test_a_chip_separator_never_starts_a_line(qtbot: Any, factory: SessionFactory) -> None:
    window = _shown(qtbot, factory)
    why._select(window, "Afterglow")
    _settle(qtbot)
    panel = window.review_page.review_why_panel
    song = panel.step_rows[0]
    holder = song.chips[0].parentWidget()
    assert holder is not None and holder.objectName() == "reviewWhyChips"
    separators = holder.findChildren(QLabel, "reviewWhyChipSeparator")
    assert len(separators) == len(song.chips) - 1
    row = holder.layout()
    assert row is not None
    # So narrow that every chip needs a line of its own: each separator stays after its chip.
    narrow = max(chip.sizeHint().width() for chip in song.chips) + 30
    row.setGeometry(QRect(0, 0, narrow, row.heightForWidth(narrow)))
    tops = [chip.geometry().top() for chip in song.chips]
    assert len(set(tops)) == len(song.chips)
    for chip, separator in zip(song.chips, separators, strict=False):
        assert separator.geometry().left() > chip.geometry().left()
        assert abs(separator.geometry().center().y() - chip.geometry().center().y()) <= 2
    window.close()


def test_a_section_summary_wraps_instead_of_being_cut(qtbot: Any, factory: SessionFactory) -> None:
    window = _shown(qtbot, factory)
    why._select(window, "Afterglow")
    _settle(qtbot)
    panel = window.review_page.review_why_panel
    for section in panel.sections.values():
        summary = section.summary
        assert summary.wordWrap()
        assert summary.toolTip() == summary.text()
    rules = panel.rules_section.summary
    assert rules.text() == "14 more · none changed this proposal"
    assert rules.heightForWidth(60) > rules.heightForWidth(1000)
    window.close()


def test_a_key_cap_keeps_its_compact_size_beside_a_taller_button(
    qtbot: Any, factory: SessionFactory
) -> None:
    window = _shown(qtbot, factory)
    why._select(window, "Afterglow")
    _settle(qtbot)
    panel = window.review_page.review_why_panel
    cap = panel.evidence_key.caps[0]
    assert cap.objectName() == "keyCap" and cap.text() == "E"
    assert cap.height() <= cap.sizeHint().height()
    assert cap.width() <= cap.sizeHint().width()
    # Centred on the button's line, not stretched to its height.
    button = panel.open_evidence_button
    centre = cap.mapTo(panel, cap.rect().center()).y()
    assert abs(centre - button.mapTo(panel, button.rect().center()).y()) <= 2
    window.close()


def test_review_has_no_pipeline_band_and_keeps_its_split(
    qtbot: Any, factory: SessionFactory
) -> None:
    """0.8.58 (option D): the band and its Hide steps are gone; a split document that remembers
    a folded band still loads, and Review keeps the divider's share."""

    with factory.begin() as session:
        ReviewSplitStateRepository(session).save(
            ReviewSplitState(queue_share=0.6, ribbon_folded=True)
        )
    window = _shown(qtbot, factory)
    page = window.review_workspace
    assert not hasattr(page, "pipeline_ribbon")
    assert window.findChild(QPushButton, "toggleReviewStepsButton") is None
    assert page.user_queue_share == pytest.approx(0.6)
    # The state segment and the progress line say where Review stands instead.
    assert page.state_segment.isVisible() and page.progress.isVisible()
    window.close()


def test_an_older_split_document_reads_as_the_ribbon_shown(factory: SessionFactory) -> None:
    with factory() as session:
        session.add(
            AppSettingModel(
                key=REVIEW_SPLIT_KEY,
                value=json.dumps({"queue_share": 0.6}),
                updated_at=datetime.now(UTC),
            )
        )
        session.commit()
    with factory() as session:
        assert ReviewSplitStateRepository(session).load() == ReviewSplitState(queue_share=0.6)
    with factory() as session:
        model = session.get(AppSettingModel, REVIEW_SPLIT_KEY)
        assert model is not None
        model.value = json.dumps({"queue_share": 0.6, "ribbon_folded": "yes"})
        session.commit()
    with factory() as session:
        assert ReviewSplitStateRepository(session).load().ribbon_folded is False


def test_a_long_choice_box_gives_up_width_but_keeps_its_choices(qtbot: Any) -> None:
    long = QComboBox()
    qtbot.addWidget(long)
    long.addItems(["Short", "A very long choice that names every condition it checks first"])
    natural = long.sizeHint().width()
    _let_shrink(long)
    narrowest = long.fontMetrics().averageCharWidth() * COMBO_SHRINK_CHARACTERS + 40
    assert long.minimumWidth() == narrowest < long.minimumSizeHint().width()
    # With room it keeps the width of its longest choice.
    assert long.sizeHint().width() == natural
    short = QComboBox()
    qtbot.addWidget(short)
    short.addItems(["On", "Off"])
    _let_shrink(short)
    assert short.minimumWidth() == 0


def test_settings_choice_boxes_can_shrink_beside_help(qtbot: Any, factory: SessionFactory) -> None:
    window = _shown(qtbot, factory)
    combo = window.findChild(QComboBox, "duplicateCopiesAcousticMatchComboBox")
    assert combo is not None
    assert 0 < combo.minimumWidth() < combo.minimumSizeHint().width()
    window.close()


def test_the_albums_no_cover_glyph_is_painted(monkeypatch: pytest.MonkeyPatch) -> None:
    painted: list[str] = []

    def record(painter: QPainter, shape: str, box: QRectF, color: QColor, **_: Any) -> None:
        painted.append(shape)

    monkeypatch.setattr(albums_view, "paint_state_glyph", record)
    image = QImage(60, 60, QImage.Format.Format_ARGB32)
    image.fill(QColor("#000000"))
    painter = QPainter(image)
    tokens = {"raised": "#202020", "line_strong": "#808080", "text2": "#a0a0a0"}
    albums_view.paint_cover(
        painter, QRectF(0, 0, 60, 60), None, tokens, QFont(), empty=True, caption="\u2205"
    )
    albums_view.paint_cover(painter, QRectF(0, 0, 60, 60), None, tokens, QFont(), empty=True)
    painter.end()
    # The slashed circle is painted; the words "No cover" stay text.
    assert painted == ["slashed_circle"]
