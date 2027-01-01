"""Time a real Windows directory walk independently of fixture creation."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import pytest

from beatneat.application import hidden_songs

pytestmark = pytest.mark.performance


@pytest.mark.skipif(os.name != "nt", reason="Windows directory entries")
def test_windows_folder_listings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []
    listing = hidden_songs.listing

    def counted(folder, stop):
        calls.append(folder)
        return listing(folder, stop)

    monkeypatch.setattr(hidden_songs, "listing", counted)
    with TemporaryDirectory(dir=tmp_path) as root:
        paths = []
        for number in range(100):
            folder = Path(root) / str(number)
            folder.mkdir()
            for index in range(200):
                path = folder / f"{index}.mp3"
                path.touch()
                paths.append(path)
        start = perf_counter()
        scan = hidden_songs.FolderScan(lambda: False)
        assert all(not scan.marks(path)[0] & hidden_songs.HIDDEN for path in paths)
        print(f"{len(paths)} files, {len(calls)} listings, {perf_counter() - start:.3f} seconds")
        assert len(calls) == len(set(calls)) == 100
