"""Research's own reads (0.9.9): which tracks it can research, and how each one stands after it.
Synthetic records in a temporary database; no provider and no file is read."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select, update

import beatneat.application.research_outcomes as outcomes
from beatneat.application.research_outcomes import (
    ATTENTION,
    NO_ALBUM,
    ResearchChange,
    ResearchReport,
    ResearchState,
    ResearchTrack,
    read_filtered_scope,
    read_report,
    read_scope,
)
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.inventory_path_history import record_path_left
from beatneat.db.inventory_scope import MISSING_FROM_SCAN_REASON, UNREACHABLE_AT_SCAN_REASON
from beatneat.db.models import (
    FingerprintModel,
    IdentificationCandidateModel,
    IdentificationRunModel,
    InventoryRecordModel,
)
from beatneat.db.repositories import InventoryRepository, RootRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateProposal
from beatneat.domain.library import InventoryFilter
from beatneat.domain.scope import ScanRoot

_NOW = datetime(2026, 12, 1, tzinfo=UTC)


@pytest.fixture
def factory(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


def _track(
    factory: SessionFactory, path: Path, *, fingerprint: bool = True, **columns: Any
) -> Path:
    with factory() as session:
        records = InventoryRepository(session)
        records.upsert_discovered_file(path=path, size_bytes=1, modified_time_ns=1, status="ok")
        if fingerprint:
            records.mark_fingerprint_ready(path, fingerprint="synthetic", duration_seconds=180.0)
        if columns:
            session.execute(
                update(InventoryRecordModel)
                .where(InventoryRecordModel.path == str(path))
                .values(**columns)
            )
        session.commit()
    return path


def _proposal(rank: int, score: float, **values: Any) -> CandidateProposal:
    return CandidateProposal(
        provider="synthetic",
        provider_recording_id=f"recording-{rank}",
        provider_release_id=None,
        **{
            "title": "Lantern Song",
            "artist": "Mara Quill",
            "album": "Paper Moons",
            "release_date": "2004-03-08",
            "original_release_date": "2004-03-08",
            **values,
        },
        release_group_id=None,
        edition=None,
        source_url=None,
        confidence_score=score,
        rank=rank,
        query_summary="synthetic",
        retrieved_at=_NOW,
        evidence=(),
    )


def _propose(factory: SessionFactory, path: Path, *proposals: CandidateProposal) -> None:
    with factory() as session:
        IdentificationReviewRepository(session).replace_candidates(path, proposals)
        session.commit()


def test_every_track_gets_the_state_that_says_what_to_do(
    factory: SessionFactory, tmp_path: Path
) -> None:
    ready = _track(factory, tmp_path / "ready.mp3")
    _propose(factory, ready, _proposal(1, 0.9))
    reason = "No provider-backed candidate met the evidence rules."
    paths = {
        ready: ResearchState.READY,
        _track(factory, tmp_path / "waiting.mp3"): ResearchState.WAITING,
        _track(
            factory, tmp_path / "unsure.mp3", identification_state="unresolved",
            unresolved_reason=reason,
        ): ResearchState.UNPLACED,
        _track(factory, tmp_path / "no.mp3", review_state="rejected"): ResearchState.REJECTED,
        _track(factory, tmp_path / "decided.mp3", review_state="approved"): ResearchState.RIGHT,
        _track(
            factory, tmp_path / "same.mp3", identification_state="identified"
        ): ResearchState.RIGHT,
        _track(factory, tmp_path / "bare.mp3", fingerprint=False): ResearchState.FINGERPRINT,
        _track(
            factory, tmp_path / "off.mp3", identification_state="blocked"
        ): ResearchState.FAILED,
        _track(factory, tmp_path / "new.mp3"): ResearchState.NEW,
        tmp_path / "gone.mp3": ResearchState.GONE,
    }  # fmt: skip
    waiting = frozenset({tmp_path / "waiting.mp3"})

    report = read_report(factory, tuple(paths), waiting)

    assert {track.path: track.state for track in report.tracks} == paths
    assert [track.path for track in report.tracks] == list(paths)  # the order chosen
    details = {track.path.name: track.detail for track in report.tracks}
    assert details["ready.mp3"] == "Mara Quill — Lantern Song"
    assert details["unsure.mp3"] == reason
    assert report.count(ResearchState.RIGHT) == 2
    assert report.count(*ATTENTION) == 6
    assert report.paths(ResearchState.READY) == (ready,)


def test_changes_count_the_fields_the_leading_proposals_change(
    factory: SessionFactory, tmp_path: Path
) -> None:
    first = _track(
        factory, tmp_path / "a.mp3",
        title="Lantern song", artist="Mara Quill", album="Paper Moons", date="2004-03-08",
    )  # fmt: skip
    second = _track(factory, tmp_path / "b.mp3", title="Old Title", artist="Mara Quill")
    # The proposal Review shows first counts, not the one stored first.
    _propose(factory, first, _proposal(1, 0.9), _proposal(2, 0.5, title="Something Else"))
    _propose(factory, second, _proposal(1, 0.9))

    report = read_report(factory, (first, second))

    changes = {change.field: change for change in report.changes}
    assert changes["title"] == ResearchChange("title", 2, "Lantern song", "Lantern Song")
    assert "artist" not in changes  # both already say so
    assert changes["album"] == ResearchChange("album", 1, "", "Paper Moons")
    assert [change.tracks for change in report.changes] == sorted(
        (change.tracks for change in report.changes), reverse=True
    )


def _with_run(factory: SessionFactory, path: Path, album_score: float | None) -> None:
    """Research's stored result: a run with one proposal whose album is this sure."""

    with factory() as session:
        record = session.scalar(
            select(InventoryRecordModel).where(InventoryRecordModel.path == str(path))
        )
        assert record is not None
        fingerprint = FingerprintModel(
            algorithm="synthetic",
            algorithm_version="1",
            duration_ms=180_000,
            fingerprint_payload=path.stem,
            fingerprint_digest=path.stem,
            generated_at=_NOW,
        )
        session.add(fingerprint)
        session.flush()
        run = IdentificationRunModel(
            id=f"run-{path.stem}",
            inventory_record_id=record.id,
            fingerprint_id=fingerprint.id,
            source_size_bytes=1,
            source_modified_time_ns=1,
            resolver_version="test",
            scoring_policy_version="test",
            status="completed",
            created_at=_NOW,
        )
        session.add(run)
        session.flush()
        session.add(
            IdentificationCandidateModel(
                id=f"candidate-{path.stem}",
                inventory_record_id=record.id,
                identification_run_id=run.id,
                provider="synthetic",
                provider_recording_id="recording",
                provider_release_id=f"release-{path.stem}",
                title="Lantern Song",
                artist="Mara Quill",
                album="Paper Moons",
                confidence_score=0.9,
                recording_confidence_score=0.9,
                release_confidence_score=album_score,
                rank=1,
                query_summary="synthetic",
                retrieved_at=_NOW,
                status="proposed",
            )
        )
        record.current_identification_run_id = run.id
        record.identification_state = "identified"
        record.review_state = "required"
        session.commit()


