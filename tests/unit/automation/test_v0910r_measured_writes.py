"""0.9.10: what a write of a measuring tool did, read from the journal alone."""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace

import pytest
from tests.unit.automation.tempo_key_songs import TempoSongs

from beatneat.application.format_conversion_transactions import FormatConversionTransactions
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.measured_writes import (
    LEVELING_EXECUTE,
    is_in_doubt,
    is_undone,
    writing_run,
    written_files,
)
from beatneat.automation.service import AutomationService
from beatneat.automation.tempo_key_batch_write import (
    TEMPO_KEY_BATCH_EXECUTE,
    TempoKeyBatchWrite,
)
from beatneat.automation.tempo_key_review import preview_tempo_key
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.plex_repair_journal import NewJournalEvent
from beatneat.domain.tempo_key_choice import TempoKeyBatchPreview


@pytest.fixture
def songs(tmp_path: Path) -> Iterator[TempoSongs]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-measured-writes")
    with closing(AutomationService.open(seeded.app_paths)) as service:
        yield TempoSongs(service, seeded.source_path)


class _Controls:
    """A run that stops after ``most`` songs."""

    run_id, segment, resumed_from = "d" * 32, 1, None

    def __init__(self, most: int) -> None:
        self.most, self.done = most, 0

    def should_stop(self) -> bool:
        return self.done >= self.most

    def position_progress(self, done: int, _total: int, _current: str = "") -> None:
        self.done = done


def _plan(songs: TempoSongs) -> str:
    asked = TempoKeyBatchPreview(run_id=songs.run_id, paths=tuple(songs.paths), existing="keep")
    return str(preview_tempo_key(songs.service, asked)["confirmation_id"])


