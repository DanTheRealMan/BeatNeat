"""0.8.37 (part LA): the replacement-copy search knows Samba and Windows recycle bins.

Until 0.8.37 ``recovery_copy_search`` looked only in QNAP ``@Recycle`` and Synology ``#recycle``
folders. A Samba share keeps deleted files in ``.recycle`` (a tree, a folder per user, or side by
side) and a local drive in ``$RECYCLE.BIN``, where Windows renames each file ``$R`` plus six
characters and keeps its name in a ``$I`` record beside it. Synthetic files in temporary folders
only; the real recycle bins of the computer running the tests are never read.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.automation.test_v0761_duplicate_copies import _mp3

from beatneat.application import recovery_copy_search
from beatneat.application.recovery_copy_search import (
    recovery_candidates,
    recycle_bin_folders,
    windows_recycled_name,
)


@pytest.fixture(autouse=True)
def only_test_folders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The search sees this test's folders only (never the drive's own Recycle Bin)."""

    recovery_copy_search.clear_cache()
    real_is_dir = recovery_copy_search._is_dir
    monkeypatch.setattr(
        recovery_copy_search,
        "_is_dir",
        lambda candidate: tmp_path in candidate.parents and real_is_dir(candidate),
    )


def _windows_record(folder: Path, token: str, original: str, *, version: int) -> Path:
    """A ``$I`` record of a Windows Recycle Bin file (version 1: Vista-8.1, 2: Windows 10+)."""

    header = version.to_bytes(8, "little") + (1234).to_bytes(8, "little") + bytes(8)
    path_bytes = (original + "\0").encode("utf-16-le")
    if version == 1:
        body = path_bytes.ljust(520, b"\0")
    else:
        body = (len(original) + 1).to_bytes(4, "little") + path_bytes
    record = folder / f"$I{token}.mp3"
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_bytes(header + body)
    return record


def test_samba_and_windows_recycle_bins_are_searched_whole(tmp_path: Path) -> None:
    share = tmp_path / "share"
    recovery = share / "MP3 Cleaner Recovery" / "v0.8.37"
    recovery.mkdir(parents=True)
    samba = share / ".recycle"
    windows = share / "$RECYCLE.BIN"
    qnap = share / "@Recycle" / "MP3 Cleaner Recovery"
    for folder in (samba, windows, qnap):
        folder.mkdir(parents=True)

    folders = recycle_bin_folders([recovery])

    assert set(folders) == {samba, windows, qnap}
    # A folder inside a recycle bin adds no recycle bin of its own.
    assert recycle_bin_folders([samba / "user" / "Music"]) == []


def test_a_recycled_samba_copy_is_found_by_its_name(tmp_path: Path) -> None:
    share = tmp_path / "share"
    damaged = _mp3(
        share / "Music" / "Artist" / "Artist - Title.mp3", title="Title", artist="Artist"
    )
    clean = _mp3(
        share / ".recycle" / "user" / "Artist - Title.mp3", title="Title", artist="Artist", kbps=320
    )

    found, searched = recovery_candidates(
        title="Title",
        artist="Artist",
        duration_seconds=None,
        damaged_path=str(damaged),
        folders=[(folder, "recycle_bin") for folder in recycle_bin_folders([damaged.parent])],
    )

    assert [item["path"] for item in found] == [str(clean)]
    assert found[0]["bitrate_kbps"] == 320
    assert [entry["folder"] for entry in searched] == [str(share / ".recycle")]


@pytest.mark.parametrize("version", [1, 2])
def test_a_windows_recycle_bin_file_is_found_by_the_name_it_had(
    tmp_path: Path, version: int
) -> None:
    drive = tmp_path / "drive"
    damaged = _mp3(drive / "Music" / "Artist - Title.mp3", title="Title", artist="Artist")
    user_bin = drive / "$RECYCLE.BIN" / "S-1-5-21-1000"
    recycled = _mp3(user_bin / "$RA1B2C3.mp3", title="Title", artist="Artist", kbps=192)
    _windows_record(user_bin, "A1B2C3", r"M:\Music\Artist - Title.mp3", version=version)
    # Another deleted song, and a record whose file is gone, are not candidates.
    _mp3(user_bin / "$RZZZZZZ.mp3", title="Other", artist="Artist")
    _windows_record(user_bin, "ZZZZZZ", r"M:\Music\Artist - Other.mp3", version=version)
    _windows_record(user_bin, "GONE00", r"M:\Music\Artist - Title.mp3", version=version)

    assert windows_recycled_name(recycled) == "Artist - Title.mp3"
    assert windows_recycled_name(damaged) is None  # not a Recycle Bin file
    found, searched = recovery_candidates(
        title="Title",
        artist="Artist",
        duration_seconds=None,
        damaged_path=str(damaged),
        folders=[(folder, "recycle_bin") for folder in recycle_bin_folders([damaged.parent])],
    )

    assert [item["path"] for item in found] == [str(recycled)]
    assert found[0]["original_name"] == "Artist - Title.mp3"
    assert found[0]["location"] == "recycle_bin"
    # Two Recycle Bin files counted; the $I records are not audio.
    assert searched[0]["files"] == 2


def test_an_unreadable_or_unknown_windows_record_names_nothing(tmp_path: Path) -> None:
    folder = tmp_path / "$RECYCLE.BIN" / "S-1"
    folder.mkdir(parents=True)
    recycled = folder / "$RABCDEF.mp3"
    recycled.write_bytes(b"x")
    assert windows_recycled_name(recycled) is None  # no record
    (folder / "$IABCDEF.mp3").write_bytes((7).to_bytes(8, "little") + bytes(40))
    assert windows_recycled_name(recycled) is None  # unknown version
    (folder / "$IABCDEF.mp3").write_bytes(b"short")
    assert windows_recycled_name(recycled) is None  # truncated
