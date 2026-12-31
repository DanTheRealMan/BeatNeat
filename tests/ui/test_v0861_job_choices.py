"""Cancel's and Start's questions, and each control's state per job state (0.8.61).

Start, Pause, Continue and Cancel for every long-running operation (never Stop
or Restart). Cancel asks first and, for a file-writing job, says plainly that the files already
written stay written and points to Activity for available Undo actions. Start asks "Continue
from N of M" (the default) or "Start over" when the job is paused with its work kept. The words
are plain: the job's name and counts, never an id.
"""

from __future__ import annotations

import re
from typing import Any

import pytest
from PySide6.QtCore import QObject, QThread

from beatneat.ui import job_choices, window_jobs
from beatneat.ui.background_workers import ScanCancellationToken
from beatneat.ui.job_choices import (
    answer_with,
    cancel_question,
    confirm_run_cancel,
    guard_start,
    start_question,
)
from beatneat.ui.job_controls import JobControlBar
from beatneat.ui.window_jobs import ITEM_LOOP, JobControls, WindowJob

_ID = re.compile(r"\b[0-9a-f]{32}\b|\b[a-z_]+\.[a-z_.]+\b|_")


def _plain(*texts: str) -> None:
    for text in texts:
        assert not _ID.search(text), text
        assert "Stop" not in text and "Restart" not in text, text


def test_the_words_are_the_owners() -> None:
    assert window_jobs.START_TEXT == "Start"
    assert window_jobs.PAUSE_TEXT == "Pause"
    assert window_jobs.CONTINUE_TEXT == "Continue"
    assert window_jobs.CANCEL_TEXT == "Cancel"
    assert window_jobs.START_OVER_TEXT == job_choices.START_OVER_TEXT == "Start over"
    assert not hasattr(window_jobs, "STOP_TEXT")


def test_cancel_asks_in_plain_words_and_a_writer_says_its_writes_stay() -> None:
    reader = cancel_question("Fingerprinting", done=410, total=1_000, unit="files")
    assert reader.title == "Cancel: Fingerprinting"
    assert reader.text == (
        "Fingerprinting ends at its next safe point and its progress (410 of 1,000 files done) "
        "is discarded. The next Start begins from the beginning."
    )
    assert reader.confirm == "Cancel the job" and reader.keep == "Keep it"
    writer = cancel_question(
        "Writing BPM and key tags", done=12, total=40, unit="files", writes_files=True, paused=True
    )
    assert "ends now" in writer.text
    assert writer.detail == (
        "No more files are written. The files already written stay written. Check Activity for "
        "available Undo actions."
    )
    _plain(reader.title, reader.text, reader.detail, writer.text, writer.detail)


def test_start_asks_continue_from_n_of_m_or_start_over() -> None:
    question = start_question("Genre repair", done=31_700, total=85_738, unit="files")
    assert question.title == "Genre repair is paused"
    assert question.continue_label == "Continue from 31,700 of 85,738 files"
    assert question.start_over == "Start over" and question.not_now == "Not now"
    _plain(question.title, question.text, question.detail, question.continue_label)


def _paused_job(discarded: list[int], continued: list[int]) -> WindowJob[QObject]:
    job: WindowJob[QObject] = WindowJob(
        "scan",
        label="Scanning",
        controls=ITEM_LOOP,
        on_continue=lambda: continued.append(1) or True,
        on_discard=lambda: discarded.append(1),
    )
    job.begin(100)
    job.advance(40, 100)
    job.state = "stopped"  # a Pause ended the work and kept it
    return job


def test_guard_start_continues_starts_over_or_does_nothing() -> None:
    discarded: list[int] = []
    continued: list[int] = []
    job = _paused_job(discarded, continued)
    with answer_with(start="continue") as asked:
        assert guard_start(None, job) is False
    assert continued == [1] and discarded == []
    assert asked[0].continue_label == "Continue from 40 of 100 files"
    with answer_with(start=None):
        assert guard_start(None, job) is False  # Not now
    assert continued == [1] and discarded == []
    with answer_with(start="start_over"):
        assert guard_start(None, job) is True  # the caller starts fresh
    assert discarded == [1] and job.state == "idle" and not job.progress.started
    # Nothing paused: Start just starts.
    with answer_with(start="continue") as asked:
        assert guard_start(None, job) is True
    assert asked == []


