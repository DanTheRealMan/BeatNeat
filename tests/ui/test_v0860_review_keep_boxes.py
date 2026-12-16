"""0.8.60: Review's Keep boxes draw only their indicator.

On the Proposal card the window's background (``QWidget { background: $bg }``) showed as a dark
square around each Keep box's smaller indicator. The card's check boxes are transparent now: in
both themes and at Large text, everything around the indicator is the card's surface, the
indicator keeps its own look, and the 24 x 24 px target is unchanged. Synthetic data only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from mutagen.id3 import ID3, TALB, TIT2, TPE1, TPE2
from PySide6.QtCore import QPoint, QRect
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFrame,
    QStyle,
    QStyleOptionButton,
    QTableView,
)
from tests.ui.test_main_window import _seed_review_candidate

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import InventoryRepository, RootRepository
from beatneat.domain.scope import ScanRoot
from beatneat.ui.appearance import apply_appearance
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.theme import THEME_TOKENS

KEEP_BOXES = (
    "lockTitleFieldCheckBox",
    "lockArtistFieldCheckBox",
    "lockAlbumFieldCheckBox",
    "lockAlbumArtistFieldCheckBox",
)


def _settle() -> None:
    for _ in range(10):
        QApplication.processEvents()


def _window(qtbot: Any, tmp_path: Path) -> MainWindow:
    library = tmp_path / "library"
    song = library / "incoming" / "song.mp3"
    song.parent.mkdir(parents=True)
    tags = ID3()
    for frame, text in (
        (TIT2, "Old title"),
        (TPE1, "Old artist"),
        (TPE2, "Old album artist"),
        (TALB, "Old album"),
    ):
        tags.add(frame(encoding=3, text=[text]))
    tags.save(song, v2_version=3)
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        RootRepository(session).upsert_root(ScanRoot(path=library, recursive=True), available=True)
        session.commit()
    _seed_review_candidate(
        session_factory, song, title="New title", artist="New artist", album="New album"
    )
    with session_factory() as session:
        InventoryRepository(session).mark_inspected(
            path=song,
            status="ok",
            error_message=None,
            title="Old title",
            artist="Old artist",
            album="Old album",
            album_artist="Old album artist",
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            year=None,
            date=None,
            genre=None,
            artwork_count=0,
            duration_seconds=None,
            bitrate=None,
            sample_rate=None,
            channels=None,
        )
        session.commit()
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.resize(1366, 900)
    window.show()
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.findChild(QTableView, "reviewQueueTable").selectRow(0)
    _settle()
    return window


def _indicator(box: QCheckBox) -> QRect:
    option = QStyleOptionButton()
    box.initStyleOption(option)
    return box.style().subElementRect(QStyle.SubElement.SE_CheckBoxIndicator, option, box)


def test_a_keep_box_draws_only_its_indicator_on_the_card(
    qtbot: Any, qapp: QApplication, tmp_path: Path
) -> None:
    window = _window(qtbot, tmp_path)
    panel = window.findChild(QFrame, "reviewProposalPanel")
    assert panel is not None
    for theme in ("midnight", "light"):
        for size in ("medium", "large"):
            tokens = THEME_TOKENS[apply_appearance(qapp, theme, size)]
            _settle()
            surface = QColor(tokens["surface"]).rgb()
            for name in KEEP_BOXES:
                box = window.findChild(QCheckBox, name)
                assert box is not None and box.isVisible() and box.isEnabled(), name
                where = (theme, size, name)
                # The target stays at least 24 x 24 px; the indicator is smaller, inside it.
                assert box.width() >= 24 and box.height() >= 24, where
                indicator = _indicator(box)
                assert box.rect().contains(indicator), where
                # 18 x 18 px and its 1 px border.
                assert indicator.width() == indicator.height() == 20, where
                image = panel.grab(QRect(box.mapTo(panel, QPoint(0, 0)), box.size())).toImage()
                # Around the indicator: the card's surface, never the window's background.
                outside = [
                    QPoint(x, y)
                    for x in range(box.width())
                    for y in range(box.height())
                    if not indicator.adjusted(-1, -1, 1, 1).contains(x, y)
                ]
                assert outside, where
                assert {image.pixel(point) for point in outside} == {surface}, where
                # The indicator keeps its own fill (an unchecked box: the sunk well).
                assert image.pixel(indicator.center()) == QColor(tokens["sunk"]).rgb(), where