def test_only_the_proposals_review_shows_are_ready(factory: SessionFactory, tmp_path: Path) -> None:
    """Review leaves out a proposal whose album is too unsure: the page counted it, and "Open N
    in Review" opened fewer."""

    names = {"shown": 0.6, "unsure": 0.41, "no album": None, "away": 0.6}
    paths = {name: _track(factory, tmp_path / f"{name}.mp3") for name in names}
    for name, score in names.items():
        _with_run(factory, paths[name], score)
    with factory() as session:
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.path == str(paths["away"]))
            .values(status="unavailable")
        )
        session.commit()

    report = read_report(factory, tuple(paths.values()))

    with factory() as session:
        queue = IdentificationReviewRepository(session).list_queue(limit=10, offset=0)
    assert [Path(item.path) for item in queue] == [paths["shown"]]
    states = {track.path.stem: track for track in report.tracks}
    assert report.paths(ResearchState.READY) == (paths["shown"],)
    assert states["unsure"].state is states["no album"].state is ResearchState.UNPLACED
    assert states["unsure"].detail == NO_ALBUM
    assert states["away"].state is ResearchState.GONE
    # Only the proposal Review shows says what changes.
    assert {change.field: change.tracks for change in report.changes}["title"] == 1


def test_a_report_keeps_its_counts_while_tracks_are_read_again() -> None:
    here = Path("C:/Library")
    changes = (("title", "lantern song", "Lantern Song"),)
    ready = [
        ResearchTrack(here / f"{n}.mp3", ResearchState.READY, "Mara Quill", changes)
        for n in range(3)
    ]
    report = ResearchReport(ResearchTrack(t.path, ResearchState.WAITING) for t in ready)
    assert report.count(ResearchState.WAITING) == 3 and report.changes == ()

    assert report.update(ready[1:])
    assert report.count(ResearchState.WAITING) == 1 and report.count(ResearchState.READY) == 2
    assert report.changes == (ResearchChange("title", 2, "lantern song", "Lantern Song"),)
    assert [track.path for track in report.tracks] == [track.path for track in ready]
    assert not report.update((ready[1], ResearchTrack(here / "other.mp3", ResearchState.NEW)))

    # Decided in Review since: it changes nothing any more.
    decided = [ResearchTrack(track.path, ResearchState.RIGHT) for track in ready[1:]]
    assert report.update(decided) and report.changes == ()
    whole = ResearchReport(report.tracks)
    assert all(report.count(state) == whole.count(state) for state in ResearchState)


