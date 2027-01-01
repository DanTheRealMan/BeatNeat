"""File IDs can be missing or change on an otherwise stable share."""

from __future__ import annotations

import hashlib
import itertools
import os
import stat
from pathlib import Path
from typing import Any

import pytest

from beatneat.application import exact_files as exact
from beatneat.application import metadata_mutation as mutation


def _proof(data: bytes) -> exact.Content:
    return len(data), hashlib.sha256(data).hexdigest()


def _id_reports(patch: pytest.MonkeyPatch, mode: str) -> None:
    reports = itertools.count(1000)

    def wrap(original: Any) -> Any:
        def report(*args: Any, **kwargs: Any) -> os.stat_result:
            info = original(*args, **kwargs)
            if not stat.S_ISREG(info.st_mode):
                return info
            fields = {k: getattr(info, k) for k in dir(info) if k.startswith("st_")}
            values = list(info)
            values[1] = fields["st_ino"] = 0 if mode == "missing" else next(reports)
            return os.stat_result(values, fields)

        return report

    for name in ("stat", "lstat", "fstat"):
        patch.setattr(os, name, wrap(getattr(os, name)))


@pytest.mark.parametrize("mode", ["missing", "changing"])
@pytest.mark.parametrize("operation", ["replace", "move", "retire", "read", "copy", "recycle"])
def test_proven_file_can_change_with_unhelpful_ids(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str, operation: str
) -> None:
    path, other = tmp_path / "one.mp3", tmp_path / "two.mp3"
    path.write_bytes(b"original")
    expected = _proof(b"original")
    approved = path.stat()
    with monkeypatch.context() as patch:
        _id_reports(patch, mode)
        if operation == "replace":
            other.write_bytes(b"incoming")
            exact.replace(
                other,
                path,
                current=expected,
                incoming=_proof(b"incoming"),
            )
            assert path.read_bytes() == b"incoming" and not other.exists()
        elif operation == "move":
            exact.move(path, other, expected, approved=approved)
            assert other.read_bytes() == b"original" and not path.exists()
        elif operation == "retire":
            exact.retire(path, expected, approved=approved)
            assert not path.exists()
        elif operation == "read":
            assert exact.content(mutation.capture_file_identity(path)) == expected
        elif operation == "copy":
            mutation._copy_from_stable_handle(path, other)
            assert path.read_bytes() == other.read_bytes() == b"original"
        else:
            exact.recycle(
                path, lambda name: Path(name).unlink(), approved=approved, expected=expected
            )
            assert not path.exists()


@pytest.mark.parametrize("mode", ["missing", "changing"])
@pytest.mark.parametrize("operation", ["move", "retire", "replace", "recycle"])
def test_wrong_bytes_with_same_size_and_time_stay_in_place(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str, operation: str
) -> None:
    path, target = tmp_path / "one.mp3", tmp_path / "target.mp3"
    path.write_bytes(b"original")
    expected, approved = _proof(b"original"), path.stat()
    path.write_bytes(b"new save")
    os.utime(path, ns=(approved.st_atime_ns, approved.st_mtime_ns))
    with monkeypatch.context() as patch:
        _id_reports(patch, mode)
        with pytest.raises(exact.Changed):
            if operation == "move":
                exact.move(path, target, expected, approved=approved)
            elif operation == "retire":
                exact.retire(path, expected, approved=approved)
            elif operation == "replace":
                target.write_bytes(b"incoming")
                exact.replace(target, path, current=expected, incoming=_proof(b"incoming"))
            else:
                exact.recycle(
                    path, lambda _: pytest.fail("removed"), approved=approved, expected=expected
                )
    assert path.read_bytes() == b"new save"
    if operation == "replace":
        assert target.read_bytes() == b"incoming"
    else:
        assert not target.exists()


