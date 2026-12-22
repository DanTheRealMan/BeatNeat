"""An independent review's adversarial tests of the move without a copy, kept as regressions.

Kills the other tests do not reach, other programs during the move, plans with two spellings of
one name, names Windows rewrites, recovery around held files and flaky answers, Undo after later
albums, and forged journal rows. Synthetic files on the test's own folder or, with
``BEATNEAT_TEST_SMB_FOLDER``, in a new subfolder of that share, removed afterwards.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from tests.unit.application.test_move_without_copy import (
    ROOT,
    PowerLoss,
    _at,
    _ids,
    _phases,
    _plan,
    _require_eligible,
    _song,
    _stop_after,
    _tree,
    _write,
)
from tests.unit.application.test_move_without_copy_kills import _killed

from beatneat.application import exact_files
from beatneat.application import move_without_copy as moves
from beatneat.application.move_without_copy import (
    AlbumMovePlan,
    MoveMember,
    MoveWithoutCopy,
    album_plan,
    capture_member_quick,
    check_eligibility,
)
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.filesystem import file_identity as files

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows sharing modes and names")

_SHARE = os.environ.get("BEATNEAT_TEST_SMB_FOLDER", "")


@pytest.fixture
def library(tmp_path: Path) -> Iterator[SessionFactory]:
    engine = create_database(tmp_path / "library.sqlite3")
    try:
        yield create_session_factory(engine)
    finally:
        engine.dispose()


@pytest.fixture(params=["local", "smb"])
def place(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Path]:
    """Where the synthetic album lives: the test's E: folder or a new folder on the share."""
    if request.param == "local":
        yield tmp_path / "local"
        return
    if not _SHARE.startswith("\\\\"):
        pytest.skip("no review share")
    folder = Path(_SHARE) / f"adv-{uuid4().hex[:10]}"
    folder.mkdir()
    try:
        yield folder
    finally:
        import shutil

        shutil.rmtree(folder)


# -- helpers ---------------------------------------------------------------------------------------

_TRY = r"""
import json, os, sys
out = []
for op, a, b in json.loads(sys.argv[1]):
    try:
        if op == "rename":
            os.rename(a, b)
        elif op == "replace":
            os.replace(a, b)
        elif op == "write":
            open(a, "r+b").close()
        elif op == "delete":
            os.remove(a)
        elif op == "create":
            with open(a, "xb") as f:
                f.write(b"intruder")
        out.append([op, a, "ok"])
    except OSError as e:
        out.append([op, a, type(e).__name__ + ":" + str(getattr(e, "winerror", None))])
print(json.dumps(out))
"""

_HOLD = r"""
import ctypes, sys
from ctypes import wintypes
k = ctypes.WinDLL("kernel32", use_last_error=True)
k.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                          wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
k.CreateFileW.restype = wintypes.HANDLE
h = k.CreateFileW(sys.argv[1], 0x80000000, int(sys.argv[2]), None, 3, 0, None)
if h == ctypes.c_void_p(-1).value:
    print("fail", ctypes.get_last_error(), flush=True)
    sys.exit(1)
print("ready", flush=True)
sys.stdin.readline()
"""

_RECOVER = r"""
import json, sys
from pathlib import Path
from beatneat.application.move_without_copy import MoveWithoutCopy
from beatneat.db.engine import create_database, create_session_factory

def main():
    engine = create_database(Path(sys.argv[1]))
    try:
        s = MoveWithoutCopy(create_session_factory(engine), projection=None).recover_pending()
        print(json.dumps({"examined": s.examined, "committed": s.committed,
                          "rolled_back": s.rolled_back, "waiting": s.waiting,
                          "attention": s.attention}))
    except BaseException as error:
        print(json.dumps({"error": f"{type(error).__name__}: {error}"}))
    finally:
        engine.dispose()

if __name__ == "__main__":
    main()
"""


def _other_process(ops: list[list[str]]) -> list[list[str]]:
    done = subprocess.run(
        [sys.executable, "-c", _TRY, json.dumps(ops)],
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )
    return json.loads(done.stdout)


