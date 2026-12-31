"""Activity tells the story without opening a library file."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QLabel, QPushButton
from tests.ui.test_v08x_activity_workspace import _open_activity
from tests.ui.test_v0859_polish_tour_empty import _callbacks
from tests.unit.application.test_v08x_activity_feed import applied as applied

from beatneat.application.activity_feed import (
    ActivityDetail,
    ActivityEntry,
    ActivityTrack,
    read_activity,
    read_activity_detail,
)
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.plex_repair_journal import USER_DATA_CARRY_SPEC, NewJournalEvent, RepairJournal
from beatneat.ui.activity_labels import entry_words, track_words
from beatneat.ui.activity_workspace import ActivityRow, UndoState
from beatneat.ui.main_window import MainWindow


def test_review_names_the_song_and_finds_both_titles(applied: Any) -> None:
    service, _ = applied
    try:
        factory = service.session_factory
        (write,) = read_activity(factory, activity_filter="file_changes", offset=0).entries
        assert "Synthetic Verified Title" in entry_words(write)[0]
        for title in ("Synthetic Source", "Synthetic Verified Title"):
            assert write.key in {e.key for e in read_activity(factory, query=title).entries}
    finally:
        service.close()


def test_removal_keeps_both_names_and_the_place_without_inventory(
    tmp_path: Path, qtbot: Any
) -> None:
    engine = create_database(tmp_path / "activity.sqlite3")
    factory = create_session_factory(engine)
    store = DuplicateRecoveryEventStore(factory)
    try:
        for i in range(2):
            for event in ("STARTED", "COMPLETED"):
                store.append(
                    operation_id=f"{i + 1:032x}",
                    transaction_kind="duplicate_remove",
                    event_type=event,
                    source_path=tmp_path / "Phone" / f"Copy{i}.mp3",
                    message="Moved a copy",
                    details={
                        "duplicate_kept_path": str(tmp_path / "Albums" / "Track.mp3"),
                        "duplicate_removed_song": ["Copper Rain", "Wickett", "Window Seat"],
                        "duplicate_kept_song": ["Copper Rain", "The Trio", "Live"],
                        "batch_operation_id": "a" * 32,
                        "destination": "managed_recovery",
                        "recovery_path": str(tmp_path / "Saved" / f"Copy{i}.mp3"),
                    },
                )
        (entry,) = read_activity(factory).entries
        assert entry_words(entry)[0] == "Copper Rain: 2 copies removed"
        for term in ("Wickett", "Window Seat", "The Trio", "Live", "Saved", "Phone"):
            assert read_activity(factory, query=term).entries == (entry,)
        detail = read_activity_detail(factory, entry)
        assert len(detail.tracks) == 2
        assert entry_words(entry)[1] == "Recovery folder"
        row = ActivityRow(entry, _callbacks(), UndoState(lambda _entry: False))
        qtbot.addWidget(row)
        row.set_expanded(True)
        row.set_detail(detail)
        steps = row.findChildren(QLabel, "activityJournalStep")
        assert len(steps) == 4 and all("Copy" in step.text() for step in steps)
        for i, track in enumerate(detail.tracks):
            shown = " ".join(track_words(entry, i, track))
            for name in ("Copper Rain", "Wickett", "The Trio", "Phone", "Albums", "Saved"):
                assert name in shown
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    ("restored", "result"), [(False, "CARRIED"), (True, "CARRIED"), (False, "PARTIAL")]
)
def test_activity_finds_the_confirmed_copy_and_the_format_match(tmp_path, qtbot, restored, result):
    engine = create_database(tmp_path / "activity.sqlite3")
    factory = create_session_factory(engine)
    store = DuplicateRecoveryEventStore(factory)
    primary = str(tmp_path / "Album" / "Cloud.flac")
    successor = str(tmp_path / "Phone" / "Cloud.mp3")
    copies = [
        {"path": primary, "rank": 1, "format_class": "lossless"},
        {"path": successor, "rank": 2, "format_class": "lossy"},
    ]
    journal = RepairJournal(factory, USER_DATA_CARRY_SPEC)
    for state in ("STARTED", result):
        journal.append(
            NewJournalEvent(
                entry_id="c" * 32,
                run_id="d" * 32,
                scope=primary,
                event_type=state,
                message="Transfer",
                details={"applied": {"plays_added": 2}},
            )
        )
    details = {
        "duplicate_kept_path": successor,
        "duplicate_kept_song": ["Cloud", "Quartet", "Sky"],
        "duplicate_retained_paths": copies,
        "duplicate_proof_kind": "same_fingerprint",
        "duplicate_kept_by": "you",
        "duplicate_user_data_carry_id": "c" * 32,
        "destination": "managed_recovery",
    }
    events = [("duplicate_remove", "a" * 32, details)]
    if restored:
        events.append(("duplicate_restore", "b" * 32, {"parent_operation_id": "a" * 32}))
    for kind, op, payload in events:
        for event in ("STARTED", "COMPLETED"):
            store.append(
                operation_id=op,
                transaction_kind=kind,
                event_type=event,
                source_path=tmp_path / "Player" / "Old.mp3",
                message="Saved",
                details=payload,
            )
    window = MainWindow(factory)
    qtbot.addWidget(window)
    try:
        _open_activity(window)
        page = window.activity_workspace
        for term in ("Old.mp3", "Cloud.mp3", "Cloud.flac"):
            page.search.setText(term)
            assert len(page.visible_entries()) == 1, term
            (entry,) = page.visible_entries()
            assert entry.change and entry.change.is_undo is restored
        row = page.row(entry.key)
        assert row is not None
        row.expand_button.click()
        qtbot.waitUntil(lambda: bool(row.findChildren(QLabel, "activityTrack")))
        text = " ".join(label.text() for label in row.findChildren(QLabel, "activityTrack"))
        assert f"Kept {primary}" in text
        assert f"Replacement for the removed copy · {successor}" in text
        assert (f"Plex plays went to {primary}" in text) == (result == "CARRIED")
    finally:
        window.close()
        engine.dispose()


def test_restored_copy_names_both_songs_and_every_step(tmp_path: Path, qtbot: Any) -> None:
    engine = create_database(tmp_path / "activity.sqlite3")
    factory = create_session_factory(engine)
    store = DuplicateRecoveryEventStore(factory)
    try:
        removed = {
            "duplicate_kept_path": str(tmp_path / "Albums" / "Live.mp3"),
            "duplicate_removed_song": ["Morning Light", "Duo", "Lake"],
            "duplicate_kept_song": ["Evening Sky", "Trio", "Stage"],
            "destination": "managed_recovery",
        }
        for kind, op, details in (
            ("duplicate_remove", "a" * 32, removed),
            ("duplicate_restore", "b" * 32, {"parent_operation_id": "a" * 32}),
        ):
            for event in ("STARTED", "COMPLETED"):
                store.append(
                    operation_id=op,
                    transaction_kind=kind,
                    event_type=event,
                    source_path=tmp_path / "Phone" / "Copy.mp3",
                    message="Saved",
                    details=details,
                )
        for term in ("Morning Light", "Evening Sky", "Live.mp3", "Copy.mp3"):
            (entry,) = read_activity(factory, query=term).entries
            assert entry.change and entry.change.is_undo
            assert not entry.undo_operation
        detail = read_activity_detail(factory, entry)
        title, text = track_words(entry, 0, detail.tracks[0])
        assert "Morning Light" in title
        assert all(word in text for word in ("Removed", "Kept", "Live.mp3", "Evening Sky"))
        row = ActivityRow(entry, _callbacks(), UndoState(lambda _entry: False))
        qtbot.addWidget(row)
        row.set_expanded(True)
        row.set_detail(detail)
        steps = [label.text() for label in row.findChildren(QLabel, "activityJournalStep")]
        assert len(steps) == 4
        for text, action in zip(
            steps, ("removing", "Removed", "restoring", "Restored"), strict=True
        ):
            assert action in text and "Copy.mp3" in text and "Morning Light" in text
    finally:
        engine.dispose()


def test_all_songs_have_a_page_and_paths_are_visible(qtbot: Any) -> None:
    now = datetime.now(UTC)
    entry = ActivityEntry("file:a", "write", (), "Changed songs", "", now, now, journal="file")
    row = ActivityRow(entry, _callbacks(), UndoState(lambda _entry: False))
    qtbot.addWidget(row)
    row.show()
    row.set_expanded(True)
    songs = tuple(
        ActivityTrack(f"Song {i}", "Changed title", f"Album/Track{i}.mp3") for i in range(103)
    )
    row.set_detail(ActivityDetail(entry.key, songs, ()))
    for name, number in (("Next", 50), ("Next", 102), ("Previous", 51), ("Previous", 0)):
        button = row.findChild(QPushButton, f"activitySongs{name}")
        assert button and button.isEnabled()
        button.click()
        assert any(
            f"Album/Track{number}.mp3" in label.text() and not label.isHidden()
            for label in row.findChildren(QLabel, "activityTrack")
        )