@pytest.mark.parametrize("same", [False, True])
def test_after_a_replace_the_final_bytes_decide(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, same: bool
) -> None:
    song, stage, saved = tmp_path / "song.mp3", tmp_path / "stage", tmp_path / "saved"
    song.write_bytes(b"original")
    stage.write_bytes(b"incoming")
    replace = os.replace

    def renumber(old: Path, new: Path) -> None:
        replace(old, new)
        new.rename(saved)
        new.write_bytes(b"incoming" if same else b"new save")

    monkeypatch.setattr(os, "replace", renumber)
    if same:
        exact.replace(stage, song, current=_proof(b"original"), incoming=_proof(b"incoming"))
    else:
        with pytest.raises(exact.Changed):
            exact.replace(stage, song, current=_proof(b"original"), incoming=_proof(b"incoming"))
    assert saved.read_bytes() == b"incoming"
    assert song.read_bytes() == (b"incoming" if same else b"new save")


def test_normal_drive_uses_only_the_two_required_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    song, stage = tmp_path / "song.mp3", tmp_path / "stage"
    song.write_bytes(b"original")
    stage.write_bytes(b"incoming")
    read = exact.descriptor_content
    reads = []

    def counted(fd: int, **kwargs: Any) -> exact.Content:
        reads.append(fd)
        return read(fd, **kwargs)

    monkeypatch.setattr(exact, "descriptor_content", counted)
    exact.replace(stage, song, current=_proof(b"original"), incoming=_proof(b"incoming"))
    assert len(reads) == 2
    assert song.read_bytes() == b"incoming"


@pytest.mark.parametrize("mode", ["missing", "changing"])
@pytest.mark.parametrize("interfere", [False, True])
def test_retirement_rechecks_the_private_copy_without_file_numbers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str, interfere: bool
) -> None:
    """Exercise the POSIX retirement step on real files, even on Windows."""
    from beatneat.application import recovery_retirement as retirement

    song = tmp_path / "song"
    song.write_bytes(b"approved")
    folder = tmp_path / "private"
    folder.mkdir()
    hidden = folder / "song"

    class Entry:
        directory = None

        def __init__(self, path: Path) -> None:
            self.name = path

        def stat(self) -> os.stat_result:
            if os.name != "nt":
                return self.name.lstat()
            # Windows lstat has the creation time, fstat the change time. POSIX agrees.
            opened = self.open_read()
            try:
                return os.fstat(opened)
            finally:
                os.close(opened)

        def open_read(self) -> exact.Opened:
            # POSIX lets a program unlink or rename a file that is open.
            return exact.Opened(
                exact.safety.open_for_change(self.name, delete=False, share_delete=True)
            )

        def absent(self) -> bool:
            return not self.name.exists()

        def require_private(self) -> None:
            assert self.name == hidden

        def move_to(self, other: Entry) -> None:
            assert other.absent()
            self.name.rename(other.name)
            if interfere and other.name == hidden:
                hidden.rename(folder / "saved")
                hidden.write_bytes(b"new save")

    with monkeypatch.context() as patch:
        _id_reports(patch, mode)
        patch.setattr(retirement, "_private", lambda _: True)
        patch.setattr(retirement, "_bound", lambda *args, **kwargs: True)
        fd = exact.Opened(exact.safety.open_for_change(song, delete=False, share_delete=True))
        try:
            result = retirement._retire(
                fd,
                song,
                Entry(song),
                Entry(hidden),
                folder,
                lambda current: exact.descriptor_content(current) == _proof(b"approved"),
                lambda: pytest.fail("An exclusive move keeps the original open"),
                lambda: pytest.fail("The caller's own open file stays open"),
            )
        finally:
            os.close(fd)
    assert result is not interfere
    assert not hidden.exists()
    if interfere:
        assert song.read_bytes() == b"new save"
        assert (folder / "saved").read_bytes() == b"approved"
    else:
        assert not song.exists()


