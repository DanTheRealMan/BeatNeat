"""Linux and macOS recovery must not unlink a competing writer's file."""

import errno
import hashlib
import os
import sys
from pathlib import Path

import pytest
from tests.unit.application.test_review_0867w_no_links import no_hard_links

from beatneat.application import recovery_retirement
from beatneat.application.filesystem_safety import remove_verified_file_by_handle
from beatneat.filesystem import no_replace

__all__ = ["no_hard_links"]

pytestmark = pytest.mark.skipif(
    sys.platform not in {"linux", "darwin"}, reason="POSIX private retirement"
)


def _holds(descriptor):
    os.lseek(descriptor, 0, os.SEEK_SET)
    return os.read(descriptor, 100) == b"ours"


def _only_exclusive_copy(monkeypatch, no_hard_links):
    def unsupported(*_args, **_kwargs):
        raise OSError(errno.ENOSYS, "No exclusive rename")

    monkeypatch.setattr(no_replace, "move_posix", unsupported)
    monkeypatch.setattr(recovery_retirement, "os", no_hard_links)


def test_the_verified_descriptor_stays_open_without_a_proc_mount(tmp_path, monkeypatch):
    original_stat = Path.stat

    def without_proc(path, **kwargs):
        if path.is_relative_to("/proc"):
            raise FileNotFoundError(errno.ENOENT, "No proc mount", path)
        return original_stat(path, **kwargs)

    monkeypatch.setattr(Path, "stat", without_proc)
    path = tmp_path / "stage"
    path.write_bytes(b"ours")
    original = path.stat()
    checks = []

    def verify(descriptor):
        assert os.path.samestat(original, os.fstat(descriptor))
        checks.append(path.exists())
        return _holds(descriptor)

    assert remove_verified_file_by_handle(path, verify)
    assert checks == [True, False]
    assert not list(tmp_path.iterdir())


def test_a_new_file_with_the_same_bytes_is_not_the_file_we_opened(tmp_path):
    path = tmp_path / "stage"
    path.write_bytes(b"ours")
    newcomer = tmp_path / "incoming"
    newcomer.write_bytes(b"ours")
    expected = newcomer.stat()

    def compete(descriptor):
        newcomer.replace(path)
        return _holds(descriptor)

    assert not remove_verified_file_by_handle(path, compete)
    assert os.path.samestat(expected, path.lstat())
    assert path.read_bytes() == b"ours"


@pytest.mark.parametrize("same_bytes", [False, True])
def test_a_substitution_during_the_move_is_returned_intact(tmp_path, monkeypatch, same_bytes):
    path = tmp_path / "stage"
    path.write_bytes(b"ours")
    newcomer = tmp_path / "incoming"
    content = b"ours" if same_bytes else b"other"
    newcomer.write_bytes(content)
    expected = newcomer.stat()
    move = no_replace.move_posix

    def compete(*args, **kwargs):
        if newcomer.exists():
            newcomer.replace(path)
        return move(*args, **kwargs)

    monkeypatch.setattr(no_replace, "move_posix", compete)
    assert not remove_verified_file_by_handle(path, _holds)
    assert os.path.samestat(expected, path.lstat())
    assert path.read_bytes() == content
    assert list(tmp_path.iterdir()) == [path]


def test_a_writer_that_kept_the_file_open_gets_its_changed_bytes_back(tmp_path):
    path = tmp_path / "stage"
    path.write_bytes(b"ours")
    with path.open("r+b") as writer:

        def change(descriptor):
            if not path.exists():
                writer.write(b"new!")
                writer.flush()
            return _holds(descriptor)

        assert not remove_verified_file_by_handle(path, change)
    assert path.read_bytes() == b"new!"
    assert list(tmp_path.iterdir()) == [path]


def test_an_occupied_original_name_preserves_and_names_the_held_file(tmp_path):
    path = tmp_path / "stage"
    path.write_bytes(b"ours")

    def compete(descriptor):
        if not path.exists():
            path.write_bytes(b"other")
        return _holds(descriptor)

    with pytest.raises(OSError) as error:
        remove_verified_file_by_handle(path, compete)
    assert path.read_bytes() == b"other"
    (kept,) = tmp_path.glob("*/stage")
    assert kept.read_bytes() == b"ours"
    assert str(kept) in str(error.value)


@pytest.mark.parametrize("change", [False, True])
def test_the_mount_needs_no_hard_links_or_exclusive_rename(
    tmp_path, monkeypatch, no_hard_links, change
):
    path = tmp_path / "stage"
    path.write_bytes(b"ours")

    _only_exclusive_copy(monkeypatch, no_hard_links)
    with path.open("r+b") as writer:

        def verify(descriptor):
            if change and not path.exists():
                writer.write(b"new!")
                writer.flush()
            return _holds(descriptor)

        assert remove_verified_file_by_handle(path, verify) is not change
    if change:
        assert path.read_bytes() == b"new!"
    else:
        assert not list(tmp_path.iterdir())