def test_a_waiting_track_changes_nothing_yet(factory: SessionFactory, tmp_path: Path) -> None:
    path = _track(factory, tmp_path / "a.mp3")
    _propose(factory, path, _proposal(1, 0.9))
    report = read_report(factory, (path,), frozenset({path}))
    assert report.count(ResearchState.WAITING) == 1
    assert report.changes == ()


def test_many_tracks_are_read_in_chunks_with_the_same_answer(
    factory: SessionFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = tuple(_track(factory, tmp_path / f"{index}.mp3") for index in range(7))
    _propose(factory, paths[5], _proposal(1, 0.9))
    whole = read_report(factory, paths)
    scope = read_scope(factory, paths)
    monkeypatch.setattr(outcomes, "CHUNK", 2)
    again = read_report(factory, paths)
    assert (again.tracks, again.changes) == (whole.tracks, whole.changes)
    assert read_scope(factory, paths) == scope


def test_the_scope_leaves_out_what_cannot_be_researched(
    factory: SessionFactory, tmp_path: Path
) -> None:
    new = _track(factory, tmp_path / "new.mp3")
    again = _track(factory, tmp_path / "again.mp3", identification_state="unresolved")
    bare = _track(factory, tmp_path / "bare.mp3", fingerprint=False)
    # Audio that can't be fingerprinted: research works from its tags.
    short = _track(factory, tmp_path / "short.mp3", fingerprint_state="too_short")

    away = _track(factory, tmp_path / "away.mp3", status="unavailable")
    gone = tmp_path / "gone.mp3"

    scope = read_scope(factory, (new, gone, again, away, bare, short))

    assert scope.ready == (new, again)
    assert scope.without == (bare, short)  # no record yet that it can't have one
    assert scope.again == frozenset({again})
    # Not in the Library, or not found at the last scan: left out, and counted.
    assert scope.gone == (gone, away) and scope.not_found == 2
    assert scope.total == 6 and scope.paths == (new, again, bare, short, gone, away)


def test_not_identified_yet_and_a_folder(factory: SessionFactory, tmp_path: Path) -> None:
    here, there = tmp_path / "Here", tmp_path / "There"
    new = _track(factory, here / "new.mp3", artist="Mara Quill")
    # Research could not finish these two: they have no answer either.
    failed = _track(factory, here / "failed.mp3", identification_state="failed")
    blocked = _track(factory, here / "off.mp3", identification_state="blocked")
    unsure = _track(factory, here / "unsure.mp3", identification_state="unresolved")
    done = _track(factory, here / "done.mp3", identification_state="identified")
    bare = _track(factory, here / "bare.mp3", fingerprint=False)
    voice = _track(factory, here / "memo.mp3", artist="Me", genre="Voice Memo")
    other = _track(factory, there / "new.mp3")
    everything = InventoryFilter(include_unavailable=False)
    folder = InventoryFilter(
        scope_roots=(ScanRoot(here),), scope_required=True, include_unavailable=False
    )

    def personal(row: Any) -> bool:
        return row.genre == "Voice Memo"

    scope = read_filtered_scope(factory, everything, only_new=True, leave_out=personal)
    assert set(scope.ready) == {new, other, failed, blocked} and scope.without == (bare,)
    assert scope.again == frozenset({failed, blocked})  # a limited run takes the new ones first
    scope = read_filtered_scope(factory, folder)
    assert set(scope.ready) == {new, done, voice, failed, blocked, unsure}
    assert scope.without == (bare,)
    assert scope.again == frozenset({done, failed, blocked, unsure})


def test_the_personal_recordings_rule_reads_a_scope_row(factory: SessionFactory) -> None:
    from beatneat.application.content_classes import personal_recording_reasons
    from beatneat.config import UserSettings

    row = SimpleNamespace(
        path="C:/Library/a.mp3", title="Lantern Song", artist="Mara Quill", album="", genre="Pop",
        album_artist="",
    )  # fmt: skip
    assert not personal_recording_reasons(UserSettings())(row)


def test_a_source_that_was_silent_is_no_answer(factory: SessionFactory, tmp_path: Path) -> None:
    """MusicBrainz was down: "Nothing sure was found" and "Research has an answer for every track"
    were said about a track nobody could look up."""

    unsure = {"identification_state": "unresolved"}
    whole = _track(factory, tmp_path / "a.mp3", provider_lookup_state="no_match", **unsure)
    partly = {
        _track(factory, tmp_path / f"{state}.mp3", provider_lookup_state=state, **unsure)
        for state in ("partial", "blocked", "failed_retryable", "failed_terminal")
    }

    report = read_report(factory, (whole, *sorted(partly)))
    assert report.paths(ResearchState.UNPLACED) == (whole,)
    assert set(report.paths(ResearchState.PARTLY)) == partly
    everything = InventoryFilter(include_unavailable=False)
    scope = read_filtered_scope(factory, everything, only_new=True)
    assert set(scope.ready) == partly and scope.again == frozenset(partly)
    whole_library = read_filtered_scope(factory, everything, only_new=False)
    assert set(whole_library.ready) == {whole, *partly}
    assert whole_library.unsettled == frozenset(partly)
    # What a run that takes only some of them leaves for the next one: never the answered one.
    assert whole_library.not_listed((whole,)) == len(partly)
    assert whole_library.not_listed(sorted(partly)) == 0


def test_what_a_folder_leaves_out_is_counted(factory: SessionFactory, tmp_path: Path) -> None:
    here = tmp_path / "Here"
    missing = {"status": "unavailable", "error_message": UNREACHABLE_AT_SCAN_REASON}
    deleted = {"status": "unavailable", "error_message": MISSING_FROM_SCAN_REASON}
    ready = _track(factory, here / "ready.mp3")
    _track(factory, here / "away.mp3", **missing)
    # A record of before says nothing about its file: nobody knows until the next scan.
    _track(factory, here / "unmarked.mp3", status="unavailable")
    _track(factory, here / "deleted.mp3", **deleted)
    _track(factory, tmp_path / "There" / "deleted.mp3", **deleted)
    _track(factory, here / "memo.mp3", genre="Voice Memo")
    # Not in this folder; removed by BeatNeat itself; never a track of the Library.
    _track(factory, tmp_path / "There" / "away.mp3", **missing)
    _track(factory, here / "copy.mp3", status="unavailable", error_message="Moved to recovery.")
    _track(factory, here / ".hidden.mp3", **missing)
    folder = InventoryFilter(
        scope_roots=(ScanRoot(here),), scope_required=True, include_unavailable=False
    )

    def personal(row: Any) -> bool:
        return row.genre == "Voice Memo"

    for only_new in (False, True):
        scope = read_filtered_scope(factory, folder, only_new=only_new, leave_out=personal)
        assert scope.ready == (ready,)
        assert (scope.missing, scope.personal, scope.not_found) == (2, 1, 2)
        assert scope.deleted == 1  # named only: there is nothing to research
        assert scope.total == 1  # what the page offers to research

    # The last scan could not reach the saved folder: its files are not proven to be deleted.
    with factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(here), available=False)
    scope = read_filtered_scope(factory, folder, leave_out=personal)
    assert (scope.missing, scope.deleted) == (3, 0)


