"""0.9.10: how sure a group of look-alikes is, what differs, and the choice that a removal takes.
Synthetic files in a temporary folder; nothing outside it is read or moved."""

from __future__ import annotations

import json
import os
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from beatneat.application.duplicate_recycle import DuplicateRecycleError, DuplicateRecycleService
from beatneat.application.duplicate_service import (
    DuplicateAnalysisService,
    DuplicateCandidateGroup,
    DuplicateCandidateMember,
    DuplicateKeepAssessment,
    LookAlikeCoverage,
)
from beatneat.application.look_alikes import (
    ChosenFile,
    ChosenGroup,
    LookAlike,
    LookAlikeCheck,
    chosen,
    chosen_problem,
    for_one_question,
    look_alike,
)
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.repositories import InventoryRepository


def _copy(folder: Path, name: str, number: int, **facts: Any) -> DuplicateCandidateMember:
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * (100 + number))
    found = path.stat()
    known: dict[str, Any] = {
        "duration_seconds": 214.0,
        "bitrate": 320_000,
        "sample_rate": 44_100,
        "channels": 2,
        "title": "Low Tide",
        "artist": "Marla Voss",
        "album": "Paper Moons",
        "artwork_count": 1,
        "integrity": "pass",
    }
    return DuplicateCandidateMember(
        inventory_record_id=number,
        path=path,
        size_bytes=found.st_size,
        modified_time_ns=found.st_mtime_ns,
        **{**known, **facts},
    )


def _group(
    *members: DuplicateCandidateMember, digest: str = "a" * 64, total: int = 0
) -> DuplicateCandidateGroup:
    return DuplicateCandidateGroup(
        fingerprint_digest=digest,
        algorithm="chromaprint",
        algorithm_version="2",
        duration_ms=214_000,
        total_members=total or len(members),
        members=members,
        members_truncated=total > len(members),
        keep_assessments=tuple(
            DuplicateKeepAssessment(
                inventory_record_id=member.inventory_record_id,
                score=50,
                rank=1,
                recommended=False,
                tied_best=True,
                reasons=("Synthetic",),
            )
            for member in members
        ),
    )


def _shown(*members: DuplicateCandidateMember, **how: Any) -> LookAlike:
    return look_alike(_group(*members, **how), UserSettings())


def _kinds(shown: LookAlike) -> tuple[str, ...]:
    return tuple(doubt.kind for doubt in shown.doubts)


@pytest.mark.parametrize(
    ("facts", "total", "doubts"),
    [
        ({}, 0, ()),
        ({"duration_seconds": 215.9}, 0, ()),
        ({"title": "LOW  tide", "album": None}, 0, ()),
        ({"duration_seconds": 219.5}, 0, ("length",)),
        ({"duration_seconds": None}, 0, ("length_unknown",)),
        ({"title": "Low Tide (Live)"}, 0, ("title",)),
        ({"artist": "Ines Holt"}, 0, ("artist",)),
        ({"album": "Greatest Hits"}, 0, ("album",)),
        # The identified name counts, not the tag it corrects.
        ({"title": "lwo tide", "identified_title": "Low Tide"}, 0, ()),
        ({}, 300, ("too_many",)),
    ],
)
def test_a_group_is_sure_only_when_nothing_speaks_against_it(
    tmp_path: Path, facts: dict[str, Any], total: int, doubts: tuple[str, ...]
) -> None:
    shown = _shown(
        _copy(tmp_path, "a.mp3", 1),
        _copy(tmp_path, "b.mp3", 2, **{"bitrate": 128_000, **facts}),
        total=total,
    )
    assert _kinds(shown) == doubts and shown.sure is not bool(doubts)
    assert shown.suggested is not None and shown.suggested.name == "a.mp3"


@pytest.mark.parametrize("facts", [{}, {"bitrate": 900_000, "sample_rate": 96_000}])
def test_a_lossless_copy_beside_a_lossy_one_is_neither_suggested_nor_sure(
    tmp_path: Path, facts: dict[str, Any]
) -> None:
    """A FLAC with the fingerprint of an MP3 was most likely made from it."""

    flac = _copy(tmp_path, "a.flac", 1, **facts)
    shown = _shown(flac, _copy(tmp_path, "b.mp3", 2, bitrate=128_000))
    assert shown.suggested is None and not shown.sure and "format" in _kinds(shown)
    # Nothing on the card calls it better.
    assert shown.differs["quality"] == frozenset()
    # A pair in two lossy formats is never sure either.
    mixed = _shown(_copy(tmp_path, "c.m4a", 3, bitrate=256_000), _copy(tmp_path, "d.mp3", 4))
    assert _kinds(mixed) == ("format",) and not mixed.sure
    assert mixed.differs["quality"] == frozenset()
    # Two lossless copies are one format: no doubt.
    assert _shown(flac, _copy(tmp_path, "e.flac", 5, **facts)).sure


