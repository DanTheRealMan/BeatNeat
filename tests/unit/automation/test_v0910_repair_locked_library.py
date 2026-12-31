"""A repair, or its Undo, while another program keeps the Library locked (0.9.1).

The files are right then, and only the Library has the old record. The entry stays open and Activity
says so. The next start updates the record, also when a scan has read the changed file as a new one
before. A person's approval and the fingerprint link end as they do without the lock.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import event
from sqlalchemy.exc import OperationalError
from tests.unit.automation import audio_trim_support as support
from tests.unit.automation import repair_bench
from tests.unit.automation.repair_bench import Bench, beatneat_moves
from tests.unit.automation.sqlite_lock_support import LockHolder
from tests.unit.automation.test_v0910_audio_trim_library import _current, _facts, _research

from beatneat.application.activity_feed import ActivityEntry, _lossless_repair_entries
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.automation.media_repairs import MediaRepairs
from beatneat.db import engine as engine_module
from beatneat.db.models import IdentificationCandidateModel
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateProposal

fingerprints = support.fingerprints
ALL_KINDS = (*repair_bench.KINDS, *repair_bench.MORE_KINDS)
DONE = {"REPAIRED", "CONVERTED"}
SAID = "The Library could not be updated for 1 song: scan its folder."
_PROPOSAL = CandidateProposal(
    provider="musicbrainz",
    provider_recording_id="12345678-1234-4234-9234-1234567890ab",
    provider_release_id=None,
    title="Another Title",
    artist="Synthetic Artist",
    album="Synthetic Album",
    release_group_id=None,
    release_date=None,
    original_release_date=None,
    edition=None,
    source_url=None,
    confidence_score=0.95,
    recording_confidence_score=0.95,
    release_confidence_score=0.9,
    rank=1,
    query_summary="Synthetic proposal.",
    retrieved_at=datetime(2026, 12, 18, tzinfo=UTC),
)


@pytest.fixture(params=ALL_KINDS)
def bench(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Bench]:
    with repair_bench.opened(str(request.param), tmp_path, monkeypatch) as made:
        yield made


@contextmanager
def _locked(bench: Bench) -> Iterator[None]:
    """Another program is writing: every write of this one fails, and it can read."""

    engine = bench.service.session_factory.kw["bind"]

    def refuse(_connection: Any, _cursor: Any, statement: str, *_rest: Any) -> None:
        if statement.lstrip().split(" ", 1)[0].upper() in {"INSERT", "UPDATE", "DELETE"}:
            raise OperationalError(statement, {}, Exception("database is locked"))

    event.listen(engine, "before_cursor_execute", refuse)
    try:
        yield
    finally:
        event.remove(engine, "before_cursor_execute", refuse)


@contextmanager
def _locked_when_the_library_follows(
    bench: Bench,
    patch: pytest.MonkeyPatch,
    locked: Callable[[Bench], AbstractContextManager[None]] = _locked,
) -> Iterator[None]:
    """Not before, and the journal's last event can be written again."""

    with patch.context() as hooked:
        for name in ("_followed", "_follow_back"):
            real = getattr(MediaRepairs, name)

            def following(*parts: Any, _real: Any = real, **options: Any) -> Any:
                with locked(bench):
                    return _real(*parts, **options)

            hooked.setattr(MediaRepairs, name, following)
        yield


def _start(bench: Bench) -> None:
    recover_media_transactions(bench.service.session_factory)


def _scan(bench: Bench) -> None:
    bench.service.scan(roots=[bench.song.parent.parent])


def _nothing(_bench: Bench) -> None:
    return


def _row(bench: Bench) -> ActivityEntry:
    rows = _lossless_repair_entries(bench.service.session_factory)
    return next(row for row in rows if bench.entry().entry_id in row.operation_ids)


def _up_to_date(bench: Bench) -> bool:
    record, there = support.record(bench.service, bench.song), bench.song.stat()
    return (record.size_bytes, record.modified_time_ns, record.status) == (
        there.st_size,
        there.st_mtime_ns,
        "ok",
    )