def test_a_missing_file_outside_the_saved_folders_is_not_forgotten(
    factory: SessionFactory, tmp_path: Path
) -> None:
    """The Library can show a folder or a file that is not saved."""

    with factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(tmp_path / "Saved"), available=True)
    _track(factory, tmp_path / "Here" / "a.mp3", status="unavailable",
           error_message=UNREACHABLE_AT_SCAN_REASON)  # fmt: skip
    folder = InventoryFilter(
        scope_roots=(ScanRoot(tmp_path / "Here"),), scope_required=True, include_unavailable=False
    )
    assert read_filtered_scope(factory, folder).not_found == 1


def test_a_track_beatneat_renamed_since_is_still_the_same_track(
    factory: SessionFactory, tmp_path: Path
) -> None:
    """Its proposal was applied with a new file name: it is neither gone nor without an answer."""

    old, new = tmp_path / "01 track.mp3", tmp_path / "Mara Quill - Lantern Song.mp3"
    _track(factory, new, identification_state="identified")
    other = _track(factory, tmp_path / "other.mp3")
    with factory.begin() as session:
        record = session.scalar(
            select(InventoryRecordModel).where(InventoryRecordModel.path == str(new))
        )
        assert record is not None
        record_path_left(
            session, inventory_record_id=record.id, path=str(old), reason="filename_rename"
        )

    report = read_report(factory, (old, other))
    assert [(track.path, track.state) for track in report.tracks] == [
        (old, ResearchState.RIGHT),
        (other, ResearchState.NEW),
    ]
    scope = read_scope(factory, (old, other))
    assert set(scope.ready) == {new, other} and scope.gone == ()
    assert scope.moved == ((old, new),)
    assert read_scope(factory, (old, new)).ready == (new,)  # once


def test_count_stops_before_reading_more_songs(factory: SessionFactory, tmp_path: Path) -> None:
    song = _track(factory, tmp_path / "one.mp3")

    def stop(done: int) -> None:
        raise InterruptedError

    with pytest.raises(InterruptedError):
        read_scope(factory, (song,), progress=stop)
    with pytest.raises(InterruptedError):
        read_filtered_scope(factory, InventoryFilter(), progress=stop)
