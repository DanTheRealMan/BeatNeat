"""A whole conversion on a drive that can only move a file by hard link, with and without lasting
file numbers. The finished song leaves its hidden work folder there without a recovery."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from tests.unit.application.test_v092_share_reads import _drive, _only_plain_moves
from tests.unit.application.test_v099_conversion_drive_away import CONVERTED, Library

from beatneat.filesystem import work_folder_notes


@pytest.mark.skipif(sys.platform != "linux", reason="Windows always has an exclusive rename.")
@pytest.mark.parametrize("drive", ["lasting numbers", "no number"])
def test_a_conversion_is_finished(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, drive: str
) -> None:
    monkeypatch.setattr(work_folder_notes, "_folder", None)
    library = Library(tmp_path, monkeypatch, "Track.wav")
    _only_plain_moves(monkeypatch)
    with _drive(monkeypatch, drive):
        done = library.convert()
    assert done.message == "The verified conversion is ready."
    (song,) = (path for path in library.drive.rglob("*") if path.is_file())
    assert song.suffix == ".flac" and song.read_bytes() == CONVERTED
    assert not any(path.name.startswith(".") for path in library.drive.rglob("*"))
