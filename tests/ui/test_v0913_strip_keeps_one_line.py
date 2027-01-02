"""0.9.13 (owner, 2 Jan 2027): the strip flipped between a server run's words and the job's line.

Every answer of the background server (each 0.75 s) wrote the status line, which hid the job's
line; the strip's timer (each 0.5 s) put the job's line back. One of them now owns the strip.
"""

from __future__ import annotations

import ast
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QWidget
from pytestqt.qtbot import QtBot

import beatneat.ui
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.activity_strip import (
    NOTICE_SECONDS,
    ActivityStripJobs,
    StripStatusLabel,
    say_progress,
)
from beatneat.ui.home_workspace import RunningJob
from beatneat.ui.main_window import MainWindow
from beatneat.ui.server_review_apply import ServerReviewApply
from beatneat.ui.track_server_runs import TrackServerRuns

_WAITS: dict[str, Any] = {
    "line": "Identify · 0 of 1 tracks done · Waiting: another job uses these songs",
    "waiting_seconds": None,
    "waiting_for": {"error": "lane_conflict", "conflicts": [{"run_id": "a" * 32}]},
}


class _Strip:
    def __init__(self, qtbot: QtBot) -> None:
        self.now = 0.0
        self.jobs = [RunningJob("Identify", "0 of 1 tracks", key="track_server_run")]
        self.parent = QWidget()
        qtbot.addWidget(self.parent)
        self.status = StripStatusLabel(self.parent)
        self.strip = ActivityStripJobs(
            lambda: self.jobs,
            open_activity=lambda: None,
            status=self.status,
            seconds=lambda: self.now,
            parent=self.parent,
        )
        self.strip.timer.stop()
        self.strip.label.setParent(self.parent)
        self.strip.refresh()

    def shown(self) -> str:
        job = not self.strip.label.isHidden()
        assert job != (not self.status.isHidden())  # always one of the two
        return "job" if job else "notice"


def test_a_running_jobs_words_never_take_the_place_of_its_line(qtbot: QtBot) -> None:
    strip = _Strip(qtbot)
    seen = []
    for tick in range(40):  # 20 s of the strip's timer beside the server's answers
        strip.now = tick * 0.5
        if tick % 3 != 2:
            say_progress(strip.status, "Running on the background server · Identify")
            seen.append(strip.shown())
        strip.strip.refresh()
        seen.append(strip.shown())
    strip.strip.shutdown()
    assert set(seen) == {"job"}


def test_a_notice_beside_a_job_can_be_read_and_the_jobs_line_comes_back(qtbot: QtBot) -> None:
    strip = _Strip(qtbot)
    strip.now = 10.0
    strip.status.setText("Not started · This window is read-only.")
    strip.strip.refresh()
    assert strip.shown() == "notice"  # before, it was gone within half a second
    strip.now += NOTICE_SECONDS - 0.1
    strip.strip.refresh()
    assert strip.shown() == "notice"
    strip.now += 0.2
    strip.strip.refresh()
    assert strip.shown() == "job"
    strip.strip.shutdown()


def test_a_part_that_still_writes_the_status_line_does_not_make_the_strip_flip(
    qtbot: QtBot,
) -> None:
    """Whatever keeps writing the plain status line, the strip changes once, not each time."""

    strip = _Strip(qtbot)
    seen = [strip.shown()]
    for tick in range(60):
        strip.now = tick * 0.5
        if tick % 2:
            strip.status.setText(f"Working {tick}")
            seen.append(strip.shown())
        strip.strip.refresh()
        seen.append(strip.shown())
    strip.strip.shutdown()
    assert sum(before != after for before, after in pairwise(seen)) == 1


def test_a_jobs_end_ends_the_notices_hold(qtbot: QtBot) -> None:
    strip = _Strip(qtbot)
    strip.status.setText("A notice")
    strip.jobs.clear()
    strip.strip.refresh()
    strip.jobs.append(RunningJob("Scan", "1 file", key="scan"))
    strip.strip.refresh()
    assert strip.shown() == "job"
    strip.strip.shutdown()


@pytest.fixture
def window(qtbot: QtBot, tmp_path: Path) -> MainWindow:
    made = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(made)
    return made


@pytest.mark.parametrize("kind", ["track", "review"])
def test_a_waiting_server_run_says_what_it_waits_for(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    runs: TrackServerRuns | ServerReviewApply
    if kind == "track":
        runs = TrackServerRuns(window)
        monkeypatch.setattr(type(runs._runner), "busy", property(lambda _self: True))
    else:
        runs = window.review_apply_controller._server_changes()
    runs.job.begin(1)
    runs._described.emit(_WAITS)
    assert runs.job.line() == _WAITS["line"]
    assert runs.job.blocking_run == "a" * 32  # the strip's Show button
    runs._described.emit({})
    assert runs.job.blocking_run == "" and runs.job.server_line == ""
    runs.job.release()


def test_no_progress_step_writes_the_plain_status_line() -> None:
    """The source itself: a step that reports progress uses ``say_progress``."""

    allowed = {
        # Writing moves between the programs: its words are the notice, no job has the line.
        "WriterLeaseController",
        # Select all in the Library is no job of the strip.
        "LibraryActionsController._on_select_all_progress",
    }
    found = []
    for path in Path(beatneat.ui.__path__[0]).glob("*.py"):
        for kind in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(kind, ast.ClassDef) or kind.name in allowed:
                continue
            steps = {step.name: step for step in kind.body if isinstance(step, ast.FunctionDef)}
            plain = {name for name, step in steps.items() if any(map(_writes, ast.walk(step)))}
            for name, step in steps.items():
                if "progress" not in name.lower() or f"{kind.name}.{name}" in allowed:
                    continue
                called = {
                    call.func.attr
                    for call in ast.walk(step)
                    if isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Attribute)
                    and ast.unparse(call.func.value) == "self"
                    and not any(word.arg == "running" for word in call.keywords)
                }
                if name in plain or called & plain:
                    found.append(f"{path.name}: {kind.name}.{name}")
    assert not found


def _writes(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "setText"
        and ast.unparse(node.func.value).endswith("status_label")
        and "window" in ast.unparse(node.func.value)
    )