def test_a_damaged_copy_is_never_suggested(tmp_path: Path) -> None:
    best = _copy(tmp_path, "a.mp3", 1, integrity="damaged")
    worse = _copy(tmp_path, "b.mp3", 2, bitrate=128_000)
    shown = _shown(best, worse)
    assert shown.suggested is None and not shown.sure
    assert shown.held == "kept_copy_unmeasured"
    assert shown.order == (worse.path, best.path) and shown.decided_by == "integrity"
    # Only the copy that passed the check is better by it: nothing is known of the other one.
    assert shown.differs["check"] == {2} and 1 not in shown.differs["quality"]
    unknown = _shown(best, replace(worse, integrity="not_checked"))
    assert unknown.differs["check"] == frozenset() and unknown.suggested is None
    # When every copy is damaged there is nothing to suggest.
    none = _shown(best, replace(worse, integrity="damaged"))
    assert none.suggested is None and "damaged" in _kinds(none) and not none.sure


@pytest.mark.parametrize(
    ("integrity", "unchecked"),
    [("pass", False), ("not_checked", True), ("outdated", True), ("attention", False)],
)
def test_a_suggested_copy_that_was_not_checked_is_said_to_be_so(
    tmp_path: Path, integrity: str, unchecked: bool
) -> None:
    shown = _shown(
        _copy(tmp_path, "a.mp3", 1, integrity=integrity),
        _copy(tmp_path, "b.mp3", 2, bitrate=64_000, integrity=integrity),
    )
    assert shown.suggested is not None and shown.suggested.name == "a.mp3"
    assert shown.suggested_unchecked is unchecked


def test_the_better_value_is_marked_only_where_one_is_better(tmp_path: Path) -> None:
    good = _copy(tmp_path, "a.mp3", 1)
    slower = _copy(tmp_path, "b.mp3", 2, bitrate=128_000, artwork_count=0, title=None)
    assert dict(_shown(good, slower).differs) == {
        "quality": {1},
        "size": frozenset(),
        "tags": {1},
        "cover": {1},
    }
    # The bit rate of a lossless file is its packing.
    packed = [_copy(tmp_path, f"{n}.flac", n, bitrate=n * 100_000) for n in (5, 9)]
    assert _shown(*packed).differs["quality"] == frozenset()


def test_the_copies_that_stay_are_listed_the_best_first(tmp_path: Path) -> None:
    a, b, c = (
        _copy(tmp_path, f"{name}.mp3", number, bitrate=rate)
        for number, (name, rate) in enumerate(
            [("a", 128_000), ("b", 192_000), ("c", 320_000)], start=1
        )
    )
    shown = _shown(a, b, c)
    group = chosen(shown, frozenset({b.path}))
    assert [file.path for file in group.stays] == [c.path, a.path]
    assert group.goes == (ChosenFile.of(b),) and group.key == shown.key
    # What a Pause keeps on disk is read back as the same choice.
    assert ChosenGroup.from_document(json.loads(json.dumps(group.document()))) == group


@pytest.mark.parametrize(
    "change",
    [
        lambda known: known.update(stays=[]),
        lambda known: known.update(goes=[]),
        lambda known: known.update(goes=known["stays"]),
        lambda known: known.update(digest="A" * 64),
        lambda known: known.update(duration_ms=True),
        lambda known: known["goes"][0].__setitem__(1, -1),
        lambda known: known["goes"][0].__setitem__(0, "b.mp3"),
        lambda known: known.update(goes="b.mp3"),
    ],
)
def test_a_choice_that_makes_no_sense_is_refused(tmp_path: Path, change: Any) -> None:
    a, b = _copy(tmp_path, "a.mp3", 1), _copy(tmp_path, "b.mp3", 2)
    known = json.loads(json.dumps(chosen(_shown(a, b), frozenset({b.path})).document()))
    change(known)
    with pytest.raises(ValueError):
        ChosenGroup.from_document(known)


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ("nothing", None),
        ("kept file is gone", "keep_changed"),
        ("kept file was written", "keep_changed"),
        ("copy is gone", "copy_changed"),
        ("copy was scanned again", "copy_changed"),
        ("copy left the group", "copy_changed"),
        ("group is gone", "not_a_group"),
        ("one file with two names", "same_file"),
    ],
)
def test_what_changed_since_the_check_is_left_out_as_a_whole_group(
    tmp_path: Path, change: str, reason: str | None
) -> None:
    keep, first, second = (_copy(tmp_path, f"{name}.mp3", n) for n, name in enumerate("abc", 1))
    if change == "one file with two names":
        first.path.unlink()
        os.link(keep.path, first.path)
        found = first.path.stat()
        first = replace(first, size_bytes=found.st_size, modified_time_ns=found.st_mtime_ns)
    asked = chosen(_shown(keep, first, second), frozenset({first.path, second.path}))
    now: DuplicateCandidateGroup | None = _group(keep, first, second)
    match change:
        case "kept file is gone":
            keep.path.unlink()
        case "kept file was written":
            keep.path.write_bytes(b"something else")
        case "copy is gone":
            second.path.unlink()
        case "copy was scanned again":
            again = replace(first, modified_time_ns=first.modified_time_ns + 1)
            now = _group(keep, again, second)
        case "copy left the group":
            now = _group(keep, second)
        case "group is gone":
            now = None
    problem = chosen_problem(asked, now)
    assert (None if problem is None else problem.reason) == reason
    assert problem is None or problem.key == asked.key