def test_links_and_non_regular_files_never_reach_the_verifier(tmp_path):
    real = tmp_path / "song"
    real.write_bytes(b"ours")
    link = tmp_path / "link"
    link.symlink_to(real)
    for path in (link, tmp_path, tmp_path / "absent"):
        assert not remove_verified_file_by_handle(path, lambda _: pytest.fail("not a file"))
    assert link.is_symlink()
    assert real.read_bytes() == b"ours"


@pytest.mark.parametrize("directory", ["shared", "private"])
@pytest.mark.parametrize("fallback", [False, True])
def test_a_reused_directory_name_cannot_redirect_retirement_or_return(
    tmp_path, monkeypatch, no_hard_links, directory, fallback
):
    parent = tmp_path / "shared"
    parent.mkdir()
    path = parent / "stage"
    path.write_bytes(b"ours")
    moved = tmp_path / "moved"
    outsider = None

    if fallback:
        _only_exclusive_copy(monkeypatch, no_hard_links)

    def replace_directory(descriptor):
        nonlocal outsider
        if not path.exists():
            folder = parent if directory == "shared" else next(parent.glob(".beatneat-recovery-*"))
            folder.rename(moved)
            folder.mkdir()
            outsider = folder / "stage"
            outsider.write_bytes(b"other")
        return _holds(descriptor)

    assert not remove_verified_file_by_handle(path, replace_directory)
    assert outsider.read_bytes() == b"other"
    original = moved / "stage" if directory == "shared" else path
    assert original.read_bytes() == b"ours"


def test_an_exclusive_return_rechecks_both_names_after_copying(
    tmp_path, monkeypatch, no_hard_links
):
    path = tmp_path / "stage"
    path.write_bytes(b"ours")
    incoming = tmp_path / "incoming"
    incoming.write_bytes(b"other")

    def compete(descriptor):
        os.fsync(descriptor)
        incoming.replace(path)

    _only_exclusive_copy(monkeypatch, no_hard_links)
    monkeypatch.setattr(no_hard_links, "fsync", compete)
    with pytest.raises(OSError) as error:
        remove_verified_file_by_handle(path, lambda fd: path.exists() and _holds(fd))
    assert path.read_bytes() == b"other"
    (kept,) = tmp_path.glob("*/stage")
    assert kept.read_bytes() == b"ours"
    assert str(kept) in str(error.value)


def test_a_same_inode_write_after_the_digest_keeps_the_held_copy(
    tmp_path, monkeypatch, no_hard_links
):
    path = tmp_path / "stage"
    path.write_bytes(b"ours")
    digest = hashlib.file_digest

    def write_after_read(stream, algorithm):
        result = digest(stream, algorithm)
        if stream.writable():
            path.write_bytes(b"new!")
            os.utime(path, ns=(1_000_000_000, 1_000_000_000))
            assert os.path.samestat(os.fstat(stream.fileno()), path.stat())
        return result

    _only_exclusive_copy(monkeypatch, no_hard_links)
    monkeypatch.setattr(hashlib, "file_digest", write_after_read)
    with pytest.raises(OSError) as error:
        remove_verified_file_by_handle(path, lambda fd: path.exists() and _holds(fd))
    assert path.read_bytes() == b"new!"
    (kept,) = tmp_path.glob("*/stage")
    assert kept.read_bytes() == b"ours"
    assert str(kept) in str(error.value)


def test_a_moved_parent_cannot_direct_a_person_to_someone_elses_file(tmp_path):
    folder = tmp_path / "shared"
    folder.mkdir()
    path = folder / "stage"
    path.write_bytes(b"ours")
    moved = tmp_path / "moved"

    def occupy(descriptor):
        if not path.exists():
            folder.rename(moved)
            folder.mkdir()
            path.write_bytes(b"unrelated")
            (moved / "stage").write_bytes(b"other")
        return _holds(descriptor)

    with pytest.raises(OSError) as error:
        remove_verified_file_by_handle(path, occupy)
    (kept,) = moved.glob("*/stage")
    assert kept.read_bytes() == b"ours"
    assert path.read_bytes() == b"unrelated"
    assert (moved / "stage").read_bytes() == b"other"
    assert error.value.filename is None
    assert kept.parent.name in str(error.value) and "moved" in str(error.value)


def test_lost_privacy_stops_even_a_disputed_return(tmp_path):
    path = tmp_path / "stage"
    path.write_bytes(b"ours")

    def lose_privacy(descriptor):
        if not path.exists():
            next(tmp_path.glob(".beatneat-recovery-*")).chmod(0o750)
        return _holds(descriptor)

    with pytest.raises(OSError) as error:
        remove_verified_file_by_handle(path, lose_privacy)
    assert not path.exists()
    (kept,) = tmp_path.glob("*/stage")
    assert kept.read_bytes() == b"ours"
    assert str(kept) in str(error.value)