@pytest.mark.parametrize(
    ("state", "active", "pause", "continue_", "cancel"),
    [
        ("running", True, True, False, True),
        ("stopping", True, False, False, True),
        ("paused", True, False, True, True),
        ("stopped", False, False, True, True),
        ("cancelling", True, False, False, False),
        ("finished", False, False, False, False),
        ("idle", False, False, False, False),
    ],
)
def test_each_control_per_job_state(
    qtbot: Any, state: str, active: bool, pause: bool, continue_: bool, cancel: bool
) -> None:
    job: WindowJob[QObject] = WindowJob(
        "fingerprint",
        label="Fingerprinting",
        controls=ITEM_LOOP,
        on_continue=lambda: True,
    )
    job.begin(100)
    job.advance(30, 100)
    if active:
        job.thread = QThread()
        job.cancellation = ScanCancellationToken()
    job.state = state  # type: ignore[assignment]
    bar = JobControlBar("stateJob", lambda: [job])
    qtbot.addWidget(bar)
    try:
        bar.refresh()
        if state in {"finished", "idle"}:
            assert bar.isHidden()
            return
        assert bar.pause_button.isEnabled() is pause, state
        assert bar.continue_button.isEnabled() is continue_, state
        assert bar.continue_button.isHidden() is not continue_, state
        assert bar.pause_button.isHidden() is continue_, state
        assert bar.cancel_button.isEnabled() is cancel, state
        _plain(
            bar.pause_button.toolTip(), bar.continue_button.toolTip(), bar.cancel_button.toolTip()
        )
    finally:
        job.thread = None


def test_a_job_that_cant_hold_part_way_says_so() -> None:
    one_step = JobControls()
    assert not one_step.can_pause and not one_step.cancel
    assert one_step.cancel_tooltip() == "This step has to finish before the job can stop."
    cancel_only = JobControls(stop=True)
    assert not cancel_only.can_pause and cancel_only.cancel
    assert "can't hold part-way" in cancel_only.pause_tooltip()
    writer = JobControls(pause=True, stop=True, continue_after_stop=True, writes_files=True)
    assert "stay written. Check Activity for available Undo actions." in writer.cancel_tooltip()


def test_a_server_runs_cancel_question_reads_its_document() -> None:
    run = {
        "status": "paused",
        "progress": {"done": 3, "total": 8, "unit_name": "albums"},
        "controls": {"cancel": True},
    }
    with answer_with(cancel=True) as asked:
        assert confirm_run_cancel(None, "Embedding covers", run, writes_files=True)
    question = asked[0]
    assert "3 of 8 albums done" in question.text and "ends now" in question.text
    assert "Undo" in question.detail


@pytest.mark.parametrize("moved_on", [False, True])
def test_the_shared_cancel_acts_on_what_its_question_was_about(qtbot: Any, moved_on: bool) -> None:
    """0.8.64 (T1017c): a job names what a Cancel asked now is about (``subject``: its running
    segment). While the question was open its next segment started; confirming cancelled that
    one. The Cancel acts only while the subject is unchanged, and says when it did not."""

    segment = [1]
    cancelled: list[int] = []
    missed: list[bool] = []
    job: WindowJob[QObject] = WindowJob(
        "compare",
        label="Comparing",
        controls=ITEM_LOOP,
        busy=lambda: True,
        on_cancel=lambda: cancelled.append(segment[0]),
    )
    job.subject = lambda: segment[0]
    job.on_cancel_missed = lambda: missed.append(True)
    job.begin(100)
    bar = JobControlBar("subjectJob", lambda: [job])
    qtbot.addWidget(bar)

    def answer(_parent: Any, _question: Any) -> bool:
        if moved_on:
            segment[0] = 2  # the next segment started while the question was open
        return True

    saved = job_choices._cancel_answer
    job_choices._cancel_answer = answer
    try:
        bar.refresh()
        bar.cancel()
    finally:
        job_choices._cancel_answer = saved
    if moved_on:
        assert cancelled == [] and missed == [True]
        assert job.state == "running"
    else:
        assert cancelled == [1] and missed == []
        assert job.state == "cancelling"


def test_a_cancel_answered_after_the_job_ended_says_nothing_was_cancelled(qtbot: Any) -> None:
    """0.8.64 (T1017d): the job ended while Cancel's question was open (nothing runs or is
    paused now). Answering it said nothing: the job could not be cancelled any more, so the
    Cancel was not told it missed."""

    running = [True]
    cancelled: list[bool] = []
    missed: list[bool] = []
    job: WindowJob[QObject] = WindowJob(
        "compare",
        label="Comparing",
        controls=ITEM_LOOP,
        busy=lambda: running[0],
        on_cancel=lambda: cancelled.append(True),
    )
    job.subject = lambda: "segment 1" if running[0] else None
    job.on_cancel_missed = lambda: missed.append(True)
    job.begin(100)
    bar = JobControlBar("endedJob", lambda: [job])
    qtbot.addWidget(bar)

    def answer(_parent: Any, _question: Any) -> bool:
        running[0] = False  # it finished while the question was open
        job.state = "finished"
        return True

    saved = job_choices._cancel_answer
    job_choices._cancel_answer = answer
    try:
        bar.refresh()
        assert not bar.cancel()
    finally:
        job_choices._cancel_answer = saved
    assert cancelled == [] and missed == [True]
