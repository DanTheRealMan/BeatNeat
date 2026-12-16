"""0.8.62: the automation server's coverage check continues from where it paused.

Every long job's Pause keeps its progress, and Continue picks it up, also after
a restart. ``library.coverage.audit`` as an operation run used to walk every folder again on
Continue. It now saves the walk's position as the run's checkpoint (every 30 seconds and when it
pauses): Continue after a Pause, a Stop or an interruption lists only the folders left, and the
result is the one an uninterrupted walk gives. Synthetic folders and temporary databases only.
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from beatneat.application import library_coverage
from beatneat.application.scan_service import ScanService
from beatneat.audio.media import inspect_media
from beatneat.automation.runs import CHECKPOINT_KEY, checkpoint_of, spec_of
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.operation_run_repository import OperationRunRepository
from beatneat.db.repositories import RootRepository
from beatneat.domain.scope import OperationScope, ScanRoot

AUDIT = "library.coverage.audit"


class _ProcessEnded(Exception):
    """The test's stand-in for a process that ended mid-run."""


def _file(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\0" * 64)
    return path


@pytest.fixture
def library(tmp_path: Path) -> Iterator[tuple[SessionFactory, Callable[[], AutomationService]]]:
    """A library of 3 artists with 2 albums each, scanned; then files the Library never saw, a
    folder it never saw and one inventoried file that is gone (every kind the result counts)."""

    database = tmp_path / "inventory.sqlite3"
    engine = create_database(database)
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
    _file(music / "Artist 0" / "Album 0" / "01 Song.flac")
    _file(music / "Artist 2" / "Bootleg" / "d1t01.wma")
    _file(music / "Loose" / "Single.ape")
    scanned[3].unlink()
    made: list[AutomationService] = []

    def make() -> AutomationService:
        service = AutomationService(
            paths=AppPaths(tmp_path, tmp_path / "cache", tmp_path / "logs", database),
            engine=engine,
            session_factory=factory,
        )
        made.append(service)
        return service

    try:
        yield factory, make
    finally:
        for service in made:
            service.close()
        engine.dispose()


class _Listings:
    """The folders the walk lists, in order; ``action`` runs once, as the ``at``-th starts."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.folders: list[str] = []
        self.at: int | None = None
        self.action: Callable[[], None] = lambda: None
        real = os.scandir

        def scandir(path: Any) -> Any:
            self.folders.append(os.fspath(path))
            if self.at is not None and len(self.folders) == self.at:
                self.action()
            return real(path)

        monkeypatch.setattr(library_coverage.os, "scandir", scandir)


# What says when or how the walk ran, not what it found.
_TIMING = frozenset({"elapsed_seconds", "walk", "continued", "rescan"})


def _decided(result: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in result.items() if key not in _TIMING}


def _running(service: AutomationService) -> str:
    runs = service.operation_runs.list_runs(status="running", operation=AUDIT)["runs"]
    assert len(runs) == 1, runs
    return str(runs[0]["run_id"])


def _stored(factory: SessionFactory, run_id: str) -> Any:
    with factory() as session:
        row = OperationRunRepository(session.connection()).get(run_id)
    assert row is not None
    return row


def _uninterrupted(
    make: Callable[[], AutomationService], listings: _Listings
) -> tuple[dict[str, Any], list[str]]:
    """The audit run in one go: what a paused and continued one must give."""

    run = make().submit_operation_run(AUDIT, {}, transport="test")
    assert run["status"] == "completed", run
    folders = list(listings.folders)
    listings.folders.clear()
    return dict(run["result"]), folders


def test_the_coverage_run_saves_its_position_and_continues_after_a_restart() -> None:
    spec = spec_of(AUDIT)
    assert spec.hooks == "checkpoint" and spec.resume == "all" and spec.resume_after_stop


@pytest.mark.parametrize("control", ["pause", "stop"])
def test_continue_lists_only_the_folders_left_and_gives_the_whole_result(
    library: tuple[SessionFactory, Callable[[], AutomationService]],
    monkeypatch: pytest.MonkeyPatch,
    control: str,
) -> None:
    factory, make = library
    listings = _Listings(monkeypatch)
    expected, every_folder = _uninterrupted(make, listings)
    assert expected["complete"] and expected["missing_count"] == 3
    assert expected["gone"]["count"] == 1 and len(every_folder) == 12

    service = make()
    pressed = service.pause_operation_run if control == "pause" else service.stop_operation_run
    # Pause (or the Stop alias) while the fourth folder is listed: it finishes that folder.
    listings.at, listings.action = 4, lambda: pressed(_running(service))
    first = service.submit_operation_run(AUDIT, {}, transport="test")
    run_id = first["run_id"]

    assert first["status"] == "paused", first
    assert first["controls"]["resume"] is True
    assert first["result"]["status"] == "paused" and not first["result"]["complete"]
    assert "walk" not in first["result"] and CHECKPOINT_KEY not in first["result"]
    listed_first = list(listings.folders)
    assert len(listed_first) == 4
    saved = checkpoint_of(AUDIT, _stored(factory, run_id).result)
    assert saved is not None and saved["pending"]
    # The position stays small: counts and the Library files not found so far, not every path.
    assert "found" not in saved and len(saved["absent"]) <= 1
    assert saved["missing"]["count"] <= 3 and isinstance(saved["missing"]["samples"], list)

    # A restart: a new service continues the paused run.
    listings.folders.clear()
    finished = make().resume_operation_run(run_id)

    assert finished["status"] == "completed", finished
    assert finished["run_id"] == run_id and finished["segment"] == 2
    assert finished["result"]["continued"] is True
    # Every folder listed once: none again, none skipped.
    assert not set(listings.folders) & set(listed_first)
    assert sorted(listed_first + listings.folders) == sorted(every_folder)
    assert _decided(finished["result"]) == _decided(expected)


def test_an_interrupted_coverage_run_continues_from_its_last_checkpoint(
    library: tuple[SessionFactory, Callable[[], AutomationService]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    factory, make = library
    listings = _Listings(monkeypatch)
    expected, every_folder = _uninterrupted(make, listings)
    # A position after every folder (the walk writes one every 30 seconds in production).
    monkeypatch.setattr(library_coverage, "WALK_CHECKPOINT_SECONDS", 0.0)

    first = make()
    first.operation_runs.background = True
    release = threading.Event()

    def hold() -> None:
        if threading.current_thread().name.startswith("mp3-cleaner-run-"):
            release.wait(60)
            raise _ProcessEnded

    listings.at, listings.action = 6, hold
    run_id = first.submit_operation_run(AUDIT, {}, transport="test")["run_id"]
    deadline = time.monotonic() + 30
    while True:
        position = checkpoint_of(AUDIT, _stored(factory, run_id).result)
        if position is not None and len(position["walked"]) == 5:
            break
        assert time.monotonic() < deadline, "the checkpoint was never written"
        time.sleep(0.05)
    # The process ends: nothing more of it reaches the database.
    first.operation_runs.stop()
    first.operation_runs._write = lambda _call: None  # type: ignore[method-assign]
    release.set()
    listed_before = list(listings.folders[:5])
    listings.folders.clear()
    listings.at = None

    second = make()
    assert run_id in second.operation_runs.recover_interrupted()
    interrupted = second.get_operation_run(run_id)
    assert interrupted["status"] == "interrupted" and interrupted["controls"]["resume"] is True
    continued = second.resume_operation_run(run_id)

    assert continued["status"] == "completed", continued
    assert continued["progress"]["resumed_from"] == run_id
    assert continued["result"]["continued"] is True
    # The five folders the checkpoint held are not listed again; the one being listed when the
    # process ended is.
    assert not set(listings.folders) & set(listed_before)
    assert sorted(listed_before + listings.folders) == sorted(every_folder)
    assert _decided(continued["result"]) == _decided(expected)


def test_cancel_discards_the_position_and_the_next_run_walks_everything(
    library: tuple[SessionFactory, Callable[[], AutomationService]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    factory, make = library
    listings = _Listings(monkeypatch)
    _expected, every_folder = _uninterrupted(make, listings)
    service = make()
    listings.at, listings.action = 3, lambda: service.pause_operation_run(_running(service))
    run_id = service.submit_operation_run(AUDIT, {}, transport="test")["run_id"]

    cancelled = service.cancel_operation_run(run_id)

    assert cancelled["status"] == "cancelled", cancelled
    assert checkpoint_of(AUDIT, _stored(factory, run_id).result) is None
    listings.folders.clear()
    listings.at = None
    again = service.submit_operation_run(AUDIT, {}, transport="test")
    assert again["status"] == "completed" and again["result"]["continued"] is False
    assert sorted(listings.folders) == sorted(every_folder)


def test_a_direct_call_still_walks_once_and_reports_no_position(
    library: tuple[SessionFactory, Callable[[], AutomationService]],
) -> None:
    _factory, make = library
    result = make().library_coverage_audit()
    assert result["complete"] and result["walk"] is None and result["continued"] is False
