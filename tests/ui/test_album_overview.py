"""The album overview reads the exact selection and never saves a decision."""

from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter
from typing import Any

import pytest
from PySide6.QtWidgets import QPushButton
from sqlalchemy import event
from tests.unit.automation.test_v0761_duplicate_copies import _fingerprint, _mp3, _record_id, _scan
from tests.unit.automation.test_v0761_duplicate_copies import library as library

from beatneat.application.release_policy import VA_ORIGINAL_MARKER
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.db.models import (
    IdentificationCandidateModel,
    IdentificationRunModel,
    InventoryRecordModel,
)
from beatneat.domain.library import InventoryFilter
from beatneat.ui.library_selection import FilterSelection
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace


def _song(service: AutomationService, root: Path) -> tuple[int, Path]:
    path = _mp3(root / "Day.mp3", title="Day", artist="North", album="Sky Vol. 1", track=1)
    _scan(service, root)
    _fingerprint(service, [path], "d" * 64)
    key = _record_id(service, path)
    now = datetime.now(UTC)
    with service.session_factory.begin() as session:
        record = session.get(InventoryRecordModel, key)
        assert record
        record.album_artist = "Various Artists"
        record.review_state = "required"
        record.date = "2001-05-02"
        session.add(
            IdentificationRunModel(
                id="run",
                inventory_record_id=key,
                fingerprint_id=record.current_fingerprint_id,
                source_size_bytes=record.size_bytes,
                source_modified_time_ns=record.modified_time_ns,
                resolver_version="test",
                scoring_policy_version="test",
                status="completed",
                created_at=now,
            )
        )
        session.flush()
        record.current_identification_run_id = "run"
        session.add(
            IdentificationCandidateModel(
                id="winner",
                inventory_record_id=key,
                identification_run_id="run",
                provider="musicbrainz",
                title="Day",
                artist="North",
                album="Sky Volume 1",
                album_artist="Various Artists",
                original_release_date="2001-05-01",
                rank=1,
                confidence_score=0.94,
                status="proposed",
                query_summary=VA_ORIGINAL_MARKER,
                retrieved_at=now,
            )
        )
    return key, path


def test_saved_album_song_and_stale_evidence(library: tuple[AutomationService, Path]) -> None:
    from beatneat.automation.album_overview import read_songs
    from beatneat.ui.settings_overviews.albums import explain

    service, root = library
    key, path = _song(service, root)
    factory = service.session_factory
    with factory() as session:
        engine = session.get_bind()

    def guard(conn: Any, cursor: Any, sql: str, *args: Any) -> None:
        assert sql.lstrip().upper().startswith(("SELECT", "WITH"))

    settings = UserSettings()
    event.listen(engine, "before_cursor_execute", guard)
    try:

        def answer(s: UserSettings) -> str:
            return explain(read_songs(factory, ((key, path),), s)[0])

        view = answer(settings)
        assert "Sky Volume 1" in view and "Various Artists" in view
        assert "original" in view and "Full Auto" in view and "verify" in view
        assert "Plex" in view and "keep" in view
        assert VA_ORIGINAL_MARKER not in view
        changed = answer(
            settings.model_copy(
                update={
                    "full_auto_verify_va_originals": False,
                    "plex_check_va_originals_correct": False,
                }
            )
        )
        assert "verify" not in changed and "flag" in changed
        with pytest.raises(ValueError):
            read_songs(factory, ((key, root / "Other.mp3"),), settings)
    finally:
        event.remove(engine, "before_cursor_execute", guard)

    with factory.begin() as session:
        candidate = session.get(IdentificationCandidateModel, "winner")
        assert candidate
        candidate.album, candidate.album_artist = "Later", "North"
        candidate.query_summary = "A match"
    proposed = answer(settings)
    assert "Later · North" in proposed and "flag" in proposed and "Review" in proposed
    with factory.begin() as session:
        row = session.get(InventoryRecordModel, key)
        assert row
        row.modified_time_ns += 1
    assert "Later" not in answer(settings)
    assert "current" in answer(settings)


def test_album_selection_is_bounded(
    qtbot: Any, library: tuple[AutomationService, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, root = library
    song = _song(service, root)
    window = MainWindow(service.session_factory, defer_startup_work=True)
    qtbot.addWidget(window)
    window.show()
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    workspace = window.settings_workspace
    panel = next(p for p in workspace._overviews if p.toggle.objectName() == "overviewAlbums")
    workspace.search_box.setText(panel.spec.title())
    workspace.search_box.returnPressed.emit()
    qtbot.waitUntil(
        lambda: panel.findChild(QPushButton, "explainSelectedSongs") is not None, timeout=15000
    )
    button = panel.findChild(QPushButton, "explainSelectedSongs")
    assert button is not None and button.isVisible()
    actions = window.library_actions_controller
    selection = FilterSelection(
        inventory_filter=InventoryFilter(),
        sort_column=0,
        descending=False,
        model_generation=1,
        ids=tuple(range(1, 300001)),
        paths=tuple(f"track-{i}.mp3" for i in range(1, 300001)),
        waiting_in_review=frozenset(),
        not_fingerprinted=frozenset(),
    )
    monkeypatch.setattr(actions, "_select_all", selection)
    monkeypatch.setattr(actions, "_summary", None)
    monkeypatch.setattr(
        actions, "tag_editor_track_source", lambda **kwargs: pytest.fail("unbounded")
    )
    started = perf_counter()
    button.click()
    assert perf_counter() - started < 0.25
    assert "Library" in workspace.save_status.text()
    monkeypatch.setattr(actions, "_select_all", None)
    monkeypatch.setattr(actions, "_summary", None)
    monkeypatch.setattr(actions, "inventory_selection_count", lambda: 1)
    monkeypatch.setattr(actions, "tag_editor_track_source", lambda **kwargs: lambda: (song,))
    button.click()
    from beatneat.ui.settings_overviews.song_dialog import SongDialog

    dialog = window.findChild(SongDialog)
    assert dialog is not None
    qtbot.waitUntil(lambda: "Sky Volume 1" in dialog.details.toPlainText(), timeout=10000)
    dialog.close()
    assert not workspace.pending_changes
