"""Settings > Plex and media servers > Other media servers: JRiver's phase 2 rows (0.8.64)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtWidgets import QComboBox, QPlainTextEdit, QWidget
from tests.ui.settings_layout_check import assert_placed

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.jriver_settings import line_text
from beatneat.ui.main_window import MainWindow
from beatneat.ui.setting_details import SETTING_DETAILS

FIELDS = ("jriver_history_to_carry", "jriver_own_fields", "jriver_old_entries")


def _window(qtbot: Any, tmp_path: Path) -> MainWindow:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    return window


def test_the_phase_2_rows_are_named_placed_and_start_at_their_defaults(
    qtbot: Any, tmp_path: Path
) -> None:
    window = _window(qtbot, tmp_path)
    for field in FIELDS:
        assert field in SETTING_DETAILS
        control = window.findChild(QWidget, SETTINGS_BY_FIELD[field].control)
        assert control is not None and control.accessibleName(), field
        assert control.minimumHeight() >= 24, field
    carry = window.findChild(QComboBox, "jriverHistoryToCarryComboBox")
    old = window.findChild(QComboBox, "jriverOldEntriesComboBox")
    own = window.findChild(QPlainTextEdit, "jriverOwnFieldsLineEdit")
    assert carry.currentData() == "history" and old.currentData() == "keep"
    # The field names are used under Also my own JRiver fields only.
    assert own.toPlainText() == "" and not own.isEnabled()
    carry.setCurrentIndex(carry.findData("also_own_fields"))
    assert own.isEnabled()
    assert_placed(window, *FIELDS)


def test_the_phase_2_rows_save_and_reload(qtbot: Any, tmp_path: Path) -> None:
    window = _window(qtbot, tmp_path)
    carry = window.findChild(QComboBox, "jriverHistoryToCarryComboBox")
    carry.setCurrentIndex(carry.findData("also_own_fields"))
    own = window.findChild(QPlainTextEdit, "jriverOwnFieldsLineEdit")
    own.setPlainText("Where bought\n  Mood  notes")
    old = window.findChild(QComboBox, "jriverOldEntriesComboBox")
    old.setCurrentIndex(old.findData("remove"))
    window.save_settings()
    reloaded = MainWindow(window._session_factory)
    qtbot.addWidget(reloaded)
    settings = reloaded.settings_form.settings_from_controls()
    assert settings.jriver_history_to_carry == "also_own_fields"
    assert settings.jriver_own_fields == "Where bought, Mood notes"
    assert settings.jriver_old_entries == "remove"


def test_the_new_preview_lines_read_as_plain_words() -> None:
    file, field, now, new = line_text({"action": "forget", "file": "f", "key": 12})
    assert (file, field, now) == ("f", "Library entry", "Old entry 12")
    assert "no file is touched" in new
    _file, field, now, new = line_text(
        {
            "action": "carry",
            "file": "f",
            "fields": ["Where bought"],
            "now": {"Rating": "4", "Number Plays": "1", "Last Played": "", "Where bought": ""},
            "new": {"Rating": "4", "Number Plays": "1", "Last Played": "", "Where bought": "a"},
        }
    )
    assert (field, now, new) == ("Where bought", "Where bought -", "Where bought a")
    waits = line_text({"action": "report", "file": "f", "reason": "delete_not_verified"})[3]
    assert "waits until this JRiver build is verified" in waits


def test_a_paused_batch_is_offered_to_continue(qtbot: Any) -> None:
    from beatneat.ui.jriver_settings import _LinesDialog

    parent = QWidget()
    qtbot.addWidget(parent)
    paused = _LinesDialog(
        parent,
        {
            "status": "paused",
            "confirmation_id": "c" * 32,
            "headline": "JRiver: 1 change paused. Continue sends it.",
            "lines": [{"action": "import", "folder": r"M:\Music\A", "file": "A"}],
        },
    )
    assert paused.windowTitle() == "Continue the paused JRiver changes"
    assert paused.send.text() == "Continue" and paused.send.isEnabled()
    ready = _LinesDialog(
        parent,
        {"status": "ready", "confirmation_id": "d" * 32, "lines": [{"action": "import"}]},
    )
    assert ready.send.text() == "Start"
    for dialog in (paused, ready):
        assert "stop" not in f"{dialog.windowTitle()} {dialog.send.text()}".casefold()
        dialog.deleteLater()


def test_an_old_entry_kept_for_its_history_is_said_plainly() -> None:
    for reason in ("history_not_carried", "changed_since_carry"):
        text = line_text({"action": "report", "file": "f", "reason": reason})[3]
        assert "stays" in text and "_" not in text
