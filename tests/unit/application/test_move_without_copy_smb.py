"""Moving an album on an SMB share: one share is one volume, a rename by handle is the server's
own, and another share (even of the same folder) is refused, never copied.

Runs only with ``BEATNEAT_TEST_SMB_FOLDER`` set to a UNC folder the test may use, such as a
loopback share of a local folder. ``BEATNEAT_TEST_SMB_OTHER_SHARE`` optionally names the same
folder through another share of the same server. Each test works in its own new subfolder,
with synthetic files only, and removes it.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from tests.unit.application.test_move_without_copy import _phases, _plan, _song, _tree, _write

from beatneat.application import exact_files
from beatneat.application import move_without_copy as moves
from beatneat.application.move_without_copy import (
    AlbumMovePlan,
    MoveMember,
    MoveWithoutCopy,
    capture_member_quick,
    check_eligibility,
)
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.filesystem import file_identity as files

_SHARE = os.environ.get("BEATNEAT_TEST_SMB_FOLDER", "")
_OTHER = os.environ.get("BEATNEAT_TEST_SMB_OTHER_SHARE", "")

pytestmark = pytest.mark.skipif(
    os.name != "nt" or not _SHARE.startswith("\\\\"),
    reason="needs BEATNEAT_TEST_SMB_FOLDER, a UNC folder on Windows",
)


@pytest.fixture
def share() -> Iterator[Path]:
    folder = Path(_SHARE) / f"test-{uuid4().hex[:12]}"
    folder.mkdir()
    try:
        yield folder
    finally:
        shutil.rmtree(folder)


@pytest.fixture(params=["id128", "index64"])
def id_source(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> str:
    """``index64``: FILE_ID_INFO answers error 87, as a Samba share does."""
    if request.param == "index64":
        monkeypatch.setattr(files, "_id128", lambda _handle: None)
    return str(request.param)


@pytest.fixture
def library(tmp_path: Path) -> Iterator[SessionFactory]:
    engine = create_database(tmp_path / "library.sqlite3")
    try:
        yield create_session_factory(engine)
    finally:
        engine.dispose()


def _album(share: Path) -> list[tuple[str, Path, Path]]:
    incoming = share / "Incoming"
    album = share / "The Alders" / "Coastlines"
    _song(incoming / "coastlines.mp3", "c")
    _song(incoming / "piers.mp3", "p")
    _write(incoming / "folder.jpg", b"\xff\xd8\xff" + b"j" * 512)
    _song(album.parent / "coastlines.mp3", "x")
    return [
        ("song", incoming / "coastlines.mp3", album / "01 - Coastlines.mp3"),
        ("song", incoming / "piers.mp3", album / "02 - Piers.mp3"),
        ("folder_file", incoming / "folder.jpg", album / "folder.jpg"),
        ("song", album.parent / "coastlines.mp3", album.parent / "Coastlines.mp3"),
    ]


def test_the_share_is_one_volume_with_numbers_that_survive_a_rename(
    share: Path, id_source: str
) -> None:
    song = _song(share / "a.mp3", "a")
    facts = files.path_facts(song)
    assert facts is not None and facts.volume.remote
    assert facts.file_id.startswith(f"{id_source}:") and facts.stable_id
    assert facts.volume.name.casefold() == Path(_SHARE).anchor.rstrip("\\").casefold()
    assert files.path_facts(song) == facts  # A second fresh open says the same.
    folder = files.path_facts(share)
    assert folder is not None and folder.directory and folder.volume.same(facts.volume)
    assert check_eligibility(song, share / "Coastlines" / "a.mp3") is None
    from beatneat.application import filesystem_safety as safety

    fd = safety.open_for_change(song, delete=True, share_delete=False)
    try:
        (share / "Coastlines").mkdir()
        exact_files._rename_handle(fd, share / "Coastlines" / "A.mp3")
    finally:
        os.close(fd)
    moved = files.path_facts(share / "Coastlines" / "A.mp3")
    assert moved is not None and moved.same_object(facts) and moved.volume.same(facts.volume)
    assert (moved.size, moved.modified_ns) == (facts.size, facts.modified_ns)
    assert files.path_facts(song) is None


def test_an_album_moves_on_the_share_and_back_with_one_read_each(
    share: Path, id_source: str, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    pairs = _album(share)
    before = _tree(share)
    numbers = [files.path_facts(source).file_id for _kind, source, _target in pairs]  # type: ignore[union-attr]
    assert all(number.startswith(f"{id_source}:") for number in numbers)
    plan = _plan(share, pairs)
    reads: list[int] = []
    real = moves.files.descriptor_digest

    def counting(fd: int, path: Path, **kwargs: Any) -> Any:
        reads.append(fd)
        return real(fd, path, **kwargs)

    monkeypatch.setattr(moves.files, "descriptor_digest", counting)
    mover = MoveWithoutCopy(library, projection=None)
    operation_id = uuid4().hex
    result = mover.execute(plan, operation_id=operation_id)
    assert result.outcome == "committed", result
    assert len(reads) == len(pairs)  # One read each at the move, none after a rename.
    assert len(_tree(share)) == len(before)  # No copy anywhere.
    assert [files.path_facts(target).file_id for _k, _s, target in pairs] == numbers  # type: ignore[union-attr]
    assert sorted(os.listdir(share / "The Alders")) == ["Coastlines", "Coastlines.mp3"]
    assert mover.check_undo(operation_id).ok
    reads.clear()
    assert mover.undo(operation_id, undo_id=uuid4().hex).outcome == "committed"
    assert len(reads) == len(pairs)  # Undo reads each file once against the move's hash.
    assert _tree(share) == before
    assert [files.path_facts(source).file_id for _k, source, _t in pairs] == numbers  # type: ignore[union-attr]


def test_another_share_or_a_local_folder_is_refused_and_never_copied(
    share: Path, library: SessionFactory, tmp_path: Path
) -> None:
    song = _song(share / "a.mp3", "a")
    original = song.read_bytes()
    # A local folder, and the very same folder through another share of the same server.
    elsewhere = [tmp_path, *([Path(_OTHER) / share.name] if _OTHER else [])]
    for folder in elsewhere:
        refused = check_eligibility(song, folder / "b.mp3")
        assert refused is not None and refused.reason == "different_volume"
    # The system itself refuses a rename by handle across shares: it never copies.
    from beatneat.application import filesystem_safety as safety

    for folder in elsewhere:
        fd = safety.open_for_change(song, delete=True, share_delete=False)
        try:
            with pytest.raises(OSError) as refused_rename:
                exact_files._rename_handle(fd, folder / f"never-{uuid4().hex}.mp3")
            assert getattr(refused_rename.value, "winerror", None) == 17  # NOT_SAME_DEVICE
        finally:
            os.close(fd)
        assert song.read_bytes() == original
        assert not any(folder.glob("never-*.mp3"))
    # A forged plan that names another share stops before its intent.
    member = capture_member_quick("song", song, share / "Coastlines" / "a.mp3", ordinal=0)
    assert isinstance(member, MoveMember)
    forged = AlbumMovePlan("x", share, (replace(member, target=elsewhere[0] / "b.mp3"),))
    result = MoveWithoutCopy(library, projection=None).execute(forged, operation_id=uuid4().hex)
    assert result.outcome == "refused" and result.problems[0].code == "outside_library"
    assert song.read_bytes() == original


def test_a_lost_connection_leaves_the_album_waiting_then_recovery_puts_it_back(
    share: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    pairs = _album(share)[:3]
    before = _tree(share)
    plan = _plan(share, pairs)
    real = exact_files._rename_handle
    calls = {"n": 0}

    def network_gone(fd: int, target: Path) -> None:
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError(None, "The specified network name is no longer available", None, 64)
        real(fd, target)

    operation_id = uuid4().hex
    with monkeypatch.context() as patch:
        patch.setattr(moves.exact_files, "_rename_handle", network_gone)
        result = MoveWithoutCopy(library, projection=None).execute(plan, operation_id=operation_id)
    assert result.outcome == "waiting"
    assert _phases(library, operation_id) == ["INTENT", "MEMBER_MOVED:0"]
    summary = MoveWithoutCopy(library, projection=None).recover_pending()
    assert summary.rolled_back == (operation_id,)
    assert _tree(share) == before


def test_a_handle_the_server_closed_sends_the_album_back(
    share: Path, library: SessionFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Stand-in: the second file's handle is no longer valid (ERROR_INVALID_HANDLE). Closing
    the real descriptor could hand its number to another file mid-test, so it is simulated."""
    pairs = _album(share)[:3]
    before = _tree(share)
    plan = _plan(share, pairs)
    real = exact_files._rename_handle
    calls = {"n": 0}

    def closed(fd: int, target: Path) -> None:
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError(None, "The handle is invalid", None, 6)
        real(fd, target)

    monkeypatch.setattr(moves.exact_files, "_rename_handle", closed)
    operation_id = uuid4().hex
    result = MoveWithoutCopy(library, projection=None).execute(plan, operation_id=operation_id)
    assert result.outcome == "rolled_back", result
    assert _phases(library, operation_id)[-1] == "ROLLED_BACK"
    assert _tree(share) == before