def test_one_question_never_asks_for_more_than_its_limit(tmp_path: Path) -> None:
    marks = []
    for n in range(1, 5):
        copies = [
            _copy(tmp_path / str(n), f"{name}.mp3", 10 * n + place)
            for place, name in enumerate("abc", 1)
        ]
        shown = _shown(*copies, digest=f"{n:064x}")
        marks.append((shown, shown.others(copies[0].path)))
    assert for_one_question(marks, limit=5) == tuple(marks[:2])
    # A group is never split: one that is larger than the limit is asked for alone.
    assert for_one_question(marks, limit=1) == tuple(marks[:1])
    assert for_one_question(marks) == tuple(marks)


def test_a_paused_check_goes_on_where_it_stopped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("beatneat.application.look_alikes._CHUNK", 2)
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with factory.begin() as session:
        inventory, work = InventoryRepository(session), IdentificationWorkRepository(session)
        for number in range(10):
            record = inventory.upsert_discovered_file(
                path=tmp_path / f"{number}.mp3", size_bytes=1, modified_time_ns=1, status="ok"
            )
            work.attach_fingerprint(
                inventory_record_id=record.id,
                fingerprint_payload=f"song {number // 2}",
                duration_seconds=180.0,
                generated_at=datetime(2026, 7, 26, tzinfo=UTC),
                algorithm_version="2",
            )
    service = DuplicateAnalysisService(factory)
    check = LookAlikeCheck(service, UserSettings())
    seen: list[tuple[int, int]] = []
    check.read(lambda *done: seen.append(done), lambda: len(seen) == 1)
    assert (seen, check.finished, len(check.found)) == ([(2, 5)], False, 2)
    covered = check.covered(datetime.now(UTC))
    assert covered.part == (2, 5) and not covered.complete
    check.read(lambda *done: seen.append(done), lambda: False)
    assert seen == [(2, 5), (4, 5), (5, 5)]
    assert check.finished and check.coverage == LookAlikeCoverage(10, {})
    assert check.covered(datetime.now(UTC)).complete
    assert {shown.key for shown in check.found} == {group.key for group in service.list_groups()}


@pytest.mark.parametrize("problem", [None, "gone", "written", "another group"])
def test_nothing_moves_when_the_copy_that_stays_is_not_there(
    tmp_path: Path, problem: str | None
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    paths = [tmp_path / "Music" / name for name in ("a.flac", "b.mp3", "c.mp3")]
    paths[0].parent.mkdir()
    with factory.begin() as session:
        inventory, work = InventoryRepository(session), IdentificationWorkRepository(session)
        for number, path in enumerate(paths):
            path.write_bytes(b"x" * (100 + number))
            found = path.stat()
            record = inventory.upsert_discovered_file(
                path=path,
                size_bytes=found.st_size,
                modified_time_ns=found.st_mtime_ns,
                status="ok",
            )
            work.attach_fingerprint(
                inventory_record_id=record.id,
                fingerprint_payload="song",
                duration_seconds=180.0,
                generated_at=datetime(2026, 7, 26, tzinfo=UTC),
                algorithm_version="2",
            )
    digest = DuplicateAnalysisService(factory).list_groups()[0].fingerprint_digest
    keep = paths[0]
    if problem == "gone":
        keep.unlink()
    elif problem == "written":
        keep.write_bytes(b"other")
    elif problem == "another group":
        keep = tmp_path / "Music" / "elsewhere.flac"
        keep.write_bytes(b"x")
    recycle = DuplicateRecycleService(factory)

    def remove() -> None:
        recycle.recycle(
            fingerprint_digest=digest,
            path=paths[1],
            recovery_directory=tmp_path / "Recovery",
            kept_path=keep,
        )

    if problem is None:
        remove()
        assert not paths[1].exists() and keep.exists()
        return
    with pytest.raises(DuplicateRecycleError, match="copy to keep"):
        remove()
    assert paths[1].exists()
    assert not (tmp_path / "Recovery").exists()
