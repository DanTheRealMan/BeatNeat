"""Settings > Backups and recovery > Database size: Make the database smaller… (0.8.x, part Z).

The section shows the database file's size and the compression setting; the dialog previews the
saving in plain words, compresses after its one confirmation with progress, Pause, Continue and
Cancel (0.8.61: no Stop), then schedules the compaction for the next start (0.8.36). Synthetic
rows in a temporary database only.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QComboBox, QLabel, QPushButton
from sqlalchemy import text

from beatneat.config import UserSettings
from beatneat.db import compressed_text
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import ProviderCacheEntryModel
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.domain.why import forbidden_display_tokens
from beatneat.ui.database_size import (
    MakeDatabaseSmallerDialog,
    database_size_text,
    open_make_smaller_dialog,
)
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.settings_layout import PLACEMENTS

_AT = datetime(2026, 11, 19, 12, tzinfo=UTC)


def _window(qtbot: Any, tmp_path: Path, rows: int = 120) -> MainWindow:
    database = tmp_path / "inventory.sqlite3"
    factory = create_session_factory(create_database(database))
    compressed_text.set_compression_enabled(False)
    with factory.begin() as session:
        for index in range(rows):
            session.add(
                ProviderCacheEntryModel(
                    provider="musicbrainz",
                    cache_key=f"key-{index}-{uuid.uuid4().hex}",
                    payload=json.dumps({"index": index, "pad": "p" * 2000}),
                    retrieved_at=_AT,
                )
            )
    compressed_text.set_compression_enabled(True)
    window = MainWindow(factory, user_settings=UserSettings())
    qtbot.addWidget(window)
    window.resize(1366, 900)
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    return window


def test_the_section_shows_the_size_the_button_and_the_setting(qtbot: Any, tmp_path: Path) -> None:
    window = _window(qtbot, tmp_path, rows=1)
    group = window.settings_controls.database_size_settings
    assert window.findChild(QPushButton, "databaseMakeSmallerButton") is group.make_smaller_button
    assert group.make_smaller_button.text() == "Make the database smaller…"
    assert group.size_status.text().endswith("on disk") or "on disk" in group.size_status.text()
    combo = window.findChild(QComboBox, "databaseCompressionComboBox")
    preference = window.settings_controls.database_compression_settings
    assert combo is preference.field_widgets()["database_compression"]
    assert combo.currentData() == "on"
    preference.set_values(UserSettings(database_compression="off"))
    assert preference.values() == {"database_compression": "off"}
    placements = {placement.key: placement for placement in PLACEMENTS.values()}
    assert placements["@databaseSizeActions"].group == "safety"
    assert placements["@databaseSizeActions"].section == "database"
    assert placements["database_compression"].section == "database"
    window.close()


def test_a_small_saving_still_shows_two_different_sizes() -> None:
    from beatneat.application.database_compression import CompressionPreview
    from beatneat.ui.database_size import preview_lines

    preview = CompressionPreview((), 100_001_000, 0, 1000, 100_001, 1, True, 1.0)
    assert "from 100,001,000 bytes to about 100,000,000 bytes" in preview_lines(preview)[0]


def test_the_size_line_reads_the_file_and_its_log(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    database.write_bytes(b"x" * 4096)
    assert database_size_text(database) == "4.10 KB on disk"
    database.with_name("inventory.sqlite3-wal").write_bytes(b"y" * 2048)
    assert database_size_text(database) == "4.10 KB on disk (and 2.05 KB not yet merged into it)"
    assert database_size_text(None) == "The database is in memory"


def test_the_dialog_previews_compresses_and_schedules_the_compaction(
    qtbot: Any, tmp_path: Path
) -> None:
    window = _window(qtbot, tmp_path)
    dialog = open_make_smaller_dialog(window)
    assert isinstance(dialog, MakeDatabaseSmallerDialog)
    assert dialog.objectName() == "makeDatabaseSmallerDialog"
    hint = dialog.findChild(QLabel, "makeDatabaseSmallerBackupHint")
    assert hint is not None and "back up the database" in hint.text()
    assert not dialog.progress.isTextVisible()
    qtbot.waitUntil(lambda: dialog.preview is not None, timeout=20_000)
    preview = dialog.preview_text
    assert preview.startswith("About ") and "smaller" in preview.split("\n")[0]
    assert "Nothing is lost" in preview
    assert "Provider cache: 120 records" in preview
    assert not forbidden_display_tokens(preview)
    assert dialog.confirm_button.isEnabled() and dialog.confirm_button.text() == "Make it smaller"

    dialog.start_compression()
    qtbot.waitUntil(lambda: dialog.compacted is not None, timeout=60_000)
    assert dialog.compression_result is not None and not dialog.compression_result.stopped
    assert dialog.status.text().startswith("Done. The database becomes about")
    assert "next starts with no other BeatNeat process running" in dialog.status.text()
    assert "inventory-before-compaction-" in dialog.status.text()
    with window._session_factory() as session:
        blobs = session.execute(
            text("SELECT count(*) FROM provider_cache_entries WHERE typeof(payload) = 'blob'")
        ).scalar_one()
    assert blobs == 120
    # 0.8.36 (part LM): the compaction is scheduled for the next start (no copy is written
    # now, so nothing written meanwhile is lost); the start writes, checks and swaps it.
    assert Path(str(dialog.compacted["plan"])).name == "pending-database-compaction.json"
    assert Path(str(dialog.compacted["plan"])).exists()
    assert int(dialog.compacted["size_bytes"]) > 0
    assert not list(tmp_path.glob("inventory-smaller-*.sqlite3"))
    assert not list(tmp_path.glob("database-restore-staging/*"))
    events = WorkflowActivityEventStore(window._session_factory).list_recent()
    assert [(event.event_type, event.message) for event in reversed(events)] == [
        ("STARTED", "Preview database size"),
        ("COMPLETED", "Database size preview ready"),
        ("STARTED", "Compress database records"),
        ("COMPLETED", "Verified compressed records"),
        ("STARTED", "Schedule database compaction"),
        ("COMPLETED", "Smaller copy scheduled for the next launch"),
    ]
    dialog.reject()
    window.close()


def test_pause_then_continue_converts_the_rest(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _window(qtbot, tmp_path, rows=300)
    dialog = open_make_smaller_dialog(window)
    assert dialog is not None
    qtbot.waitUntil(lambda: dialog.preview is not None, timeout=20_000)
    # Pause as soon as the first chunk is under way: the run ends after that chunk.
    dialog._stop.set()
    dialog._pause_requested = True
    service = dialog._service()
    result = service.execute(chunk_rows=100, is_cancelled=dialog._stop.is_set)
    dialog.show_compressed(result)
    assert dialog.status.text().startswith("Paused.")
    assert dialog.continue_button.isVisible() or not dialog.isVisible()
    dialog._stop.clear()
    monkeypatch.setattr(dialog, "start_compaction", lambda: None)
    dialog.start_compression()
    qtbot.waitUntil(
        lambda: dialog.compression_result is not None and not dialog.compression_result.stopped,
        timeout=60_000,
    )
    with window._session_factory() as session:
        plain = session.execute(
            text("SELECT count(*) FROM provider_cache_entries WHERE typeof(payload) = 'text'")
        ).scalar_one()
    assert plain == 0
    dialog.reject()
    window.close()


def test_cancel_asks_first_and_leaves_no_continue(qtbot: Any, tmp_path: Path) -> None:
    from beatneat.ui.job_choices import answer_with

    window = _window(qtbot, tmp_path, rows=300)
    dialog = open_make_smaller_dialog(window)
    assert dialog is not None
    assert dialog.findChild(QPushButton, "makeDatabaseSmallerStopButton") is None
    assert dialog.cancel_button.text() == "Cancel…"
    qtbot.waitUntil(lambda: dialog.preview is not None, timeout=20_000)
    # The progress line: "X of Y records done · N%" and "Working out the time" at first.
    dialog._scope.start(300)
    dialog._on_progress("compress", 3, 300, "Provider cache")
    assert dialog.progress_text.text() == (
        "3 of 300 records done · 1% · Provider cache · Working out the time"
    )
    # Cancel while a compression runs: it asks first, then ends after the current step.
    runner = dialog._runner
    runner._thread, runner._phase = object(), "compress"  # type: ignore[assignment]
    with answer_with(cancel=False):
        dialog.cancel()
    assert not dialog._stop.is_set()
    with answer_with(cancel=True) as asked:
        dialog.cancel()
    assert "3 of 300 records done" in asked[0].text and dialog._stop.is_set()
    runner._thread = None
    service = dialog._service()
    result = service.execute(chunk_rows=100, is_cancelled=dialog._stop.is_set)
    dialog.show_compressed(result)
    assert dialog.status.text().startswith("Cancelled.")
    assert not dialog.continue_button.isVisible()
    dialog.reject()
    window.close()


def test_with_compression_off_the_dialog_offers_nothing(qtbot: Any, tmp_path: Path) -> None:
    window = _window(qtbot, tmp_path, rows=10)
    compressed_text.set_compression_enabled(False)
    dialog = open_make_smaller_dialog(window)
    assert dialog is not None
    qtbot.waitUntil(lambda: dialog.preview is not None, timeout=20_000)
    assert "Database compression is off in Settings" in dialog.status.text()
    assert not dialog.confirm_button.isEnabled()
    dialog.reject()
    window.close()
