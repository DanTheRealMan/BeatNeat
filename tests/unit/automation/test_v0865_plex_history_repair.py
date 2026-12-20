"""0.8.65: Plex history a stopped batch dropped comes back at the next start.

Production, 2026-12-06: a Bulk Apply stopped part-way. The Plex ratings, plays and playlist
places recorded for its files were all closed as "the file did not move", although some of
the files had moved. The repair finds those records, checks the new file, records them again
and lets the existing carries give the history to the new Plex item.

Synthetic files, a temporary database and an in-process fake Plex; no Plex is contacted.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path, PureWindowsPath
from uuid import NAMESPACE_URL, uuid5

import pytest
from mutagen.id3 import ID3, TIT2, TPE1
from tests.unit.automation.test_v0745_plex_playlist_carry import Mapper
from tests.unit.automation.test_v0798a_duplicate_user_data import UserDataPlex

import beatneat.application.dropped_plex_history as dropped_module
import beatneat.application.metadata_mutation as mutation_module
from beatneat import cli
from beatneat.application.dropped_plex_history import (
    REPAIR_OF_KEY,
    find_dropped_playlist_entries,
    find_dropped_user_data,
)
from beatneat.application.file_recovery import recover_file_transactions
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    MetadataMutationExecutor,
    MetadataMutationReceipt,
)
from beatneat.application.mutation_plan import (
    ManagedID3Values,
    MutationAuthorization,
    SourceIdentity,
    build_mutation_manifest,
)
from beatneat.application.plex_integration import PlexClient
from beatneat.automation.plex_history_repair import repair_dropped_plex_history, repair_once
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.models import ReviewDecisionModel
from beatneat.db.plex_playlist_carry_repository import (
    NewPlexPlaylistCarryEvent,
    PlexPlaylistCarryStore,
)
from beatneat.db.plex_repair_journal import (
    RENAME_USER_DATA_SPEC,
    JournalEntry,
    RepairJournal,
)
from beatneat.db.review_execution_repository import ReviewExecutionSnapshotRepository


class _BatchStopped(Exception):
    """The batch stopped before it told the carries which files had moved."""


class _Library:
    def __init__(self, service: AutomationService, music: Path, plex: UserDataPlex) -> None:
        self.service = service
        self.music = music
        self.plex = plex
        self.backups = music.parent / "backups"
        self._count = 0

    def plex_path(self, path: Path) -> str:
        return Mapper(self.music).to_plex(path)

    def song(self, name: str, key: str, *, playlist: str | None = None) -> Path:
        """A file Plex knows, with a rating and plays, optionally in a playlist."""

        path = self.music / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(bytes([0xFF, 0xFB, 0x90, 0x64]) + b"invented-audio-" + name.encode())
        tags = ID3()
        tags.add(TIT2(encoding=3, text=["Old Name"]))
        tags.add(TPE1(encoding=3, text=["Old Artist"]))
        tags.save(path)
        self.plex.add_track(key, self.plex_path(path))
        self.plex.set_user(key, userRating=8.0, viewCount=5, lastViewedAt=1792537644)
        if playlist is not None:
            for neighbour in ("a", "b"):
                self.plex.add_track(neighbour, f"/music/{neighbour}.mp3")
            self.plex.add_playlist(playlist, "Invented List", ["a", key, "b"])
        return path

    def write(self, source: Path, new_relative: str) -> MetadataMutationReceipt:
        """One committed file Apply that gives ``source`` the path ``new_relative``."""

        self._count += 1
        store = FileTransactionEventStore(self.service.session_factory)
        root = self.music.resolve()
        status = source.stat()
        manifest = build_mutation_manifest(
            decision_id=str(uuid5(NAMESPACE_URL, f"0865-repair:{source}:{self._count}")),
            source=SourceIdentity(
                path=source.resolve(),
                size_bytes=status.st_size,
                modified_time_ns=status.st_mtime_ns,
                sha256_hex=hashlib.sha256(source.read_bytes()).hexdigest(),
            ),
            managed_values=ManagedID3Values(
                title="New Name",
                artist="Invented Artist",
                album_artist="Invented Artist",
                album="Invented Album",
                track_number=2,
                track_total=10,
                disc_number=1,
                disc_total=1,
                date="2026",
                genre="Rock",
            ),
            library_root=root,
            target_relative_path=PureWindowsPath(new_relative),
            backup_root=self.backups.resolve(),
        )
        authorization = MutationAuthorization(
            manifest.manifest_id, True, manifest.requires_source_removal, "candidate-1"
        )
        with self.service.session_factory.begin() as session:
            session.add(
                ReviewDecisionModel(
                    id=manifest.decision_id,
                    batch_id=str(uuid5(NAMESPACE_URL, f"batch:{manifest.decision_id}")),
                    inventory_record_id=self._count,
                    candidate_id="candidate-1",
                    path=str(manifest.source.path),
                    decision="approved",
                    reason=None,
                    provider="synthetic",
                    proposed_title=manifest.managed_values.title,
                    proposed_artist=manifest.managed_values.artist,
                    proposed_album=manifest.managed_values.album,
                    proposed_date=manifest.managed_values.date,
                    proposed_genre=manifest.managed_values.genre,
                    confidence_score=0.99,
                    decided_at=datetime(2026, 12, 6, tzinfo=UTC),
                )
            )
            session.flush()
            ReviewExecutionSnapshotRepository(session).bind(manifest, authorization)
        receipt = MetadataMutationExecutor(event_store=store).apply(
            manifest=manifest, authorization=authorization
        )
        self.record_in_library(receipt.operation_id)
        return receipt

    def record_in_library(self, operation_id: str) -> None:
        store = FileTransactionEventStore(self.service.session_factory)
        latest = store.load_transaction(operation_id)[-1]
        for event_type in ("PROJECTION_INTENT", "PROJECTION_UPDATED", "COMMITTED"):
            latest = store.append(
                operation_id=operation_id,
                parent_operation_id=latest.parent_operation_id,
                transaction_kind=latest.transaction_kind,
                event_type=event_type,  # type: ignore[arg-type]
                payload=latest.payload,
            )

    def stopped_batch(self, source: Path, new_relative: str | None) -> Path | None:
        """A batch that (maybe) wrote ``source`` and then stopped: its carries are dropped."""

        target: Path | None = None
        with (
            pytest.raises(_BatchStopped),
            self.service._plex_playlists().scope([source], operation_kind="review.bulk_apply"),
        ):
            if new_relative is not None:
                target = self.write(source, new_relative).target_path
            raise _BatchStopped
        return target

    def indexed(self, old_key: str, new_key: str, path: Path) -> None:
        """Plex's scan: the old item is purged, the renamed file becomes a new item."""

        self.plex.purge(old_key)
        self.plex.add_track(new_key, self.plex_path(path))

    def user_data(self) -> list[JournalEntry]:
        journal = RepairJournal(self.service.session_factory, RENAME_USER_DATA_SPEC)
        return list(journal.list_recent(limit=100))

    def playlist_carries(self) -> list[tuple[str, str | None]]:
        store = PlexPlaylistCarryStore(self.service.session_factory)
        return [(carry.state, carry.successor_path) for carry in store.list_recent(limit=100)]


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Library]:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    music.mkdir()
    service.update_settings(
        {
            "plex_enabled": True,
            "plex_library_key": "1",
            "plex_windows_root": str(music),
            "plex_server_root": "/music",
        }
    )
    plex = UserDataPlex()
    client = PlexClient("http://127.0.0.1:32400", transport=plex)
    monkeypatch.setattr(
        service, "_configured_plex", lambda **_kwargs: (service._settings(), client, Mapper(music))
    )
    # The tests look at records seconds after their batch stopped.
    monkeypatch.setattr(dropped_module, "MIN_OPEN_AGE", timedelta(0))
    try:
        yield _Library(service, music, plex)
    finally:
        service.close()