@pytest.mark.parametrize("first", [_nothing, _scan])
@pytest.mark.parametrize("in_undo", [False, True])
def test_the_next_start_updates_the_library(
    bench: Bench,
    monkeypatch: pytest.MonkeyPatch,
    in_undo: bool,
    first: Callable[[Bench], None],
) -> None:
    if in_undo:
        assert bench.repair()["state"] in DONE
    with _locked_when_the_library_follows(bench, monkeypatch):
        said = bench.undo() if in_undo else bench.repair()
    assert said["state"] == "UNDONE" if in_undo else said["state"] in DONE
    assert "keeps the library locked" in str(said["registration"])
    assert not _up_to_date(bench) and SAID in _row(bench).detail
    first(bench)
    assert SAID in _row(bench).detail
    _start(bench)
    assert _up_to_date(bench)
    assert bench.entry().state == "UNDONE" if in_undo else bench.entry().state in DONE
    rows = _lossless_repair_entries(bench.service.session_factory)
    assert not any(SAID in row.detail for row in rows)
    closed = bench.entry()
    _start(bench)
    assert bench.entry() == closed
    if not in_undo:
        assert bench.undo()["state"] == "UNDONE"
    assert bench.song.read_bytes() == bench.original and _up_to_date(bench)


@pytest.mark.parametrize("kind", ["trim", "mp2", "riff"])
def test_a_second_process_holds_the_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """The same with SQLite's own lock, which this program waits for in vain."""

    monkeypatch.setattr(engine_module, "_SQLITE_BUSY_TIMEOUT_MILLISECONDS", 200)
    with repair_bench.opened(kind, tmp_path, monkeypatch) as bench:
        database = bench.service.session_factory.kw["bind"].url.database
        with LockHolder(database) as holder:

            @contextmanager
            def held(_bench: Bench) -> Iterator[None]:
                holder.take()
                try:
                    yield
                finally:
                    holder.release()

            with _locked_when_the_library_follows(bench, monkeypatch, held):
                said = bench.repair()
        assert said["state"] in DONE and not _up_to_date(bench)
        assert "keeps the library locked" in str(said["registration"])
        assert SAID in _row(bench).detail
        _start(bench)
        assert _up_to_date(bench) and bench.entry().state in DONE


@pytest.mark.parametrize("first", [_nothing, _scan])
@pytest.mark.parametrize("review", ["approved", "required"])
def test_an_approval_and_the_fingerprint_link_survive_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, review: str, first: Callable[[Bench], None]
) -> None:
    """Every repair that keeps the record: the same record as without the lock."""

    for kind in ("trim", "header", "flac", "mp4", "backup"):
        with repair_bench.opened(kind, tmp_path / kind, monkeypatch) as bench:
            service, song = bench.service, bench.song
            service.invoke("library.fingerprint", {"paths": [str(song)]})
            run = _research(service, song, review=review)
            before = _facts(service, song)
            assert bench.repair()["state"] in DONE
            repaired, kept = _facts(service, song), _current(service, run)
            assert kept == (review == "approved" or kind != "trim")
            assert bench.undo()["state"] == "UNDONE"
            assert _facts(service, song) == before and _current(service, run)
            # Once more, and the Library is locked both times.
            with _locked_when_the_library_follows(bench, monkeypatch):
                done = bench.repair()
            assert done["state"] in DONE
            first(bench)
            _start(bench)
            again = _facts(service, song)
            assert _comparable(again) == _comparable(repaired)
            assert _current(service, run) == kept
            with _locked_when_the_library_follows(bench, monkeypatch):
                (undone,) = bench.operations.undo(repair_ids=[done["repair_id"]])["results"]
            assert undone["state"] == "UNDONE"
            first(bench)
            _start(bench)
            assert _facts(service, song) == before and _current(service, run)


def _comparable(facts: dict[str, Any]) -> dict[str, Any]:
    """Without the number of the fingerprint's row; ``linked`` is what it says."""

    return {name: value for name, value in facts.items() if name != "current_fingerprint_id"}


