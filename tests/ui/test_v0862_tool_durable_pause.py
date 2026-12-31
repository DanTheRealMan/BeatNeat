"""0.8.62: the cover facts read pauses durably.

Every long job has Start, Pause, Continue and Cancel; Pause keeps the progress
on disk, lets go of the workers and the writer, and survives a restart; Cancel asks first and
discards it; Start while a job is paused asks "Continue from N of M" or "Start over".

* **Read cover facts** (``ui/cover_facts_dialog``): the read is an operation run, so a Pause ends
  its segment and the paused run is found again by a new window, whose Continue reads exactly
  the files still missing; Cancel discards its place (the facts read stay stored).

The old lossless conversion window's tests went with the window (0.8.62: no menu opened it since
0.8.44; WAV and SHN files convert through Format conversion's preset, an operation run).

Synthetic temporary files and databases only.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from tests.unit.automation.cover_facts_support import picture, track

from beatneat.application.cover_fact_reader import read_cover_facts
from beatneat.automation import cover_facts_runs
from beatneat.automation.runs import OperationRunManager
from beatneat.config import AppPaths
from beatneat.db.cover_facts_repository import CoverFactsStore
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.cover_facts_dialog import JOB_KEY as COVER_FACTS_JOB
from beatneat.ui.cover_facts_dialog import CoverFactsPage
from beatneat.ui.job_choices import answer_with
from beatneat.ui.main_window import MainWindow

# -- Read cover facts ----------------------------------------------------------------------------


def _cover_library(tmp_path: Path, count: int = 6) -> tuple[Any, list[str]]:
    from beatneat.automation.service import AutomationService

    music = tmp_path / "Music"
    for index in range(count):
        track(
            music / f"{index:02d}.mp3",
            title=f"T{index}",
            cover=picture(300 + index, seed=index + 1),
        )
    paths = AppPaths.from_base(tmp_path / "app")
    service = AutomationService.open(paths)
    service.add_root(music)
    service.update_settings({"cover_facts_at_scan": "off"})
    service.scan(roots=[music])
    service.close()
    return create_session_factory(create_database(paths.database_path)), sorted(
        str(path) for path in music.glob("*.mp3")
    )


class _Reader:
    """The cover reader, held before the file at ``hold_at`` (0-based) until released."""

    def __init__(self, hold_at: int | None) -> None:
        self.calls: list[str] = []
        self.hold_at = hold_at
        self.holding = threading.Event()
        self.release = threading.Event()

    def __call__(self, path: str) -> Any:
        self.calls.append(path)
        if self.hold_at is not None and len(self.calls) == self.hold_at + 1:
            self.holding.set()
            self.release.wait(10)
        return read_cover_facts(path)


def _open(window: MainWindow) -> CoverFactsPage:
    window.open_cover_facts_dialog()
    dialog = window._cover_facts_page
    assert isinstance(dialog, CoverFactsPage)
    dialog.songs.set_value("all")
    assert not dialog.songs.paths
    return dialog


def _status(factory: Any) -> list[str]:
    with factory() as session:
        return [
            str(row[0])
            for row in session.execute(
                text(
                    "SELECT status FROM operation_runs WHERE operation = :operation "
                    "ORDER BY submitted_at"
                ),
                {"operation": cover_facts_runs.OPERATION},
            )
        ]


def _paused_read(qtbot: Any, window: MainWindow, reader: _Reader) -> CoverFactsPage:
    """Start the read, Pause it while file ``hold_at`` is read: it pauses after that file."""

    dialog = _open(window)
    assert dialog.start()
    assert reader.holding.wait(10)
    qtbot.waitUntil(lambda: dialog.pause_button.isEnabled(), timeout=10_000)
    dialog.pause()
    # The pause is recorded before the file being read is let go.
    qtbot.waitUntil(lambda: not dialog.read.run_job.command_pending, timeout=10_000)
    reader.release.set()
    qtbot.waitUntil(lambda: dialog.paused, timeout=20_000)
    assert dialog.continue_button.isVisibleTo(dialog) and dialog.pause_button.isHidden()
    return dialog


def test_a_paused_cover_facts_read_continues_after_a_restart_with_exactly_the_files_left(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory, files = _cover_library(tmp_path)
    reader = _Reader(hold_at=2)
    monkeypatch.setattr(cover_facts_runs, "read_cover_facts", reader)
    monkeypatch.setattr(cover_facts_runs, "CHUNK", 1)
    first = MainWindow(factory)
    qtbot.addWidget(first)
    _paused_read(qtbot, first, reader)
    assert reader.calls == files[:3]
    assert CoverFactsStore(factory).counts()["rows"] == 3
    assert _status(factory) == ["paused"]
    first.close()

    # A restart: the new window finds the paused read and offers its Continue, at 3 of 6.
    reader.calls.clear()
    reader.hold_at = None
    again = MainWindow(factory)
    qtbot.addWidget(again)
    again.follow_paused_cover_facts_read()
    run_job = again.cover_facts_read().run_job
    qtbot.waitUntil(lambda: run_job.can_continue, timeout=15_000)
    job = run_job.job
    assert job in again.tool_jobs() and job.key == COVER_FACTS_JOB
    assert job.state == "paused" and "3 of 6 tracks done" in job.line()

    # Continue (the activity strip's) reads exactly the files still missing.
    assert job.continue_()
    qtbot.waitUntil(lambda: run_job.run.get("status") == "completed", timeout=20_000)
    assert reader.calls == files[3:]
    assert CoverFactsStore(factory).counts()["rows"] == 6
    assert not run_job.can_continue and _status(factory) == ["completed"]
    assert (job.progress.done, job.progress.total) == (6, 6)
    again.close()


def test_cancel_of_a_paused_cover_facts_read_forgets_its_place_and_keeps_the_facts(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory, files = _cover_library(tmp_path)
    reader = _Reader(hold_at=1)
    monkeypatch.setattr(cover_facts_runs, "read_cover_facts", reader)
    monkeypatch.setattr(cover_facts_runs, "CHUNK", 1)
    window = MainWindow(factory)
    qtbot.addWidget(window)
    dialog = _paused_read(qtbot, window, reader)

    # Start while it is paused asks first.
    with answer_with(start=None) as asked:
        assert not dialog.start()
    assert asked and asked[-1].continue_label == "Continue from 2 of 6 tracks"
    with answer_with(cancel=True) as asked:
        assert dialog.cancel()
    assert asked and "discarded" in asked[-1].text
    qtbot.waitUntil(lambda: _status(factory) == ["cancelled"], timeout=15_000)
    qtbot.waitUntil(lambda: not dialog.paused and dialog.start_button.isEnabled(), timeout=15_000)
    assert CoverFactsStore(factory).counts()["rows"] == 2
    assert "Cancelled after 2" in dialog.outcome.message_label.text()
    assert "facts read are kept" in dialog.outcome.message_label.text()

    # A new start is a new read of the rest.
    reader.calls.clear()
    reader.hold_at = None
    assert dialog.start()
    qtbot.waitUntil(lambda: _status(factory) == ["cancelled", "completed"], timeout=20_000)
    assert reader.calls == files[2:]
    window.close()


def test_closing_the_window_pauses_a_running_cover_facts_read(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory, files = _cover_library(tmp_path, count=4)
    reader = _Reader(hold_at=1)
    monkeypatch.setattr(cover_facts_runs, "read_cover_facts", reader)
    monkeypatch.setattr(cover_facts_runs, "CHUNK", 1)
    real_pause = OperationRunManager.pause_live

    def pause_live(manager: OperationRunManager, run_id: str, *, closing: bool = False) -> bool:
        # The pause is asked for (in memory) before the file being read is let go.
        asked = real_pause(manager, run_id, closing=closing)
        reader.release.set()
        return asked

    monkeypatch.setattr(OperationRunManager, "pause_live", pause_live)
    window = MainWindow(factory)
    qtbot.addWidget(window)
    dialog = _open(window)
    assert dialog.start()
    assert reader.holding.wait(10)
    qtbot.waitUntil(lambda: bool(dialog.read.run_job.run.get("run_id")), timeout=10_000)

    window.close()

    qtbot.waitUntil(lambda: _status(factory) == ["paused"], timeout=15_000)
    assert reader.calls == files[:2]
    assert CoverFactsStore(factory).counts()["rows"] == 2