def test_dropped_history_whose_file_moved_is_recorded_again_and_carried_once(
    library: _Library,
) -> None:
    old = library.song("Old Name.mp3", "201", playlist="10")
    new = library.stopped_batch(old, "Invented Artist/Invented Album/02 - New Name.mp3")
    assert new is not None and new.is_file() and not old.exists()
    (dropped,) = library.user_data()
    assert dropped.state == "ABANDONED"
    # After a real rename the playlist record is left open, with no new path named.
    assert library.playlist_carries() == [("CAPTURED", None)]
    library.indexed("201", "305", new)
    assert library.plex.keys("10") == ["a", "b"]  # Plex dropped the old entry with its item

    result = repair_dropped_plex_history(library.service)

    assert result["status"] == "repaired"
    assert result["user_data_recorded_again"] == 1
    assert result["playlist_entries_recorded_again"] == 1
    assert result["user_data"]["counts"] == {"CARRIED": 1}
    assert result["playlists"]["counts"]["carried"] == 1
    # The new Plex item has the rating and the plays, and the song is back in its old place.
    assert library.plex.user["305"]["userRating"] == 8.0
    assert library.plex.user["305"]["viewCount"] == 5
    assert library.plex.keys("10") == ["a", "305", "b"]
    # The dropped records stay as they were; the new ones say what they stand for.
    entries = {entry.entry_id: entry for entry in library.user_data()}
    assert entries[dropped.entry_id].state == "ABANDONED"
    (again,) = [entry for entry in entries.values() if entry.entry_id != dropped.entry_id]
    assert again.started[REPAIR_OF_KEY] == dropped.entry_id
    assert again.started["sources"] == dropped.started["sources"]
    assert again.state == "CARRIED" and again.scope == str(old)
    assert library.playlist_carries() == [("CARRIED", str(new))]

    # A second look changes nothing and does not contact Plex.
    writes = library.plex.writes()
    requests = len(library.plex.requests)
    assert repair_dropped_plex_history(library.service) == {"status": "nothing_to_repair"}
    assert library.plex.writes() == writes and len(library.plex.requests) == requests
    assert len(library.user_data()) == 2 and len(library.playlist_carries()) == 1

    # The carry has its usual Undo.
    undone = library.service.invoke("plex.renames.user_data.undo", {"operation_id": again.run_id})
    assert undone["undone_count"] == 1
    assert library.plex.user["305"]["userRating"] is None
    assert library.plex.user["305"]["viewCount"] == 0


