"""Library readers coexist and keep a future switch out until every process is done."""

from pathlib import Path

import pytest

from beatneat import data_folders
from beatneat.data_folders import DataFolderStartupError


def test_readers_cover_the_entire_launch_and_release_on_failure(tmp_path: Path) -> None:
    old, new = tmp_path / "old/v0", tmp_path / "new/v0"
    with pytest.raises(ValueError, match="cancel"), data_folders.library_reader(old, new):
        with (
            data_folders.library_reader(old, new),
            pytest.raises(DataFolderStartupError),
            data_folders._library_lock(old, new, exclusive=True),
        ):
            pytest.fail("a reader was ignored")
        with (
            pytest.raises(DataFolderStartupError),
            data_folders._library_lock(old, new, exclusive=True),
        ):
            pytest.fail("the first reader lost its lock")
        raise ValueError("cancel")
    with (
        data_folders._library_lock(old, new, exclusive=True),
        pytest.raises(DataFolderStartupError),
        data_folders.library_reader(old, new),
    ):
        pytest.fail("a busy choice was admitted")
    assert not old.exists() and not new.exists()


def test_no_reader_file_for_absent_uninstall(tmp_path: Path) -> None:
    parent = tmp_path / "absent"
    with data_folders.library_reader(parent / "old/v0", parent / "new/v0", create=False):
        assert not parent.exists()
    assert not parent.exists()


def test_reader_never_follows_a_link_to_an_unrelated_file(tmp_path: Path) -> None:
    old, new = tmp_path / "old/v0", tmp_path / "new/v0"
    other = tmp_path / "unrelated"
    other.write_bytes(b"unchanged")
    lock = data_folders.choice_file(old, new).with_suffix(".lock")
    lock.hardlink_to(other)
    with pytest.raises(DataFolderStartupError), data_folders.library_reader(old, new):
        pytest.fail("an unrelated file was locked")
    assert other.read_bytes() == b"unchanged"
