"""0.8.65: a start-up row's text is its whole status, whatever the font.

On a narrow screen (or with a large font) the start-up window shortens the longest statuses
with "…". It used to shorten the label's text itself, so what a row said depended on the font's
metrics: on one laptop's fonts the window row read "Working · 1 of …" and the count was gone
(``test_the_overall_bar_shows_the_time_left_from_the_last_start`` failed there on master). Now
the label keeps the whole status as its text, its tooltip and its accessible name, and only its
painting is shortened.
"""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication

from beatneat.application.startup_progress import StartupEvent, StartupStep
from beatneat.ui.startup_launch import load_application_icon
from beatneat.ui.startup_screen import StartupDialog, StartupView


@pytest.mark.parametrize("size", ["medium", "large"])
def test_a_shortened_row_keeps_its_whole_status_as_its_text(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, size: str
) -> None:
    monkeypatch.setattr(StartupDialog, "_available_width", lambda _self: 400)
    monkeypatch.setattr(StartupDialog, "_available_height", lambda _self: 1040)
    dialog = StartupDialog(load_application_icon(), StartupView("always", "light", size, None))
    try:
        dialog.show()
        dialog.update_progress(StartupEvent(StartupStep.WINDOW, "working", 3.0, 1, 2))
        QApplication.processEvents()

        status = dialog.rows[StartupStep.WINDOW].status
        whole = "Working · 1 of 2 · about 3.0 s left"
        assert status.text() == whole
        assert status.toolTip() == whole
        assert status.accessibleName() == f"{StartupStep.WINDOW.value}, {whole}"
        shown = status.shown_text()  # type: ignore[attr-defined]
        assert shown != whole and shown.endswith("…")
        assert status.fontMetrics().horizontalAdvance(shown) <= status.contentsRect().width() + 1
    finally:
        dialog.handoff()


def test_a_row_with_room_paints_its_whole_status(qapp: QApplication) -> None:
    dialog = StartupDialog(load_application_icon(), StartupView("always", "light", "medium", None))
    try:
        dialog.resize(1200, dialog.height())
        dialog.update_progress(StartupEvent(StartupStep.WINDOW, "working", 1.0, 1, 2))
        QApplication.processEvents()

        status = dialog.rows[StartupStep.WINDOW].status
        assert status.text().startswith("Working · 1 of 2")
        if dialog._status_cap is None:  # a screen this wide: nothing is shortened
            assert status.shown_text() == status.text()  # type: ignore[attr-defined]
            assert status.toolTip() == ""
    finally:
        dialog.handoff()
