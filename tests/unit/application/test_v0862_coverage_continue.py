"""0.8.62: the library coverage check pauses at a folder and continues with the folders left.

Pause keeps the progress on disk and Continue picks it up, also after a
restart. The coverage walk now stops at the next folder when a Pause is asked, returns its
position (the folders still to list, the folders listed, the files found and the counts), and a
walk started from that position lists only the folders left and gives exactly the result of an
uninterrupted walk. Synthetic folders and a temporary database only.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from beatneat.application import library_coverage
from beatneat.application.library_coverage import audit_library_coverage, walk_remaining
from beatneat.application.scan_service import ScanService
from beatneat.audio.media import inspect_media
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import RootRepository
from beatneat.domain.scope import OperationScope, ScanRoot


def _file(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\0" * 64)
    return path


@pytest.fixture
def library(tmp_path: Path) -> Iterator[tuple[Callable[[], Any], Path]]:
    engine = create_database(tmp_path / "library.sqlite3")
    factory = create_session_factory(engine)
    music = tmp_path / "Music"
    scanned = [
        _file(music / f"Artist {artist}" / f"Album {album}" / f"{track:02d} Song.mp3")
        for artist in range(3)
        for album in range(2)
        for track in range(1, 3)
    ]
    ScanService(factory, inspector=inspect_media, batch_size=50).scan(
        OperationScope(roots=(ScanRoot(music),))
    )
    with factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(music), available=True)
    # Files the Library never saw, and one inventoried file that is gone.
    _file(music / "Artist 0" / "Album 0" / "01 Song.flac")
    _file(music / "Artist 2" / "Bootleg" / "d1t01.wma")
    _file(music / "Loose" / "Single.ape")
    scanned[3].unlink()
    try:
        yield factory, music
    finally:
        engine.dispose()


_TIMING = frozenset({"elapsed_seconds", "walk", "continued"})


def _decided(result: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in result.items() if key not in _TIMING}


class _Listings:
    """The folders the walk lists, in order."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.folders: list[str] = []
        real = os.scandir

        def scandir(path: Any) -> Any:
            self.folders.append(os.fspath(path))
            return real(path)

        monkeypatch.setattr(library_coverage.os, "scandir", scandir)


def test_a_paused_walk_continues_with_the_folders_left_and_gives_the_whole_result(
    library: tuple[Callable[[], Any], Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    factory, _music = library
    expected = audit_library_coverage(factory)
    assert expected["complete"] and expected["missing_count"] == 3
    assert expected["gone"]["count"] == 1
    listings = _Listings(monkeypatch)

    first = audit_library_coverage(factory, pause_requested=lambda: len(listings.folders) >= 4)

    assert first["status"] == "paused" and not first["complete"]
    walk = first["walk"]
    assert walk is not None and walk["root_index"] == 0
    listed_first = list(listings.folders)
    assert len(listed_first) == 4 and walk_remaining(walk)
    assert "Paused after" in first["summary"]
    listings.folders.clear()

    resumed = audit_library_coverage(factory, resume=walk)

    assert resumed["continued"] and resumed["complete"]
    # Every folder listed once: none again, none skipped.
    assert not set(listings.folders) & set(listed_first)
    assert sorted(listed_first + listings.folders) == sorted(audit_folders(factory, monkeypatch))
    assert _decided(resumed) == _decided(expected)


def audit_folders(factory: Callable[[], Any], monkeypatch: pytest.MonkeyPatch) -> list[str]:
    listings = _Listings(monkeypatch)
    audit_library_coverage(factory)
    return listings.folders


def test_the_walk_hands_its_position_to_a_checkpoint_as_it_goes(
    library: tuple[Callable[[], Any], Path],
) -> None:
    factory, _music = library
    positions: list[dict[str, Any]] = []

    result = audit_library_coverage(factory, checkpoint=positions.append, checkpoint_seconds=0.0)

    assert result["complete"] and positions
    # Each is a position a walk can continue from, with the folders left so far.
    last = positions[-1]
    again = audit_library_coverage(factory, resume=last)
    assert again["continued"] and _decided(again) == _decided(result)


def test_a_position_of_other_roots_starts_over(
    library: tuple[Callable[[], Any], Path], tmp_path: Path
) -> None:
    factory, _music = library
    paused = audit_library_coverage(factory, pause_requested=lambda: True)
    walk = dict(paused["walk"])
    walk["roots"] = [{"path": str(tmp_path / "Elsewhere"), "recursive": True}]

    result = audit_library_coverage(factory, resume=walk)

    assert not result["continued"] and result["complete"]
    assert audit_library_coverage(factory, resume={"version": 99})["continued"] is False
