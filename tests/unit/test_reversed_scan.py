"""The release probe changes enumeration only in the pytest session that requests it."""

import os
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace

import pytest


def test_reversed_scan_is_opt_in_and_restores_the_previous_scanner(tmp_path: Path) -> None:
    previous = os.scandir
    from scripts import reversed_scan

    assert os.scandir is previous
    (tmp_path / "B.mp3").write_bytes(b"tone")
    (tmp_path / "C").mkdir()
    (tmp_path / "A.mp3").touch()

    with ExitStack() as cleanup:
        reversed_scan.pytest_configure(SimpleNamespace(add_cleanup=cleanup.callback))
        assert os.scandir is not previous
        with os.scandir(path=tmp_path) as entries:
            assert iter(entries) is entries
            folder, song, last = entries
        assert [folder.name, song.name, last.name] == ["C", "B.mp3", "A.mp3"]
        assert folder.is_dir()
        assert song.is_file() and song.stat().st_size == 4
        assert Path(song) == tmp_path / "B.mp3"
        with os.scandir(os.fsencode(tmp_path)) as raw:
            assert [entry.name for entry in raw] == [b"C", b"B.mp3", b"A.mp3"]
        with pytest.raises(FileNotFoundError):
            os.scandir(tmp_path / "absent")
    assert os.scandir is previous


def test_reversed_listdir_preserves_types_and_drives_path_enumeration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from scripts import reversed_scan

    previous = os.listdir
    for name in ("B.mp3", "C.mp3", "A.mp3"):
        (tmp_path / name).touch()
    monkeypatch.chdir(tmp_path)
    expected = ["C.mp3", "B.mp3", "A.mp3"]
    with ExitStack() as cleanup:
        reversed_scan.pytest_configure(SimpleNamespace(add_cleanup=cleanup.callback))
        assert os.listdir is not previous
        assert os.listdir() == os.listdir(None) == os.listdir(path=tmp_path) == expected
        assert os.listdir(os.fsencode(tmp_path)) == [os.fsencode(name) for name in expected]
        assert [p.name for p in tmp_path.iterdir()] == expected
        assert [p.name for p in tmp_path.glob("*.mp3")] == expected
        with pytest.raises(FileNotFoundError):
            os.listdir(tmp_path / "absent")
    assert os.listdir is previous


def test_reversed_scan_closes_partly_consumed_iterators(tmp_path: Path) -> None:
    from scripts import reversed_scan

    (tmp_path / "A").touch()
    (tmp_path / "B").touch()
    with ExitStack() as cleanup:
        reversed_scan.pytest_configure(SimpleNamespace(add_cleanup=cleanup.callback))
        with os.scandir(tmp_path) as entries:
            assert next(entries).name == "B"
        assert list(entries) == []
        second = os.scandir(tmp_path)
        second.close()
        assert list(second) == []
