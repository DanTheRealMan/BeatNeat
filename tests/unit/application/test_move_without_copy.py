"""Albums move to new names without a copy: eligibility, the move, refusals, recovery and Undo.

Synthetic files in the test's own folder (on Windows real NTFS: run with ``--basetemp`` on an NTFS
drive). ``test_move_without_copy_kills`` ends a real process at each step; this module stops the
move in-process with ``SystemExit``, which no ``except Exception`` catches, and checks every row
of the recovery table.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text

from beatneat.application import move_without_copy as moves
from beatneat.application import recovery_availability as availability
from beatneat.application.move_without_copy import (
    AlbumMovePlan,
    MoveMember,
    MoveWithoutCopy,
    album_plan,
    capture_member,
    capture_member_quick,
    check_eligibility,
)
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.move_journal import MoveJournal
from beatneat.filesystem import file_identity as files

ROOT = "Music"


class PowerLoss(BaseException):
    """The program ends here: nothing after this line runs, no handler sees it."""


@pytest.fixture
def library(tmp_path: Path) -> Iterator[SessionFactory]:
    engine = create_database(tmp_path / "library.sqlite3")
    try:
        yield create_session_factory(engine)
    finally:
        engine.dispose()


def _write(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _song(path: Path, seed: str) -> Path:
    return _write(path, b"ID3\x03\x00" + seed.encode() * 700)


def _require_eligible(path: Path) -> None:
    refused = check_eligibility(path, path.with_name("probe-target.bin"))
    if refused is not None and refused.reason in {
        "unsupported_file_system",
        "unsupported_platform",
        "network_volume",
    }:
        pytest.skip(f"The test folder cannot prove moves here: {refused.reason}")


def _plan(
    root: Path,
    pairs: list[tuple[str, Path, Path]],
    *,
    run_id: str | None = None,
    read: bool = False,
) -> AlbumMovePlan:
    """The run's plan: identities without bytes (``read``: with the preview's SHA-256)."""
    capture = capture_member if read else capture_member_quick
    members = [
        capture(kind, source, target, ordinal=index)  # type: ignore[arg-type]
        for index, (kind, source, target) in enumerate(pairs)
    ]
    assert all(isinstance(member, MoveMember) for member in members), members
    plan = album_plan("the-alders/coastlines", root, members, run_id=run_id)  # type: ignore[arg-type]
    assert isinstance(plan, AlbumMovePlan), plan
    return plan


def _album(tmp_path: Path) -> tuple[Path, list[tuple[str, Path, Path]]]:
    """Two songs, a same-stem lyrics file and a cover moving from Incoming to their album."""
    root = tmp_path / ROOT
    incoming = root / "Incoming"
    album = root / "The Alders" / "Coastlines"
    _song(incoming / "coastlines.mp3", "c")
    _song(incoming / "piers.mp3", "p")
    _write(incoming / "coastlines.lrc", b"[00:01.00]Synthetic line\n")
    _write(incoming / "folder.jpg", b"\xff\xd8\xff" + b"j" * 512)
    _require_eligible(incoming / "coastlines.mp3")
    return root, [
        ("song", incoming / "coastlines.mp3", album / "01 - Coastlines.mp3"),
        ("companion", incoming / "coastlines.lrc", album / "01 - Coastlines.lrc"),
        ("song", incoming / "piers.mp3", album / "02 - Piers.mp3"),
        ("folder_file", incoming / "folder.jpg", album / "folder.jpg"),
    ]


def _tree(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _phases(factory: SessionFactory, operation_id: str) -> list[str]:
    stored = MoveJournal(factory).load(operation_id)
    assert stored is not None
    return [
        event.phase + ("" if event.member_ordinal is None else f":{event.member_ordinal}")
        for event in stored.events
    ]


def _ids(pairs: list[tuple[str, Path, Path]]) -> list[str]:
    found = []
    for _kind, source, _target in pairs:
        facts = files.path_facts(source)
        assert facts is not None
        found.append(facts.file_id)
    return found


def _at(paths: list[Path]) -> list[str]:
    found = []
    for path in paths:
        facts = files.path_facts(path)
        assert facts is not None, path
        found.append(facts.file_id)
    return found


def _stop_after(
    monkeypatch: pytest.MonkeyPatch, step: str, *, count: int = 1, phase: str = "MEMBER_MOVED"
) -> None:
    """End the program right after the ``count``-th rename, or the ``count``-th journal step."""
    seen = {"n": 0}
    if step == "rename":
        original: Callable[..., Any] = MoveWithoutCopy._rename

        def renaming(self: Any, held: Any, destination: Path) -> Any:
            facts = original(self, held, destination)
            seen["n"] += 1
            if seen["n"] == count:
                raise PowerLoss
            return facts

        monkeypatch.setattr(MoveWithoutCopy, "_rename", renaming)
    elif step == "journal":
        append = MoveJournal.append

        def journaling(self: Any, operation_id: str, kind: str, **kwargs: Any) -> None:
            append(self, operation_id, kind, **kwargs)  # type: ignore[arg-type]
            if kind == phase:
                seen["n"] += 1
                if seen["n"] == count:
                    raise PowerLoss

        monkeypatch.setattr(MoveJournal, "append", journaling)
    else:  # Right after the intent committed, before the first folder or file.

        def stopping(_folders: Any, _created: Any) -> None:
            raise PowerLoss

        monkeypatch.setattr(MoveWithoutCopy, "_create_folders", staticmethod(stopping))


def _interrupted(
    library: SessionFactory, plan: AlbumMovePlan, monkeypatch: pytest.MonkeyPatch, step: str, **how
) -> str:
    operation_id = uuid4().hex
    with monkeypatch.context() as patch:
        _stop_after(patch, step, **how)
        with pytest.raises(PowerLoss):
            MoveWithoutCopy(library, projection=None).execute(plan, operation_id=operation_id)
    return operation_id


# -- eligibility -----------------------------------------------------------------------------------


def test_eligibility_names_each_reason(tmp_path: Path) -> None:
    root = tmp_path / ROOT
    song = _song(root / "Incoming" / "a.mp3", "a")
    _require_eligible(song)
    taken = _song(root / "The Alders" / "taken.mp3", "t")
    assert check_eligibility(song, root / "The Alders" / "Coastlines" / "a.mp3") is None
    assert check_eligibility(song, song).reason == "same_path"  # type: ignore[union-attr]
    occupied = check_eligibility(song, taken)
    assert occupied is not None and occupied.reason == "destination_occupied"
    missing = check_eligibility(root / "Incoming" / "gone.mp3", root / "b.mp3")
    assert missing is not None and missing.reason == "source_missing"
    folder = check_eligibility(root / "Incoming", root / "Elsewhere")
    assert folder is not None and folder.reason == "not_a_regular_file"
    blocked = check_eligibility(song, taken / "inside.mp3")
    assert blocked is not None and blocked.reason == "destination_occupied"


def test_a_hard_link_is_never_moved(tmp_path: Path, library: SessionFactory) -> None:
    root = tmp_path / ROOT
    song = _song(root / "Incoming" / "a.mp3", "a")
    _require_eligible(song)
    target = root / "The Alders" / "a.mp3"
    plan = _plan(root, [("song", song, target)])
    os.link(song, root / "Incoming" / "second name.mp3")
    refused = check_eligibility(song, target)
    assert refused is not None and refused.reason == "hard_link"
    member = capture_member("song", song, target, ordinal=0)
    assert not isinstance(member, MoveMember) and member.reason == "hard_link"
    # A link made after the preview stops the album before its intent.
    result = MoveWithoutCopy(library, projection=None).execute(plan, operation_id=uuid4().hex)
    assert result.outcome == "refused"
    assert [problem.code for problem in result.problems] == ["hard_link"]
    assert song.exists() and not target.exists()


def test_two_spellings_of_one_volume_are_one_volume(tmp_path: Path) -> None:
    """A drive letter proves nothing: the volume's own GUID path names the same volume. A move
    itself only takes plain paths: a device path is never a name."""
    if os.name != "nt":
        pytest.skip("Windows names volumes by GUID")
    song = _song(tmp_path / ROOT / "a.mp3", "a")
    _require_eligible(song)
    facts = files.path_facts(song)
    assert facts is not None and facts.volume.name.startswith("\\\\?\\Volume{")
    other_spelling = Path(facts.volume.name + str(tmp_path / ROOT)[3:])
    assert files.path_facts(other_spelling / "a.mp3") == facts
    assert check_eligibility(song, song.parent / "Coastlines" / "a.mp3") is None
    refused = check_eligibility(song, other_spelling / "Coastlines" / "a.mp3")
    assert refused is not None and refused.reason == "unsafe_name"


def test_another_volume_is_not_eligible(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / ROOT
    song = _song(root / "Incoming" / "a.mp3", "a")
    _require_eligible(song)
    elsewhere = root / "Elsewhere"
    elsewhere.mkdir()
    real = files.path_facts

    def another_drive(path: Path, **kwargs: Any) -> files.ObjectFacts | None:
        facts = real(path, **kwargs)
        if facts is not None and path == elsewhere:
            volume = facts.volume
            return replace(
                facts,
                volume=files.VolumeFacts("1", volume.name + "x", volume.file_system, False),
            )
        return facts

    monkeypatch.setattr(files, "path_facts", another_drive)
    refused = check_eligibility(song, elsewhere / "a.mp3")
    assert refused is not None and refused.reason == "different_volume"


def test_a_real_second_volume_is_refused_by_eligibility_and_by_the_rename(
    tmp_path: Path, library: SessionFactory
) -> None:
    root = tmp_path / ROOT
    song = _song(root / "Incoming" / "a.mp3", "a")
    _require_eligible(song)
    other = Path(tempfile.mkdtemp(prefix="beatneat-other-volume-"))
    try:
        here, there = files.path_facts(song), files.path_facts(other)
        assert here is not None and there is not None
        if here.volume.same(there.volume):
            pytest.skip("The system temp folder is on the same volume")
        refused = check_eligibility(song, other / "a.mp3")
        assert refused is not None and refused.reason == "different_volume"
        # Even a plan that claims otherwise cannot make the system copy: the layout refuses it.
        member = capture_member("song", song, root / "Same" / "a.mp3", ordinal=0)
        assert isinstance(member, MoveMember)
        forged = AlbumMovePlan("x", root, (replace(member, target=other / "a.mp3"),))
        result = MoveWithoutCopy(library, projection=None).execute(forged, operation_id=uuid4().hex)
        assert result.outcome == "refused"
        assert [problem.code for problem in result.problems] == ["outside_library"]
        assert song.exists() and not (other / "a.mp3").exists()
    finally:
        shutil.rmtree(other)


def test_a_folder_case_change_is_a_folder_rename(tmp_path: Path) -> None:
    root = tmp_path / ROOT
    song = _song(root / "the alders" / "a.mp3", "a")
    _require_eligible(song)
    if files.entry_spelling(root / "THE ALDERS") is None:
        pytest.skip("This folder tells capital letters apart")
    refused = check_eligibility(song, root / "The Alders" / "a.mp3")
    assert refused is not None and refused.reason == "folder_case_change"


def test_album_rules_refuse_swaps_duplicates_and_other_folder_spellings(tmp_path: Path) -> None:
    root = tmp_path / ROOT
    first = _song(root / "Incoming" / "01.mp3", "1")
    second = _song(root / "Incoming" / "02.mp3", "2")
    _require_eligible(first)
    one = capture_member("song", first, root / "Incoming" / "03.mp3", ordinal=0)
    swap = capture_member("song", second, root / "Incoming" / "04.mp3", ordinal=1)
    assert isinstance(one, MoveMember) and isinstance(swap, MoveMember)
    chain = replace(swap, target=first)
    found = album_plan("a", root, [one, chain])
    assert isinstance(found, tuple)
    assert [problem.reason for problem in found] == ["target_is_member_source"]
    twice = replace(swap, target=one.target)
    found = album_plan("a", root, [one, twice])
    assert isinstance(found, tuple) and [p.reason for p in found] == ["duplicate_target"]
    if files.entry_spelling(root / "INCOMING") is not None:
        spelled = replace(swap, target=root / "INCOMING" / "04.mp3")
        found = album_plan("a", root, [one, spelled])
        assert isinstance(found, tuple)
        assert {p.reason for p in found} == {"two_folder_spellings", "folder_spelling_differs"}
    with pytest.raises(ValueError):
        album_plan("a", root, [swap])  # Members are numbered from 0.


# -- the move -------------------------------------------------------------------------------------


def test_an_album_moves_without_a_copy_and_undo_brings_it_back(
    tmp_path: Path, library: SessionFactory
) -> None:
    root, pairs = _album(tmp_path)
    before, numbers = _tree(root), _ids(pairs)
    run_id = uuid4().hex
    plan = _plan(root, pairs, run_id=run_id)
    assert plan.document()["run_id"] == run_id
    assert replace(plan, run_id=None).digest != plan.digest
    seen: list[tuple[str, int]] = []

    def link(session: Any, operation_id: str) -> None:
        # The run's receipt link sees the uncommitted intent in the same transaction.
        rows = session.execute(
            text("SELECT count(*) FROM album_move_plans WHERE operation_id=:op"),
            {"op": operation_id},
        ).scalar_one()
        seen.append((operation_id, rows))

    mover = MoveWithoutCopy(library, projection=None)
    operation_id = uuid4().hex
    result = mover.execute(plan, operation_id=operation_id, on_intent=link)

    assert result.outcome == "committed", result
    assert seen == [(operation_id, 1)]
    assert result.moved == tuple((source, target) for _kind, source, target in pairs)
    after = _tree(root)
    assert sorted(after.values()) == sorted(before.values())  # The same bytes, no copy.
    assert len(after) == len(before)
    assert _at([target for _kind, _source, target in pairs]) == numbers  # The same objects.
    assert not any(source.exists() for _kind, source, _target in pairs)
    assert _phases(library, operation_id) == [
        "INTENT",
        "MEMBER_MOVED:0",
        "MEMBER_MOVED:1",
        "MEMBER_MOVED:2",
        "MEMBER_MOVED:3",
        "COMMITTED",
    ]
    stored = MoveJournal(library).load(operation_id)
    assert stored is not None and stored.run_id == run_id and stored.plan_digest == plan.digest
    assert stored.document["folders"] == [
        str(root / "The Alders"),
        str(root / "The Alders" / "Coastlines"),
    ]

    check = mover.check_undo(operation_id)
    assert check.ok, check
    undo_id = uuid4().hex
    undone = mover.undo(operation_id, undo_id=undo_id)
    assert undone.outcome == "committed", undone
    assert _tree(root) == before
    assert _ids(pairs) == numbers
    assert not (root / "The Alders").exists()  # The folders the move made went with it.
    assert mover.is_undone(operation_id)
    assert MoveJournal(library).load(undo_id).parent_operation_id == operation_id  # type: ignore[union-attr]
    again = mover.undo(operation_id, undo_id=uuid4().hex)
    assert again.outcome == "refused" and again.problems[0].code == "already_undone"


def test_the_intent_and_the_runs_link_commit_together(
    tmp_path: Path, library: SessionFactory
) -> None:
    root, pairs = _album(tmp_path)
    before = _tree(root)
    plan = _plan(root, pairs)

    def failing(_session: Any, _operation_id: str) -> None:
        raise RuntimeError("the run's link was refused")

    operation_id = uuid4().hex
    with pytest.raises(RuntimeError, match="link was refused"):
        MoveWithoutCopy(library, projection=None).execute(
            plan, operation_id=operation_id, on_intent=failing
        )
    assert MoveJournal(library).load(operation_id) is None
    assert _tree(root) == before


def test_protected_sources_keep_writers_out_during_the_move(
    tmp_path: Path, library: SessionFactory
) -> None:
    if os.name != "nt":
        pytest.skip("Only Windows enforces sharing modes on local files")
    root, pairs = _album(tmp_path)
    plan = _plan(root, pairs)
    refused: list[str] = []

    def try_to_write(_session: Any, _operation_id: str) -> None:
        for _kind, source, _target in pairs:
            try:
                with source.open("r+b"):
                    pass
            except PermissionError:
                refused.append(source.name)

    result = MoveWithoutCopy(library, projection=None).execute(
        plan, operation_id=uuid4().hex, on_intent=try_to_write
    )
    assert result.outcome == "committed"
    assert refused == [source.name for _kind, source, _target in pairs]


@pytest.mark.parametrize("protected", [False, True])
def test_each_file_is_read_once_at_the_move_and_its_hash_journaled(
    tmp_path: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch, protected: bool
) -> None:
    root, pairs = _album(tmp_path)
    plan = _plan(root, pairs)
    assert all(member.identity.sha256_hex == "" for member in plan.members)
    reads: list[int] = []
    real = moves.files.descriptor_digest

    def counting(fd: int, path: Path, **kwargs: Any) -> Any:
        reads.append(fd)
        return real(fd, path, **kwargs)

    monkeypatch.setattr(moves.files, "descriptor_digest", counting)
    mover = MoveWithoutCopy(library, projection=None)
    operation_id = uuid4().hex
    if protected:
        with mover.protect(plan) as held:
            assert len(reads) == len(pairs)
            result = mover.execute(plan, operation_id=operation_id, protected=held)
        assert held.closed
    else:
        result = mover.execute(plan, operation_id=operation_id)
    assert result.outcome == "committed"
    assert len(reads) == len(pairs)  # Once each, before the intent; nothing after the rename.
    stored = MoveJournal(library).load(operation_id)
    assert stored is not None
    assert stored.document["hashes"] == {
        str(index): moves.hashlib.sha256(
            _tree(root)[target.relative_to(root).as_posix()]
        ).hexdigest()
        for index, (_kind, _source, target) in enumerate(pairs)
    }


def test_a_full_preview_hash_must_match_the_bytes_at_the_move(
    tmp_path: Path, library: SessionFactory
) -> None:
    root, pairs = _album(tmp_path)
    plan = _plan(root, pairs, read=True)
    assert all(len(member.identity.sha256_hex) == 64 for member in plan.members)
    forged = replace(
        plan,
        members=(
            replace(
                plan.members[0], identity=replace(plan.members[0].identity, sha256_hex="0" * 64)
            ),
            *plan.members[1:],
        ),
    )
    before = _tree(root)
    result = MoveWithoutCopy(library, projection=None).execute(forged, operation_id=uuid4().hex)
    assert result.outcome == "refused" and [p.ordinal for p in result.problems] == [0]
    assert _tree(root) == before
    assert (
        MoveWithoutCopy(library, projection=None).execute(plan, operation_id=uuid4().hex).outcome
        == "committed"
    )


def test_a_case_only_rename_goes_through_a_recorded_intermediate(
    tmp_path: Path, library: SessionFactory
) -> None:
    root = tmp_path / ROOT
    song = _song(root / "The Alders" / "coastlines.mp3", "c")
    _require_eligible(song)
    target = song.with_name("Coastlines.mp3")
    number = _ids([("song", song, target)])
    plan = _plan(root, [("song", song, target)])
    mover = MoveWithoutCopy(library, projection=None)
    operation_id = uuid4().hex
    result = mover.execute(plan, operation_id=operation_id)
    assert result.outcome == "committed", result
    assert os.listdir(song.parent) == ["Coastlines.mp3"]
    assert _at([target]) == number
    stored = MoveJournal(library).load(operation_id)
    assert stored is not None
    insensitive = files.entry_spelling(root / "THE ALDERS") is not None
    steps = stored.document["intermediates"]
    if insensitive:
        (step,) = steps.values()  # type: ignore[union-attr]
        assert Path(step).parent == song.parent and "case-move-0" in Path(step).name
    else:
        assert steps == {}
    assert mover.undo(operation_id, undo_id=uuid4().hex).outcome == "committed"
    assert os.listdir(song.parent) == ["coastlines.mp3"]


# -- refusals before the intent -------------------------------------------------------------------


@pytest.mark.parametrize("edit", ["bytes", "same_size_and_time", "replaced", "renamed_away"])
def test_an_edit_between_preview_and_move_is_refused(
    tmp_path: Path, library: SessionFactory, edit: str
) -> None:
    """Only a plan with the preview's SHA-256 can see a rewrite of the same size whose time was
    put back: the change time never refuses a file."""
    root, pairs = _album(tmp_path)
    plan = _plan(root, pairs, read=edit == "same_size_and_time")
    piers = pairs[2][1]
    if edit == "bytes":
        with piers.open("ab") as stream:
            stream.write(b"later tag")
    elif edit == "same_size_and_time":
        info = piers.stat()
        data = bytearray(piers.read_bytes())
        data[-1] ^= 0xFF
        piers.write_bytes(bytes(data))
        os.utime(piers, ns=(info.st_atime_ns, info.st_mtime_ns))
    elif edit == "replaced":
        data = piers.read_bytes()
        piers.unlink()
        piers.write_bytes(data)  # The same bytes, another file object.
    else:
        piers.rename(piers.with_name("elsewhere.mp3"))
    before = _tree(root)
    operation_id = uuid4().hex
    result = MoveWithoutCopy(library, projection=None).execute(plan, operation_id=operation_id)
    assert result.outcome == "refused", result
    assert [(problem.ordinal, problem.code) for problem in result.problems] == [
        (2, "source_missing" if edit == "renamed_away" else "changed")
    ]
    assert edit == "renamed_away" or "piers.mp3" in result.message
    assert MoveJournal(library).load(operation_id) is None
    assert _tree(root) == before


def _change_attributes(path: Path) -> None:
    """What backup software does: flip an attribute (the archive bit), which moves the change
    time and nothing else."""
    before = files.path_facts(path)
    assert before is not None
    for _attempt in range(50):
        time.sleep(0.02)
        if os.name == "nt":
            import ctypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.GetFileAttributesW.restype = ctypes.c_uint32
            kernel32.GetFileAttributesW.argtypes = [ctypes.c_wchar_p]
            kernel32.SetFileAttributesW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32]
            current = kernel32.GetFileAttributesW(str(path))
            assert current != 0xFFFFFFFF
            assert kernel32.SetFileAttributesW(str(path), current ^ 0x20)  # ARCHIVE
        else:
            os.chmod(path, path.stat().st_mode ^ 0o040)
        after = files.path_facts(path)
        assert after is not None
        if after.changed_ns != before.changed_ns:
            assert after.stamp == before.stamp and after.same_object(before)
            return
    pytest.fail(f'The change time of "{path.name}" did not move.')


@pytest.mark.parametrize("read", [False, True])
def test_an_attribute_change_between_preview_and_move_still_moves(
    tmp_path: Path, library: SessionFactory, read: bool
) -> None:
    root, pairs = _album(tmp_path)
    plan = _plan(root, pairs, read=read)
    before, numbers = _tree(root), _ids(pairs)
    for _kind, source, _target in pairs[::2]:
        _change_attributes(source)
    result = MoveWithoutCopy(library, projection=None).execute(plan, operation_id=uuid4().hex)
    assert result.outcome == "committed", result
    assert sorted(_tree(root).values()) == sorted(before.values())
    assert [files.path_facts(target).file_id for _k, _s, target in pairs] == numbers  # type: ignore[union-attr]


def test_a_quick_plan_moves_the_bytes_it_read_and_journals_their_hash(
    tmp_path: Path, library: SessionFactory
) -> None:
    """A rewrite of the same size with its time put back is invisible without the preview's
    hash. The move reads each file once under its handle: what moved is what was journaled."""
    root, pairs = _album(tmp_path)
    plan = _plan(root, pairs)
    piers = pairs[2][1]
    info = piers.stat()
    data = bytearray(piers.read_bytes())
    data[-1] ^= 0xFF
    piers.write_bytes(bytes(data))
    os.utime(piers, ns=(info.st_atime_ns, info.st_mtime_ns))
    operation_id = uuid4().hex
    result = MoveWithoutCopy(library, projection=None).execute(plan, operation_id=operation_id)
    assert result.outcome == "committed", result
    stored = MoveJournal(library).load(operation_id)
    assert stored is not None
    assert stored.document["hashes"]["2"] == moves.hashlib.sha256(bytes(data)).hexdigest()
    assert pairs[2][2].read_bytes() == bytes(data)


def test_a_destination_taken_after_the_preview_is_refused(
    tmp_path: Path, library: SessionFactory
) -> None:
    root, pairs = _album(tmp_path)
    plan = _plan(root, pairs)
    taken = _write(pairs[2][2], b"another program's file")
    before = _tree(root)
    operation_id = uuid4().hex
    result = MoveWithoutCopy(library, projection=None).execute(plan, operation_id=operation_id)
    assert result.outcome == "refused"
    assert [(p.ordinal, p.code) for p in result.problems] == [(2, "destination_occupied")]
    assert MoveJournal(library).load(operation_id) is None
    assert _tree(root) == before and taken.read_bytes() == b"another program's file"


def test_a_destination_taken_during_the_move_sends_the_album_back(
    tmp_path: Path, library: SessionFactory
) -> None:
    root, pairs = _album(tmp_path)
    plan = _plan(root, pairs)
    before, numbers = _tree(root), _ids(pairs)
    late = pairs[2][2]

    def another_program(_session: Any, _operation_id: str) -> None:
        _write(late, b"arrived during the move")

    operation_id = uuid4().hex
    result = MoveWithoutCopy(library, projection=None).execute(
        plan, operation_id=operation_id, on_intent=another_program
    )
    assert result.outcome == "rolled_back", result
    assert _phases(library, operation_id) == [
        "INTENT",
        "MEMBER_MOVED:0",
        "MEMBER_MOVED:1",
        "REVERSING",
        "MEMBER_RETURNED:1",
        "MEMBER_RETURNED:0",
        "ROLLED_BACK",
    ]
    assert late.read_bytes() == b"arrived during the move"
    late.unlink()
    assert _tree(root) == before and _ids(pairs) == numbers


# -- recovery: every row of the table -------------------------------------------------------------


def test_original_only_nothing_moved(
    tmp_path: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, pairs = _album(tmp_path)
    before = _tree(root)
    operation_id = _interrupted(library, _plan(root, pairs), monkeypatch, "intent")
    summary = MoveWithoutCopy(library, projection=None).recover_pending()
    assert summary.rolled_back == (operation_id,)
    assert _phases(library, operation_id) == ["INTENT", "ROLLED_BACK"]
    assert _tree(root) == before


def test_destination_only_records_the_checkpoint_and_reverses_the_partial_album(
    tmp_path: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, pairs = _album(tmp_path)
    before, numbers = _tree(root), _ids(pairs)
    operation_id = _interrupted(library, _plan(root, pairs), monkeypatch, "rename", count=2)
    assert pairs[1][2].exists() and not pairs[2][2].exists()
    summary = MoveWithoutCopy(library, projection=None).recover_pending()
    assert summary.rolled_back == (operation_id,)
    assert _phases(library, operation_id) == [
        "INTENT",
        "MEMBER_MOVED:0",
        "MEMBER_MOVED:1",  # Recorded by recovery: the file proved it.
        "REVERSING",
        "MEMBER_RETURNED:1",
        "MEMBER_RETURNED:0",
        "ROLLED_BACK",
    ]
    assert MoveJournal(library).load(operation_id).events[2].details["by"] == "recovery"  # type: ignore[union-attr]
    assert _tree(root) == before and _ids(pairs) == numbers


def test_a_fully_verified_album_is_finished(
    tmp_path: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, pairs = _album(tmp_path)
    numbers = _ids(pairs)
    operation_id = _interrupted(library, _plan(root, pairs), monkeypatch, "journal", count=4)
    summary = MoveWithoutCopy(library, projection=None).recover_pending()
    assert summary.committed == (operation_id,)
    assert _phases(library, operation_id)[-1] == "COMMITTED"
    assert _at([target for _kind, _source, target in pairs]) == numbers
    assert MoveWithoutCopy(library, projection=None).recover_pending().examined == 0


@pytest.mark.parametrize("others", ["none", "one waiting"])
def test_intermediate_only_finishes_or_reverses_that_exact_step(
    tmp_path: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch, others: str
) -> None:
    root = tmp_path / ROOT
    song = _song(root / "The Alders" / "coastlines.mp3", "c")
    _require_eligible(song)
    if files.entry_spelling(root / "THE ALDERS") is None:
        pytest.skip("Only a case-insensitive folder needs an intermediate name")
    pairs = [("song", song, song.with_name("Coastlines.mp3"))]
    if others == "one waiting":
        other = _song(root / "Incoming" / "piers.mp3", "p")
        pairs.append(("song", other, root / "The Alders" / "Piers.mp3"))
    number = _ids(pairs)
    operation_id = _interrupted(library, _plan(root, pairs), monkeypatch, "rename", count=1)
    (step,) = [name for name in os.listdir(song.parent) if "case-move" in name]
    summary = MoveWithoutCopy(library, projection=None).recover_pending()
    names = sorted(os.listdir(song.parent))
    if others == "none":
        assert summary.committed == (operation_id,)
        assert names == ["Coastlines.mp3"]
    else:
        assert summary.rolled_back == (operation_id,)
        assert names == ["coastlines.mp3"]
        assert _phases(library, operation_id)[-3:] == [
            "REVERSING",
            "MEMBER_RETURNED:0",
            "ROLLED_BACK",
        ]
    assert step not in names
    assert _at([song.parent / names[0]]) == number[:1]


def _partial(
    tmp_path: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, list[tuple[str, Path, Path]], str]:
    root, pairs = _album(tmp_path)
    operation_id = _interrupted(library, _plan(root, pairs), monkeypatch, "journal", count=2)
    return root, pairs, operation_id


def _left_for_attention(library: SessionFactory, operation_id: str, root: Path) -> None:
    before = _tree(root)
    mover = MoveWithoutCopy(library, projection=None)
    summary = mover.recover_pending()
    assert summary.attention == (operation_id,), summary
    assert _phases(library, operation_id)[-1] == "RECOVERY_REQUIRED"
    assert _tree(root) == before  # Nothing moved.
    assert mover.needing_attention() == (operation_id,)
    assert mover.recover_pending().examined == 0  # It waits for a person.


def test_both_places_leave_everything_for_attention(
    tmp_path: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, pairs, operation_id = _partial(tmp_path, library, monkeypatch)
    _kind, source, target = pairs[0]
    shutil.copyfile(target, source)  # Another file with the same bytes at the old name.
    _left_for_attention(library, operation_id, root)


def test_neither_place_leaves_everything_for_attention(
    tmp_path: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, pairs, operation_id = _partial(tmp_path, library, monkeypatch)
    aside = tmp_path / "aside.mp3"
    pairs[1][2].rename(aside)
    _left_for_attention(library, operation_id, root)
    assert aside.exists()


def test_changed_bytes_leave_everything_for_attention(
    tmp_path: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, pairs, operation_id = _partial(tmp_path, library, monkeypatch)
    moved = pairs[0][2]
    info = moved.stat()
    data = bytearray(moved.read_bytes())
    data[10] ^= 0x01
    moved.write_bytes(bytes(data))
    os.utime(moved, ns=(info.st_atime_ns, info.st_mtime_ns))
    _left_for_attention(library, operation_id, root)


def test_another_object_at_the_new_name_leaves_everything_for_attention(
    tmp_path: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, pairs, operation_id = _partial(tmp_path, library, monkeypatch)
    moved = pairs[1][2]
    aside = tmp_path / "aside.lrc"
    moved.rename(aside)
    _write(moved, b"[00:02.00]Another program's lyrics\n")  # Another object at the name.
    _left_for_attention(library, operation_id, root)


def test_an_occupied_return_path_stops_the_reversal(
    tmp_path: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    _root, pairs, operation_id = _partial(tmp_path, library, monkeypatch)
    blocker = _write(pairs[0][1], b"a new file where the song was")
    summary = MoveWithoutCopy(library, projection=None).recover_pending()
    assert summary.attention == (operation_id,)
    assert _phases(library, operation_id) == [
        "INTENT",
        "MEMBER_MOVED:0",
        "MEMBER_MOVED:1",
        "REVERSING",
        "MEMBER_RETURNED:1",
        "RECOVERY_REQUIRED",
    ]
    assert blocker.read_bytes() == b"a new file where the song was"
    assert pairs[0][2].exists()  # The song stays at its new name.
    assert pairs[1][1].exists()  # The lyrics went back before the stop.


def test_a_disconnected_drive_pauses_until_it_answers(
    tmp_path: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, _pairs, operation_id = _partial(tmp_path, library, monkeypatch)
    before = _tree(root)
    with monkeypatch.context() as patch:
        patch.setattr(availability, "accessible", lambda *_args, **_kwargs: False)
        summary = MoveWithoutCopy(library, projection=None).recover_pending()
    assert summary.waiting == (operation_id,) and summary.attention == ()
    assert _phases(library, operation_id) == ["INTENT", "MEMBER_MOVED:0", "MEMBER_MOVED:1"]
    assert _tree(root) == before
    # A drive that went away in the middle of the reads waits too.
    with monkeypatch.context() as patch:

        def away(_path: Path) -> None:
            raise TimeoutError("The network name is no longer available")

        patch.setattr(files, "entry_spelling", away)
        summary = MoveWithoutCopy(library, projection=None).recover_pending()
    assert summary.waiting == (operation_id,)
    assert MoveWithoutCopy(library, projection=None).recover_pending().rolled_back == (
        operation_id,
    )


def test_recovery_leaves_an_album_this_process_is_moving_alone(
    tmp_path: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, pairs = _album(tmp_path)
    plan = _plan(root, pairs)
    looked: list[int] = []
    append = MoveJournal.append

    def looking(self: Any, operation_id: str, kind: Any, **kwargs: Any) -> None:
        append(self, operation_id, kind, **kwargs)
        if kind == "MEMBER_MOVED":
            looked.append(MoveWithoutCopy(library, projection=None).recover_pending().examined)

    monkeypatch.setattr(MoveJournal, "append", looking)
    result = MoveWithoutCopy(library, projection=None).execute(plan, operation_id=uuid4().hex)
    assert result.outcome == "committed" and looked == [0, 0, 0, 0]


def test_a_journal_that_cannot_be_written_leaves_the_album_waiting(
    tmp_path: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.db.writer_lease import WriterLeaseUnavailableError

    root, pairs = _album(tmp_path)
    plan = _plan(root, pairs)
    append = MoveJournal.append

    def lease_lost(self: Any, operation_id: str, kind: Any, **kwargs: Any) -> None:
        if kind == "MEMBER_MOVED" and kwargs.get("ordinal") == 1:
            raise WriterLeaseUnavailableError("Another program holds the library now.")
        append(self, operation_id, kind, **kwargs)

    operation_id = uuid4().hex
    with monkeypatch.context() as patch:
        patch.setattr(MoveJournal, "append", lease_lost)
        result = MoveWithoutCopy(library, projection=None).execute(plan, operation_id=operation_id)
    assert result.outcome == "waiting"
    assert _phases(library, operation_id) == ["INTENT", "MEMBER_MOVED:0"]
    assert pairs[1][2].exists()  # Moved, not journaled: the next start proves it.
    summary = MoveWithoutCopy(library, projection=None).recover_pending()
    assert summary.rolled_back == (operation_id,)


# -- the Library and Undo -------------------------------------------------------------------------


def _seed(library: SessionFactory, root: Path, songs: list[Path]) -> None:
    from beatneat.db.repositories import InventoryRepository, RootRepository
    from beatneat.domain.scope import ScanRoot

    with library.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(path=root, recursive=True), available=True)
        inventory = InventoryRepository(session)
        for song in songs:
            info = song.stat()
            inventory.upsert_discovered_file(
                path=song, size_bytes=info.st_size, modified_time_ns=info.st_mtime_ns, status="ok"
            )


def _inventory_paths(library: SessionFactory) -> list[str]:
    with library() as session:
        return sorted(
            Path(row[0]).name for row in session.execute(text("SELECT path FROM inventory_records"))
        )


def test_the_library_follows_the_commit_and_the_undo(
    tmp_path: Path, library: SessionFactory
) -> None:
    root, pairs = _album(tmp_path)
    _seed(library, root, [source for kind, source, _target in pairs if kind == "song"])
    plan = _plan(root, pairs)
    mover = MoveWithoutCopy(library)
    operation_id = uuid4().hex
    assert mover.execute(plan, operation_id=operation_id).outcome == "committed"
    assert _inventory_paths(library) == ["01 - Coastlines.mp3", "02 - Piers.mp3"]
    assert mover.undo(operation_id, undo_id=uuid4().hex).outcome == "committed"
    assert _inventory_paths(library) == ["coastlines.mp3", "piers.mp3"]


def test_a_library_that_cannot_follow_sends_the_album_back(
    tmp_path: Path, library: SessionFactory
) -> None:
    root, pairs = _album(tmp_path)
    before = _tree(root)
    plan = _plan(root, pairs)  # The songs are not in the Library.
    operation_id = uuid4().hex
    result = MoveWithoutCopy(library).execute(plan, operation_id=operation_id)
    assert result.outcome == "rolled_back"
    assert _phases(library, operation_id)[-1] == "ROLLED_BACK"
    assert _tree(root) == before


def test_undo_names_a_song_changed_since_the_move_and_leaves_the_album(
    tmp_path: Path, library: SessionFactory
) -> None:
    root, pairs = _album(tmp_path)
    mover = MoveWithoutCopy(library, projection=None)
    operation_id = uuid4().hex
    assert mover.execute(_plan(root, pairs), operation_id=operation_id).outcome == "committed"
    piers = pairs[2][2]
    info = piers.stat()
    data = bytearray(piers.read_bytes())
    data[-1] ^= 0x01  # A tag edit after the move, even with the old time put back.
    piers.write_bytes(bytes(data))
    os.utime(piers, ns=(info.st_atime_ns, info.st_mtime_ns))
    before = _tree(root)
    check = mover.check_undo(operation_id)
    assert not check.ok
    assert [(p.ordinal, p.code, p.path) for p in check.problems] == [(2, "changed", piers)]
    assert "02 - Piers.mp3" in check.message
    undo_id = uuid4().hex
    result = mover.undo(operation_id, undo_id=undo_id)
    assert result.outcome == "refused"
    assert [p.path for p in result.problems] == [piers] and "02 - Piers.mp3" in result.message
    assert MoveJournal(library).load(undo_id) is None
    assert _tree(root) == before and not mover.is_undone(operation_id)


def test_undo_stops_at_a_taken_return_path(tmp_path: Path, library: SessionFactory) -> None:
    root, pairs = _album(tmp_path)
    mover = MoveWithoutCopy(library, projection=None)
    operation_id = uuid4().hex
    assert mover.execute(_plan(root, pairs), operation_id=operation_id).outcome == "committed"
    _write(pairs[3][1], b"a new cover in the old folder")
    check = mover.check_undo(operation_id)
    assert [(p.code, p.path) for p in check.problems] == [("occupied", pairs[3][1])]
    assert mover.undo(operation_id, undo_id=uuid4().hex).outcome == "refused"
    assert all(target.exists() for _kind, _source, target in pairs)


def test_an_undo_that_stopped_is_put_back_and_can_run_again(
    tmp_path: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, pairs = _album(tmp_path)
    before = _tree(root)
    mover = MoveWithoutCopy(library, projection=None)
    operation_id = uuid4().hex
    assert mover.execute(_plan(root, pairs), operation_id=operation_id).outcome == "committed"
    moved = _tree(root)
    undo_id = uuid4().hex
    with monkeypatch.context() as patch:
        _stop_after(patch, "journal", count=2)
        with pytest.raises(PowerLoss):
            mover.undo(operation_id, undo_id=undo_id)
    summary = mover.recover_pending()
    assert summary.rolled_back == (undo_id,)
    assert _tree(root) == moved and not mover.is_undone(operation_id)
    assert mover.check_undo(operation_id).ok
    assert mover.undo(operation_id, undo_id=uuid4().hex).outcome == "committed"
    assert _tree(root) == before


# -- Navidrome -------------------------------------------------------------------------------------


def test_a_navidrome_scan_waits_for_an_album_in_flight(
    tmp_path: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.unit.application.test_navidrome_scan_worker import _connection, _save
    from tests.unit.db.test_navidrome_scan_state import SCOPE

    from beatneat.db.navidrome_moves import incoming_move
    from beatneat.db.navidrome_scan_state import read_scan_snapshot, save_scan_result

    root, pairs = _album(tmp_path)
    _save(library, _connection(tmp_path))
    assert save_scan_result(
        library, read_scan_snapshot(library, SCOPE), proven_at=1000, proof_kind="quick"
    )
    album = str(pairs[0][2].parent)
    incoming = str(pairs[0][1].parent)

    def under(folder: str) -> Callable[[str], bool]:
        return lambda path: os.path.normcase(path).startswith(os.path.normcase(folder))

    asked: list[tuple[bool, bool, bool]] = []
    append = MoveJournal.append

    def scan_request(self: Any, operation_id: str, kind: Any, **kwargs: Any) -> None:
        append(self, operation_id, kind, **kwargs)
        if kind == "MEMBER_MOVED" and kwargs.get("ordinal") == 0:
            opened = read_scan_snapshot(library, SCOPE)
            asked.append(
                (
                    incoming_move(library, opened, under(album)),
                    incoming_move(library, opened, under(incoming)),
                    incoming_move(library, opened, under(str(tmp_path / "Other"))),
                )
            )

    monkeypatch.setattr(MoveJournal, "append", scan_request)
    result = MoveWithoutCopy(library, projection=None).execute(
        _plan(root, pairs), operation_id=uuid4().hex
    )
    assert result.outcome == "committed"
    assert asked == [(True, True, False)]
    finished = read_scan_snapshot(library, SCOPE)
    assert not incoming_move(library, finished, under(album))


@pytest.mark.parametrize(("step", "reads"), [("journal", 0), ("rename", 1)])
def test_recovery_reads_only_a_file_whose_identity_is_uncertain(
    tmp_path: Path,
    library: SessionFactory,
    monkeypatch: pytest.MonkeyPatch,
    step: str,
    reads: int,
) -> None:
    """Journaled change times prove the files without a read. A file moved but not yet
    journaled has no known change time at its new name: it alone is read."""
    root, pairs = _album(tmp_path)
    before = _tree(root)
    operation_id = _interrupted(library, _plan(root, pairs), monkeypatch, step, count=2)
    counted: list[int] = []
    real = moves.files.descriptor_digest

    def counting(fd: int, path: Path, **kwargs: Any) -> Any:
        counted.append(fd)
        return real(fd, path, **kwargs)

    monkeypatch.setattr(moves.files, "descriptor_digest", counting)
    summary = MoveWithoutCopy(library, projection=None).recover_pending()
    assert summary.rolled_back == (operation_id,)
    assert len(counted) == reads
    assert _tree(root) == before


def test_the_start_recovers_album_moves_with_the_other_journals(
    tmp_path: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.transaction_recovery import recover_media_transactions

    root, pairs = _album(tmp_path)
    before = _tree(root)
    operation_id = _interrupted(library, _plan(root, pairs), monkeypatch, "journal", count=1)
    summary = recover_media_transactions(library)
    assert summary.album_moves_examined == 1
    assert summary.album_moves_attention == () and summary.album_moves_waiting == ()
    assert _phases(library, operation_id)[-1] == "ROLLED_BACK"
    assert _tree(root) == before


@pytest.mark.parametrize("where", ["moved", "not_moved"])
def test_an_attribute_change_before_recovery_is_proved_by_one_read(
    tmp_path: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    root, pairs = _album(tmp_path)
    before = _tree(root)
    operation_id = _interrupted(library, _plan(root, pairs), monkeypatch, "journal", count=2)
    # Members 0 and 1 moved and were journaled; 2 and 3 are still at their old names.
    _change_attributes(pairs[0][2] if where == "moved" else pairs[2][1])
    counted: list[int] = []
    real = moves.files.descriptor_digest

    def counting(fd: int, path: Path, **kwargs: Any) -> Any:
        counted.append(fd)
        return real(fd, path, **kwargs)

    monkeypatch.setattr(moves.files, "descriptor_digest", counting)
    summary = MoveWithoutCopy(library, projection=None).recover_pending()
    assert summary.rolled_back == (operation_id,), summary
    assert len(counted) == 1
    assert _tree(root) == before
