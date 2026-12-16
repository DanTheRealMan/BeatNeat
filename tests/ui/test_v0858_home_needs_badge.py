"""Home's needs say what needs attention and open it.

0.8.59: the card's strip names each need. 0.8.62: Home has
no "needs you" badge any more, beside its title or its card's heading; the strip says how many
and lists each one, and the other workspaces have the Needs you button in their title rows
(``tests/ui/test_v0862_home_header_needs_you.py``). The AcoustID key has its own row."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from beatneat.application.home_status import HomeConfiguration
from beatneat.ui import shell_wiring
from beatneat.ui.home_configuration import configuration_rows
from beatneat.ui.home_configuration_panel import ConfigurationPanel
from beatneat.ui.home_dashboard import StatusRow
from beatneat.ui.needs_you import summarize

PLEX = StatusRow(
    "Plex",
    "The server did not answer.",
    "Not reachable",
    "attention",
    destination="plex",
    need="Plex is not answering",
)
KEY = StatusRow(
    "Fingerprints",
    "Needed from 1 January 2027.",
    "36 days",
    "attention",
    destination="acoustid_key",
    need="Add an AcoustID key within 36 days",
)
DATABASE = StatusRow("Database", "11.4 GB, checked today.", "Healthy", "ok")


def test_the_summary_names_the_need_not_the_row() -> None:
    summary = summarize((KEY, DATABASE))
    assert summary.text == "1 needs you"
    assert summary.titles == ("Add an AcoustID key within 36 days",)
    assert "• Add an AcoustID key within 36 days" in summary.tooltip
    assert summarize((DATABASE,)).level == "none"
    row = StatusRow("Updates", "An update is pending", "Needs you", "attention")
    assert summarize((row,)).titles == ("Updates",)


def _configuration(**changes: Any) -> HomeConfiguration:
    base = HomeConfiguration(
        checked_at=datetime(2026, 11, 26, tzinfo=UTC),
        database_bytes=1024,
        last_backup=None,
        backup_overdue=False,
        data_free_percent=None,
        library_free_percent=None,
        settings_profile="Default",
        settings_changes=0,
        assistant_label="Not configured",
        recovery_bytes=None,
        recovery_limit_bytes=None,
        recovery_percent=None,
        recovery_near_limit=False,
        recovery_checked_at=None,
        acoustid_key_configured=False,
        acoustid_days_left=36,
        acoustid_warning=True,
        fpcalc_version="1.5.1",
        fpcalc_outdated=False,
        fpcalc_available=True,
        newer_version=None,
        update_checked_at=None,
    )
    return replace(base, **changes)


def test_disabled_lookups_have_no_key_deadline_but_still_show_fingerprints() -> None:
    configuration = _configuration(acoustid_days_left=None, acoustid_warning=False)
    rows = configuration_rows(configuration, None, None, read_only=False, recovery_configured=True)
    assert "AcoustID user API key" not in {row.label for row in rows}
    assert "Fingerprints" in {row.label for row in rows}


def _row(configuration: HomeConfiguration, label: str = "Fingerprints") -> StatusRow:
    rows = configuration_rows(configuration, None, None, read_only=False, recovery_configured=True)
    return next(row for row in rows if row.label == label)


def test_the_key_deadline_opens_the_acoustid_key_and_fpcalc_opens_its_program() -> None:
    key = _row(_configuration(), "AcoustID user API key")
    assert key.tone == "attention"
    assert (key.need, key.due) == ("Add your AcoustID user API key", "36 days left")
    assert key.destination == "acoustid_connect"
    assert _row(_configuration(acoustid_days_left=1), "AcoustID user API key").due == "1 day left"
    assert _row(_configuration(acoustid_days_left=0), "AcoustID user API key").due == "Key required"
    assert _row(_configuration()).tone == "ok"  # Chromaprint itself is ready
    old = _row(_configuration(fpcalc_outdated=True))
    assert (old.need, old.destination) == ("Update fpcalc to fingerprint tracks", "acoustid")
    ready = _row(
        _configuration(acoustid_warning=False, acoustid_key_configured=True),
        "AcoustID user API key",
    )
    assert (ready.tone, ready.need) == ("ok", "")
    fields = shell_wiring._HOME_SETTINGS_FIELDS
    assert fields["acoustid_key"] == "acoustid_credential_ref"
    assert fields["acoustid"] == "fingerprint_executable"


def test_the_card_has_no_badge_its_strip_counts_and_opens_each_need(qtbot: Any) -> None:
    panel = ConfigurationPanel()
    qtbot.addWidget(panel)
    panel.set_rows((DATABASE, PLEX, KEY))
    panel.show()
    qtbot.waitExposed(panel)
    assert panel.findChild(QLabel, "homeHealthBadge") is None
    title = panel.findChild(QLabel, "homeConfigurationNeedsTitle")
    assert title is not None and title.text() == "2 need you"
    first = panel.need_rows()[0]
    assert first.fact == PLEX
    button = first.fix_button
    assert isinstance(button, QPushButton)
    with qtbot.waitSignal(panel.activated) as opened:
        qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    assert opened.args == ["plex"]
    button.setFocus()
    qtbot.waitUntil(lambda: QApplication.focusWidget() is button, timeout=2000)
    with qtbot.waitSignal(panel.activated) as opened:
        qtbot.keyClick(button, Qt.Key.Key_Space)
    assert opened.args == ["plex"]


def test_a_card_without_needs_shows_no_strip() -> None:
    panel = ConfigurationPanel()
    panel.set_rows((DATABASE,))
    assert panel.need_rows() == ()
    panel.deleteLater()