@pytest.mark.parametrize("mode", ["missing", "changing"])
def test_real_posix_retirement_with_unstable_regular_file_ids(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    if os.name == "nt":
        pytest.skip("Native POSIX directory descriptors")
    from beatneat.application import recovery_retirement as retirement

    song = tmp_path / "song"
    song.write_bytes(b"approved")
    _id_reports(monkeypatch, mode)
    assert retirement.retire_posix_copy(
        song, lambda fd: exact.descriptor_content(fd) == _proof(b"approved")
    )
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("mode", ["missing", "changing"])
def test_repair_link_verifies_bytes_even_when_the_names_have_different_numbers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    from tests.unit.automation.test_v092_repair_publication import _posix, _swap

    from beatneat.automation import recovery_transaction as recovery

    swap = _swap(tmp_path)
    _posix(monkeypatch)
    _id_reports(monkeypatch, mode)
    recovery.take_off(swap)
    recovery.give_back(swap)
    assert swap.place.read_bytes() == b"old"


@pytest.mark.parametrize("mode", ["missing", "changing"])
def test_posix_undo_copy_can_publish_on_a_share_without_a_reliable_number(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    from tests.unit.application.test_v092_exact_move import _Drive

    source = tmp_path / "backup.mp3"
    destination = tmp_path / "restore.mp3"
    data = b"the backed up file"
    source.write_bytes(data)
    with monkeypatch.context() as patch:
        _id_reports(patch, mode)
        patch.setattr(mutation, "os", _Drive())
        mutation._durable_copy(source, destination)
    assert source.read_bytes() == destination.read_bytes() == data
    assert set(tmp_path.iterdir()) == {source, destination}


@pytest.mark.parametrize("mode", ["missing", "changing"])
def test_identity_does_not_hash_both_files_before_its_own_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    source = tmp_path / "track.mp3"
    source.write_bytes(b"one track")
    count = 0
    real = hashlib.sha256
    file_digest = hashlib.file_digest

    def streamed(*args: Any, **kwargs: Any) -> Any:
        nonlocal count
        count += 1
        return file_digest(*args, **kwargs)

    def digest(*args: Any, **kwargs: Any) -> Any:
        nonlocal count
        count += 1
        return real(*args, **kwargs)

    with monkeypatch.context() as patch:
        _id_reports(patch, mode)
        patch.setattr(hashlib, "sha256", digest)
        patch.setattr(hashlib, "file_digest", streamed)
        identity = mutation.capture_file_identity(source)
    assert exact.content(identity) == _proof(source.read_bytes())
    assert 1 <= count <= 2


def test_apply_preserves_a_file_that_already_occupies_its_stage(tmp_path: Path) -> None:
    from tests.unit.application import test_v0865_apply_safety as tags

    store, manifest, source = tags._in_place_manifest(tmp_path, "occupied")
    original = source.read_bytes()
    stage = manifest.staging_path
    stage.parent.mkdir(parents=True, exist_ok=True)
    stage.write_bytes(b"someone else created this")
    with pytest.raises(mutation.MetadataMutationError):
        tags._apply(store, manifest)
    assert source.read_bytes() == original
    assert stage.read_bytes() == b"someone else created this"


@pytest.mark.skipif(
    os.name != "nt", reason="Windows opens the file without write or delete sharing"
)
@pytest.mark.parametrize("mode", ["missing", "changing"])
def test_holding_a_file_spares_no_last_look(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    source = tmp_path / "track.mp3"
    data = b"one track"
    source.write_bytes(data)
    count = 0
    stream = exact.descriptor_content

    def read(fd: int, **options: Any) -> exact.Content:
        nonlocal count
        count += 1
        return stream(fd, **options)

    with monkeypatch.context() as patch:
        _id_reports(patch, mode)
        patch.setattr(exact, "descriptor_content", read)
        with exact.hold(source, _proof(data)) as opened:
            for looks in (2, 3):
                opened.check()
                assert count == looks


@pytest.mark.parametrize("mode", ["missing", "changing"])
def test_same_stamp_at_the_wrong_open_name_does_not_prove_the_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    old, named = tmp_path / "open.mp3", tmp_path / "name.mp3"
    old.write_bytes(b"original")
    named.write_bytes(b"outsider")
    at = old.stat().st_mtime_ns
    os.utime(named, ns=(at, at))
    with monkeypatch.context() as patch, old.open("rb") as stream:
        _id_reports(patch, mode)
        with pytest.raises(mutation.MetadataMutationError):
            mutation._identity_from_open_handle(named, exact.Opened(stream.fileno()))
    assert named.read_bytes() == b"outsider"


@pytest.mark.parametrize("mode", ["missing", "changing"])
def test_undo_copy_on_a_share_without_any_move_that_keeps_other_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    """Neither a hard link nor an exclusive rename. Apply in place works there, so Undo has to."""
    source, destination = tmp_path / "backup.mp3", tmp_path / "restore.mp3"
    data = b"the backed up file"
    source.write_bytes(data)

    def refuse(*args: Any, **kwargs: Any) -> None:
        raise exact.NoSafeMove("This folder cannot move the file.")

    with monkeypatch.context() as patch:
        _id_reports(patch, mode)
        patch.setattr(exact, "move", refuse)
        mutation._durable_copy(source, destination)
        assert destination.read_bytes() == data
        assert set(tmp_path.iterdir()) == {source, destination}
        destination.write_bytes(b"someone else's file")
        with pytest.raises(FileExistsError):
            mutation._durable_copy(source, destination)
    assert destination.read_bytes() == b"someone else's file"


@pytest.mark.skipif(os.name == "nt", reason="Windows always has a move that keeps other files")
@pytest.mark.parametrize("mode", ["missing", "changing"])
def test_undo_of_tags_on_a_share_without_any_move_that_keeps_other_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    import errno

    from tests.unit.application import test_v0865_apply_safety as tags

    from beatneat.filesystem import no_replace

    store, manifest, source = tags._in_place_manifest(tmp_path, "no-moves")
    original = source.read_bytes()

    def refuse(*args: Any, **kwargs: Any) -> None:
        raise OSError(errno.EINVAL, "not supported")

    with monkeypatch.context() as patch:
        _id_reports(patch, mode)
        patch.setattr(no_replace, "move_posix", refuse)
        patch.setattr(os, "link", refuse)
        receipt = tags._apply(store, manifest)
        assert source.read_bytes() != original
        tags._complete_projection(store, receipt.operation_id)
        mutation.MetadataMutationExecutor(event_store=store).undo(receipt)
    assert source.read_bytes() == original
    assert [path.name for path in source.parent.iterdir()] == [source.name]


@pytest.mark.parametrize("mode", ["missing", "changing"])
def test_a_read_by_name_notices_an_exchange_at_its_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    """The other file has the same size and time. Only its own third time gives it away."""
    import time

    song, other = tmp_path / "song.mp3", tmp_path / "other.mp3"
    song.write_bytes(b"original")
    time.sleep(0.05)
    other.write_bytes(b"outsider")
    at = song.stat().st_mtime_ns
    os.utime(other, ns=(at, at))
    read = exact.descriptor_content

    def exchange(fd: int, **options: Any) -> exact.Content:
        result = read(fd, **options)
        os.rename(song, tmp_path / "saved.mp3")
        os.rename(other, song)
        return result

    with monkeypatch.context() as patch:
        _id_reports(patch, mode)
        patch.setattr(exact, "descriptor_content", exchange)
        with pytest.raises(exact.Changed):
            exact.named_content(song)
    assert song.read_bytes() == b"outsider"


@pytest.mark.parametrize("mode", ["missing", "changing"])
def test_an_open_file_counts_for_its_name_only_while_it_has_that_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    """Everything else agrees, as for two files made within one step of the drive's clock."""
    song = tmp_path / "song.mp3"
    song.write_bytes(b"original")
    with monkeypatch.context() as patch:
        _id_reports(patch, mode)
        patch.setattr(exact, "marks", lambda info: (info.st_size, 0, 0))
        patch.setattr(exact, "named_content", lambda path: (0, "the bytes were read"))
        fd = exact.Opened(exact.safety.open_for_change(song, delete=False, share_delete=True))
        try:
            known = exact._system_name(fd) is not None
            assert exact.bound(song, fd, data=_proof(b"original")) is known
            song.rename(tmp_path / "saved.mp3")
            song.write_bytes(b"outsider")
            assert not exact.bound(song, fd, data=_proof(b"original"))
        finally:
            os.close(fd)
