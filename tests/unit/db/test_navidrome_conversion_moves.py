"""A conversion and its Undo change a song's place only when the original left it."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from tests.unit.application.test_filename_rename import _seed_track
from tests.unit.application.test_navidrome_scan_worker import _connection, _save
from tests.unit.db.test_media_server_receipts import ENTRY, RUN, _conversion, database
from tests.unit.db.test_navidrome_scan_state import SCOPE

from beatneat.application.filename_rename import FilenameRenameService
from beatneat.automation.navidrome_operations import NavidromeOperations
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.lossless_conversion_repository import LosslessConversionEventStore
from beatneat.db.navidrome_moves import incoming_move, moved_paths_since
from beatneat.db.navidrome_scan_state import read_scan_snapshot, save_scan_result
from beatneat.db.plex_repair_journal import NewJournalEvent

__all__ = ["database"]


def _prove(factory: SessionFactory) -> None:
    snapshot = read_scan_snapshot(factory, SCOPE)
    assert save_scan_result(factory, snapshot, proven_at=1000, proof_kind="quick")


def _lossless(
    factory: SessionFactory, source: Path, op: str, *, replace: bool, replaced: bool
) -> None:
    journal = LosslessConversionEventStore(factory)
    target = str(source.with_suffix(".flac"))
    journal.append(
        operation_id=op,
        event_type="STARTED",
        source_path=source,
        message="Started",
        details={"target_path": target, "replace_originals": replace},
    )
    journal.append(operation_id=op, event_type="VERIFIED", source_path=source, message="Verified")
    journal.append(operation_id=op, event_type="PROMOTED", source_path=source, message="Published")
    if replace:
        journal.append(
            operation_id=op,
            event_type="ORIGINAL_RECOVERY_INTENT",
            source_path=source,
            message="Recovering original",
        )
    if replaced:
        journal.append(
            operation_id=op,
            event_type="ORIGINAL_RECOVERED",
            source_path=source,
            message="Recovered",
        )
    journal.append(
        operation_id=op,
        event_type="COMPLETED",
        source_path=source,
        message="Completed",
        details={"target_path": target, "original_replaced": replaced},
    )


def test_only_replacements_at_new_paths_need_a_scan_before_new_tags(
    database: SessionFactory, tmp_path: Path
) -> None:
    connection = _connection(tmp_path)
    _save(database, connection)
    settings = UserSettings(media_server_navidrome=connection)
    nav = NavidromeOperations(database, lambda: settings, lambda _: pytest.fail("Network"))
    root = tmp_path / "Music"
    first, second = root / "Song.wav", root / "Old.shn"
    copied, kept, fallback = root / "Copy.wav", root / "Kept.wav", root / "Fallback.wav"
    same = root / "Same.flac"
    for source, retire, op in ((first, True, ENTRY), (copied, False, RUN), (same, True, "c" * 32)):
        _conversion(
            database,
            source,
            source.with_suffix(".flac"),
            tmp_path / "Recovery",
            retire_source=retire,
            operation_id=op,
        )
    _lossless(database, second, "d" * 32, replace=True, replaced=True)
    _lossless(database, kept, "e" * 32, replace=False, replaced=False)
    _lossless(database, fallback, "f" * 32, replace=True, replaced=False)
    sources = [first, copied, same, second, kept, fallback]
    selection = [*sources, *(path.with_suffix(".flac") for path in sources)]
    pending = {first, second, first.with_suffix(".flac"), second.with_suffix(".flac")}
    assert nav.unread_moves(selection) == pending
    _prove(database)
    assert not nav.unread_moves(selection)


@pytest.mark.parametrize("lossless", [True, False])
def test_scan_during_undo_only_covers_work_already_finished(
    database: SessionFactory, tmp_path: Path, lossless: bool
) -> None:
    _save(database, _connection(tmp_path))
    source = tmp_path / "Music" / "Song.wav"
    target = source.with_suffix(".flac")
    if lossless:
        store = LosslessConversionEventStore(database)
        _lossless(database, source, ENTRY, replace=True, replaced=True)
    else:
        journal = _conversion(database, source, target, tmp_path / "Recovery", retire_source=True)
    _prove(database)
    if lossless:
        store.append(
            operation_id=ENTRY, event_type="UNDO_STARTED", source_path=source, message="Undo"
        )
    else:
        journal.append(NewJournalEvent(ENTRY, "UNDO_STARTED", RUN, str(source), "Undo"))
    opened = read_scan_snapshot(database, SCOPE)
    assert incoming_move(database, opened, lambda path: path == str(source))
    assert not incoming_move(database, opened, lambda path: path == str(target))
    _prove(database)
    if lossless:
        for event in ("ORIGINAL_RESTORED", "FLAC_RECOVERED", "UNDONE"):
            store.append(operation_id=ENTRY, event_type=event, source_path=source, message="Undo")
    else:
        journal.append(NewJournalEvent(ENTRY, "UNDONE", RUN, str(source), "Restored"))
    finished = read_scan_snapshot(database, SCOPE)
    assert not incoming_move(database, finished, lambda path: True)
    assert set(moved_paths_since(database, finished)) == {str(source), str(target)}
    _prove(database)
    assert not set(moved_paths_since(database, read_scan_snapshot(database, SCOPE)))


def test_conversion_committed_after_the_scan_snapshot_is_still_unread(
    database: SessionFactory, tmp_path: Path
) -> None:
    _save(database, _connection(tmp_path))
    source = tmp_path / "Music" / "Song.wav"
    target = source.with_suffix(".flac")
    journal = _conversion(
        database, source, target, tmp_path / "Recovery", retire_source=True, commit=False
    )
    _prove(database)
    journal.append(NewJournalEvent(ENTRY, "COMMITTED", RUN, str(source), "Published"))
    snapshot = read_scan_snapshot(database, SCOPE)
    assert set(moved_paths_since(database, snapshot)) == {str(source), str(target)}


def test_a_failed_conversion_does_not_hold_an_unmoved_song_with_the_successful_one(
    database: SessionFactory, tmp_path: Path
) -> None:
    _save(database, _connection(tmp_path))
    source = tmp_path / "Music" / "Song.wav"
    target = source.with_suffix(".flac")
    recovery = tmp_path / "Recovery"
    _conversion(database, source, target, recovery, retire_source=True)
    failed = source.with_name("Unchanged.wav")
    journal = _conversion(
        database,
        failed,
        failed.with_suffix(".flac"),
        recovery,
        retire_source=True,
        commit=False,
        operation_id=RUN,
    )
    journal.append(NewJournalEvent(RUN, "FAILED", RUN, str(failed), "No change"))
    snapshot = read_scan_snapshot(database, SCOPE)
    assert set(moved_paths_since(database, snapshot)) == {str(source), str(target)}


def test_rename_finishing_after_a_scan_of_its_intent_also_needs_another_scan(
    database: SessionFactory, tmp_path: Path
) -> None:
    _save(database, _connection(tmp_path))
    source = _seed_track(database, tmp_path / "Music")
    service = FilenameRenameService(database)
    preview = service.preview(
        (source,),
        naming_template="{title} - {artist}.mp3",
        include_disc_when_single=False,
        backup_root=tmp_path / "Recovery",
    )
    service.execute(preview.plan, confirmation_id=preview.plan.plan_id)
    finished = read_scan_snapshot(database, SCOPE, include_events=False)
    # The scanner took its snapshot at INTENT_RECORDED, before the file moved.
    positions = dict(finished.positions)
    assert positions["filename_rename_events"] > 1
    positions["filename_rename_events"] = 1
    observed = replace(finished, positions=tuple(positions.items()))
    assert save_scan_result(database, observed, proven_at=1000, proof_kind="quick")
    paths = moved_paths_since(database, read_scan_snapshot(database, SCOPE))
    assert str(preview.plan.members[0].target_path) in set(paths)
