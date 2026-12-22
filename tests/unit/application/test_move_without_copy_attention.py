"""Albums for a person: where their files are (locate), leaving them as they are (keep), and the
one check of names that every route uses (target_name_problems). Synthetic files only."""

from __future__ import annotations

import os
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text
from tests.unit.application.test_move_without_copy import (
    ROOT,
    _album,
    _interrupted,
    _partial,
    _phases,
    _plan,
    _require_eligible,
    _song,
    _tree,
)

from beatneat.application import move_without_copy as moves
from beatneat.application.move_without_copy import (
    KEEP_NOTE_LIMIT,
    AlbumMovePlan,
    MemberLocation,
    MoveMember,
    MoveWithoutCopy,
    album_plan,
    capture_member_quick,
    target_name_problems,
)
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.move_journal import in_flight_paths
from beatneat.filesystem import file_identity as files

WINDOWS = pytest.mark.skipif(os.name != "nt", reason="Windows naming rules")


@pytest.fixture
def library(tmp_path: Path) -> Iterator[SessionFactory]:
    engine = create_database(tmp_path / "library.sqlite3")
    try:
        yield create_session_factory(engine)
    finally:
        engine.dispose()


def _attention(
    tmp_path: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, list[tuple[str, Path, Path]], str]:
    """Members 0 and 1 moved, 2 and 3 did not; another file with member 0's bytes sits at its
    old name, so recovery leaves the album for a person."""
    root, pairs, operation_id = _partial(tmp_path, library, monkeypatch)
    shutil.copyfile(pairs[0][2], pairs[0][1])
    summary = MoveWithoutCopy(library, projection=None).recover_pending()
    assert summary.attention == (operation_id,)
    return root, pairs, operation_id


