"""Configuration and health: needs and healthy checks.

* In a narrow card each healthy group folds to one line; its line or Show all opens it.
* No database backup on record is a need, with Create backup….
* A drive below the cache space warning (Cache volume: warn below) is a need.
* Times are in the user's Windows short time format, like the rest of Home.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QPushButton
from tests.ui.home_clock import freeze_home_clock
from tests.ui.test_v0859_home_configuration_card import (
    GB,
    NOW,
    RUNTIME,
    _configuration,
    _panel,
    _providers,
    _row,
    _rows,
)

from beatneat.application.database_maintenance import DatabaseBackupRecord
from beatneat.application.home_status import ProviderHealth, read_home_configuration
from beatneat.config import UserSettings
from beatneat.ui import shell_wiring
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.home_configuration import configuration_rows
from beatneat.ui.home_dashboard import STATUS_GROUPS
from beatneat.ui.journal_time import short_time_text

HEALTHY = _configuration(
    backup_overdue=False,
    acoustid_key_configured=True,
    acoustid_warning=False,
    last_backup=DatabaseBackupRecord(NOW - timedelta(days=2), 12 * GB, "0122"),
)


def test_no_backup_on_record_is_a_need_with_create_backup() -> None:
    rows = _rows(_configuration(last_backup=None, backup_overdue=False))
    backup = _row(rows, "Database backup")
    assert backup.tone == "attention" and backup.state == "No record"
    assert backup.need == "No database backup on record"
    assert backup.action == "Create backup…" and backup.destination == "backups"
    assert backup.why.endswith(".") and not backup.off


def test_disk_space_below_the_cache_space_warning_is_a_need() -> None:
    low = _rows(replace(HEALTHY, library_free_percent=8.0, space_warning_percent=15))
    disk = _row(low, "Disk space")
    assert disk.tone == "attention" and disk.need == "Disk space is low"
    assert "library's drive has 8% free" in disk.why and "below 15%" in disk.why
    assert "Cache volume: warn below" in disk.why
    assert disk.action and disk.destination == "disk_space"
    assert shell_wiring._HOME_SETTINGS_FIELDS["disk_space"] == "cache_space_warning_percent"
    # At or above the warning it is a working check, as before.
    fine = _row(_rows(replace(HEALTHY, space_warning_percent=8)), "Disk space")
    assert fine.tone == "ok" and not fine.need


def test_the_reads_say_when_a_drive_is_below_the_warning(tmp_path: Path) -> None:
    database = tmp_path / "data" / "inventory.sqlite3"
    database.parent.mkdir()
    settings = UserSettings(cache_space_warning_percent=50)
    facts = read_home_configuration(settings, database, roots=(tmp_path,))
    assert facts.space_warning_percent == 50
    shares = [share for share in (facts.data_free_percent, facts.library_free_percent) if share]
    assert facts.space_low == any(share < 50 for share in shares)


def test_an_outage_since_today_uses_the_users_short_time() -> None:
    since = NOW - timedelta(minutes=30)
    rows = configuration_rows(
        HEALTHY,
        RUNTIME,
        _providers(ProviderHealth("unavailable", NOW, since=since)),
        read_only=False,
        recovery_configured=True,
        now=NOW,
    )
    plex = _row(rows, "Plex")
    assert plex.due == f"since {short_time_text(since)}"


def test_a_narrow_card_folds_each_group_to_its_line(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    freeze_home_clock(monkeypatch, NOW)
    # The app's own fonts, as in the desktop: without them (this test alone) the system fallback
    # is wider, and the wide arrangement needs more than the 760 px used below.
    assert register_bundled_fonts().complete
    panel = _panel(qtbot, _rows())
    assert all(not panel.group_folded(name) for name in STATUS_GROUPS)
    panel.window().resize(550, 1100)
    qtbot.waitUntil(lambda: all(panel.group_folded(name) for name in STATUS_GROUPS), timeout=3000)
    # The needs stay listed above the folded groups; no check row shows.
    assert len(panel.need_rows()) == 2
    assert not any(row.isVisibleTo(panel) for row in panel.check_rows())
    show_all = panel.findChild(QPushButton, "homeShowAllConfigurationButton")
    assert show_all.isVisible()

    # A group's line opens that group alone, and folds it again.
    line = panel.group_line("Library & storage")
    assert line is not None and line.focusPolicy() == Qt.FocusPolicy.StrongFocus
    assert "folded" in line.accessibleName()
    qtbot.mouseClick(line, Qt.MouseButton.LeftButton)
    assert not panel.group_folded("Library & storage")
    assert panel.group_folded("Identification")
    shown = [row.fact.label for row in panel.check_rows() if row.isVisibleTo(panel)]
    assert shown and set(shown) <= {"Database", "Recovery folder", "Disk space"}
    qtbot.keyClick(line, Qt.Key.Key_Return)
    assert panel.group_folded("Library & storage")

    # Show all opens every group; Show fewer folds them again.
    show_all.click()
    assert all(not panel.group_folded(name) for name in STATUS_GROUPS)
    assert show_all.text() == "Show fewer"
    show_all.click()
    assert all(panel.group_folded(name) for name in STATUS_GROUPS)

    # Wide again: the groups are lines with their checks, never folded.
    panel.window().resize(760, 1100)
    qtbot.waitUntil(
        lambda: all(not panel.group_folded(name) for name in STATUS_GROUPS), timeout=3000
    )
    assert panel.group_line("Library & storage").focusPolicy() == Qt.FocusPolicy.NoFocus


def test_the_folded_lines_take_the_keyboard_after_the_needs(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    freeze_home_clock(monkeypatch, NOW)
    panel = _panel(qtbot, _rows())
    panel.window().resize(550, 1100)
    qtbot.waitUntil(lambda: panel.group_folded("Library & storage"), timeout=3000)
    panel.window().activateWindow()
    last_fix = panel.need_rows()[-1].focus_target()
    last_fix.setFocus()
    qtbot.waitUntil(lambda: QApplication.focusWidget() is last_fix, timeout=2000)
    qtbot.keyClick(last_fix, Qt.Key.Key_Tab)
    line = panel.group_line("Library & storage")
    qtbot.waitUntil(lambda: QApplication.focusWidget() is line, timeout=2000)
    qtbot.keyClick(line, Qt.Key.Key_Space)
    assert not panel.group_folded("Library & storage")