def test_what_a_person_did_meanwhile_stays(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    """The song went on with its life before the next start: the repair is over, and nothing of it
    comes back."""

    with _locked_when_the_library_follows(bench, monkeypatch):
        bench.repair()
    repaired = bench.song.read_bytes()
    other = bench.song.with_name(f"Mine{bench.song.suffix}")
    bench.song.rename(other)
    _start(bench)
    assert bench.files() == [other.name] and other.read_bytes() == repaired
    assert bench.entry().state in DONE and SAID not in bench.entry().message


def test_the_same_repair_after_its_undo_is_not_undone(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Undo waits for the Library, and the person repairs the song again before the next start:
    the place has the repaired bytes."""

    bench.repair()
    repaired = bench.song.read_bytes()
    with _locked_when_the_library_follows(bench, monkeypatch):
        bench.undo()
    bench.song.write_bytes(repaired)
    _start(bench)
    assert bench.song.read_bytes() == repaired and bench.entry().state == "UNDONE"


def test_beatneat_moves_the_song_before_the_next_start(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _locked_when_the_library_follows(bench, monkeypatch):
        bench.repair()
    target = beatneat_moves(bench, f"Renamed{bench.song.suffix}")
    _start(bench)
    assert bench.files() == [target.name] and bench.entry().state in DONE


def test_undo_while_the_library_is_still_locked(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _locked_when_the_library_follows(bench, monkeypatch):
        bench.repair()
        assert bench.undo()["state"] == "UNDONE"
    assert bench.song.read_bytes() == bench.original and bench.files() == [bench.song.name]
    _start(bench)
    assert _up_to_date(bench) and bench.entry().state == "UNDONE"


def test_a_scan_before_a_stopped_repair_is_finished(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The program ended when the new file was in its place, and a scan came before the start."""

    for kind in ("trim", "header"):
        with repair_bench.opened(kind, tmp_path / kind, monkeypatch) as bench:
            service, song = bench.service, bench.song
            service.invoke("library.fingerprint", {"paths": [str(song)]})
            run = _research(service, song, review="approved")
            bench.stop_after(monkeypatch, "put_in_place")
            _scan(bench)  # it keeps the proposal, and asks for a check
            assert _facts(service, song)["review_state"] == "required"
            _start(bench)
            assert _facts(service, song)["review_state"] == "approved" and _current(service, run)


@pytest.mark.parametrize("withdrawn", [False, True])
def test_a_scan_in_between_takes_no_real_approval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, withdrawn: bool
) -> None:
    """With its candidate and decision. One that the person took back since stays taken back."""

    with repair_bench.opened("header", tmp_path, monkeypatch) as bench:
        service, song = bench.service, bench.song
        service.invoke("library.fingerprint", {"paths": [str(song)]})
        run = _research(service, song, review="required")
        with service.session_factory.begin() as session:
            stored = IdentificationReviewRepository(session).replace_candidates(
                song, (_PROPOSAL,), identification_run_id=run
            )
        service.approve(song, stored[0].id)
        with _locked_when_the_library_follows(bench, monkeypatch):
            assert bench.repair()["state"] in DONE
        _scan(bench)
        assert _facts(service, song)["review_state"] == "required"
        if withdrawn:
            service.reject(song, stored[0].id, reason="As it is")
        _start(bench)
        after, item = _facts(service, song), service._review_queue_item(song)
        if withdrawn:
            assert after["review_state"] != "approved"
            return
        assert after["review_state"] == "approved" and _current(service, run)
        assert item is not None and item.review_state == "approved"
        with service.session_factory() as session:
            chosen = session.get(IdentificationCandidateModel, stored[0].id)
            assert chosen is not None and chosen.status == "selected"


@pytest.mark.parametrize("first", [_nothing, _scan])
def test_the_approval_survives_the_conversion_that_apply_makes_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, first: Callable[[Bench], None]
) -> None:
    with repair_bench.opened("mp2", tmp_path, monkeypatch) as bench:
        service, song = bench.service, bench.song
        service.invoke("library.fingerprint", {"paths": [str(song)]})
        run = _research(service, song, review="approved")
        before = _facts(service, song)
        with _locked_when_the_library_follows(bench, monkeypatch):
            done = bench.operations.convert_before_write(
                song, expected_sha256=hashlib.sha256(bench.original).hexdigest()
            )
        assert done["state"] == "CONVERTED"
        first(bench)
        _start(bench)
        assert _facts(service, song)["review_state"] == "approved" and _current(service, run)
        with _locked_when_the_library_follows(bench, monkeypatch):
            assert bench.undo()["state"] == "UNDONE"
        first(bench)
        _start(bench)
        assert _current(service, run) and _comparable(_facts(service, song)) == _comparable(before)
