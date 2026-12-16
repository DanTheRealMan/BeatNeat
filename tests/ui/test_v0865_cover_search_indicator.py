"""0.8.65: while covers are looked for, the proposed cover itself says so.

The only sign was the small grey caption under an empty cover ("Looking for other covers…"); the
search's progress panel is in the evidence drawer, usually closed. The indicator lies over the
proposed cover's preview while the search runs and goes when it ends. Invented names only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QRect
from PySide6.QtWidgets import QLabel, QListWidget, QProgressBar, QTableView
from tests.ui.test_main_window import _seed_review_candidate

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.artwork_search_indicator import CoverSearchIndicator
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace


def test_the_sign_fills_the_empty_preview_and_becomes_a_strip_once_covers_are_found(
    qtbot: Any,
) -> None:
    preview = QLabel("No artwork proposed")
    qtbot.addWidget(preview)
    preview.resize(220, 220)
    preview.show()
    indicator = CoverSearchIndicator(preview)
    bar = indicator.findChild(QProgressBar, "coverSearchIndicatorBar")
    assert indicator.isHidden() and not indicator.running

    indicator.start()

    assert indicator.running
    assert indicator.geometry() == QRect(0, 0, 220, 220)  # the whole preview: it can't be missed
    assert indicator.text() == "Looking for covers…"
    assert (bar.minimum(), bar.maximum()) == (0, 0)  # a moving bar
    assert indicator.text() == indicator.accessibleDescription()

    indicator.set_elapsed(2)
    assert indicator.text() == "Looking for covers…"
    indicator.set_elapsed(7)
    assert indicator.text() == "Looking for covers… 7 s"

    indicator.set_found(3)  # the best cover found is shown: the sign stays, under it

    assert indicator.text() == "Looking for more… 7 s · 3 found"
    assert indicator.geometry() == QRect(0, 186, 220, 34)
    preview.resize(300, 260)
    qtbot.waitUntil(lambda: indicator.geometry() == QRect(0, 226, 300, 34), timeout=2000)

    indicator.stop()

    assert indicator.isHidden() and not indicator.running
    assert (bar.minimum(), bar.maximum()) == (0, 1)  # nothing keeps animating out of sight
    indicator.start()  # the next search starts from nothing found
    assert indicator.text() == "Looking for covers…"
    assert indicator.geometry() == QRect(0, 0, 300, 260)


def test_review_shows_the_sign_from_the_start_of_a_cover_search_to_its_end(
    qtbot: Any, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    _seed_review_candidate(
        session_factory,
        tmp_path / "The Salt Pilgrims - Low Tide.mp3",
        title="Low Tide",
        artist="The Salt Pilgrims",
        album="Estuary",
    )
    window = MainWindow(session_factory, user_settings=UserSettings())
    qtbot.addWidget(window)
    window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.REVIEW)
    window.findChild(QTableView, "reviewQueueTable").selectRow(0)
    lookup = window.artwork_lookup_controller
    preview = window.review_page.proposed_cover_art_preview

    lookup._begin_cover_art_search_progress("The Salt Pilgrims — Estuary")

    indicator = lookup.cover_search_indicator()
    assert indicator.parent() is preview
    assert not indicator.isHidden()
    assert indicator.text() == "Looking for covers…"
    assert indicator.size() == preview.size()

    lookup._finish_cover_art_search_queue()

    assert indicator.isHidden()

    # A search stopped because another row was selected takes its sign with it.
    lookup._begin_cover_art_search_progress("The Salt Pilgrims — Estuary")
    assert not indicator.isHidden()
    lookup._finish_cover_art_search_queue("Selection Changed")
    assert indicator.isHidden()
