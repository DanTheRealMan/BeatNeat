"""What the core does when something other than the files goes wrong: the library refuses a step,
the drive does not answer a question, a link appears on the way, a later album shares a folder.
Each test names the review finding it holds. Synthetic files only."""

from __future__ import annotations

import os
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError, OperationalError
from tests.unit.application.test_move_without_copy import (
    ROOT,
    PowerLoss,
    _album,
    _ids,
    _interrupted,
    _phases,
    _plan,
    _require_eligible,
    _seed,
    _song,
    _stop_after,
    _tree,
    _write,
)

from beatneat.application import exact_files
from beatneat.application import move_without_copy as moves
from beatneat.application.move_without_copy import MoveWithoutCopy
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.move_journal import MoveJournal
from beatneat.filesystem import file_identity as files

WINDOWS = pytest.mark.skipif(os.name != "nt", reason="Windows file numbers and junctions")


@pytest.fixture
def library(tmp_path: Path) -> Iterator[SessionFactory]:
    engine = create_database(tmp_path / "library.sqlite3")
    try:
        yield create_session_factory(engine)
    finally:
        engine.dispose()


# -- MEDIUM 4: errors of the library ---------------------------------------------------------------


def test_a_reversal_that_cannot_be_journaled_goes_to_a_person(
    tmp_path: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, pairs = _album(tmp_path)
    plan = _plan(root, pairs)
    append = MoveJournal.append

    def refusing(self: Any, operation_id: str, phase: str, **kwargs: Any) -> None:
        if phase == "REVERSING":
            raise IntegrityError("INSERT", {}, Exception("CHECK constraint failed"))
        append(self, operation_id, phase, **kwargs)  # type: ignore[arg-type]

    def failing(_session: Any, _moves: Any) -> None:
        raise IntegrityError("UPDATE inventory", {}, Exception("UNIQUE constraint failed"))

    monkeypatch.setattr(MoveJournal, "append", refusing)
    operation_id = uuid4().hex
    result = MoveWithoutCopy(library, projection=failing).execute(plan, operation_id=operation_id)
    assert result.outcome == "recovery_required", result
    assert _phases(library, operation_id)[-1] == "RECOVERY_REQUIRED"
    numbers = _ids([(k, t, t) for k, _s, t in pairs])
    assert all(number for number in numbers)  # Every file is still at its new name, whole.


def test_a_busy_library_at_the_commit_waits_and_a_refused_commit_goes_back(
    tmp_path: Path, library: SessionFactory
) -> None:
    root, pairs = _album(tmp_path)
    before = _tree(root)
    busy = {"left": 1}

    def projecting(_session: Any, _moves: Any) -> None:
        if busy["left"]:
            busy["left"] -= 1
            raise OperationalError("UPDATE inventory", {}, Exception("database is locked"))

    mover = MoveWithoutCopy(library, projection=projecting)
    waiting = mover.execute(_plan(root, pairs), operation_id=uuid4().hex)
    assert waiting.outcome == "waiting", waiting
    assert mover.recover_pending().committed == (waiting.operation_id,)
    assert mover.undo(waiting.operation_id, undo_id=uuid4().hex).outcome == "committed"
    assert _tree(root) == before

    def refusing(_session: Any, _moves: Any) -> None:
        raise IntegrityError("UPDATE inventory", {}, Exception("FOREIGN KEY constraint failed"))

    refused = MoveWithoutCopy(library, projection=refusing).execute(
        _plan(root, pairs), operation_id=uuid4().hex
    )
    assert refused.outcome == "rolled_back", refused
    assert _tree(root) == before


# -- MEDIUM 3: one album's trouble stays its own ---------------------------------------------------


def test_recovery_settles_the_other_albums_when_one_cannot_be_settled(
    tmp_path: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = _interrupted(library, _plan(*_album(tmp_path / "one")), monkeypatch, "journal", count=1)
    second = _interrupted(
        library, _plan(*_album(tmp_path / "two")), monkeypatch, "journal", count=1
    )
    real = MoveWithoutCopy._resolve

    def resolving(self: Any, journaled: Any, *args: Any, **kwargs: Any) -> Any:
        if journaled.stored.operation_id == first:
            raise RuntimeError("an unforeseen fault")
        return real(self, journaled, *args, **kwargs)

    monkeypatch.setattr(MoveWithoutCopy, "_resolve", resolving)
    summary = MoveWithoutCopy(library, projection=None).recover_pending()
    assert summary.attention == (first,) and summary.rolled_back == (second,), summary
    (problem,) = summary.results[0].problems
    assert "unforeseen" in problem.message


# -- MEDIUM 2: a question the drive did not answer -------------------------------------------------


@WINDOWS
def test_a_plan_made_with_the_64_bit_index_is_proved_with_it(
    tmp_path: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Captured where FILE_ID_INFO was not supported; recovery runs where it answers again. The
    recorded source is asked, so the numbers still match."""
    root, pairs = _album(tmp_path)
    before = _tree(root)
    with monkeypatch.context() as patch:
        patch.setattr(files, "_id128", lambda _handle: None)
        plan = _plan(root, pairs)
        assert all(member.identity.file_id.startswith("index64:") for member in plan.members)
        operation_id = _interrupted(library, plan, patch, "journal", count=2)
    summary = MoveWithoutCopy(library, projection=None).recover_pending()
    assert summary.rolled_back == (operation_id,), summary
    assert _tree(root) == before


@WINDOWS
@pytest.mark.parametrize(("code", "falls_back"), [(87, True), (1, True), (50, True), (59, False)])
def test_only_not_supported_chooses_the_64_bit_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int, falls_back: bool
) -> None:
    song = _song(tmp_path / ROOT / "a.mp3", "a")
    _require_eligible(song)
    real = files._windows()

    def info(handle: int, kind: int, *args: Any) -> int:
        return 0 if kind == 18 else int(real.info(handle, kind, *args))

    monkeypatch.setattr(files, "_windows", lambda: replace(real, info=info))
    monkeypatch.setattr(files, "_last_error", lambda: code)
    if falls_back:
        facts = files.path_facts(song)
        assert facts is not None and facts.file_id.startswith("index64:")
        with pytest.raises(files.IdentityUnavailable):
            files.path_facts(song, source="id128")  # A plan that had FILE_ID_INFO waits.
    else:
        with pytest.raises(files.IdentityUnavailable):
            files.path_facts(song)


@WINDOWS
def test_a_failed_question_about_the_share_waits(
    tmp_path: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, pairs = _album(tmp_path)
    operation_id = _interrupted(library, _plan(root, pairs), monkeypatch, "journal", count=2)
    real = files._windows()

    def info(handle: int, kind: int, *args: Any) -> int:
        return 0 if kind == 13 else int(real.info(handle, kind, *args))

    with monkeypatch.context() as patch:
        patch.setattr(files, "_windows", lambda: replace(real, info=info))
        patch.setattr(files, "_last_error", lambda: 64)  # The network name went away.
        summary = MoveWithoutCopy(library, projection=None).recover_pending()
        assert summary.waiting == (operation_id,), summary
    assert MoveWithoutCopy(library, projection=None).recover_pending().rolled_back == (
        operation_id,
    )


def test_a_read_allows_an_attribute_change_but_not_a_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LOW: the read checks number, size and modification time, never the change time (on Linux
    an attribute change moves st_ctime)."""
    song = _song(tmp_path / "a.mp3", "a")
    real = files.handle_facts
    calls = {"n": 0}

    def later(fd: int, path: Path, **kwargs: Any) -> files.ObjectFacts:
        facts = real(fd, path, **kwargs)
        calls["n"] += 1
        return replace(facts, changed_ns=facts.changed_ns + calls["n"])

    monkeypatch.setattr(files, "handle_facts", later)
    _facts, digest = files.fresh_content(song)
    assert len(digest) == 64

    def written(fd: int, path: Path, **kwargs: Any) -> files.ObjectFacts:
        facts = real(fd, path, **kwargs)
        calls["n"] += 1
        return replace(facts, modified_ns=facts.modified_ns + calls["n"])

    monkeypatch.setattr(files, "handle_facts", written)
    with pytest.raises(files.ContentChanged):
        files.fresh_content(song)


# -- LOW: protect and folders ----------------------------------------------------------------------


def test_protect_stops_reading_at_the_first_refusal(
    tmp_path: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, pairs = _album(tmp_path)
    plan = _plan(root, pairs)
    with pairs[1][1].open("ab") as stream:
        stream.write(b"later")
    with pairs[3][1].open("ab") as stream:
        stream.write(b"later")
    reads: list[str] = []
    real = files.descriptor_digest

    def counting(fd: int, path: Path, **kwargs: Any) -> Any:
        reads.append(path.name)
        return real(fd, path, **kwargs)

    monkeypatch.setattr(files, "descriptor_digest", counting)
    result = MoveWithoutCopy(library, projection=None).execute(plan, operation_id=uuid4().hex)
    assert result.outcome == "refused"
    assert [problem.ordinal for problem in result.problems] == [1, 3]  # Both are named...
    assert reads == [pairs[0][1].name]  # ...and nothing after the first refusal was read.


def test_undo_keeps_a_folder_the_move_did_not_make(tmp_path: Path, library: SessionFactory) -> None:
    root, pairs = _album(tmp_path)
    (root / "The Alders").mkdir()  # The person made it before the move.
    mover = MoveWithoutCopy(library, projection=None)
    moved = mover.execute(_plan(root, pairs), operation_id=uuid4().hex)
    assert moved.outcome == "committed"
    stored = MoveJournal(library).load(moved.operation_id)
    assert stored is not None
    assert stored.events[1].details["created"] == [str(root / "The Alders" / "Coastlines")]
    assert mover.undo(moved.operation_id, undo_id=uuid4().hex).outcome == "committed"
    assert (root / "The Alders").is_dir() and not (root / "The Alders" / "Coastlines").exists()


@WINDOWS
def test_a_rollback_keeps_a_folder_another_program_made_meanwhile(
    tmp_path: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, pairs = _album(tmp_path)
    plan = _plan(root, pairs)
    real = MoveWithoutCopy._create_folders

    def racing(folders: Any, created: list[Path]) -> None:
        folders[0].mkdir()  # Another program made the first missing folder first.
        real(folders, created)

    monkeypatch.setattr(MoveWithoutCopy, "_create_folders", staticmethod(racing))
    taken = pairs[2][2]

    def occupy(call: int, target: Path) -> None:
        if call == 3:
            target.write_bytes(b"another file")

    real_rename = exact_files._rename_handle
    seen = {"n": 0}

    def renaming(fd: int, target: Path) -> None:
        seen["n"] += 1
        occupy(seen["n"], target)
        real_rename(fd, target)

    monkeypatch.setattr(exact_files, "_rename_handle", renaming)
    result = MoveWithoutCopy(library, projection=None).execute(plan, operation_id=uuid4().hex)
    assert result.outcome == "rolled_back", result
    assert taken.read_bytes() == b"another file"
    assert (root / "The Alders").is_dir()  # Not this move's to remove.
    assert not (root / "The Alders" / "Coastlines").exists() or any(
        (root / "The Alders" / "Coastlines").iterdir()
    )


# -- HIGH 1: a link swapped in on the way ----------------------------------------------------------


@WINDOWS
def test_a_junction_swapped_in_during_the_rename_is_caught(
    tmp_path: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    import _winapi

    root = tmp_path / ROOT
    song = _song(root / "Incoming" / "a.mp3", "a")
    _require_eligible(song)
    album = root / "The Alders"
    album.mkdir(parents=True)
    elsewhere = tmp_path / "Elsewhere"
    elsewhere.mkdir()
    plan = _plan(root, [("song", song, album / "01 - A.mp3")])
    (number,) = _ids([("song", song, song)])
    real = exact_files._rename_handle
    junction = {"made": False}

    def swapping(fd: int, target: Path) -> None:
        if not junction["made"]:
            junction["made"] = True
            album.rmdir()
            _winapi.CreateJunction(str(elsewhere), str(album))
        real(fd, target)

    monkeypatch.setattr(exact_files, "_rename_handle", swapping)
    try:
        result = MoveWithoutCopy(library, projection=None).execute(plan, operation_id=uuid4().hex)
        assert result.outcome in {"rolled_back", "recovery_required"}, result
        found = [
            path
            for folder in (root / "Incoming", elsewhere)
            for path in folder.iterdir()
            if (facts := files.path_facts(path)) and facts.file_id == number
        ]
        assert len(found) == 1, found  # One file, never lost, never doubled.
    finally:
        if album.exists():
            os.rmdir(album)  # Removes the junction itself, not what it points to.


def test_final_paths_are_expected_below_the_roots_own_final_path(tmp_path: Path) -> None:
    """Final paths are compared below the library root's own final path, so a root reached
    through a mapped name or a link still proves moves inside it."""
    root = tmp_path / ROOT
    root.mkdir()
    real = files.final_folder(root)
    assert real.casefold().endswith(str(Path(*root.parts[1:])).casefold())
    held = moves._Held(
        member=None,  # type: ignore[arg-type]
        fd=-1,
        facts=None,  # type: ignore[arg-type]
        at=root,
        root=root,
        root_final=real,
    )
    target = root / "The Alders" / "01.mp3"
    separator = "\\" if os.name == "nt" else "/"
    assert moves._expected_final(held, target) == separator.join(
        [real.rstrip("\\/"), "The Alders", "01.mp3"]
    )
    assert moves._expected_final(held, tmp_path / "Other" / "01.mp3") is None


# -- Undo after a later Rename ---------------------------------------------------------------------


def _later_rename_and_its_undo(path: Path, data: bytes | None = None) -> str:
    """Simulate a copy-route Undo restoring the bytes under a new file number."""
    original = files.path_facts(path)
    assert original is not None
    # Allocate the replacement while the original still owns its number. After an
    # unlink, ext4 can immediately give that same inode to the restored file.
    replacement = path.with_name("restored.tmp")
    replacement.write_bytes(path.read_bytes() if data is None else data)
    replacement.replace(path)
    restored = files.path_facts(path)
    assert restored is not None and restored.file_id != original.file_id
    return restored.file_id


@pytest.mark.parametrize("project", [False, True])
def test_undo_never_takes_a_byte_identical_file_a_later_album_moved_in(
    tmp_path: Path, library: SessionFactory, project: bool
) -> None:
    """Album A moves song S to N. A later album C moves S on (N -> N2). A later album B moves a
    byte-identical duplicate D (another file, another record) to N. Undo of A must not take D,
    which B moved there and B's Undo still needs."""
    root = tmp_path / ROOT
    payload = b"ID3\x03\x00" + b"same bytes " * 300
    s = _write(root / "In-A" / "s.mp3", payload)
    d = _write(root / "In-B" / "d.mp3", payload)
    _require_eligible(s)
    new = root / "Album" / "01.mp3"
    if project:
        _seed(library, root, [s, d])
    mover = MoveWithoutCopy(library) if project else MoveWithoutCopy(library, projection=None)
    a = mover.execute(_plan(root, [("song", s, new)]), operation_id=uuid4().hex)
    assert a.outcome == "committed"
    c = mover.execute(
        _plan(root, [("song", new, new.with_name("01 - Old.mp3"))]), operation_id=uuid4().hex
    )
    assert c.outcome == "committed"
    b = mover.execute(_plan(root, [("song", d, new)]), operation_id=uuid4().hex)
    assert b.outcome == "committed"
    d_id = files.path_facts(new).file_id  # type: ignore[union-attr]
    check = mover.check_undo(a.operation_id)
    undo_a = mover.undo(a.operation_id, undo_id=uuid4().hex)
    moved_d = files.path_facts(s) is not None and files.path_facts(s).file_id == d_id  # type: ignore[union-attr]
    undo_b = mover.check_undo(b.operation_id)
    assert not moved_d, (
        f"Undo of A: {undo_a.outcome}; it moved B's duplicate to A's old name; "
        f"B's Undo now: {undo_b.ok} {[p.code for p in undo_b.problems]}"
    )
    assert not check.ok and [p.code for p in check.problems] == ["replaced"]
    assert undo_a.outcome == "refused" and [p.code for p in undo_a.problems] == ["replaced"]
    assert new.name in check.message and new.name in undo_a.message
    assert undo_b.ok


@pytest.mark.parametrize("index", [1, 3])
def test_undo_never_accepts_a_renewed_companion_or_folder_file(
    tmp_path: Path, library: SessionFactory, index: int
) -> None:
    root, pairs = _album(tmp_path)
    _seed(library, root, [old for kind, old, _ in pairs if kind == "song"])
    mover = MoveWithoutCopy(library)
    moved = mover.execute(_plan(root, pairs), operation_id=uuid4().hex)
    path = pairs[index][2]
    _later_rename_and_its_undo(path)
    snapshot = _tree(root)
    check = mover.check_undo(moved.operation_id)
    refused = mover.undo(moved.operation_id, undo_id=uuid4().hex)
    assert not check.ok and [p.code for p in check.problems] == ["replaced"]
    assert refused.outcome == "refused" and [p.code for p in refused.problems] == ["replaced"]
    assert path.name in refused.message and _tree(root) == snapshot


@pytest.mark.parametrize("stage", ["protect", "_layout"])
def test_unusual_os_error_before_intent_refuses_without_touching_the_album(
    tmp_path: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch, stage: str
) -> None:
    root, pairs = _album(tmp_path)
    before = _tree(root)
    path = pairs[0][1]
    mover = MoveWithoutCopy(library, projection=None)

    def fail(*args: Any) -> None:
        raise OSError(22, "Unexpected drive response", str(path))

    monkeypatch.setattr(mover, stage, fail)
    result = mover.execute(_plan(root, pairs), operation_id=uuid4().hex)
    assert result.outcome == "refused" and result.problems[0].path == path
    assert path.name in result.message and "Unexpected drive response" in result.message
    assert MoveJournal(library).load(result.operation_id) is None and _tree(root) == before


def test_undo_rechecks_the_renewed_song_under_the_intent_lock(
    tmp_path: Path, library: SessionFactory
) -> None:
    from beatneat.db.repositories import InventoryRepository

    root, pairs = _album(tmp_path)
    _seed(library, root, [old for kind, old, _ in pairs if kind == "song"])
    mover = MoveWithoutCopy(library)
    moved = mover.execute(_plan(root, pairs), operation_id=uuid4().hex)
    song = pairs[0][2]
    _later_rename_and_its_undo(song)
    snapshot = _tree(root)
    assert mover.check_undo(moved.operation_id).ok

    def switch(session: Any, operation_id: str) -> None:
        inventory = InventoryRepository(session)
        info = song.stat()
        inventory.relocate_filename_only(
            source_path=song,
            target_path=song.with_name("other.mp3"),
            size_bytes=info.st_size,
            modified_time_ns=info.st_mtime_ns,
        )

    undo_id = uuid4().hex
    result = mover.undo(moved.operation_id, undo_id=undo_id, on_intent=switch)
    assert result.outcome == "refused" and [p.code for p in result.problems] == ["replaced"]
    assert song.name in result.message and _tree(root) == snapshot
    assert MoveJournal(library).load(undo_id) is None
    assert mover.check_undo(moved.operation_id).ok  # Both writes rolled back.


def test_commit_refusal_rolls_back_the_projected_ids_and_the_files(
    tmp_path: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.unit.application.test_move_without_copy import _inventory_paths

    root, pairs = _album(tmp_path)
    _seed(library, root, [old for kind, old, _ in pairs if kind == "song"])
    before = _tree(root), _inventory_paths(library)
    append = moves.move_journal.append_in
    attempted: list[dict[str, int]] = []

    def refuse(session: Any, operation_id: str, phase: str, **kwargs: Any) -> None:
        if phase == "COMMITTED":
            attempted.append(kwargs["details"]["inventory_ids"])
            raise IntegrityError("INSERT", {}, Exception("CHECK constraint failed"))
        append(session, operation_id, phase, **kwargs)

    monkeypatch.setattr(moves.move_journal, "append_in", refuse)
    result = MoveWithoutCopy(library).execute(_plan(root, pairs), operation_id=uuid4().hex)
    assert result.outcome == "rolled_back" and len(attempted) == 1
    assert set(attempted[0]) == {"0", "2"}
    assert (_tree(root), _inventory_paths(library)) == before


def test_undo_after_a_later_rename_and_its_undo_takes_the_song_by_its_bytes(
    tmp_path: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, pairs = _album(tmp_path)
    before = _tree(root)
    _seed(library, root, [old for kind, old, _ in pairs if kind == "song"])
    mover = MoveWithoutCopy(library)
    moved = mover.execute(_plan(root, pairs), operation_id=uuid4().hex)
    assert moved.outcome == "committed"
    song = pairs[0][2]
    stored_move = MoveJournal(library).load(moved.operation_id)
    assert stored_move and set(stored_move.last.details["inventory_ids"]) == {"0", "2"}
    new_number = _later_rename_and_its_undo(song)
    assert mover.check_undo(moved.operation_id).ok
    reads: list[str] = []
    real = files.descriptor_digest

    def counting(fd: int, path: Path, **kwargs: Any) -> Any:
        reads.append(path.name)
        return real(fd, path, **kwargs)

    monkeypatch.setattr(files, "descriptor_digest", counting)
    undo_id = uuid4().hex
    assert mover.undo(moved.operation_id, undo_id=undo_id).outcome == "committed"
    assert len(reads) == len(pairs)  # One read each, the new file included.
    assert _tree(root) == before
    assert files.path_facts(pairs[0][1]).file_id == new_number  # type: ignore[union-attr]
    stored = MoveJournal(library).load(undo_id)
    assert stored is not None
    numbers = {
        member["source"]: member["identity"]["file_id"]
        for member in stored.document["plan"]["members"]
    }
    assert numbers[str(song)] == new_number  # The Undo journals the song's current number.


def test_undo_refuses_a_song_whose_bytes_changed_under_a_new_number(
    tmp_path: Path, library: SessionFactory
) -> None:
    root, pairs = _album(tmp_path)
    _seed(library, root, [old for kind, old, _ in pairs if kind == "song"])
    mover = MoveWithoutCopy(library)
    moved = mover.execute(_plan(root, pairs), operation_id=uuid4().hex)
    song = pairs[0][2]
    data = bytearray(song.read_bytes())
    data[-1] ^= 0xFF
    _later_rename_and_its_undo(song, bytes(data))
    snapshot = _tree(root)
    check = mover.check_undo(moved.operation_id)
    assert not check.ok and [p.code for p in check.problems] == ["changed"]
    assert check.message == f'The album stays. These files changed since the move: "{song.name}".'
    refused = mover.undo(moved.operation_id, undo_id=uuid4().hex)
    assert refused.outcome == "refused" and [p.code for p in refused.problems] == ["changed"]
    assert song.name in refused.message
    assert _tree(root) == snapshot


def test_an_interrupted_undo_of_a_renewed_song_recovers_by_its_own_journal(
    tmp_path: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, pairs = _album(tmp_path)
    _seed(library, root, [old for kind, old, _ in pairs if kind == "song"])
    mover = MoveWithoutCopy(library)
    moved = mover.execute(_plan(root, pairs), operation_id=uuid4().hex)
    _later_rename_and_its_undo(pairs[0][2])
    after = _tree(root)
    undo_id = uuid4().hex
    with monkeypatch.context() as patch:
        _stop_after(patch, "journal", count=4)  # Every file back, the commit not yet journaled.
        with pytest.raises(PowerLoss):
            mover.undo(moved.operation_id, undo_id=undo_id)
    summary = mover.recover_pending()
    assert summary.committed == (undo_id,) and summary.attention == (), summary
    assert mover.is_undone(moved.operation_id)
    assert sorted(_tree(root).values()) == sorted(after.values())


def test_undo_says_a_file_is_no_longer_at_its_new_name(
    tmp_path: Path, library: SessionFactory
) -> None:
    root, pairs = _album(tmp_path)
    mover = MoveWithoutCopy(library, projection=None)
    moved = mover.execute(_plan(root, pairs), operation_id=uuid4().hex)
    song, cover = pairs[0][2], pairs[3][2]
    song.rename(song.with_name("01 - Coastlines (later).mp3"))
    check = mover.check_undo(moved.operation_id)
    assert [p.code for p in check.problems] == ["missing"]
    assert check.message == (
        f'The album stays. "{song.name}" is no longer at its new name. '
        "If a later Rename moved it, undo that Rename first."
    )
    cover.rename(cover.with_name("cover.jpg"))
    refused = mover.undo(moved.operation_id, undo_id=uuid4().hex)
    assert refused.message == (
        f'The album stays. "{song.name}", "{cover.name}" are no longer at their new names. '
        "If a later Rename moved them, undo that Rename first."
    )