def test_an_open_playlist_record_of_a_write_that_may_still_run_is_left_alone(
    library: _Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = library.song("Old Name.mp3", "201", playlist="10")
    library.stopped_batch(old, "Renamed/New Name.mp3")
    factory = library.service.session_factory
    monkeypatch.setattr(dropped_module, "MIN_OPEN_AGE", timedelta(minutes=15))

    assert find_dropped_playlist_entries(factory) == ()
    a_while_later = datetime.now(UTC) + timedelta(minutes=16)
    (dropped,) = find_dropped_playlist_entries(factory, now=a_while_later)
    assert dropped.still_open is True and dropped.repair_id == dropped.carry.carry_id


def test_a_change_of_capitals_only_counts_as_a_move(library: _Library) -> None:
    old = library.song("invented song.mp3", "201", playlist="10")
    new = library.stopped_batch(old, "Invented Song.mp3")
    assert new is not None and "Invented Song.mp3" in os.listdir(library.music)
    library.indexed("201", "305", new)

    result = repair_dropped_plex_history(library.service)

    assert result["status"] == "repaired"
    assert result["user_data_recorded_again"] == 1
    assert result["playlist_entries_recorded_again"] == 1
    assert library.plex.user["305"]["viewCount"] == 5
    assert library.plex.keys("10") == ["a", "305", "b"]


def test_a_file_that_did_not_move_is_left_and_plex_is_not_contacted(library: _Library) -> None:
    kept = library.song("Stayed.mp3", "201", playlist="10")
    library.stopped_batch(kept, None)
    assert [entry.state for entry in library.user_data()] == ["ABANDONED"]
    requests = len(library.plex.requests)

    assert repair_dropped_plex_history(library.service) == {"status": "nothing_to_repair"}

    assert len(library.plex.requests) == requests
    assert [entry.state for entry in library.user_data()] == ["ABANDONED"]
    assert library.playlist_carries() == [("ABANDONED", None)]
    assert library.plex.keys("10") == ["a", "201", "b"]


def test_a_file_written_in_place_or_put_back_is_left(library: _Library) -> None:
    in_place = library.song("Same Name.mp3", "201")
    library.stopped_batch(in_place, "Same Name.mp3")
    put_back = library.song("Went And Came Back.mp3", "202")
    with (
        pytest.raises(_BatchStopped),
        library.service._plex_playlists().scope([put_back], operation_kind="review.bulk_apply"),
    ):
        receipt = library.write(put_back, "Elsewhere/Went.mp3")
        executor = MetadataMutationExecutor(
            event_store=FileTransactionEventStore(library.service.session_factory)
        )
        library.record_in_library(executor.undo(receipt).operation_id)
        raise _BatchStopped
    assert put_back.is_file()

    assert repair_dropped_plex_history(library.service) == {"status": "nothing_to_repair"}
    assert {entry.state for entry in library.user_data()} == {"ABANDONED"}


def test_a_new_file_that_changed_since_is_not_assumed_to_be_the_song(library: _Library) -> None:
    old = library.song("Old Name.mp3", "201")
    new = library.stopped_batch(old, "Renamed/New Name.mp3")
    assert new is not None
    new.write_bytes(new.read_bytes() + b"written by something else since")

    assert find_dropped_user_data(library.service.session_factory) == ()
    assert repair_dropped_plex_history(library.service) == {"status": "nothing_to_repair"}


def test_a_file_whose_write_still_needs_recovery_waits_for_a_later_start(
    library: _Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = library.song("Old Name.mp3", "201")
    store = FileTransactionEventStore(library.service.session_factory)
    with monkeypatch.context() as failing:
        real_append = FileTransactionEventStore.append
        fired = {"done": False}

        def fail_the_commit_record_once(self, **kwargs):  # type: ignore[no-untyped-def]
            if kwargs["event_type"] == "FILESYSTEM_COMMITTED" and not fired["done"]:
                fired["done"] = True
                raise RuntimeError("injected commit-record failure")
            return real_append(self, **kwargs)

        failing.setattr(FileTransactionEventStore, "append", fail_the_commit_record_once)
        failing.setattr(mutation_module, "_rollback_apply", lambda **_kwargs: False)
        with (
            pytest.raises(MetadataMutationError),
            library.service._plex_playlists().scope([old], operation_kind="review.bulk_apply"),
        ):
            library.write(old, "Renamed/New Name.mp3")
    new = library.music / "Renamed" / "New Name.mp3"
    assert new.is_file() and not old.exists()  # finished on disk, recorded as needing recovery
    assert store.list_recent(limit=1)[0].event_type == "RECOVERY_REQUIRED"

    assert repair_dropped_plex_history(library.service) == {"status": "nothing_to_repair"}

    # A later start settles the file's own record first; then its history comes back.
    assert recover_file_transactions(store).rolled_forward == 1
    library.record_in_library(store.list_recent(limit=1)[0].operation_id)
    library.indexed("201", "305", new)
    result = repair_dropped_plex_history(library.service)

    assert result["status"] == "repaired" and result["user_data"]["counts"] == {"CARRIED": 1}
    assert library.plex.user["305"]["viewCount"] == 5


def test_no_plex_means_no_change_and_the_next_start_tries_again(library: _Library) -> None:
    old = library.song("Old Name.mp3", "201", playlist="10")
    new = library.stopped_batch(old, "Renamed/New Name.mp3")
    assert new is not None
    library.indexed("201", "305", new)

    library.plex.unavailable = True
    assert repair_dropped_plex_history(library.service) == {
        "status": "plex_unreachable",
        "waiting_count": 2,
    }
    assert [entry.state for entry in library.user_data()] == ["ABANDONED"]
    assert library.playlist_carries() == [("CAPTURED", None)]
    assert library.plex.writes() == []

    library.plex.unavailable = False
    library.service.update_settings({"plex_enabled": False})
    requests = len(library.plex.requests)
    assert repair_dropped_plex_history(library.service) == {"status": "plex_off"}
    assert len(library.plex.requests) == requests
    assert [entry.state for entry in library.user_data()] == ["ABANDONED"]

    library.service.update_settings({"plex_enabled": True})
    assert repair_dropped_plex_history(library.service)["status"] == "repaired"
    assert library.plex.user["305"]["viewCount"] == 5
    assert library.plex.keys("10") == ["a", "305", "b"]


def test_plex_that_is_not_set_up_means_no_change(
    library: _Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = library.song("Old Name.mp3", "201")
    library.stopped_batch(old, "Renamed/New Name.mp3")

    def not_set_up(**_kwargs: object) -> object:
        raise ValueError("Discover and select a Plex music library first.")

    monkeypatch.setattr(library.service, "_configured_plex", not_set_up)

    assert repair_dropped_plex_history(library.service) == {"status": "not_configured"}
    assert [entry.state for entry in library.user_data()] == ["ABANDONED"]
    assert library.plex.requests == [] or library.plex.writes() == []


def test_a_new_item_plex_has_not_indexed_yet_stays_open_for_the_next_look(
    library: _Library,
) -> None:
    old = library.song("Old Name.mp3", "201")
    new = library.stopped_batch(old, "Renamed/New Name.mp3")
    assert new is not None

    first = repair_dropped_plex_history(library.service)

    assert first["status"] == "repaired" and first["user_data_recorded_again"] == 1
    assert first["user_data"]["counts"] == {"waiting_for_plex": 1}
    assert sorted(entry.state for entry in library.user_data()) == ["ABANDONED", "MOVED"]
    assert library.plex.writes() == []

    library.indexed("201", "305", new)
    second = repair_dropped_plex_history(library.service)

    assert second["user_data_recorded_again"] == 0
    assert second["user_data"]["counts"] == {"CARRIED": 1}
    assert library.plex.user["305"]["userRating"] == 8.0


def test_the_first_plex_synchronization_after_a_start_runs_the_repair_once(
    library: _Library,
) -> None:
    old = library.song("Old Name.mp3", "201")
    new = library.stopped_batch(old, "Renamed/New Name.mp3")
    assert new is not None
    library.indexed("201", "305", new)

    # A synchronization of some other file: Plex answers, so the repair runs first.
    library.service._rename_user_data().apply_after_sync({"items": []})

    assert library.plex.user["305"]["viewCount"] == 5
    assert sorted(entry.state for entry in library.user_data()) == ["ABANDONED", "CARRIED"]
    assert repair_once(library.service) is None  # once per start


def test_old_drops_and_records_closed_in_other_words_are_not_looked_at(
    library: _Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = library.song("Old Name.mp3", "201", playlist="10")
    library.stopped_batch(old, "Renamed/New Name.mp3")
    factory = library.service.session_factory
    assert len(find_dropped_user_data(factory)) == 1
    assert len(find_dropped_playlist_entries(factory)) == 1

    later = datetime.now(UTC) + timedelta(days=31)
    assert find_dropped_user_data(factory, now=later) == ()
    assert find_dropped_playlist_entries(factory, now=later) == ()

    monkeypatch.setattr(dropped_module, "USER_DATA_NOT_MOVED_MESSAGE", "Dismissed by hand.")
    assert find_dropped_user_data(factory) == ()


@pytest.mark.skipif(
    os.name != "nt",
    reason=(
        "A stopped batch closes a playlist record only while the old name still answers, "
        "which a change of capitals does only where names compare without case (Windows)."
    ),
)
def test_a_closed_playlist_record_is_recorded_again_as_a_new_one(
    library: _Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = library.song("invented song.mp3", "201", playlist="10")
    new = library.stopped_batch(old, "Invented Song.mp3")
    assert new is not None
    assert library.playlist_carries() == [("ABANDONED", None)]
    factory = library.service.session_factory

    with monkeypatch.context() as other_words:
        other_words.setattr(dropped_module, "PLAYLIST_NOT_MOVED_MESSAGE", "Dismissed by hand.")
        assert find_dropped_playlist_entries(factory) == ()
    (dropped,) = find_dropped_playlist_entries(factory)
    assert dropped.still_open is False and dropped.repair_id != dropped.carry.carry_id

    library.indexed("201", "305", new)
    assert repair_dropped_plex_history(library.service)["playlists"]["counts"]["carried"] == 1

    assert sorted(library.playlist_carries(), key=str) == [
        ("ABANDONED", None),
        ("CARRIED", str(new)),
    ]
    assert library.plex.keys("10") == ["a", "305", "b"]
    assert find_dropped_playlist_entries(factory) == ()


def test_a_playlist_record_closed_although_its_file_moved_is_recorded_again_anywhere(
    library: _Library,
) -> None:
    """The test above on any system. There a change of capitals lets the old name answer on
    Windows, so the stopped batch closes the record as "the file did not move"; here the record
    is closed in those words after a real rename, and the same repair records it again."""

    old = library.song("Old Name.mp3", "201", playlist="10")
    new = library.stopped_batch(old, "Renamed/New Name.mp3")
    assert new is not None
    store = PlexPlaylistCarryStore(library.service.session_factory)
    (carry,) = store.open_carries()
    store.append(
        NewPlexPlaylistCarryEvent(
            carry_id=carry.carry_id,
            event_type="ABANDONED",
            message=dropped_module.PLAYLIST_NOT_MOVED_MESSAGE,
        )
    )
    assert library.playlist_carries() == [("ABANDONED", None)]
    factory = library.service.session_factory
    (dropped,) = find_dropped_playlist_entries(factory)
    assert dropped.still_open is False and dropped.repair_id != dropped.carry.carry_id

    library.indexed("201", "305", new)
    assert repair_dropped_plex_history(library.service)["playlists"]["counts"]["carried"] == 1

    assert sorted(library.playlist_carries(), key=str) == [
        ("ABANDONED", None),
        ("CARRIED", str(new)),
    ]
    assert library.plex.keys("10") == ["a", "305", "b"]
    assert find_dropped_playlist_entries(factory) == ()


# --- A batch still running keeps its records (review of 0.8.65) ----------------------------


def _running_batch(library: _Library, write_operation_id: str) -> str:
    """A Bulk Apply's journal as it stands while the batch runs: its intent, naming its files'
    writes. The batch names its moved files' new paths only when it ends."""

    batch_id = uuid5(NAMESPACE_URL, f"0865-running-batch:{write_operation_id}").hex
    members = [write_operation_id, uuid5(NAMESPACE_URL, f"0865-next-file:{batch_id}").hex]
    BulkFileTransactionEventStore(library.service.session_factory).append(
        operation_id=batch_id,
        transaction_kind="bulk_file_apply",
        event_type="INTENT_RECORDED",
        payload={
            "plan_id": hashlib.sha256(batch_id.encode()).hexdigest(),
            "manifest_ids": [hashlib.sha256(member.encode()).hexdigest() for member in members],
            "member_operation_ids": members,
            "member_count": len(members),
        },
    )
    return batch_id


def _batch_ended(library: _Library, batch_id: str) -> None:
    """The batch's journal reaches an end (here: start-up found it needing recovery)."""

    store = BulkFileTransactionEventStore(library.service.session_factory)
    store.append(
        operation_id=batch_id,
        transaction_kind="bulk_file_apply",
        event_type="RECOVERY_REQUIRED",
        payload=store.load_transaction(batch_id)[-1].payload,
    )


def test_an_open_playlist_record_of_a_batch_still_running_is_not_carried(
    library: _Library,
) -> None:
    """A batch of 256 files on a share can run longer than the 15 minutes an open record waits
    (0 here), and a server's first Plex synchronization can fall inside it. Had the place gone
    to the new Plex item, a batch that then puts its files back would leave it on an item that
    disappears with the renamed file."""

    old = library.song("Old Name.mp3", "201", playlist="10")
    with library.service._plex_playlists().scope([old], operation_kind="review.bulk_apply"):
        receipt = library.write(old, "Renamed/New Name.mp3")
        _running_batch(library, receipt.operation_id)
        assert library.playlist_carries() == [("CAPTURED", None)]
        library.indexed("201", "305", receipt.target_path)

        repair_dropped_plex_history(library.service)  # while the batch runs

        assert library.playlist_carries() == [("CAPTURED", None)]
        assert library.plex.keys("10") == ["a", "b"]


def test_once_its_batch_has_ended_the_open_record_is_carried(library: _Library) -> None:
    old = library.song("Old Name.mp3", "201", playlist="10")
    with (
        pytest.raises(_BatchStopped),
        library.service._plex_playlists().scope([old], operation_kind="review.bulk_apply"),
    ):
        receipt = library.write(old, "Renamed/New Name.mp3")
        batch_id = _running_batch(library, receipt.operation_id)
        raise _BatchStopped
    library.indexed("201", "305", receipt.target_path)
    factory = library.service.session_factory
    # Its journal does not say it ended yet (a start-up that has not recovered it): it waits.
    assert find_dropped_playlist_entries(factory) == ()

    _batch_ended(library, batch_id)
    result = repair_dropped_plex_history(library.service)

    assert result["playlists"]["counts"]["carried"] == 1
    assert library.playlist_carries() == [("CARRIED", str(receipt.target_path))]
    assert library.plex.keys("10") == ["a", "305", "b"]


def test_a_server_start_runs_the_repair_once_and_its_first_synchronization_does_not(
    library: _Library,
) -> None:
    """The first Plex synchronization after a server's start ran the repair a second time, and
    it can fall inside a Bulk Apply started over the API."""

    old = library.song("Old Name.mp3", "201")
    new = library.stopped_batch(old, "Renamed/New Name.mp3")
    assert new is not None
    library.indexed("201", "305", new)

    report = cli._run_startup_recovery(library.service, "test")

    assert report["plex_history_repair"]["status"] == "repaired"
    assert library.plex.user["305"]["viewCount"] == 5
    assert repair_once(library.service) is None


def test_a_batch_closing_its_records_passes_over_one_already_carried(
    library: _Library,
) -> None:
    """A record carried while its batch ran (by an older version, or by hand) can no longer
    be closed as "the file did not move" when the batch puts that file back. Its other
    records are still closed: before, the one refused step refused them all."""

    moved = library.song("Moved.mp3", "201", playlist="10")
    kept = library.song("Kept.mp3", "202", playlist="11")
    with library.service._plex_playlists().scope(
        [moved, kept], operation_kind="review.bulk_apply"
    ) as scope:
        new = library.write(moved, "Renamed/Moved.mp3").target_path
        library.indexed("201", "305", new)
        repair_dropped_plex_history(library.service)  # no batch journal here: it carries
        assert sorted(state for state, _path in library.playlist_carries()) == [
            "CAPTURED",
            "CARRIED",
        ]
        os.replace(new, moved)  # the batch puts the file back under its old name

    assert sorted(state for state, _path in library.playlist_carries()) == [
        "ABANDONED",
        "CARRIED",
    ]
    assert "Carrying the entries failed" not in str(getattr(scope, "message", ""))
