"""Changing a tray filter's caption must never change the diagnostic summaries it selects."""

from datetime import datetime
from typing import Any

import pytest

from beatneat.application.tray_logs import LogLine, LogTail
from beatneat.messages import display_date, load_catalog, using_catalog
from beatneat.ui import tray_logs


@pytest.mark.parametrize(
    ("language", "all_days", "warning", "library"),
    [
        ("en", "All days", "Warning", "Library"),
        ("de", "Alle Tage", "Warnung", "Bibliothek"),
        ("fr", "Tous les jours", "Avertissement", "Bibliothèque"),
        ("es", "Todos los días", "Advertencia", "Biblioteca"),
    ],
)
def test_log_filters_survive_identical_captions_and_new_entries(
    qtbot: Any,
    monkeypatch: pytest.MonkeyPatch,
    language: str,
    all_days: str,
    warning: str,
    library: str,
) -> None:
    stamp = datetime(2026, 2, 19, 12, 30)
    wanted = LogLine(stamp, "Warning", "Library", "Job blocked")
    others = (
        LogLine(stamp, "Error", "Library", "Job failed"),
        LogLine(stamp, "Warning", "Settings", "Settings unchanged"),
        LogLine(stamp.replace(day=18), "Warning", "Library", "Earlier job blocked"),
    )
    newer = LogLine(stamp.replace(day=20), "Warning", "Desktop", "Startup cancelled")
    tails = iter((LogTail((wanted, *others)), LogTail((newer, wanted, *others)), LogTail((newer,))))
    monkeypatch.setattr(tray_logs, "_request", lambda _, replies, folder: replies.put(next(tails)))

    with using_catalog(load_catalog(language)):
        page = tray_logs.LogPage(lambda: None)
        qtbot.addWidget(page)
        page.show()
        qtbot.waitUntil(page.refresh.isEnabled)
        assert page.day.currentText() == all_days
        page.day.setCurrentIndex(1)
        page.kind.setCurrentIndex(2)
        page.topic.setCurrentIndex(1)
        assert page.day.currentText() == (
            wanted.day if language == "en" else display_date(stamp.date())
        )
        assert page.kind.currentText() == warning
        assert page.topic.currentText() == library
        assert page.lines.toPlainText() == wanted.text

        # All three labels now match their respective "all" options. A new day and
        # topic then move the chosen items to different positions during refresh.
        for combo in (page.day, page.kind, page.topic):
            combo.setItemText(combo.currentIndex(), combo.itemText(0))
        page.search.setText("Warning")
        assert page.lines.toPlainText() == wanted.text
        page.search.clear()
        page.refresh.click()
        qtbot.waitUntil(page.refresh.isEnabled)
        assert page.day.currentData() == wanted.day
        assert page.kind.currentData() == wanted.kind
        assert page.topic.currentData() == wanted.topic
        assert page.lines.toPlainText() == wanted.text

        page.refresh.click()
        qtbot.waitUntil(page.refresh.isEnabled)
        assert page.day.currentIndex() == page.topic.currentIndex() == 0
        assert page.kind.currentData() == wanted.kind
        assert page.lines.toPlainText() == newer.text
