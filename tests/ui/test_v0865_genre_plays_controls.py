"""0.8.65: Owned and played's buttons are in sight at every window size the app allows.

While all plays are read again, Pause and Cancel (and Continue and Cancel while it is paused)
are whole in the chart's pane without scrolling: in the smallest window and at 1,300 pixels, in
both themes, at Medium and Large text. The two lines that say what is read have a row of their
own under them.

Synthetic data only; no request leaves the test.
"""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import suppress
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QPoint, QRect
from PySide6.QtWidgets import QApplication, QScrollArea, QWidget
from pytestqt.exceptions import TimeoutError as QtTimeout

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.appearance import apply_appearance
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.genres_time_section import SECTION_TAB, GenresTimeSection
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.plex_plays_freshness import DesktopPlexPlays

READING: dict[str, Any] = {
    "configured": True,
    "reading": True,
    "reading_on_server": True,
    "progress": {"again": True, "tracks": 123_456},
    "read_all_again": {"schedule": "monthly", "paused": False, "next_night": "2026-12-20"},
    "accounts": [],
}
PAUSED: dict[str, Any] = {
    **READING,
    "reading": False,
    "reading_on_server": False,
    "progress": {},
    "read_at": "2026-12-12T09:00:00+00:00",
    "read_ago": "3 h ago",
    "read_all_again": {"schedule": "monthly", "paused": True},
}


class _Plays(DesktopPlexPlays):
    document: Mapping[str, Any] = READING

    def status(self) -> Mapping[str, Any]:
        return self.document

    local_status = status


def _place(widget: QWidget, pane: QWidget) -> QRect:
    return QRect(widget.mapTo(pane, QPoint(0, 0)), widget.size())


@pytest.mark.parametrize("theme", ["light", "midnight"])
def test_the_full_reads_buttons_are_whole_at_every_size(
    qtbot: Any, qapp: QApplication, tmp_path: Path, theme: str
) -> None:
    register_bundled_fonts()
    apply_appearance(qapp, theme, "medium")
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    control = window.__dict__["_plex_plays_control"] = _Plays(window)
    assert window.minimumSize().toTuple() == (1080, 680)
    window.resize(window.minimumSize())
    window.show()
    window.navigation.setCurrentRow(Workspace.ANALYTICS)
    window.analytics_workspace.show_tab(SECTION_TAB)
    section = window.findChild(GenresTimeSection)
    assert section is not None
    section.show_view("played")
    view = section._owned_view()
    assert view is not None
    area = view.parentWidget()
    while area is not None and not isinstance(area, QScrollArea):
        area = area.parentWidget()
    assert area is not None
    pane = area.viewport()
    for size in ("medium", "large"):
        apply_appearance(qapp, theme, size)
        for width in (1_080, 1_300):
            window.resize(width, 680)
            for document, buttons in (
                (READING, (view.pause_button, view.cancel_button)),
                (PAUSED, (view.continue_button, view.cancel_button)),
            ):
                control.document = document
                section.check_plays()
                qtbot.waitUntil(lambda shown=buttons[0]: shown.isVisible(), timeout=8_000)
                # A busy computer needs longer than one pass to lay the panel out again.
                lines = (view.again_status, view.freshness)
                with suppress(QtTimeout):
                    qtbot.waitUntil(
                        lambda shown=buttons, below=lines: all(
                            _place(line, pane).top() > _place(button, pane).bottom()
                            and pane.rect().contains(_place(button, pane))
                            for button in shown
                            for line in below
                        ),
                        timeout=8_000,
                    )
                where = [_place(button, pane) for button in buttons]
                case = (theme, size, width, pane.size().toTuple(), where)
                for button, place in zip(buttons, where, strict=True):
                    assert pane.rect().contains(place), case
                    assert button.width() >= button.sizeHint().width(), case
                assert len({place.top() for place in where}) == 1, case
                for line in lines:
                    assert _place(line, pane).top() > where[0].bottom(), case