def test_a_stopped_tag_write_lists_only_the_songs_it_wrote(
    songs: TempoSongs, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("01 A.mp3", "02 B.mp3", "03 C.mp3"):
        songs.song(name, bpm=128.0)
    songs.finish()
    batch, sessions = TempoKeyBatchWrite(songs.service), songs.service.session_factory
    plan = _plan(songs)
    asked = (sessions, TEMPO_KEY_BATCH_EXECUTE, plan)
    assert writing_run(*asked) is None and written_files(*asked) == ()

    result = batch.execute(plan, _Controls(2))
    assert writing_run(*asked) == _Controls.run_id
    first, second = written_files(*asked)
    assert [first.path, second.path] == songs.paths[:2]
    assert {first.state, second.state} == {"written"}
    assert [first.operation_id, second.operation_id] == [
        item["operation_id"] for item in result["items"]
    ]
    assert not is_undone(*asked[:2], first.operation_id)
    songs.service.invoke("review.undo", {"operation_id": first.operation_id})
    assert is_undone(*asked[:2], first.operation_id)
    assert [file.state for file in written_files(*asked)] == ["undone", "written"]

    assert [file.path for file in written_files(*asked, songs.paths[1:])] == songs.paths[1:2]

    # A change that was taken back, and one that nobody finished. Its Undo is the whole write's,
    # which finishes it first.
    for event, state in (("ROLLED_BACK", "failed"), ("PROMOTION_INTENT", "unfinished")):
        monkeypatch.setattr(
            FileTransactionEventStore,
            "latest_apply_for_decision",
            lambda _store, _decision, event=event: SimpleNamespace(
                event_type=event, operation_id="b" * 32
            ),
        )
        assert {file.state for file in written_files(*asked)} == {state}
    assert {file.operation_id for file in written_files(*asked)} == {""}


def test_the_newest_apply_of_a_decision_counts_also_when_it_changed_nothing(
    songs: TempoSongs,
) -> None:
    songs.song("01 A.mp3", bpm=128.0)
    songs.finish()
    batch = TempoKeyBatchWrite(songs.service)
    plan = _plan(songs)
    (item,) = batch._load(plan)["items"]
    journal = FileTransactionEventStore(songs.service.session_factory)
    assert journal.latest_apply_for_decision(item["decision_id"]) is None
    batch.execute(plan, _Controls(1))
    newest = journal.latest_apply_for_decision(item["decision_id"])
    blocking = journal.latest_blocking_apply_for_decision(item["decision_id"])
    assert newest is not None and newest == blocking and newest.event_type == "COMMITTED"


def test_a_leveling_write_lists_each_file_as_the_journal_has_it(songs: TempoSongs) -> None:
    sessions = songs.service.session_factory
    transactions = FormatConversionTransactions(sessions)
    plan = transactions.album_store.retain_plan("{}")
    asked = (sessions, LEVELING_EXECUTE, plan)
    assert writing_run(*asked) is None and written_files(*asked) == ()
    transactions.album_store.load_plan(plan, run_id="d" * 32)
    assert writing_run(*asked) == "d" * 32

    def record(name: str, *events: str, **outcome: object) -> str:
        entry = hashlib.md5(name.encode(), usedforsecurity=False).hexdigest()
        for event in events:
            details = {"write_kind": "audio_leveling"}
            if event == events[-1]:
                details |= outcome
            transactions.journal.append(
                NewJournalEvent(
                    entry,
                    event,
                    "d" * 32,
                    rf"D:\Music\{name}.flac",
                    f"{event} said so",
                    details=details,
                )
            )
        return entry

    written = record("written", "STARTED", "STAGED", "COMMITTED")
    taken_back = record("failed", "STARTED", "FAILED")
    undone = record("undone", "STARTED", "STAGED", "COMMITTED", "UNDO_STARTED", "UNDONE")
    record("begun", "STARTED")
    record("unfinished", "STARTED", "STAGED")
    recovery = record("recovery", "STARTED", "RECOVERY_REQUIRED")
    undoing = ("STARTED", "STAGED", "COMMITTED", "UNDO_STARTED", "UNDO_FAILED")
    record("half undone", *undoing)
    record("held album", *undoing, leveling_album_compensation="a" * 32)
    # The leveled file is at its place and was changed since: nothing waits for a recovery.
    record("changed", "STARTED", "STAGED", "RECOVERY_REQUIRED", new_version_stays=True)
    stays = record("undo refused", *undoing, new_version_stays=True)
    # An album is written whole or not at all: this one is not settled yet.
    album = tuple(record(name, "STARTED", "STAGED") for name in ("first", "second"))
    transactions.album_store.register_album("a" * 32, "d" * 32, album)
    record("first", "COMMITTED")
    found = {PureWindowsPath(file.path).stem: file for file in written_files(*asked)}
    assert {name: file.state for name, file in found.items()} == {
        "written": "written",
        "failed": "failed",
        "undone": "undone",
        "begun": "unfinished",
        "unfinished": "unfinished",
        "recovery": "unfinished",
        "half undone": "unfinished",
        "held album": "unfinished",
        "changed": "written",
        "undo refused": "written",
        "first": "unfinished",
        "second": "unfinished",
    }
    assert found["failed"].message == "FAILED said so"
    # A file in doubt keeps its Undo when Undo takes it, and the sentence that says where it is.
    in_doubt = {name: file for name, file in found.items() if file.state == "unfinished"}
    assert {name for name, file in in_doubt.items() if file.operation_id} == {
        "unfinished",
        "recovery",
        "half undone",
    }
    # One that only waits has the sentence that Activity has, and a track of an album none.
    waits = {name: in_doubt.pop(name).message for name in ("begun", "unfinished")}
    begun = r'Not finished. BeatNeat did not change the original, "D:\Music\begun.flac".'
    assert waits["begun"] == begun
    assert waits["unfinished"].startswith("Not finished: BeatNeat stopped, or a drive")
    assert {name: file.message for name, file in in_doubt.items() if file.message} == {
        "recovery": "RECOVERY_REQUIRED said so",
        "half undone": "UNDO_FAILED said so",
        "held album": "UNDO_FAILED said so",
    }
    (one,) = written_files(*asked, [r"D:\Music\recovery.flac"])
    assert one == found["recovery"]
    # "FAILED" is what an Undo ends with that found the write stopped in the middle.
    assert all(is_undone(*asked[:2], change) for change in (undone, taken_back))
    assert not any(is_undone(*asked[:2], change) for change in (written, recovery, stays))
    assert is_in_doubt(*asked[:2], recovery)
    assert not any(is_in_doubt(*asked[:2], change) for change in (written, undone, stays))


def test_a_tag_preview_cannot_be_reordered_in_storage(songs):
    from beatneat.db.repositories import ProviderCacheRepository

    for name in ("01 A.mp3", "02 B.mp3"):
        songs.song(name, bpm=128.0)
    songs.finish()
    batch = TempoKeyBatchWrite(songs.service)
    plan = _plan(songs)
    with songs.service.session_factory.begin() as session:
        cache = ProviderCacheRepository(session)
        record = cache.get(provider=batch._plans, key=plan)
        payload = dict(record.payload)
        assert len(payload["items"]) == 2
        payload["items"].reverse()
        cache.upsert(
            provider=batch._plans,
            key=plan,
            payload=payload,
            retrieved_at=record.retrieved_at,
            expires_at=record.expires_at,
        )
    with pytest.raises(ValueError):
        batch.arguments_for_submit(plan)