def _no_reads(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    reads: list[str] = []

    def reading(*args: Any, **kwargs: Any) -> Any:
        reads.append(str(args[:2]))
        raise AssertionError("locate and keep never read a file's bytes")

    monkeypatch.setattr(files, "descriptor_digest", reading)
    monkeypatch.setattr(files, "fresh_content", reading)
    return reads


# -- keep ------------------------------------------------------------------------------------------


def test_keep_leaves_an_album_that_needed_attention_and_frees_scans_and_continue(
    tmp_path: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, _pairs, operation_id = _attention(tmp_path, library, monkeypatch)
    before = _tree(root)
    mover = MoveWithoutCopy(library, projection=None)
    with library() as session:
        assert in_flight_paths(session)  # A Navidrome scan of these folders waits.
    _no_reads(monkeypatch)
    seen: list[object] = []

    def guard(session: Any) -> None:
        seen.append(session.execute(text("SELECT count(*) FROM album_move_events")).scalar())

    note = "Checked in Recovery: the copy at the old name is mine. ✓ " * 10
    result = mover.keep(operation_id, note=note, guard=guard)
    assert (result.outcome, result.problems) == ("kept", ())
    assert len(seen) == 1
    assert _phases(library, operation_id)[-2:] == ["RECOVERY_REQUIRED", "KEPT"]
    stored = moves.MoveJournal(library).load(operation_id)
    assert stored is not None and stored.last.details == {"note": note}
    assert _tree(root) == before  # Nothing moved.
    assert mover.needing_attention() == () and mover.pending() == ()
    assert mover.recover_pending().examined == 0
    with library() as session:
        assert in_flight_paths(session) == ()
    again = mover.keep(operation_id, note="")
    assert again.outcome == "refused" and [p.code for p in again.problems] == ["already_kept"]


def test_keep_refuses_what_is_not_waiting_for_a_person(
    tmp_path: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, pairs = _album(tmp_path)
    mover = MoveWithoutCopy(library, projection=None)
    committed = mover.execute(_plan(root, pairs), operation_id=uuid4().hex)
    assert committed.outcome == "committed"
    refused = mover.keep(committed.operation_id, note="no")
    assert refused.outcome == "refused"
    assert [p.code for p in refused.problems] == ["not_attention"]
    unknown = mover.keep(uuid4().hex, note="no")
    assert [p.code for p in unknown.problems] == ["unknown"]
    open_op = _interrupted(
        library, _plan(*_album(tmp_path / "second")), monkeypatch, "journal", count=1
    )
    assert [p.code for p in mover.keep(open_op, note="").problems] == ["not_attention"]
    assert _phases(library, committed.operation_id)[-1] == "COMMITTED"
    with pytest.raises(ValueError):
        mover.keep("not an operation", note="")


def test_keep_takes_a_long_note_and_refuses_a_longer_one(
    tmp_path: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    _root, _pairs, operation_id = _attention(tmp_path, library, monkeypatch)
    mover = MoveWithoutCopy(library, projection=None)
    assert KEEP_NOTE_LIMIT >= 1000
    too_long = mover.keep(operation_id, note="n" * (KEEP_NOTE_LIMIT + 1))
    assert [p.code for p in too_long.problems] == ["note_too_long"]
    assert _phases(library, operation_id)[-1] == "RECOVERY_REQUIRED"
    longest = "é" * KEEP_NOTE_LIMIT
    assert mover.keep(operation_id, note=longest).outcome == "kept"
    stored = moves.MoveJournal(library).load(operation_id)
    assert stored is not None and stored.last.details["note"] == longest


def test_a_guard_that_refuses_writes_nothing(
    tmp_path: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    _root, _pairs, operation_id = _attention(tmp_path, library, monkeypatch)

    class LeaseTaken(Exception):
        pass

    def guard(_session: Any) -> None:
        raise LeaseTaken

    with pytest.raises(LeaseTaken):
        MoveWithoutCopy(library, projection=None).keep(operation_id, note="x", guard=guard)
    assert _phases(library, operation_id)[-1] == "RECOVERY_REQUIRED"


# -- locate ----------------------------------------------------------------------------------------


def test_locate_names_each_member_without_reading_it(
    tmp_path: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    _root, pairs, operation_id = _attention(tmp_path, library, monkeypatch)
    _no_reads(monkeypatch)
    found = MoveWithoutCopy(library, projection=None).locate(operation_id)
    assert [type(item) for item in found] == [MemberLocation] * 4
    assert [(item.ordinal, item.kind, item.where) for item in found] == [
        (0, "song", "destination"),
        (1, "companion", "destination"),
        (2, "song", "original"),
        (3, "folder_file", "original"),
    ]
    assert [(item.source, item.target) for item in found] == [(s, t) for _k, s, t in pairs]
    assert all(item.message for item in found)


def test_locate_reports_neither_mismatch_and_unreachable(
    tmp_path: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    _root, pairs, operation_id = _partial(tmp_path, library, monkeypatch)
    pairs[1][2].rename(tmp_path / "aside.lrc")  # Member 1 is at none of its names.
    with pairs[0][2].open("ab") as stream:  # Member 0's file grew at its new name.
        stream.write(b"more")
    mover = MoveWithoutCopy(library, projection=None)
    where = [item.where for item in mover.locate(operation_id)]
    assert where == ["mismatch", "neither", "original", "original"]
    real = files.path_facts

    def away(path: Path, **kwargs: Any) -> Any:
        if path == pairs[2][1]:
            raise files.IdentityUnavailable(64, "The network name is no longer available")
        return real(path, **kwargs)

    monkeypatch.setattr(files, "path_facts", away)
    assert [item.where for item in mover.locate(operation_id)][2] == "unreachable"
    with pytest.raises(ValueError):
        mover.locate(uuid4().hex)


def test_locate_finds_a_member_at_its_temporary_name(
    tmp_path: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / ROOT
    song = _song(root / "Album" / "coast.mp3", "c")
    _require_eligible(song)
    if files.entry_spelling(song.with_name("COAST.MP3")) is None:
        pytest.skip("Only a case-insensitive folder needs a temporary name")
    plan = _plan(root, [("song", song, song.with_name("Coast.mp3"))])
    operation_id = _interrupted(library, plan, monkeypatch, "rename", count=1)
    (found,) = MoveWithoutCopy(library, projection=None).locate(operation_id)
    assert found.where == "intermediate", found
    assert "temporary" in found.message


# -- the one check of names ------------------------------------------------------------------------


@WINDOWS
@pytest.mark.parametrize(
    "name",
    [
        "Dotted./01 - A.mp3",
        "Spaced /01 - A.mp3",
        "Album/01 - A.mp3.",
        "Album/01 - A.mp3 ",
        "Album/NUL",
        "Album/con.mp3",
        "Album/Com1",
        "Album/LPT\u00b9.txt",
        "Album/CONOUT$",
        "Album/a:stream.mp3",
        "Album/tab\t.mp3",
        "Album/odd\ud800.mp3",
        "Album/what?.mp3",
        "Album/../01.mp3",
    ],
)
def test_a_name_windows_would_not_keep_is_refused_without_opening_anything(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    root = tmp_path / ROOT
    target = root.joinpath(*name.split("/"))

    def never(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("the check of names opens nothing")

    monkeypatch.setattr(files, "_windows_open", never)
    monkeypatch.setattr(files, "path_facts", never)
    (problem,) = target_name_problems([target, root / "Album" / "01 - B.mp3"], library_root=root)
    assert (problem.reason, problem.target, problem.source, problem.ordinal) == (
        "unsafe_name",
        target,
        target,
        None,
    )
    assert problem.message


@WINDOWS
def test_a_device_path_and_a_path_windows_rewrites_are_refused(tmp_path: Path) -> None:
    root = tmp_path / ROOT
    found = target_name_problems(
        [Path("\\\\?\\" + str(root / "Album" / "01.mp3")), root / "Album" / "02.mp3"],
        library_root=root,
    )
    assert [problem.reason for problem in found] == ["unsafe_name"]


def test_targets_outside_the_root_compare_whole_parts(tmp_path: Path) -> None:
    root = tmp_path / "Lib"
    targets = [
        tmp_path / "Library2" / "a.mp3",  # Shares the text "Lib", not the folder.
        tmp_path / "a.mp3",
        root,
        root / "Album" / "a.mp3",
    ]
    found = target_name_problems(targets, library_root=root)
    assert [(problem.target, problem.reason) for problem in found] == [
        (targets[0], "outside_library"),
        (targets[1], "outside_library"),
        (targets[2], "outside_library"),
    ]


@WINDOWS
def test_two_spellings_of_one_folder_across_albums(tmp_path: Path) -> None:
    root = tmp_path / ROOT
    targets = [
        root / "New" / "Album" / "a.mp3",
        root / "Other" / "b.mp3",
        root / "NEW" / "Album" / "c.mp3",
        root / "New" / "Album" / "d.mp3",
    ]
    found = target_name_problems(targets, library_root=root)
    assert [(problem.target, problem.ordinal) for problem in found] == [
        (targets[0], None),
        (targets[2], None),
        (targets[3], None),
    ]
    assert {problem.reason for problem in found} == {"two_folder_spellings"}
    assert all('"' in problem.message and "NEW" in problem.message for problem in found)
    assert all(str(root / "New") in problem.message for problem in found)


@WINDOWS
def test_capture_and_album_plan_use_the_same_check(tmp_path: Path) -> None:
    root = tmp_path / ROOT
    a = _song(root / "Incoming" / "a.mp3", "a")
    b = _song(root / "Incoming" / "b.mp3", "b")
    _require_eligible(a)
    refused = capture_member_quick("song", a, root / "Album" / "NUL.mp3", ordinal=0)
    assert not isinstance(refused, MoveMember) and refused.reason == "unsafe_name"
    one = capture_member_quick("song", a, root / "New" / "a.mp3", ordinal=0)
    two = capture_member_quick("song", b, root / "NEW" / "b.mp3", ordinal=1)
    assert isinstance(one, MoveMember) and isinstance(two, MoveMember)
    found = album_plan("k", root, [one, two])
    assert not isinstance(found, AlbumMovePlan)
    assert {problem.reason for problem in found} == {"two_folder_spellings"}
    outside = album_plan("k", root / "Incoming" / "Elsewhere", [one])
    assert not isinstance(outside, AlbumMovePlan)
    assert {problem.reason for problem in outside} == {"outside_library"}