@contextmanager
def _held_elsewhere(path: Path, share: int = 0) -> Iterator[None]:
    """Another program keeps the file open (share 0: nobody else; 1: readers only)."""
    process = subprocess.Popen(
        [sys.executable, "-c", _HOLD, str(path), str(share)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    assert process.stdout is not None and process.stdin is not None
    line = process.stdout.readline().strip()
    assert line == "ready", line
    try:
        yield
    finally:
        process.stdin.write("\n")
        process.stdin.flush()
        process.wait(60)


def _four(root: Path) -> list[tuple[str, Path, Path]]:
    incoming = root / "Incoming"
    album = root / "The Alders" / "Coastlines"
    _song(incoming / "coastlines.mp3", "c")
    _write(incoming / "coastlines.lrc", b"[00:01.00]Synthetic line\n")
    _song(incoming / "piers.mp3", "p")
    _write(incoming / "folder.jpg", b"\xff\xd8\xff" + b"j" * 512)
    return [
        ("song", incoming / "coastlines.mp3", album / "01 - Coastlines.mp3"),
        ("companion", incoming / "coastlines.lrc", album / "01 - Coastlines.lrc"),
        ("song", incoming / "piers.mp3", album / "02 - Piers.mp3"),
        ("folder_file", incoming / "folder.jpg", album / "folder.jpg"),
    ]


def _with_case_only(root: Path) -> list[tuple[str, Path, Path]]:
    """Member 1 changes only the case of its name, in the album's own folder."""
    album = root / "Album"
    _song(root / "Incoming" / "x.mp3", "x")
    _song(album / "coast.mp3", "c")
    _write(root / "Incoming" / "y.jpg", b"\xff\xd8\xff" + b"y" * 300)
    return [
        ("song", root / "Incoming" / "x.mp3", album / "01 - X.mp3"),
        ("song", album / "coast.mp3", album / "Coast.mp3"),
        ("folder_file", root / "Incoming" / "y.jpg", album / "folder.jpg"),
    ]


def _wrap_rename(monkeypatch: pytest.MonkeyPatch, before: Any) -> None:
    """Run ``before(call, target)`` inside the rename by handle, after the module's own checks."""
    real = exact_files._rename_handle
    seen = {"n": 0}

    def renaming(fd: int, target: Path) -> None:
        seen["n"] += 1
        before(seen["n"], target)
        real(fd, target)

    monkeypatch.setattr(exact_files, "_rename_handle", renaming)


# -- 1. kills the existing tests do not reach ------------------------------------------------------


@pytest.mark.parametrize(
    "where",
    ["rename:2", "rename:3", "journal:MEMBER_MOVED:2", "rename:4"],
)
def test_a_kill_around_a_case_only_member_in_the_middle_of_an_album(
    tmp_path: Path, where: str
) -> None:
    """rename:2: the case-only member sits at its intermediate name. rename:3: it reached its new
    name, unproved and unjournaled. rename:4: the last member moved, unjournaled."""
    database = tmp_path / "library.sqlite3"
    create_database(database).dispose()
    root = tmp_path / ROOT
    pairs = _with_case_only(root)
    _require_eligible(pairs[0][1])
    if files.entry_spelling(root / "Album" / "COAST.MP3") is None:
        pytest.skip("case-sensitive folder")
    before, numbers = _tree(root), _ids(pairs)
    operation_id = uuid4().hex
    _killed(database, where, json.dumps(_plan(root, pairs).document()), operation_id)
    engine = create_database(database)
    try:
        factory = create_session_factory(engine)
        summary = MoveWithoutCopy(factory, projection=None).recover_pending()
        phases = _phases(factory, operation_id)
        if where == "rename:4":
            assert summary.committed == (operation_id,), (summary, phases)
            assert sorted(os.listdir(root / "Album")) == ["01 - X.mp3", "Coast.mp3", "folder.jpg"]
            assert _at([t for _k, _s, t in pairs]) == numbers
        else:
            assert summary.rolled_back == (operation_id,), (summary, phases)
            assert _tree(root) == before and _ids(pairs) == numbers
            assert sorted(os.listdir(root / "Album")) == ["coast.mp3"], os.listdir(root / "Album")
        assert MoveWithoutCopy(factory, projection=None).recover_pending().examined == 0
    finally:
        engine.dispose()


def test_a_recovery_killed_inside_the_reversal_of_a_case_only_member(tmp_path: Path) -> None:
    """The move ends with the case-only member at its new name; the recovery starts putting it back
    through the intermediate name and ends right after that first step."""
    database = tmp_path / "library.sqlite3"
    create_database(database).dispose()
    root = tmp_path / ROOT
    pairs = _with_case_only(root)
    _require_eligible(pairs[0][1])
    before, numbers = _tree(root), _ids(pairs)
    operation_id = uuid4().hex
    _killed(database, "rename:3", json.dumps(_plan(root, pairs).document()), operation_id)
    _killed(database, "rename:1", "recover")  # first reversal step: new name -> intermediate
    leftovers = sorted(os.listdir(root / "Album"))
    engine = create_database(database)
    try:
        factory = create_session_factory(engine)
        summary = MoveWithoutCopy(factory, projection=None).recover_pending()
        assert summary.rolled_back == (operation_id,), (summary, _phases(factory, operation_id))
        assert _tree(root) == before and _ids(pairs) == numbers, leftovers
        assert sorted(os.listdir(root / "Album")) == ["coast.mp3"]
    finally:
        engine.dispose()


def test_a_recovery_killed_while_it_finishes_an_intermediate_step(tmp_path: Path) -> None:
    """Every member moved except the case-only one, which waits at its intermediate name (the album
    is a single case-only member). The recovery finishes it and is killed between that rename and
    its proof; the next recovery commits."""
    database = tmp_path / "library.sqlite3"
    create_database(database).dispose()
    root = tmp_path / ROOT
    song = _song(root / "Album" / "coast.mp3", "c")
    _require_eligible(song)
    pairs = [("song", song, song.with_name("Coast.mp3"))]
    numbers = _ids(pairs)
    operation_id = uuid4().hex
    _killed(database, "rename:1", json.dumps(_plan(root, pairs).document()), operation_id)
    _killed(database, "rename:1", "recover")
    engine = create_database(database)
    try:
        factory = create_session_factory(engine)
        summary = MoveWithoutCopy(factory, projection=None).recover_pending()
        assert summary.committed == (operation_id,), (summary, _phases(factory, operation_id))
        assert os.listdir(root / "Album") == ["Coast.mp3"]
        assert _at([song.with_name("Coast.mp3")]) == numbers
    finally:
        engine.dispose()


def test_an_undo_of_a_case_only_member_killed_at_each_step(tmp_path: Path) -> None:
    database = tmp_path / "library.sqlite3"
    create_database(database).dispose()
    root = tmp_path / ROOT
    pairs = _with_case_only(root)
    _require_eligible(pairs[0][1])
    before = _tree(root)
    for step in ("rename:1", "rename:2", "rename:3", "journal:MEMBER_MOVED:2"):
        engine = create_database(database)
        try:
            factory = create_session_factory(engine)
            plan = _plan(root, [(k, s, t) for k, s, t in pairs])
            moved = MoveWithoutCopy(factory, projection=None).execute(
                plan, operation_id=uuid4().hex
            )
            assert moved.outcome == "committed", moved
        finally:
            engine.dispose()
        after_move = _tree(root)
        _killed(database, step, f"undo:{moved.operation_id}", uuid4().hex)
        engine = create_database(database)
        try:
            factory = create_session_factory(engine)
            mover = MoveWithoutCopy(factory, projection=None)
            summary = mover.recover_pending()
            assert summary.attention == () and summary.waiting == (), (step, summary)
            if mover.is_undone(moved.operation_id):
                assert _tree(root) == before, step
            else:
                assert _tree(root) == after_move, step
                assert mover.undo(moved.operation_id, undo_id=uuid4().hex).outcome == "committed"
            assert _tree(root) == before, step
            assert sorted(os.listdir(root / "Album")) == ["coast.mp3"], (
                step,
                os.listdir(root / "Album"),
            )
        finally:
            engine.dispose()


# -- 2. another process during the move ------------------------------------------------------------


def test_another_process_cannot_rename_replace_write_or_delete_held_songs(
    place: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = place / ROOT
    pairs = _four(root)
    _require_eligible(pairs[0][1])
    decoy = _song(place / "decoy.mp3", "d")
    plan = _plan(root, pairs)
    numbers = _ids(pairs)
    attempts: dict[str, list[list[str]]] = {}

    def meddle(call: int, _target: Path) -> None:
        if call == 2:  # member 0 sits at its new name, member 1 is still at its old name
            source, moved = pairs[1][1], pairs[0][2]
            attempts["during"] = _other_process(
                [
                    ["rename", str(source), str(source.with_name("stolen.lrc"))],
                    ["replace", str(decoy), str(source)],
                    ["write", str(source), ""],
                    ["delete", str(source), ""],
                    ["rename", str(source.parent), str(source.parent.with_name("Elsewhere"))],
                    ["replace", str(decoy), str(moved)],
                    ["rename", str(moved), str(moved.with_name("stolen.mp3"))],
                    ["write", str(moved), ""],
                    ["rename", str(moved.parent), str(moved.parent.with_name("Elsewhere2"))],
                ]
            )

    _wrap_rename(monkeypatch, meddle)
    result = MoveWithoutCopy(library, projection=None).execute(plan, operation_id=uuid4().hex)
    assert [entry for entry in attempts["during"] if entry[2] == "ok"] == [], attempts
    assert result.outcome == "committed", result
    assert _at([t for _k, _s, t in pairs]) == numbers
    assert decoy.read_bytes().startswith(b"ID3")


def test_a_destination_created_by_another_process_after_the_check(
    place: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = place / ROOT
    pairs = _four(root)
    _require_eligible(pairs[0][1])
    plan = _plan(root, pairs)
    before, numbers = _tree(root), _ids(pairs)
    intruder = pairs[2][2]

    def race(call: int, target: Path) -> None:
        if call == 3:
            assert str(target) == str(intruder)
            assert _other_process([["create", str(target), ""]])[0][2] == "ok"

    _wrap_rename(monkeypatch, race)
    result = MoveWithoutCopy(library, projection=None).execute(plan, operation_id=uuid4().hex)
    assert result.outcome == "rolled_back", result
    assert intruder.read_bytes() == b"intruder"
    intruder.unlink()
    assert _tree(root) == before and _ids(pairs) == numbers


def test_a_return_path_taken_by_another_process_during_the_reversal(
    place: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Member 2's new name is taken (call 3), so the album goes back; while member 1 goes back
    (call 4), another program creates a file at its old name after the module's check."""
    root = place / ROOT
    pairs = _four(root)
    _require_eligible(pairs[0][1])
    plan = _plan(root, pairs)
    numbers = _ids(pairs)

    def race(call: int, target: Path) -> None:
        if call in (3, 4):
            assert _other_process([["create", str(target), ""]])[0][2] == "ok"

    _wrap_rename(monkeypatch, race)
    mover = MoveWithoutCopy(library, projection=None)
    operation_id = uuid4().hex
    try:
        result: Any = mover.execute(plan, operation_id=operation_id)
    except Exception as error:
        result = error
    occupant = pairs[1][1]
    assert occupant.read_bytes() == b"intruder"
    # Nothing was overwritten: member 1 is still at its new name, member 0 too.
    assert _at([pairs[0][2], pairs[1][2]]) == numbers[:2]
    phases = _phases(library, operation_id)
    assert isinstance(result, moves.AlbumMoveResult), (
        f"execute() raised {type(result).__name__}: {result}; journal {phases}"
    )
    assert result.outcome == "recovery_required", (result, phases)


def test_a_file_held_by_another_program_when_execute_must_settle(
    place: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Member 2's new name is taken; when the move closes its handles to settle the album, another
    program (an indexer, a player) has member 0 open. The album should wait, not raise."""
    root = place / ROOT
    pairs = _four(root)
    _require_eligible(pairs[0][1])
    plan = _plan(root, pairs)
    holder: dict[str, Any] = {}

    def race(call: int, target: Path) -> None:
        if call == 3:
            assert _other_process([["create", str(target), ""]])[0][2] == "ok"

    _wrap_rename(monkeypatch, race)
    real_settle = MoveWithoutCopy._settle

    def settle(self: Any, operation_id: str, **kwargs: Any) -> Any:
        context = _held_elsewhere(pairs[0][2], share=1)
        context.__enter__()
        holder["context"] = context
        return real_settle(self, operation_id, **kwargs)

    monkeypatch.setattr(MoveWithoutCopy, "_settle", settle)
    operation_id = uuid4().hex
    try:
        try:
            result: Any = MoveWithoutCopy(library, projection=None).execute(
                plan, operation_id=operation_id
            )
        except Exception as error:
            result = error
    finally:
        if "context" in holder:
            holder["context"].__exit__(None, None, None)
    phases = _phases(library, operation_id)
    assert isinstance(result, moves.AlbumMoveResult), (
        f"execute() raised {type(result).__name__}: {result}; journal {phases}"
    )
    assert result.outcome == "waiting", result


# -- 3. plans with two spellings of one name -------------------------------------------------------


def test_two_targets_that_differ_only_in_case_or_prefix(
    tmp_path: Path, library: SessionFactory
) -> None:
    root = tmp_path / ROOT
    a = _song(root / "Incoming" / "a.mp3", "a")
    b = _song(root / "Incoming" / "b.mp3", "b")
    _require_eligible(a)
    album = root / "Album"
    album.mkdir(parents=True)
    by_case = album_plan(
        "k",
        root,
        [
            capture_member_quick("song", a, album / "Song.mp3", ordinal=0),  # type: ignore[list-item]
            capture_member_quick("song", b, album / "SONG.mp3", ordinal=1),  # type: ignore[list-item]
        ],
    )
    assert not isinstance(by_case, AlbumMovePlan)
    assert {problem.reason for problem in by_case} == {"duplicate_target"}
    # The same name through the \\?\ prefix escapes the plan's own check; the rename must refuse.
    before, numbers = _tree(root), _ids([("song", a, a), ("song", b, b)])
    prefixed = Path("\\\\?\\" + str(album / "song.mp3"))
    refused = capture_member_quick("song", b, prefixed, ordinal=1)
    assert not isinstance(refused, MoveMember) and refused.reason == "unsafe_name"
    member = capture_member_quick("song", b, album / "other.mp3", ordinal=1)
    assert isinstance(member, MoveMember)
    by_prefix = album_plan(
        "k",
        root,
        [
            capture_member_quick("song", a, album / "song.mp3", ordinal=0),  # type: ignore[list-item]
            replace(member, target=prefixed),
        ],
    )
    assert not isinstance(by_prefix, AlbumMovePlan)
    if isinstance(by_prefix, AlbumMovePlan):
        result = MoveWithoutCopy(library, projection=None).execute(
            by_prefix, operation_id=uuid4().hex
        )
        assert result.outcome in {"refused", "rolled_back"}, result
    assert _tree(root) == before and _ids([("song", a, a), ("song", b, b)]) == numbers


def test_two_spellings_of_one_source_in_one_album(tmp_path: Path, library: SessionFactory) -> None:
    root = tmp_path / ROOT
    a = _song(root / "Incoming" / "a.mp3", "a")
    _require_eligible(a)
    album = root / "Album"
    album.mkdir(parents=True)
    before = _tree(root)
    for other in (a.with_name("A.MP3"), Path("\\\\?\\" + str(a))):
        members = [
            capture_member_quick("song", a, album / "01.mp3", ordinal=0),
            capture_member_quick("song", other, album / "02.mp3", ordinal=1),
        ]
        if not all(isinstance(member, MoveMember) for member in members):
            continue
        plan = album_plan("k", root, members)  # type: ignore[arg-type]
        if isinstance(plan, AlbumMovePlan):
            result = MoveWithoutCopy(library, projection=None).execute(
                plan, operation_id=uuid4().hex
            )
            assert result.outcome == "refused", (other, result)
        assert _tree(root) == before, other


def _spellings_of(song: Path) -> dict[str, Path]:
    import ctypes

    buffer = ctypes.create_unicode_buffer(1024)
    ctypes.windll.kernel32.GetShortPathNameW(str(song), buffer, 1024)  # type: ignore[attr-defined]
    short = Path(buffer.value)
    return {
        "8.3 short name": song.parent / short.name,
        "\\\\?\\ prefix": Path("\\\\?\\" + str(song)),
        "dot-dot": song.parent / "sub" / ".." / song.name,
        "trailing dot": song.with_name(song.name + "."),
        "trailing space": song.with_name(song.name + " "),
        "folder case": song.parent.parent / song.parent.name.upper() / song.name,
        "8.3 folder": short.parent / song.name,
    }


def test_a_member_whose_target_is_its_own_source_spelled_otherwise(
    tmp_path: Path, library: SessionFactory
) -> None:
    root = tmp_path / ROOT
    song = _song(root / "A Long Folder Name" / "a long song name.mp3", "a")
    (song.parent / "sub").mkdir()
    _require_eligible(song)
    eligible: dict[str, object] = {}
    for label, target in _spellings_of(song).items():
        if str(target) == str(song):
            continue
        refused = check_eligibility(song, target)
        if refused is None:
            eligible[label] = target
    # Whatever eligibility lets through must never leave the song anywhere but one place.
    outcomes: dict[str, str] = {}
    for label, target in eligible.items():
        member = capture_member_quick("song", song, target, ordinal=0)  # type: ignore[arg-type]
        if not isinstance(member, MoveMember):
            outcomes[label] = f"capture: {member.reason}"
            continue
        plan = album_plan("k", root, [member])
        if not isinstance(plan, AlbumMovePlan):
            outcomes[label] = f"plan: {[p.reason for p in plan]}"
            continue
        result = MoveWithoutCopy(library, projection=None).execute(plan, operation_id=uuid4().hex)
        outcomes[label] = result.outcome
    assert eligible == {}, (eligible, outcomes)


# -- 4. Windows names the file system rewrites -----------------------------------------------------


@pytest.mark.parametrize(
    "target",
    [
        "Dotted./01 - A.mp3",
        "Spaced /01 - A.mp3",
        "Album/01 - A.mp3.",
        "Album/01 - A.mp3 ",
        "Album/NUL",
        "Album/other.mp3:stream",
    ],
)
def test_a_name_windows_rewrites_is_refused_before_it_moves(
    place: Path, library: SessionFactory, target: str
) -> None:
    root = place / ROOT
    song = _song(root / "Incoming" / "a.mp3", "a")
    _song(root / "Album" / "other.mp3", "o")
    _require_eligible(song)
    destination = root.joinpath(*target.split("/"))
    number = _ids([("song", song, song)])
    member = capture_member_quick("song", song, destination, ordinal=0)
    detail: dict[str, object] = {"capture": getattr(member, "reason", "eligible")}
    if isinstance(member, MoveMember):
        plan = album_plan("k", root, [member])
        detail["plan"] = "ok" if isinstance(plan, AlbumMovePlan) else [p.reason for p in plan]
        if isinstance(plan, AlbumMovePlan):
            operation_id = uuid4().hex
            result = MoveWithoutCopy(library, projection=None).execute(
                plan, operation_id=operation_id
            )
            detail["outcome"] = result.outcome
            detail["phases"] = _phases(library, operation_id)
            detail["listing"] = {
                str(folder.relative_to(root)): sorted(os.listdir(folder))
                for folder in [root, *[p for p in root.rglob("*") if p.is_dir()]]
            }
            detail["inventory_would_say"] = str(destination)
    # Wherever it went, the song is in exactly one place and keeps its number.
    found = [
        path
        for path in root.rglob("*")
        if path.is_file() and (facts := files.path_facts(path)) and facts.file_id == number[0]
    ]
    assert len(found) == 1, (found, detail)
    assert detail.get("outcome") in (None, "refused"), detail


# -- 5. recovery: twice, concurrently, around a held file, flaky IDs -------------------------------


def test_two_recoveries_at_once_in_two_processes(tmp_path: Path) -> None:
    database = tmp_path / "library.sqlite3"
    create_database(database).dispose()
    root = tmp_path / ROOT
    pairs = _four(root)
    _require_eligible(pairs[0][1])
    before, numbers = _tree(root), _ids(pairs)
    operation_id = uuid4().hex
    _killed(database, "rename:3", json.dumps(_plan(root, pairs).document()), operation_id)
    runs = [
        subprocess.Popen(
            [sys.executable, "-c", _RECOVER, str(database)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for _ in range(2)
    ]
    reports = [json.loads(run.communicate(timeout=300)[0].strip().splitlines()[-1]) for run in runs]
    engine = create_database(database)
    try:
        factory = create_session_factory(engine)
        final = MoveWithoutCopy(factory, projection=None).recover_pending()
        phases = _phases(factory, operation_id)
        assert phases[-1] == "ROLLED_BACK", (reports, final, phases)
        assert _tree(root) == before and _ids(pairs) == numbers, (reports, phases)
        assert MoveWithoutCopy(factory, projection=None).recover_pending().examined == 0
    finally:
        engine.dispose()


def test_recovery_waits_while_another_program_holds_a_moved_file(
    place: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = place / ROOT
    pairs = _four(root)
    _require_eligible(pairs[0][1])
    plan = _plan(root, pairs)
    before, numbers = _tree(root), _ids(pairs)
    with monkeypatch.context() as patch:
        _stop_after(patch, "rename", count=2)
        operation_id = uuid4().hex
        with pytest.raises(PowerLoss):
            MoveWithoutCopy(library, projection=None).execute(plan, operation_id=operation_id)
    phases = _phases(library, operation_id)
    for share in (0, 1):
        with _held_elsewhere(pairs[1][2], share=share):
            summary = MoveWithoutCopy(library, projection=None).recover_pending()
            assert summary.waiting == (operation_id,), (share, summary)
            assert _phases(library, operation_id) == phases
    summary = MoveWithoutCopy(library, projection=None).recover_pending()
    assert summary.rolled_back == (operation_id,), summary
    assert _tree(root) == before and _ids(pairs) == numbers


def test_a_transient_file_id_answer_never_decides_recovery(
    place: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FILE_ID_INFO fails once (a share that answered late) during the recovery. The recovery
    should wait or prove the file, never send the album to a person as 'both' or 'mismatch'."""
    root = place / ROOT
    pairs = _four(root)
    _require_eligible(pairs[0][1])
    if not files.path_facts(pairs[0][1]).file_id.startswith("id128:"):  # type: ignore[union-attr]
        pytest.skip("this drive gives no FILE_ID_INFO")
    plan = _plan(root, pairs)
    with monkeypatch.context() as patch:
        _stop_after(patch, "rename", count=2)
        operation_id = uuid4().hex
        with pytest.raises(PowerLoss):
            MoveWithoutCopy(library, projection=None).execute(plan, operation_id=operation_id)
    real = files._id128
    seen = {"n": 0}

    def flaky(handle: int) -> Any:
        seen["n"] += 1
        return None if seen["n"] == 1 else real(handle)

    monkeypatch.setattr(files, "_id128", flaky)
    summary = MoveWithoutCopy(library, projection=None).recover_pending()
    assert summary.attention == (), (summary, _phases(library, operation_id))


def test_a_transient_final_path_answer_never_decides_recovery(
    place: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = place / ROOT
    pairs = _four(root)
    _require_eligible(pairs[0][1])
    plan = _plan(root, pairs)
    with monkeypatch.context() as patch:
        _stop_after(patch, "rename", count=2)
        operation_id = uuid4().hex
        with pytest.raises(PowerLoss):
            MoveWithoutCopy(library, projection=None).execute(plan, operation_id=operation_id)
    real = files._final_path
    seen = {"n": 0}

    def flaky(handle: int, flags: int) -> Any:
        seen["n"] += 1
        return None if seen["n"] == 1 else real(handle, flags)

    monkeypatch.setattr(files, "_final_path", flaky)
    summary = MoveWithoutCopy(library, projection=None).recover_pending()
    assert summary.attention == (), (summary, _phases(library, operation_id))


def test_a_library_error_that_never_clears_is_not_waited_on_forever(
    tmp_path: Path, library: SessionFactory
) -> None:
    root = tmp_path / ROOT
    pairs = _four(root)
    _require_eligible(pairs[0][1])
    plan = _plan(root, pairs)

    def failing(_session: Any, _moves: Any) -> None:
        raise IntegrityError("UPDATE inventory", {}, Exception("UNIQUE constraint failed"))

    mover = MoveWithoutCopy(library, projection=failing)
    operation_id = uuid4().hex
    result = mover.execute(plan, operation_id=operation_id)
    outcomes = [result.outcome]
    for _ in range(3):
        outcomes.append(
            "waiting" if mover.recover_pending().waiting == (operation_id,) else "settled"
        )
    where = "new names" if all(t.exists() for _k, _s, t in pairs) else "old names"
    assert outcomes[-1] != "waiting", (
        f"outcomes {outcomes}; files at their {where}; journal {_phases(library, operation_id)}"
    )


# -- 6. Undo after a later album ------------------------------------------------------------------


def test_undo_after_a_later_album_moved_into_the_same_folders(
    tmp_path: Path, library: SessionFactory
) -> None:
    root = tmp_path / ROOT
    a1 = _song(root / "In-A" / "a1.mp3", "1")
    a2 = _song(root / "In-A" / "a2.mp3", "2")
    b1 = _song(root / "In-B" / "b1.mp3", "3")
    _require_eligible(a1)
    new = root / "Artist" / "Album"
    mover = MoveWithoutCopy(library, projection=None)
    first = mover.execute(
        _plan(root, [("song", a1, new / "01.mp3"), ("song", a2, new / "02.mp3")]),
        operation_id=uuid4().hex,
    )
    assert first.outcome == "committed"
    second = mover.execute(_plan(root, [("song", b1, new / "03.mp3")]), operation_id=uuid4().hex)
    assert second.outcome == "committed"
    assert mover.undo(first.operation_id, undo_id=uuid4().hex).outcome == "committed"
    assert a1.exists() and a2.exists() and (new / "03.mp3").exists()
    assert mover.undo(second.operation_id, undo_id=uuid4().hex).outcome == "committed"
    assert b1.exists()
    leftovers = [str(p.relative_to(root)) for p in root.rglob("*") if p.is_dir()]
    assert "Artist" not in leftovers, f"empty folders left after both Undos: {leftovers}"


def test_undo_when_a_later_album_took_the_old_name_or_moved_the_song_on(
    tmp_path: Path, library: SessionFactory
) -> None:
    root = tmp_path / ROOT
    a1 = _song(root / "In-A" / "a1.mp3", "1")
    b1 = _song(root / "In-B" / "b1.mp3", "3")
    _require_eligible(a1)
    new = root / "Album" / "01.mp3"
    mover = MoveWithoutCopy(library, projection=None)
    first = mover.execute(_plan(root, [("song", a1, new)]), operation_id=uuid4().hex)
    assert first.outcome == "committed"
    taker = mover.execute(_plan(root, [("song", b1, a1)]), operation_id=uuid4().hex)
    assert taker.outcome == "committed"
    snapshot = _tree(root)
    refused = mover.undo(first.operation_id, undo_id=uuid4().hex)
    assert refused.outcome == "refused" and [p.code for p in refused.problems] == ["occupied"]
    assert _tree(root) == snapshot
    assert mover.undo(taker.operation_id, undo_id=uuid4().hex).outcome == "committed"
    onward = mover.execute(
        _plan(root, [("song", new, new.with_name("01 - Later.mp3"))]), operation_id=uuid4().hex
    )
    assert onward.outcome == "committed"
    missing = mover.undo(first.operation_id, undo_id=uuid4().hex)
    assert missing.outcome == "refused" and [p.code for p in missing.problems] == ["missing"]
    assert mover.undo(onward.operation_id, undo_id=uuid4().hex).outcome == "committed"
    assert mover.undo(first.operation_id, undo_id=uuid4().hex).outcome == "committed"
    assert a1.exists() and b1.exists() and not new.exists()


# -- 7. forged or edited journal rows --------------------------------------------------------------


def test_forged_and_edited_journal_rows_are_refused(
    tmp_path: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / ROOT
    pairs = _four(root)
    _require_eligible(pairs[0][1])
    plan = _plan(root, pairs)
    with monkeypatch.context() as patch:
        _stop_after(patch, "journal", count=2)
        operation_id = uuid4().hex
        with pytest.raises(PowerLoss):
            MoveWithoutCopy(library, projection=None).execute(plan, operation_id=operation_id)
    committed = MoveWithoutCopy(library, projection=None).execute(
        _plan(
            root / "Other",
            [("song", _song(root / "Other" / "o.mp3", "o"), root / "Other" / "O2.mp3")],
        ),
        operation_id=uuid4().hex,
    )
    assert committed.outcome == "committed"
    op, done = operation_id, committed.operation_id
    now = 1_800_000_000_000_000_000

    def event(index: int, phase: str, ordinal: object = None, *, operation: str = op) -> str:
        ordinal_sql = "NULL" if ordinal is None else str(ordinal)
        return (
            "INSERT INTO album_move_events (operation_id, event_index, phase, member_ordinal,"
            f" details, occurred_at) VALUES ('{operation}', {index}, '{phase}', {ordinal_sql},"
            f" '{{}}', {now})"
        )

    forged = {
        "update plan": "UPDATE album_move_plans SET album_key='x'",
        "delete plan": f"DELETE FROM album_move_plans WHERE operation_id='{op}'",
        "update event": f"UPDATE album_move_events SET phase='COMMITTED' WHERE operation_id='{op}'",
        "delete event": f"DELETE FROM album_move_events WHERE operation_id='{op}'",
        "explicit sequence": (
            "INSERT INTO album_move_events (sequence, operation_id, event_index, phase,"
            f" member_ordinal, details, occurred_at) VALUES (999999, '{op}', 4, 'MEMBER_MOVED', 2,"
            f" '{{}}', {now})"
        ),
        "gap": event(5, "MEMBER_MOVED", 2),
        "replay": event(4, "MEMBER_MOVED", 0),
        "early commit": event(4, "COMMITTED"),
        "ordinal out of range": event(4, "MEMBER_MOVED", 4),
        "negative ordinal": event(4, "MEMBER_MOVED", -1),
        "rollback with moved": event(4, "ROLLED_BACK"),
        "returned before reversing": event(4, "MEMBER_RETURNED", 0),
        "kept while open": event(4, "KEPT"),
        "second intent": event(4, "INTENT"),
        "replace plan": (
            "INSERT OR REPLACE INTO album_move_plans SELECT * FROM album_move_plans"
            f" WHERE operation_id='{op}'"
        ),
        "replace event": (
            "INSERT OR REPLACE INTO album_move_events (operation_id, event_index, phase,"
            f" member_ordinal, details, occurred_at) VALUES ('{op}', 3, 'MEMBER_MOVED', 1, '{{}}',"
            f" {now})"
        ),
        "undo of an open move": (
            "INSERT INTO album_move_plans SELECT '" + "e" * 32 + "', 'undo', operation_id, NULL,"
            " album_key, plan_digest, json_set(plan_document, '$.kind', 'undo'), member_count,"
            f" created_at FROM album_move_plans WHERE operation_id='{op}'"
        ),
        "after a commit": event(4, "REVERSING", operation=done),
        "move with a parent": (
            "INSERT INTO album_move_plans SELECT '" + "f" * 32 + "', 'move', operation_id, run_id,"
            " album_key, plan_digest, plan_document, member_count, created_at"
            f" FROM album_move_plans WHERE operation_id='{done}'"
        ),
    }
    accepted = []
    for label, statement in forged.items():
        try:
            with library.begin() as session:
                session.execute(text(statement))
        except SQLAlchemyError:
            continue
        accepted.append(label)
    assert accepted == [], accepted
    assert _phases(library, op) == ["INTENT", "MEMBER_MOVED:0", "MEMBER_MOVED:1"]
    # After a person's attention only KEPT may follow, and nothing after that.
    with library.begin() as session:
        session.execute(text(event(4, "RECOVERY_REQUIRED")))
    for label, statement in {
        "moved after attention": event(5, "MEMBER_MOVED", 2),
        "commit after attention": event(5, "COMMITTED"),
        "returned after attention": event(5, "MEMBER_RETURNED", 0),
    }.items():
        with pytest.raises(SQLAlchemyError), library.begin() as session:
            session.execute(text(statement))
        del label
    with library.begin() as session:
        session.execute(text(event(5, "KEPT")))
    with pytest.raises(SQLAlchemyError), library.begin() as session:
        session.execute(text(event(6, "KEPT")))


# -- 8. names Python cannot store as UTF-8 ---------------------------------------------------------


def test_a_name_with_a_lone_surrogate_is_refused_not_raised(
    tmp_path: Path, library: SessionFactory
) -> None:
    root = tmp_path / ROOT
    song = root / "Incoming" / "odd\ud800.mp3"
    song.parent.mkdir(parents=True)
    with open(song, "wb") as stream:
        stream.write(b"ID3" + b"s" * 400)
    _require_eligible(song)
    member = capture_member_quick("song", song, root / "Album" / "01.mp3", ordinal=0)
    if not isinstance(member, MoveMember):
        return
    plan = album_plan("k", root, [member])
    assert isinstance(plan, AlbumMovePlan)
    try:
        result: Any = MoveWithoutCopy(library, projection=None).execute(
            plan, operation_id=uuid4().hex
        )
    except Exception as error:
        result = error
    assert song.exists()
    assert isinstance(result, moves.AlbumMoveResult), f"{type(result).__name__}: {result}"


# -- 9. a return path whose folder is gone ---------------------------------------------------------


def test_a_reversal_whose_old_folder_is_gone_stops_for_attention(
    tmp_path: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Member 0 comes from its own folder and moved; the process ended; someone removed that
    now-empty folder. Recovery must put the album back or stop for a person, not raise forever."""
    root = tmp_path / ROOT
    lone = _song(root / "Lone" / "a.mp3", "a")
    other = _song(root / "Incoming" / "b.mp3", "b")
    _require_eligible(lone)
    plan = _plan(
        root,
        [("song", lone, root / "Album" / "01.mp3"), ("song", other, root / "Album" / "02.mp3")],
    )
    with monkeypatch.context() as patch:
        _stop_after(patch, "rename", count=1)
        operation_id = uuid4().hex
        with pytest.raises(PowerLoss):
            MoveWithoutCopy(library, projection=None).execute(plan, operation_id=operation_id)
    (root / "Lone").rmdir()
    outcomes = []
    for _ in range(2):
        try:
            summary = MoveWithoutCopy(library, projection=None).recover_pending()
            outcomes.append(repr(summary.results))
        except Exception as error:
            outcomes.append(f"raised {type(error).__name__}: {error}")
    assert (root / "Album" / "01.mp3").exists() or lone.exists()
    assert not outcomes[-1].startswith("raised"), (outcomes, _phases(library, operation_id))


def test_two_members_that_spell_a_new_folder_differently(
    tmp_path: Path, library: SessionFactory
) -> None:
    root = tmp_path / ROOT
    a = _song(root / "Incoming" / "a.mp3", "a")
    b = _song(root / "Incoming" / "b.mp3", "b")
    _require_eligible(a)
    if files.entry_spelling(root / "INCOMING") is None:
        pytest.skip("case-sensitive folder")
    pairs = [("song", a, root / "New" / "a.mp3"), ("song", b, root / "NEW" / "b.mp3")]
    members = [capture_member_quick(k, s, t, ordinal=i) for i, (k, s, t) in enumerate(pairs)]  # type: ignore[arg-type]
    plan = album_plan("k", root, members)  # type: ignore[arg-type]
    if not isinstance(plan, AlbumMovePlan):
        return
    result = MoveWithoutCopy(library, projection=None).execute(plan, operation_id=uuid4().hex)
    on_disk = sorted(os.listdir(root))
    assert result.outcome == "refused", (result.outcome, on_disk, [str(t) for _k, _s, t in pairs])


def test_a_return_path_taken_during_the_reversal_waits_for_a_person(
    tmp_path: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / ROOT
    pairs = _four(root)
    _require_eligible(pairs[0][1])
    plan = _plan(root, pairs)
    numbers = _ids(pairs)

    def race(call: int, target: Path) -> None:
        if call in (3, 4):
            assert _other_process([["create", str(target), ""]])[0][2] == "ok"

    operation_id = uuid4().hex
    with monkeypatch.context() as patch:
        _wrap_rename(patch, race)
        result = MoveWithoutCopy(library, projection=None).execute(plan, operation_id=operation_id)
    assert result.outcome == "recovery_required", result
    mover = MoveWithoutCopy(library, projection=None)
    assert mover.recover_pending().examined == 0
    assert mover.needing_attention() == (operation_id,)
    assert _at([pairs[0][2], pairs[1][2]]) == numbers[:2]
    assert pairs[1][1].read_bytes() == b"intruder"
